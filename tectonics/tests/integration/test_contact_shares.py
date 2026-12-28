import math
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from atlas_tectonics._private.integration.heat import contact_cells, contact_layer as L, contact_score as S, contact_shares as C
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from tests.integration.test_contact_cells import AWAY, INTO, OUTER, block

Q = L.Q
TOP, D = Q(68), float(L.DIFFUSED)
ROCK = dict(duration_s=L.DURATION, conductivity=L.CONDUCTIVITY, heat_capacity=L.HEAT_CAPACITY)


def new(kind='trench', new_k=None):
    return L.birth_moving(kind, 1473, 1573, low=1473, high=1573, inner_m=5711000, outer_m=int(OUTER), new_k=new_k)


def solved(record, tops):
    kept = []
    S.reference(record, tops, kept.append)
    return kept.pop()


def moved(record, tops):
    for top in tops:
        record = L.move(record, top, **ROCK)[0]
    return record


def seen(layer, right, faces, away=AWAY, into=INTO):
    # Isolate the existing arc and polynomial errors.
    return C.true_shares(layer, bool(right), away, into, faces, OUTER, 0., 0., 100., False,
                         prepared=C._prepare_cells(faces))


def added(layer, faces, spread, turned, ridge=False):
    prepared = C._prepare_cells(faces)
    real, flat = (C.true_shares(layer, True, AWAY, INTO, faces, OUTER, w, q, 100., ridge, prepared=prepared)['a'][1]
                  for w, q in ((spread, turned), (0., 0.)))
    return real-flat


def wedge(start, end, length, height):
    """A prism with one edge on the axis, between two angles from the contact."""
    low = [np.zeros(3), *(length*(math.sin(a)*INTO+math.cos(a)*AWAY) for a in (start, end))]
    high = [p+height*np.cross(INTO, AWAY) for p in low]
    faces, middle = [], sum(low+high)/6
    for ring in [low, high]+[[low[i], low[j], high[j], high[i]] for i, j in ((0, 1), (1, 2), (2, 0))]:
        ring = np.array(ring)
        inward = np.cross(ring[1]-ring[0], ring[2]-ring[0])@(ring[0]-middle) < 0
        faces.append((ring[::-1] if inward else ring, [('a', 1)]))
    return faces


class Shares(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.still = solved(new(), [Q(0)])          # nothing moves: erfc is exact
        cls.sinking = solved(new(), [TOP]*2)

    def test_a_still_contact_gives_the_heat_of_erfc(self):
        w, area = math.sqrt(4*D), 1e5*1e5
        beyond = lambda d: w*(math.exp(-(d/w)**2)/math.sqrt(math.pi)-d/w*math.erfc(d/w))/2      # of 1 K, deeper than d
        for right, sign in ((0, 100), (1, -100)):
            for low, high in ((0, 7), (0, 90000), (250, 251), (900, 5000)):
                with self.subTest(right=right, low=low):
                    found, most = seen(self.still, right, block('a', (low, high), (6e6, 6.1e6), (0, 1e5)))['a']
                    exact = sign*area*(beyond(low)-beyond(high))
                    self.assertLessEqual(abs(found-exact), most)
                    self.assertLess(most, .001*100*area*(high-low))

    def test_the_bound_holds_the_arcs_of_a_place_near_the_axis(self):
        # Depth is the arc and speed the distance from the axis: added up here at even points of the real block.
        from atlas_tectonics._private.integration.heat.contact_outer import _warmed
        for right in (0, 1):
            size = (0, 9000), (3e4, 4e4), (0, 1e4)
            found, most = seen(self.sinking, right, block('a', *size))['a']
            x, y = ((lo+(np.arange(1500)+.5)/1500*(hi-lo)) for lo, hi in size[:2])
            x, y = np.meshgrid(x, y[::15])
            r, d = np.hypot(x, y), np.hypot(x, y)*np.arctan2(x, y)
            exact = 100*_warmed(d if right else -d, 2., r/OUTER*float(TOP)).mean()*9e3*1e8
            self.assertLessEqual(abs(found-exact), most)
            self.assertGreater(most, abs(found-exact)*.9 if abs(found-exact) > 1e-3*abs(exact) else 0)

    def test_speed_goes_with_the_distance_from_the_axis(self):
        mesh = S._Mesh(6000.)
        w = np.zeros((S.SHARE+1, 2, S.SPACE+1))
        w[:2, 1, :2] = .5                           # as many times 100 K as the share of the greatest speed, at any depth
        layer = SimpleNamespace(w=(w, w), mesh=mesh, right=0., area=0., unit=100.)
        found, most = seen(layer, 1, block('a', (0, 3000), (8000, 9000), (0, 1000)))['a']
        x, y = np.meshgrid((np.arange(1000)+.5)*3, 8000+np.arange(1000)+.5)
        off = abs(found-100*np.hypot(x, y).mean()/OUTER*3e9)
        self.assertGreater(off, 1e3)
        self.assertLessEqual(off, most)
        self.assertLess(most, 20*off)

    def test_a_block_across_the_axis(self):
        # Beyond the axis depth goes on round it, as an arc: added up here at even points.
        from atlas_tectonics._private.integration.heat.contact_outer import _warmed
        for right in (0, 1):
            for size in (((0, 20000), (-20000, 20000), (0, 1000)), ((0, 900), (-300, 700), (0, 1e4)),
                         ((0, 900), (-700, -10), (0, 1e4)), ((200, 900), (-300, 700), (0, 1e4))):
                with self.subTest(right=right, size=size):
                    found, most = seen(self.sinking, right, block('a', *size))['a']
                    x, y = np.meshgrid(*(lo+(np.arange(700)+.5)/700*(hi-lo) for lo, hi in size[:2]))
                    r, d = np.hypot(x, y), np.hypot(x, y)*np.arctan2(x, y)
                    volume = np.prod([hi-lo for lo, hi in size])
                    exact = 100*np.concatenate([_warmed(a if right else -a, 2., b/OUTER*float(TOP)) for a, b in
                                                zip(np.array_split(d.ravel(), 50), np.array_split(r.ravel(), 50), strict=True)]).mean()*volume
                    self.assertLessEqual(abs(found-exact), most)
                    if size[0][1] == 20000:                             # smaller ones there may stay unresolved
                        self.assertLess(most, .1*volume)

    def test_a_sliver_that_starts_at_the_axis(self):
        # Real meshes hold cells 150 km long and 0.4 m wide between a contact and the axis' meridians. One lies beside its
        # contact, one stands across it. The second leans back past the axis, so that depth is an arc of up to 1.7 rad.
        from atlas_tectonics._private.integration.heat.contact_outer import _warmed
        for right in (0, 1):
            for turned in (0., 1.3, 1.7):
                with self.subTest(right=right, turned=turned):
                    found, most = seen(self.sinking, right, wedge(turned, turned+3e-6, 150000, 6e5))['a']
                    r = (np.arange(200000)+.5)*.75
                    d = r*(turned+1.5e-6)
                    heat = _warmed(d if right else -d, 2., r/OUTER*float(TOP))
                    exact = 100*float((heat*r).sum())*.75*3e-6*6e5
                    self.assertLessEqual(abs(found-exact), most)
                    self.assertLess(most, .1*150000**2/2*3e-6*6e5)

    def test_a_wedge_that_widens_from_the_axis(self):
        # Arcs count most far from the axis here. The sum round the axis is graded towards the contact and the axis.
        from atlas_tectonics._private.integration.heat.contact_outer import _warmed
        x, by = np.polynomial.legendre.leggauss(8)
        edges = np.append(0., np.geomspace(1e-7, 1, 40))
        part = (edges[:-1, None]+np.diff(edges)[:, None]*(x+1)/2).ravel()
        by = (np.diff(edges)[:, None]*by/2).ravel()
        for start, end, length in ((0, .1, 4e4), (.1, .3, 1e4)):
            with self.subTest(end=end):
                found, most = seen(self.sinking, 1, wedge(start, end, length, 1e5))['a']
                angle = start+(end-start)*part
                reach = length*math.cos((end-start)/2)/np.cos(angle-(start+end)/2)
                r = reach[:, None]*part
                heat = _warmed((r*angle[:, None]).ravel(), 2., r.ravel()/OUTER*float(TOP)).reshape(r.shape)
                exact = 100*1e5*(end-start)*float((heat*part*by).sum(1)@(reach**2*by))
                self.assertLessEqual(abs(found-exact), most)
                self.assertLess(most, 20*abs(found-exact))

    def test_what_a_flat_contact_misses_is_charged(self):
        faces, w = block('a', (0, 9000), (6e6, 6.1e6), (0, 1e5)), math.sqrt(4*D)
        self.assertAlmostEqual(added(self.still, faces, w, 0.)/(100*9000*1e10), .41*w/OUTER, 13)

    def test_a_sliver_pays_for_the_error_at_a_point_only(self):
        faces = block('a', (0, 1), (6e6, 6.1e6), (0, 1e5))
        spread, turned = math.sqrt(8*D), 2*float(TOP)/OUTER
        self.assertAlmostEqual(added(self.sinking, faces, spread, turned)/1e12,
                               (.41*spread+.75*2*float(TOP))/OUTER, 13)
        # Driven ridge: the two plates differ by 50 K, but new rock takes the range to 100 K.
        record = L.birth_moving('ridge', 1473, 1523, low=1473, high=1573,
                                inner_m=5711000, outer_m=int(OUTER), new_k=1573)
        ridge = solved(record, [TOP])
        spread, turned = math.sqrt(4*D), float(TOP)/OUTER
        gone = float(TOP)/(2*spread)
        self.assertAlmostEqual(added(ridge, faces, spread, turned, ridge=True)/1e12,
                               (.41+2.6*gone)*spread/OUTER+(7.6+8.6*gone)*turned, 12)

    def test_beyond_the_stored_layer_a_path_can_still_reach_the_plane(self):
        faces = block('a', (7000, 8000), (5e6, 5.001e6), (0, 1000))
        w = math.sqrt(4*D)
        # The physical I1 gap exceeds seven spreads. A synthetic turn exposes the erfc term above the floor.
        for travel in (0., 4000.):
            gap = 6000.-travel
            chance = math.erfc(gap/w-7*(gap+5*w)/OUTER)+2*C._FAR
            extra = added(self.still, faces, w, travel/OUTER)
            self.assertGreater(extra, 0.)
            self.assertAlmostEqual(extra/(100*1e9*chance), 1., 7)

    def test_volume_by_depth(self):
        faces = [(np.asarray(ring), own[0][1]) for ring, own in block('a', (0, 900), (-300, 700), (0, 1e4))]
        for least, part in ((-1, 1), (300, 2/3), (900.1, 0)):
            self.assertAlmostEqual(C._deeper(faces, INTO, least)/9e9, part, 9)

    def test_a_thin_cell_far_along_the_axis(self):
        # Corners are only good to 1e-9 m there, off the grid's axes. The layer's own error would hide that.
        layer = SimpleNamespace(**{name: getattr(self.sinking, name) for name in ('w', 'mesh', 'right', 'unit')}, area=0.)
        into, away, _ = np.linalg.qr(np.random.default_rng(1).normal(size=(3, 3)))[0]
        up = np.cross(into, away)
        for angle in (1e-6, 1e-4):
            with self.subTest(angle=angle):
                (exact, most), (found, wide) = (seen(layer, False, [
                    (np.outer(ring@INTO, into)+np.outer(ring@AWAY, away)+np.outer(ring@np.cross(INTO, AWAY)+shift, up), own)
                    for ring, own in wedge(0, angle, 50, 5e4)], away, into)['a'] for shift in (0, 4e6))
                self.assertLessEqual(abs(found-exact), wide-most)

    def test_nothing_beyond_the_axis_is_added_up(self):
        # Arcs are not charged there, only all the heat that it can hold.
        self.assertEqual(seen(self.sinking, 1, block('a', (0, 900), (-700, -10), (0, 1e4)))['a'][0], 0)
        with mock.patch.object(contact_cells, 'integrate', wraps=contact_cells.integrate) as add:
            seen(self.sinking, 1, block('a', (0, 20000), (-20000, 20000), (0, 1000)))
        added = [ring for ring, _ in add.call_args.args[5]]
        self.assertGreater(len(added), 0)
        self.assertGreaterEqual(min((ring@AWAY).min() for ring in added), 1-1e-9)

    def test_only_the_part_within_the_layer_can_be_near_the_axis(self):
        # The far side leans back past the axis, 60 km into the plate. The layer ends 6 km into it.
        faces = [(np.array([p-(.9*max(p@INTO, 0))*AWAY for p in ring]), own) for ring, own in block('a', (0, 60000), (4e4, 8e4), (0, 1e4))]
        self.assertLess(min((ring@AWAY).min() for ring, _ in faces), 0)
        heat, most = seen(self.still, 1, faces)['a']
        self.assertLessEqual(abs(heat+100*math.sqrt(D/math.pi)*4e8), most)
        self.assertLess(most, 1e10)

    def test_the_program_s_shares_are_scored(self):
        record, faces = moved(new(), [TOP]*2), []
        for depth in ((0, 60), (60, 90000)):
            faces += block(depth[0], depth, (6e6, 6.1e6), (0, 1e5))
        shares = contact_cells.heat(record, False, AWAY, INTO, faces)
        post = dict(layers={'t': dict(layer=record, shares=[{c: _enc(Q(h)*L.HEAT_CAPACITY) for c, h in shares.items()}, {}])})
        terms = C.shares(post, {'t': (self.sinking, AWAY, -INTO)}, {'t': (faces, [])}, (0, 60))
        for cell, volume in ((0, 60e10), (60, 89940e10)):
            known = terms[None, 'cell', cell]
            self.assertTrue(known['shares'].bound)
            self.assertEqual(known['shares'].interval_j, known['shares'].since_birth_j)
            self.assertEqual(known['scaling'], S.Term(0))                   # it is in the booked share already
            self.assertLess(known['shares'].interval_j, .001*100*volume*float(L.HEAT_CAPACITY))
        # Heat that was booked wrongly comes back in full.
        post['layers']['t']['shares'][0][0] = _enc(_q(post['layers']['t']['shares'][0][0])+10**19)
        worse = C.shares(post, {'t': (self.sinking, AWAY, -INTO)}, {'t': (faces, [])}, [0])[None, 'cell', 0]['shares'].interval_j
        self.assertAlmostEqual(float(worse-terms[None, 'cell', 0]['shares'].interval_j)/1e19, 1, 1)
        # So does heat that was never booked. A cell without a face at the contact has none.
        before = terms[None, 'cell', 60]['shares'].interval_j
        true = float(_q(post['layers']['t']['shares'][0].pop(60)))
        terms = C.shares(post, {'t': (self.sinking, AWAY, -INTO)}, {'t': (faces, [])}, (60, 'other'))
        self.assertAlmostEqual(float(terms[None, 'cell', 60]['shares'].interval_j-before)/abs(true), 1, 2)
        self.assertEqual(terms[None, 'cell', 'other']['shares'], S.Term(0, 0))

    def test_two_contacts_in_one_cell_add_up(self):
        faces = block('a', (0, 90000), (6e6, 6.1e6), (0, 1e5))
        record = moved(new(), [TOP]*2)
        row = lambda: dict(layer=record, shares=[{'a': _enc(Q(contact_cells.heat(record, False, AWAY, INTO, faces)['a'])*L.HEAT_CAPACITY)}, {}])
        how = self.sinking, AWAY, -INTO         # the left plate lies along INTO
        one = C.shares(dict(layers=dict(t=row())), dict(t=how), dict(t=(faces, [])), 'a')[None, 'cell', 'a']['shares'].interval_j
        away, across, layer = AWAY, -INTO, record
        both = 4*L.HEAT_CAPACITY*(_q(layer['T_high'])-_q(layer['T_low']))*Q(C.beyond(
            away, across, 2*float(_q(layer['travel_m'])/_q(layer['ring'][1])), math.sqrt(4*D*layer['age']),
            float(_q(layer['ring'][1])), C._prepare_cells(faces))['a'])
        two = C.shares(dict(layers=dict(t=row(), u=row())), dict(t=how, u=how), dict(t=(faces, []), u=(faces, [])), 'a')
        self.assertAlmostEqual(float((two[None, 'cell', 'a']['shares'].interval_j-both)/one), 2, 9)


class Tail(unittest.TestCase):
    """The second contact stands ``angle`` rad from the first, across the first one's left plate."""
    @classmethod
    def setUpClass(cls):
        cls.layer = solved(new(), [Q(0)])

    def charged(self, angles, blocks, *, age=1, travel=0, high=1573):
        """Cell -> m3 at full contrast that `shares` charges for tails: all contacts together less each one alone."""
        contacts, layers = {}, {}
        for name, angle in angles.items():
            away, into = (math.cos(angle)*a+math.sin(angle)*b for a, b in ((AWAY, -INTO), (INTO, AWAY)))
            contacts[name] = self.layer, away, into*(1 if name == 't' else -1)
            layers[name] = dict(layer=dict(new(), age=age, travel_m=_enc(Q(travel)),
                                           fastest_m=_enc(Q(travel, age))), shares=[{}, {}])
        layers['t']['layer']['T_high'] = _enc(Q(high))
        faces = {name: tuple([face for cell in own for face in blocks.get(cell, [])] for own in sides)
                 for name, sides in dict(t=('m', 'a'), r=('m', 'b'), u=('a', 'b')).items() if name in angles}
        off = lambda names: {key[2]: row['shares'].interval_j for key, row in C.shares(
            dict(layers={n: layers[n] for n in names}), {n: contacts[n] for n in names}, {n: faces[n] for n in names}, blocks).items()}
        both, alone = off(angles), [off([name]) for name in angles]
        return {c: float((both[c]-sum(row[c] for row in alone))/L.HEAT_CAPACITY)/(high-1473) for c in blocks}

    def places(self, size, count):
        """Even points of a block, by angle from the first contact into its right plate, and distance from the axis."""
        x, y = np.meshgrid(*(lo+(np.arange(count)+.5)/count*(hi-lo) for lo, hi in size[:2]))
        return np.arctan2(x, y), np.hypot(x, y), np.prod([hi-lo for lo, hi in size])

    @staticmethod
    def ending(turn, r):
        """The chance of a normal spread from there to end between two angles."""
        part, by = np.polynomial.legendre.leggauss(60)
        r = r/math.sqrt(4*D)

        def within(low, high):
            total = 0.
            for p, b in zip(part, by, strict=True):
                c, s = r*np.cos(turn-(low+high)/2-p*(high-low)/2), r*np.sin(turn-(low+high)/2-p*(high-low)/2)
                ray = np.exp(-r**2)/2+math.sqrt(math.pi)/2*c*np.exp(-s**2)*(1+np.vectorize(math.erf)(c))
                total = total+b*(high-low)/2*ray/math.pi
            return total
        return within

    def test_what_is_beyond_the_next_contact_is_never_more_than_its_charge(self):
        # Nothing moves, so the true temperature is the part of a normal spread that lies in the plate between.
        size = (0, 4000), (0, 4000), (0, 1e4)
        turn, r, volume = self.places(size, 200)
        within = self.ending(turn, r)
        for angle in (.05, .3, 1.76, 2.9):
            with self.subTest(angle=angle):
                found = self.charged(dict(t=0., r=angle), dict(
                    a=block('a', *size), m=block('m', (-900, 0), (5e6, 5.1e6), (0, 1e4)), b=block('b', (-9000, -8000), (-9e6, -8e6), (0, 1e4))))
                true = np.abs(within(-angle, 0)-within(-math.pi, 0)).mean()*volume
                self.assertGreaterEqual(found['a'], true)
                self.assertLess(found['b'], 1e-11*1000*1e6*1e4)

    def test_two_layers_in_the_plate_between_are_off_by_no_more_than_the_charge(self):
        # The plates past both contacts are equally hot. Each layer has all beyond its plane hot, so their sum counts
        # what lies beyond both planes twice.
        for angle, size in ((1.76, ((-4000, 0), (0, 4000), (0, 1e4))), (2.9, ((-4000, 0), (0, 4000), (0, 1e4))),
                            (.3, ((-100, 0), (400, 1000), (0, 1e4)))):
            with self.subTest(angle=angle):
                turn, r, volume = self.places(size, 200)
                within = self.ending(turn, r)
                true = np.abs(within(math.pi-angle, math.pi)).mean()*volume
                found = self.charged(dict(t=0., r=angle), dict(m=block('m', *size)))['m']
                self.assertGreater(true, 0)
                self.assertGreaterEqual(found, true)

    def test_the_charge_is_the_chance_to_have_touched_the_other_contact(self):
        # It counts as near as it came at any time: turned by all that the plates moved.
        for angle, size, age, travel in (
                (.05, ((0, 9000), (3e4, 4e4), (0, 1e4)), 1, 0), (.05, ((0, 9000), (3e4, 4e4), (0, 1e4)), 4, 20000),
                (2., ((0, 900), (0, 3000), (0, 1e4)), 1, 0), (2., ((200, 900), (-3000, -2000), (0, 1e4)), 9, 9000),
                (4., ((-500, 700), (-9000, -2000), (0, 1e4)), 1, 0), (4., ((0, 2000), (-300, 300), (0, 1e4)), 1, 0)):
            with self.subTest(angle=angle, size=size, age=age):
                turn, r, volume = self.places(size, 400)
                far = np.abs((turn+angle+math.pi) % (2*math.pi)-math.pi)
                far = np.maximum(far-2*travel/OUTER, 0)
                far = np.where(far < math.pi/2, r*np.sin(np.minimum(far, math.pi/2)), r)
                exact = np.vectorize(math.erfc)(far/math.sqrt(4*D*age)).mean()*volume
                found = self.charged(dict(t=0., r=angle), dict(a=block('a', *size)), age=age, travel=travel)['a']/2
                self.assertGreaterEqual(found, exact*.999)     # the points are that good
                self.assertLess(found, 2*exact)

    def test_a_small_chance_beside_a_large_one_counts(self):
        # A cell on one contact and six spreads from the other pays exactly for the smaller tail.
        faces = block('m', (-10, 0), (12000, 12050), (0, 1e4))
        found = self.charged(dict(t=0., r=.3), dict(m=faces))['m']
        c, s = math.cos(.3), math.sin(.3)
        small = C.beyond(c*AWAY-s*INTO, -c*INTO-s*AWAY, 0., math.sqrt(4*D), OUTER, C._prepare_cells(faces))
        self.assertAlmostEqual(found/(4*small['m']), 1., 2)

    def test_rounding_the_axis_reduces_the_projected_gap(self):
        w, turned = math.sqrt(8*D), 4*float(TOP)/OUTER
        # Centred opposite the contact, wholly in the first slab. Its normal stays fixed as the group turns.
        depth = 2*w
        faces = block('a', (-1, 1), (-depth-1, -depth), (0, 3))
        found = C.beyond(AWAY, INTO, turned, w, OUTER, C._prepare_cells(faces))['a']
        low = depth*math.cos(turned)
        chance = math.erfc(low/w-7*(low+5*w)/OUTER)+2*C._FAR
        volume = 6+2*22*C._CORNER*math.hypot(depth+1, 1, 3)
        self.assertAlmostEqual(found/volume, chance, 13)
        self.assertGreater(found/volume, math.erfc(depth/w-7*(depth+5*w)/OUTER)+2*C._FAR)

    def test_the_globe_s_surfaces_bring_a_contact_nearer(self):
        cells = C._prepare_cells(block('a', (3000, 3001), (6.3e6, 6.300001e6), (0, 1)))
        near, far = (C.beyond(AWAY, INTO, 0., 5000., outer, cells)['a'] for outer in (6.4e6, 1e30))
        self.assertGreater(near/far, 1+2/math.sqrt(math.pi)*math.exp(-.36)*.6*5000/6.4e6/math.erfc(.6))   # as steep as erfc is there
        self.assertLess(near/far, 1.1)

    def test_a_tail_counts_once_at_the_whole_group_s_contrast(self):
        cells = dict(a=block('a', (0, 900), (0, 3000), (0, 1e4)))
        one = self.charged(dict(t=0., r=2.), cells)['a']
        self.assertGreater(one, 0)
        self.assertAlmostEqual(self.charged(dict(t=0., r=2.), cells, high=1773)['a']/one, 1, 9)
        self.assertAlmostEqual(self.charged(dict(t=0., r=2., u=math.pi), cells)['a']/one, 3, 9)     # and four times what can meet both of its own
        self.assertEqual(self.charged(dict(t=0.), cells)['a'], 0)


class Collar(unittest.TestCase):
    def test_heat_along_the_contact(self):
        # Rock sheared by g: T = erf-like in y-g f x, so what crosses a plane x = const is known.
        g, height = 1e-3, 1e5
        found = C.along(g, 100., 3e5*height, 1)
        exact = float(L.HEAT_CAPACITY)*D*100*height*g/2                     # D times the slope g f, over the whole step in T
        self.assertGreater(found, exact)
        self.assertAlmostEqual(found/(float(L.HEAT_CAPACITY)*3e5*height*100*g*math.exp(g)*math.sqrt(D/2)*2/3), 1, 12)
        self.assertAlmostEqual(C.along(g/4, 100., 1., 4)/C.along(g, 100., 1., 1), 2*math.exp(0), 12)


    def test_the_rock_s_greatest_strain(self):
        # Speed 3 y + 4 x^2 (m/s, km) in the first cell only: at most 3 and 8 km^-1 s^-1 at its end.
        nodes, at = np.zeros((2, 2, 2, 3, 3, 3, 3)), np.array([0, .5, 1])
        nodes[0, 0, 0, 1] = 3*at[None, :, None]+4*at[:, None, None]**2
        found = C.strain(SimpleNamespace(nodes=nodes, step=np.array([1e3]*3)))
        self.assertAlmostEqual(found/(math.sqrt(9+64)/1e3*float(L.DURATION)), 1, 12)


class Mesh(unittest.TestCase):
    def test_each_cell_takes_the_worst_offset_of_its_contacts(self):
        row = lambda left, right, a, b: dict(d_L=_enc(Q(left)), d_R=_enc(Q(right)), shares=[dict.fromkeys(a), dict.fromkeys(b)])
        record = dict(layers=dict(r=row(4, 5, 'ab', 'c'), t=row(3, 1, 'b', 'd')))
        terms = C.mesh(record, dict(a=Q(10), b=Q(10), c=Q(2), d=Q(7), box=Q(9)))
        self.assertEqual({key[2]: known['mesh'] for key, known in terms.items()},
                         dict(a=S.Term(40, 40), b=S.Term(40, 40), c=S.Term(10, 10), d=S.Term(7, 7)))


if __name__ == '__main__':
    unittest.main()
