import math
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

from atlas_tectonics._private.integration.heat import contact_cells, contact_layer as L, contact_score as S, contact_shares as C
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from tests.integration.test_contact_cells import AWAY, AXIS, INNER, INTO, OUTER, block, inside, slab, solid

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
            self.assertAlmostEqual(C._deeper_edges(faces, INTO, (least,))[0]/9e9, part, 9)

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
        shares = contact_cells.heat([record], False, AWAY, INTO, faces)[0]
        post = dict(layers={'t': dict(layer=record, shares=[{c: _enc(Q(h)*L.HEAT_CAPACITY) for c, h in shares.items()}, {}])})
        terms = C.shares(post, {'t': (self.sinking, AWAY, -INTO)}, {'t': (faces, [])}, (0, 60))
        for cell, volume in ((0, 60e10), (60, 89940e10)):
            known = terms[None, 'cell', cell]
            self.assertFalse(known['shares'].bound)                         # nobody knows the shape between the spheres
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
        self.assertEqual(terms[None, 'cell', 'other']['shares'], S.Term(0, 0, False))

    def test_two_contacts_in_one_cell_add_up(self):
        faces = block('a', (0, 90000), (6e6, 6.1e6), (0, 1e5))
        record = moved(new(), [TOP]*2)
        row = lambda: dict(layer=record, shares=[{'a': _enc(Q(contact_cells.heat([record], False, AWAY, INTO, faces)[0]['a'])*L.HEAT_CAPACITY)}, {}])
        how = self.sinking, AWAY, -INTO         # the left plate lies along INTO
        one = C.shares(dict(layers=dict(t=row())), dict(t=how), dict(t=(faces, [])), 'a')[None, 'cell', 'a']['shares'].interval_j
        away, across, layer = AWAY, -INTO, record
        both = 2*L.HEAT_CAPACITY*(_q(layer['T_high'])-_q(layer['T_low']))*Q(C.beyond(
            away, across, 2*float(_q(layer['travel_m'])/_q(layer['ring'][1])), math.sqrt(4*D*layer['age']),
            float(_q(layer['ring'][1])), C._prepare_cells(faces))['a'])
        two = C.shares(dict(layers=dict(t=row(), u=row())), dict(t=how, u=how), dict(t=(faces, []), u=(faces, [])), 'a')
        self.assertAlmostEqual(float((two[None, 'cell', 'a']['shares'].interval_j-both)/one), 2, 9)


class Rims(unittest.TestCase):
    """Cells whose top and bottom are the globe's spheres, against sums along rays from its centre."""

    @classmethod
    def setUpClass(cls):
        cls.sinking = solved(new(), [TOP]*2)

    def body(self, limits, volume=None, slack=1e-9, moved=0., contacts=((INTO, AWAY),)):
        found = contact_cells.rounded(solid(*limits), contacts, INNER, OUTER)
        volume = volume or C._volume(found.discs, self.middle(found), OUTER)[0]
        return C.enclosed(found, INNER, OUTER, moved, (Q(volume*(1-slack)), Q(volume*(1+slack))))

    def middle(self, found):
        middle = contact_cells.corners(found.discs, INNER).mean(0)
        return middle/np.linalg.norm(middle)

    def held(self, layer, right, body, **how):
        faces = [(ring, [('a', 1)]) for ring in body.faces]
        rows = C._prepare_cells(faces)['a']
        prepared = dict(a=(*rows[:3], rows[3]+body.floor, rows[4]))
        return C.true_shares(layer, bool(right), AWAY, INTO, faces, OUTER, 0., 0., 100., False, prepared=prepared, bodies=dict(a=body))['a']

    def test_layer_error_follows_circles_through_a_thin_slab(self):
        layer = SimpleNamespace(mesh=self.sinking.mesh, w=(np.zeros_like(self.sinking.w[0]),), right=0., area=1., unit=1.)
        body = self.body(slab((2800, 3000), (3000, 3010), (5.8e6, 6.3e6)))
        heat, bound = self.held(layer, True, body)
        self.assertEqual(heat, 0.)
        # Each fixed-speed circle meeting the slab can carry the entire 1 K m allowance.
        self.assertGreaterEqual(bound, (math.hypot(3000, 3010)-math.hypot(2800, 3000))*5e5)

    def test_the_weights_in_a_triangle_and_in_a_segment_add_up_to_their_area(self):
        corners = np.array([[[0, 0, 0], [3, 0, 0], [0, 4, 0.]]])
        points, by, vectors, scale = C._triangles(corners)
        np.testing.assert_allclose(by.sum()*vectors, [[0, 0, 6]], atol=1e-14)
        np.testing.assert_allclose((by[:, None]*points).sum((0, 1)), [1, 4/3, 0], atol=1e-14)
        self.assertEqual(scale[0], 6)
        # The long edges from the first corner lose a half-ulp in the determinant.
        needle = np.array([[0., 4e6, 4.1e6], [0., 4.4e6, 4.5e6+2**-6], [0., 4.4e6+2**-10, 4.5e6+2**-6]])
        areas = contact_cells._areas(np.array([np.roll(needle, i, axis=0) for i in range(3)]))
        np.testing.assert_array_equal(areas[:, 0], -(400000+2**-6)*2**-11)
        disc = contact_cells.discs(solid((-INTO, -3000), (INTO, 7e6)), INNER, OUTER)[0]
        points, by = C._segments(disc, np.array([.3]), np.array([.03]))
        self.assertAlmostEqual(by.sum()/(disc.radius**2*(.03-math.sin(.03))/2), 1, 9)

    def test_what_flows_through_a_top_of_known_shape(self):
        # One K m at any depth down to the last edge: -x dphi dx over a rectangle in x and phi.
        beyond, w, edges = np.zeros((S.SHARE+1, 2, S.SPACE+2)), np.zeros((S.SHARE+1, 2, S.SPACE+1)), np.array([0., 5000, 90000])
        beyond[0, :, 0] = 1
        found = contact_cells.discs(solid(*slab((1000, 21000), (0, 7e6), (-7e6, 7e6), (AXIS-.2*AWAY, 0), (-AXIS-.1*AWAY, 0))), INNER, OUTER)
        for sphere, sign in ((OUTER, 1), (INNER, -1)):
            flow, off = C._Rims(beyond, w, edges, OUTER).caps(dict(a=[disc for disc in found if disc.sphere == sphere]), INTO, AWAY)['a']
            exact = -sign*(math.atan(.2)+math.atan(.1))*(21000**2-1000**2)/2
            self.assertLessEqual(abs(flow-exact), off)
            self.assertLess(off, 1e-6*abs(exact))

    def test_a_top_where_the_modes_cancel(self):
        # 1-(1-1e-9)z over the last part of an element: a billionth of what each of the two gives.
        beyond, w, edges = np.zeros((S.SHARE+1, 1, S.SPACE+2)), np.zeros((S.SHARE+1, 1, S.SPACE+1)), np.array([0., 90000])
        beyond[0, 0, :2] = 1, -(1-1e-9)
        w[0, 0, 0] = 2*(1-1e-9)/90000
        low, high = 89000, 89999.99
        found = contact_cells.discs(solid(*slab((low, high), (0, 7e6), (-7e6, 7e6), (AXIS-.2*AWAY, 0), (-AXIS-.1*AWAY, 0))), INNER, OUTER)
        flow, off = C._Rims(beyond, w, edges, OUTER).caps(dict(a=[disc for disc in found if disc.sphere == OUTER]), INTO, AWAY)['a']
        whole = lambda x: x*x-Q(1-1e-9)*(Q(4, 3)*x**3/90000-x*x)               # twice the integral of x (1-(1-1e-9) z)
        low, high = (Q(float(x)) for x in (low, high))
        exact = -(math.atan(.2)+math.atan(.1))*float(whole(high)-whole(low))/2
        self.assertLessEqual(abs(flow-exact), off)
        self.assertLess(off, 1e-6*89000*1000)

    def test_the_top_counts_each_power_of_the_speed(self):
        # The same for the s-th polynomial of the speed, against a plain sum over the rectangle.
        edges, x = np.array([0., 5000, 90000]), 1000+(np.arange(400)+.5)*50
        nodes, by = np.polynomial.legendre.leggauss(60)
        low, high = -math.atan(.1), math.atan(.2)
        phi, by = low+(nodes+1)*(high-low)/2, by*(high-low)/2
        found = contact_cells.discs(solid(*slab((1000, 21000), (0, 7e6), (-7e6, 7e6), (AXIS-.2*AWAY, 0), (-AXIS-.1*AWAY, 0))), INNER, OUTER)
        for share in (1, 6, S.SHARE):
            beyond = np.zeros((S.SHARE+1, 2, S.SPACE+2))
            beyond[share, :, 0] = 1
            flow, off = C._Rims(beyond, np.zeros((S.SHARE+1, 2, S.SPACE+1)), edges, OUTER).caps(
                dict(a=[disc for disc in found if disc.sphere == OUTER]), INTO, AWAY)['a']
            speed = np.sqrt(OUTER**2-x[:, None]**2)*np.cos(phi)/OUTER
            exact = -float((x[:, None]*np.polynomial.legendre.legval(2*speed-1, [0]*share+[1])@by).sum())*50
            self.assertLess(abs(flow-exact), off+1e-5*abs(exact))
            self.assertLess(off, 1e-3*abs(exact))

    def test_a_cut_shell_has_its_exact_volume(self):
        # An eighth of a shell 1 km thick above a height. Its volume is a difference of caps, over 4.
        inner, outer = 6371000., 6372000.
        cap = lambda radius, height: math.pi*max(radius-height, 0)**2*(radius-max(radius-height, 0)/3)
        x, y, z = np.eye(3)
        for height in (inner, outer-10, 3e6):
            with self.subTest(height=height):
                found = contact_cells.rounded(solid((-x, 0), (-y, 0), (-z, -height)), ((x, y),), inner, outer)
                exact = (cap(outer, height)-cap(inner, height))/4
                body = C.enclosed(found, inner, outer, 0., (Q(exact), Q(exact)))
                self.assertLessEqual(abs(body.volume-exact), body.off)
                self.assertLess(body.off, 1e-3*exact)
        found = contact_cells.rounded(solid((-x, 0), (-y, 0), (-z, -outer)), ((x, y),), inner, outer)
        self.assertIsNone(found and C.enclosed(found, inner, outer, 0., (Q(0), Q(0))))

    def test_volume_of_rotated_thin_columns(self):
        from atlas_tectonics._private.integration.heat import contact_build
        from tests.integration.test_contact_cells import CORNERS, SIDES

        # Integer quaternions give exact orthogonal axes before _solid rounds the corners.
        rng = np.random.default_rng(138)
        radius, base = Q(OUTER), Q(5800000)
        for i in range(64):
            a, b, c, d = map(int, rng.integers(1, 10000, size=4))
            norm = a*a+b*b+c*c+d*d
            axes = np.array([
                [norm-2*(c*c+d*d), 2*(b*c-a*d), 2*(b*d+a*c)],
                [2*(b*c+a*d), norm-2*(b*b+d*d), 2*(c*d-a*b)],
                [2*(b*d-a*c), 2*(c*d+a*b), norm-2*(b*b+c*c)],
            ], dtype=object)*Q(1, norm)
            x, y = Q(1, 2**(1+i%5)), Q(1, 2**(1+i//5%5))
            rim = i % 2
            top = radius+1000 if rim else radius-1000
            limits = ((-x, x), (-y, y), (base, top))
            points = [tuple(np.array([pair[k] for pair, k in zip(limits, corner, strict=True)])@axes)
                      for corner in CORNERS]
            rings = [[points[k] for k in (ids if sign < 0 else ids[::-1])] for ids, sign in SIDES]
            planes = []
            for axis, (low, high) in zip(axes, limits, strict=True):
                for normal, offset in ((-axis, -low), (axis, high)):
                    planes.append((tuple(normal), offset, contact_build._unit(normal, offset)[:2]))
            with self.subTest(column=i, rim=rim):
                column = contact_build._solid(rings, planes)
                found = contact_cells.rounded(column, (), INNER, OUTER)
                self.assertIsNotNone(found)
                # The flat needles lie wholly in the shell. At the outer rim the missing
                # height is r^2/(R+sqrt(R^2-r^2)), at most (x^2+y^2)/R everywhere.
                high = 4*x*y*(min(radius, top)-base)
                low = high-rim*4*x*y*(x*x+y*y)/radius
                body = C.enclosed(found, INNER, OUTER, 0., (Q(0), 2*high))
                self.assertIsNotNone(body)
                self.assertLessEqual(max(Q(body.volume)-low, high-Q(body.volume)), Q(body.off))

    def test_a_flat_needle_pays_for_the_gap_at_the_ends_of_the_rim(self):
        from atlas_shared.execution.budgets import WorkBudget
        from atlas_tectonics._private.integration.heat import contact_build
        from atlas_tectonics.integration.geometry import volume_bounds
        from atlas_tectonics.integration.geometry.shell_volume import shell_volume
        from tests.integration.test_contact_cells import CORNERS, SIDES

        # Long enough to expose the rim gap, with enough volume to clear the rounding allowance.
        width = 3/64
        x = np.array([-162247, 289324, 165032], dtype=object)*Q(1, 370497)
        z = np.array([-308308, -60977, -196204], dtype=object)*Q(1, 370497)
        y = np.array([126056, 223252, -267463], dtype=object)*Q(1, 370497)
        cuts = ((x, 3500), (-x, 3500), (y, width), (-y, width), (-z, 1.25-OUTER))
        size = Q(8000000)
        points = [tuple(size*(2*k-1) for k in corner) for corner in CORNERS]
        rings = tuple(tuple(points[k] for k in (ids if sign < 0 else ids[::-1])) for ids, sign in SIDES)
        planes = [(tuple(Q(sign*(i == j)) for j in range(3)), size) for i in range(3) for sign in (-1, 1)]
        with volume_bounds._Arena(WorkBudget(1 << 30)) as arena:
            for axis, offset in cuts:
                planes.append((tuple(axis), Q(float(offset))))
                rings = volume_bounds._clip(rings, (*axis, Q(float(offset))), arena)
            low, high = shell_volume(rings, Q(INNER), Q(OUTER), 160, arena)
        needle = contact_build._solid(rings, [(n, d, contact_build._unit(n, d)[:2]) for n, d in planes])
        found = contact_cells.rounded(needle, (), INNER, OUTER)
        self.assertIsNotNone(found)
        body = C.enclosed(found, INNER, OUTER, 0., (Q(0), Q(1000)))
        self.assertIsNotNone(body)
        self.assertLessEqual(max(Q(body.volume)-Q(low), Q(high)-Q(body.volume)), Q(body.off))

    def test_a_volume_that_does_not_fit_is_not_certain(self):
        limits = slab((0, 9000), (5.6e6, 7e6), (0, 1e5))
        volume = self.body(limits).volume
        self.assertIsNone(self.body(limits, volume*1.001))
        self.assertIsNone(self.body(limits, volume*.999))
        moved = 1e-3*volume/(math.pi*OUTER**2)
        self.assertGreater(self.body(limits, volume*1.0005, moved=moved).off, 1e-3*volume)
        self.assertIsNone(self.body(limits, moved=1.1e3*moved))                                         # nothing may be left
        self.assertIsNone(self.body([(-AWAY, 1e5)], volume))                                            # half the globe and more

    def test_a_thin_oblique_wedge_shares_the_same_rim_crossings(self):
        # 0 <= x <= p(y + z/5). The odd z term cancels to first order on symmetric slices.
        # At fixed z the angular width is atan(p) + asin(p*z/(5*r*sqrt(1+p*p))).
        p, height = 3e-6, 100000.
        limits = [(-INTO, 0), (INTO-p*(AWAY+.2*AXIS), 0), (-AWAY, -5e6), (AXIS, height), (-AXIS, height)]
        exact = height*math.atan(p)*(OUTER**2-INNER**2)
        body = self.body(limits, exact)
        self.assertLessEqual(abs(body.volume-exact), body.off)
        for sphere in (INNER, OUTER):
            starts, stops = [], []
            for disc in body.round.discs:
                if disc.sphere == sphere:
                    for (run, arc), (after, _) in zip(disc.path, disc.path[1:]+disc.path[:1], strict=True):
                        if arc:
                            starts.append(tuple(run[-1]))
                            stops.append(tuple(after[0]))
            self.assertEqual(len(starts), 4)
            self.assertCountEqual(starts, stops)
        # Divide one constraint by a different length without moving its plane.
        limits[1] = (7*limits[1][0], 0)
        other = self.body(limits, exact)
        self.assertLessEqual(abs(other.volume-exact), other.off)

    def test_the_flat_solid_holds_the_cell_and_its_floor(self):
        limits = slab((0, 9e4), (5e6, 7e6), (-2e6, 2e6))
        body = self.body(limits)
        rows = C._prepare_cells([(ring, [('a', 1)]) for ring in body.faces])['a']
        self.assertGreater(rows[4], body.volume)
        self.assertLess(rows[4], 1.6*body.volume)
        # The floor is 90 km wide and as long as the inner sphere between the two ends.
        floor = 9e4*INNER*2*math.asin(2e6/INNER)
        self.assertGreater(body.floor, floor*(1-1e-3))
        self.assertLess(body.floor, floor*1.1)
        for x in np.concatenate([disc.at(np.linspace(arc[0], arc[0]+arc[1], 99)) for disc in body.round.discs for _, arc in disc.path if arc]):
            for ring in body.faces:
                normal = np.cross(ring[1]-ring[0], ring[2]-ring[0])
                self.assertLess((x-ring[0])@normal/np.linalg.norm(normal), 1e-6)

    def test_the_bound_holds_against_the_shell_itself(self):
        from atlas_tectonics._private.integration.heat.contact_outer import _warmed
        plain, edges = slab((0, 3000), (5e6, 7e6), (0, 1e5)), self.sinking.mesh.edges
        edges = edges[np.isin(edges, (270., 1500.))]           # m into the right plate. The left one's are the same
        cells = {
            'from top to floor': (plain, ((0, .0006), (-.018, 0))),
            'top only': (slab((0, 3000), (6.3e6, 7e6), (0, 1e5)), ((0, .0005), (-.0165, 0))),
            'floor only': (slab((0, 3000), (5e6, 5.75e6), (0, 1e5)), ((0, .0006), (-.018, 0))),
            'a corner and a face past the rim': ([*plain, (INTO+.05*AXIS, 4000), (AWAY+2*AXIS, 6.5e6), (AWAY+30*INTO, 6.43e6)],
                                                 ((0, .0006), (-.018, 0))),
            'oblique ends': (slab((0, 3000), (5e6, 7e6), (-9e6, 9e6), (AXIS-.3*AWAY-.5*INTO, 1e5), (-AXIS+.29*AWAY, -5e4)), ((0, .0006), (-.32, -.297))),
            'sides at depth edges': (slab(edges, (5e6, 7e6), (0, 1e5)), (edges/[OUTER, 5.6e6]*[.99, 1.01], (-.018, 0))),
            'just past the contact': (slab((400, 403), (5e6, 7e6), (0, 1e5)), ((6e-5, 7.1e-5), (-.018, 0))),
        }
        for (name, (limits, spread)), right in ((cell, right) for cell in cells.items() for right in (0, 1)):
            with self.subTest(name=name, right=right):
                found, most = self.held(self.sinking, right, body := self.body(limits))
                def value(x):
                    r = np.hypot(x@INTO, x@AWAY)
                    d = r*np.arctan2(x@INTO, x@AWAY)
                    return 100*_warmed((d if right else -d).ravel(), 2., (r/OUTER*float(TOP)).ravel()).reshape(d.shape)
                exact, off = inside(limits, value, INTO, -AXIS, spread, 200)
                self.assertLess(off, 1e-3*abs(exact))
                self.assertLess(abs(found-exact), most+2*off)
                self.assertLess(most, float(S.LIMIT)*100*body.volume)

    def test_a_cell_at_the_axis_is_cut_there(self):
        # It reaches from the axis to 6 km from it, in the globe's top. What is close to the axis is charged.
        from atlas_tectonics._private.integration.heat.contact_outer import _warmed
        limits = slab((0, 6e3), (-10, 6e3), (6.2e6, 7e6))
        body = self.body(limits)
        for right in (0, 1):
            with mock.patch.object(contact_cells, 'cut', wraps=contact_cells.cut) as cut:
                found, most = self.held(self.sinking, right, body)
            self.assertGreaterEqual(-cut.call_args.args[2], 1)
            def value(x):
                r = np.hypot(x@INTO, x@AWAY)
                d = r*np.arctan2(x@INTO, x@AWAY)
                return 100*_warmed((d if right else -d).ravel(), 2., (r/OUTER*float(TOP)).ravel()).reshape(d.shape)
            exact, off = inside(limits, value, INTO, AWAY, ((0, .00097), (-2e-6, .00097)), 400)
            self.assertLess(abs(found-exact), most+2*off)
            self.assertLess(off, .1*most)
            self.assertLess(most, .1*100*body.volume)

    def test_chords_and_corners_off_their_circles_are_paid_for(self):
        # One K m at any place: the flow through a face is its area. Chords keep that but for the ends that miss the circle.
        beyond, w, edges = np.zeros((S.SHARE+1, 1, S.SPACE+2)), np.zeros((S.SHARE+1, 1, S.SPACE+1)), np.array([0., 90000])
        beyond[0, :, 0] = 1
        rims = C._Rims(beyond, w, edges, OUTER)
        for radius, turn in ((5e6, .1), (5e6, .049), (5e6, .051), (300., .1), (300., 1e-6)):
            for first, last in ((0., 0.), (.3, 0.), (.3, .2), (-.3, .2)):
                with self.subTest(radius=radius, turn=turn, first=first, last=last):
                    ends = np.array([[0, r*math.sin(a), r*math.cos(a)] for r, a in ((radius+first, 0.), (radius+last, turn))])
                    chord = np.array([[*ends[0], *ends[1], turn, 1, 0, 0, radius, abs(first), abs(last)]])
                    off = rims.chords(chord, np.array([1., 0, 0]), np.array([0, 1., 0]))
                    # From the centre: the triangle to the chord and its bulge, against the sector.
                    area = (radius+first)*(radius+last)*math.sin(turn)/2+radius**2*float(contact_cells._bulge(turn))/2
                    self.assertLessEqual(abs(area-radius**2*turn/2), off*(1+1e-9)+1e-15*radius**2)
        # A slope along the chord counts by its length cubed, and a peak past the globe by the polynomials' growth there.
        plain = [0, 0, 0, 0, 5e5, 0, .1, 1, 0, 0, 5e6, 0, 0]
        w[0, 0, 0] = 1
        steep, both = C._Rims(beyond, w, edges, OUTER), np.array([plain])
        way = np.array([.6, .8, 0])
        bulge = 5e6**2*float(contact_cells._bulge(.1))/5e5+2*5e6*math.sin(.025)**2
        grow = np.polynomial.legendre.legval(1+2*5e6*.01/23/OUTER, [0]*S.SHARE+[1])
        extra = steep.chords(both, way, np.array([-.8, .6, 0]))-rims.chords(both, way, np.array([-.8, .6, 0]))
        self.assertAlmostEqual(extra/(.6*grow*5e5**3/160/5e6*(4e5+bulge)), 1, 9)

    def test_the_volume_a_temperature_is_booked_with_counts_once(self):
        limits = slab((0, 9000), (5e6, 7e6), (0, 1e5))
        body, record = self.body(limits), moved(new(), [TOP]*2)
        flat = [(ring, [('a', sign)]) for ring, sign in body.round.faces]
        row = lambda: dict(layer=record, shares=[{'a': _enc(Q(contact_cells.heat([record], False, AWAY, INTO, flat)[0]['a'])*L.HEAT_CAPACITY)}, {}])
        faces, how = [(ring, [('a', 1)]) for ring in body.faces], (self.sinking, AWAY, -INTO)
        def scored(names, volume, body=body):
            return C.shares(dict(layers={name: row() for name in names}), dict.fromkeys(names, how), dict.fromkeys(names, (faces, [])),
                            ['a'], dict(a=body), dict(a=Q(volume)))[None, 'cell', 'a']['shares']
        for names in ('t', 'tu'):
            fits = scored(names, body.volume)
            self.assertTrue(fits.bound)
            held = len(names)*abs(self.held(self.sinking, False, body)[0])*float(L.HEAT_CAPACITY)
            self.assertLess(float(fits.interval_j), .001*100*body.volume*float(L.HEAT_CAPACITY)*(1 if names == 't' else 1e3))
            most = float(fits.interval_j)-len(names)*abs(self.held(self.sinking, False, body)[0]-_heat(row()))*float(L.HEAT_CAPACITY)
            extra = float(scored(names, body.volume*.99).interval_j-fits.interval_j)
            self.assertAlmostEqual(extra/(.01*(held+most)), 1, 4)
        off = body._replace(moved=1e-4*body.volume)
        self.assertAlmostEqual(float(scored('t', body.volume, off).interval_j-scored('t', body.volume).interval_j)
                               / (1e-4*body.volume*100*float(L.HEAT_CAPACITY)), 1, 3)


def _heat(row):
    return float(_q(row['shares'][0]['a'])/L.HEAT_CAPACITY)


class Tail(unittest.TestCase):
    """The second contact stands ``angle`` rad from the first, across the first one's left plate."""
    @classmethod
    def setUpClass(cls):
        cls.layer = solved(new(), [Q(0)])

    def charged(self, angles, blocks, *, age=1, travel=0, high=1573):
        """Cell -> m3 at full contrast charged for meetings, with zero layer contributions."""
        contacts, layers = {}, {}
        for name, angle in angles.items():
            away, into = (math.cos(angle)*a+math.sin(angle)*b for a, b in ((AWAY, -INTO), (INTO, AWAY)))
            contacts[name] = self.layer, away, into*(1 if name == 't' else -1)
            layers[name] = dict(layer=dict(new(), age=age, travel_m=_enc(Q(travel)),
                                           fastest_m=_enc(Q(travel, age))), shares=[{}, {}])
        layers['t']['layer']['T_high'] = _enc(Q(high))
        faces = {name: tuple([face for cell in own for face in blocks.get(cell, [])] for own in sides)
                 for name, sides in dict(t=('m', 'a'), r=('m', 'b'), u=('a', 'b')).items() if name in angles}
        def zero(layer, right, away, into, side, *args, **kwargs):
            return {cell: (0., 0.) for _, owners in side for cell, _ in owners}
        with mock.patch.object(C, 'true_shares', zero):
            both = C.shares(dict(layers=layers), contacts, faces, blocks)
        return {key[2]: float(row['shares'].interval_j/L.HEAT_CAPACITY)/(high-1473) for key, row in both.items()}

    def test_far_layer_pays_its_own_reach_and_computed_heat(self):
        # A thin cell touches t. Give r a nonzero signed integral and a loose
        # error so that either missing part of its reach bound changes the result.
        side = block('m', (-.5, 0), (0, 28560), (0, 1e4))
        c, s = math.cos(1.76), math.sin(1.76)
        away, across = c*AWAY-s*INTO, -c*INTO-s*AWAY
        contacts = dict(t=(self.layer, AWAY, INTO), r=(self.layer, away, across))
        layers = {n: dict(layer=moved(new(), [Q(0)]), shares=[{}, {}]) for n in contacts}
        layers['t']['layer']['T_high'] = _enc(Q(1773))
        faces = dict.fromkeys(contacts, (side, []))
        reach = Q(C.beyond(away, across, 0., math.sqrt(4*D), OUTER, C._prepare_cells(side))['m'])
        heat, off = -7*reach, 1000*reach
        with mock.patch.object(C, 'true_shares', side_effect=[{'m': (0., 0.)}, {'m': (heat, off)}]):
            result = C.shares(dict(layers=layers), contacts, faces, ['m'])[None, 'cell', 'm']['shares']
        uncapped = abs(heat)+off+2*300*reach
        self.assertGreater(uncapped, result.interval_j/L.HEAT_CAPACITY)
        self.assertEqual(uncapped-result.interval_j/L.HEAT_CAPACITY, off-(abs(heat)+100*reach))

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
                found = self.charged(dict(t=0., r=angle), dict(a=block('a', *size)), age=age, travel=travel)['a']
                self.assertGreaterEqual(found, exact*.999)     # the points are that good
                self.assertLess(found, 2*exact)

    def test_a_small_chance_beside_a_large_one_counts(self):
        # A cell on one contact and six spreads from the other pays exactly for the smaller tail.
        faces = block('m', (-10, 0), (12000, 12050), (0, 1e4))
        angle = .28  # keep the tail above cancellation noise when subtracting single-contact magnitudes
        found = self.charged(dict(t=0., r=angle), dict(m=faces))['m']
        c, s = math.cos(angle), math.sin(angle)
        small = C.beyond(c*AWAY-s*INTO, -c*INTO-s*AWAY, 0., math.sqrt(4*D), OUTER, C._prepare_cells(faces))
        self.assertAlmostEqual(found/(2*small['m']), 1., 2)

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
        self.assertAlmostEqual(self.charged(dict(t=0., r=2., u=math.pi), cells)['a']/one, 3, 9)     # plus twice what can meet both of its own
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
