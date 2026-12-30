import math
import unittest
from unittest.mock import patch
from fractions import Fraction as Q
from types import SimpleNamespace

import numpy as np
from scipy.integrate import quad
from scipy.linalg import solve_banded
from scipy.sparse import diags, identity, kron
from scipy.sparse.linalg import splu
from scipy.special import erf, erfc

from atlas_tectonics._private.integration.heat import contact_layer, contact_outer, contact_reach
from atlas_tectonics._private.integration.heat.contact_interior import Interior
from atlas_tectonics._private.integration.heat.contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY
from atlas_tectonics.integration.heat.mimetic_heat import _enc

D, S, C = float(DIFFUSED), float(DURATION), float(HEAT_CAPACITY)
TOP, TURN = 68.039, -2.99e-6


def layer(contrast=100, age=0):
    record = contact_layer.birth_moving('trench', 0, 100, low=0, high=100, inner_m=3480000, outer_m=6371000,
                                        opening=(5853500, 6191000, 300000))
    return dict(record, T_R=_enc(Q(contrast)), age=age)


def collar(speed, power=0.):
    """``speed`` in m an interval: one for all of the rock, or 5x5x5 nodes along x, y and z."""
    self = Interior.__new__(Interior)
    world = np.broadcast_to(np.asarray(speed, float)/S, (5, 5, 5, 3))
    self.nodes = np.lib.stride_tricks.sliding_window_view(world, (3, 3, 3), axis=(0, 1, 2))[::2, ::2, ::2]
    self.middle, self.step, self.power = (6041e3, 0., 0.), np.full(3, 150e3), np.full((2, 2, 2), power)
    return self


def nothing(cells, **more):
    """What `contact_build.build` hands over, for cells that the walls gave nothing."""
    return dict(dict(Rpre={}, DP={}, k={}, capacity_j_k=cells), **more)


def beside_a_wall(speeds):
    """Finite differences across y and one Z wall: at z < 0 rock moves along y at a speed for each interval, the plates beside
    it don't. K at the end by z and y, and the heat that crosses y = 0 at z > 0 in the last interval, K m2 for each m of edge."""
    z, dz = np.linspace(-3000, 3000, 121, retstep=True)
    y, dy = np.linspace(-2500, 2500, 201, retstep=True)
    lap = lambda n, h: diags([np.ones(n-1), np.r_[-1, np.full(n-2, -2.), -1], np.ones(n-1)], (-1, 0, 1))/h**2
    slope = diags([-np.ones(len(y)-1), np.ones(len(y)-1)], (-1, 1))/(2*dy)
    spread = D*(kron(identity(len(z)), lap(len(y), dy))+kron(lap(len(z), dz), identity(len(y))))
    now, steps, at = np.repeat(np.where(y == 0, 50., np.where(y > 0, 100., 0.))[None], len(z), 0), 60, len(y)//2
    for speed in speeds:
        moved = kron(diags(np.where(z < 0, speed, np.where(z > 0, 0., speed/2))), slope)
        solve, crossed = splu((identity(now.size)-(spread-moved)/steps).tocsc()), 0.
        for _ in range(steps):
            now = solve.solve(now.ravel()).reshape(now.shape)
            crossed += D*((now[z > 0, at+1]-now[z > 0, at-1]).sum()+(now[z == 0, at+1]-now[z == 0, at-1]).sum()/2)*dz/(2*dy*steps)
    return now, y, z, crossed


class Bounds(unittest.TestCase):
    def test_an_exact_case_never_passes_it(self):
        """No trench motion, and rock that moves its contact away at a speed of its own in each interval: two error functions apart."""
        y = np.linspace(-1500, 1500, 1201)
        for speeds in ((5.,), (120.,), (34., 34.), (20., -90., 60.)):
            some = contact_reach.first(layer(age=len(speeds)-1), [(collar((0, v, 0)), 0., 0.) for v in speeds])
            most = some.warm*contact_reach._dense(some, np.abs(y))[0]
            for f in (.01, .3, 1.):
                now, went = len(speeds)-1+f, sum(speeds[:-1])+f*speeds[-1]
                wide = math.sqrt(4*D*now)
                true = 50*np.abs(erf(y/wide)-erf((y-went)/wide))
                self.assertTrue((true <= most*(1+1e-9)).all(), (speeds, f))
            if len(set(speeds)) == 1:
                self.assertGreater(true.max(), .5*most.max())                      # and it is no more than it needs

    def test_no_drift_makes_a_place_likelier(self):
        """The density of paths with a speed between ``low`` and ``high`` along y, by finite differences for some such speeds."""
        for low, high in ((0., 68.), (30., 90.), (200., 200.)):
            some = SimpleNamespace(spread=D, middle=abs(high-low)/2, quick=(high+low)/2)
            y, h = np.linspace(-2500, 2500, 1251, retstep=True)
            for speed in (lambda v: np.where(v < 0, high, -low), lambda v: np.where(v < 150, high, -low), lambda v: np.full_like(v, high)):
                at, steps = speed((y[1:]+y[:-1])/2), 400                          # between the points
                up, down = D/h**2-at/2/h, D/h**2+at/2/h                             # what crosses there from above and from below
                bands = np.zeros((3, len(y)))
                bands[0, 1:], bands[2, :-1] = -up/steps, -down/steps
                bands[1] = 1+(np.append(down, 0)+np.append(0, up))/steps
                p = np.where(y == 0, 1/h, 0.)
                for _ in range(steps):
                    p = solve_banded((1, 1), bands, p)
                self.assertAlmostEqual(p.sum()*h, 1, 6)
                self.assertLess((p-contact_reach._dense(some, np.abs(y))[0]).max(), 2e-6, (low, high))        # 0.1% of its most
        still = SimpleNamespace(spread=D, middle=0., quick=60.)
        for a, b in ((0., 40.), (300., 900.)):
            added = np.diff(contact_reach._dense(still, [a, b])[1])[0]
            self.assertAlmostEqual(added/quad(lambda v: contact_reach._dense(still, v)[0], a, b)[0], 1, 9)

    def test_intervals_count_as_one_that_is_as_long(self):
        inside, twice = collar((-80, 40., 3), 3e-7), collar((-160, 80., 6), 6e-7)
        two = contact_reach.first(layer(age=1), [(inside, TOP, TURN)]*2)
        with patch.object(contact_reach, '_D', 2*D):
            one = contact_reach.first(layer(), [(twice, 2*TOP, 2*TURN)])
        for key, value in vars(one).items():
            if key not in ('start', 'collar', 'count', 'prev', 'speeds', 'inflow_strips', 'max_inflow_per_stage', 'apart_last'):
                np.testing.assert_allclose(vars(two)[key], value, rtol=1e-12, err_msg=key)
        self.assertEqual((two.start, one.start, 2*two.collar), (.5, 0, one.collar))
        self.assertAlmostEqual(two.collar, math.hypot(80, 40, 3), 9)              # in one interval, not in all

    def test_the_most_of_any_interval_counts_for_all(self):
        slow, fast = (collar((0, 10, 0)), 20., -1e-6), (collar((-90, 50, 0), 3e-7), 120., 4e-6)
        some = [contact_reach.first(layer(age=1), flows) for flows in ([slow, fast], [fast, slow], [fast, fast], [slow, slow])]
        for key in ('fast', 'quick', 'top', 'power', 'warm', 'stock'):
            np.testing.assert_allclose(vars(some[0])[key], vars(some[1])[key])
        self.assertAlmostEqual(some[0].warm, (some[2].warm+some[3].warm)/2)
        self.assertGreater(some[0].apart_last, some[1].apart_last)
        self.assertGreater(some[0].quick, 2*some[3].quick)

    def test_even_heating_of_still_rock_is_within_it(self):
        some = contact_reach.first(layer(0), [(collar((0, 0, 0), 3e-7), 0., 0.)])
        self.assertGreaterEqual(2*some.rest, 3e-7*S/C)

    def test_the_trench_is_nowhere_steeper(self):
        for top in (0., 68., 400.):
            for f in (1e-3, .1, 1.):
                steep = contact_outer._back(lambda s, p, q: p*q/(s*(p+q)), f, top)
                self.assertLess(100*steep, contact_reach.steepest(100., top)/math.sqrt(f)*(1+1e-9))
                self.assertGreater(100*steep, (.7 if top < 100 else 0)*contact_reach.steepest(100., top)/math.sqrt(f))

    def test_the_slope_far_from_the_trench_is_less(self):
        """The distance times the slope there never passes ``aside``, and comes near it at birth."""
        for top in (0., 68., 200.):
            most = 0.
            for f in (1e-3, .1, 1.):
                away = np.linspace(-6, 6, 401)*math.sqrt(D*f)
                slope = contact_outer._back(lambda s, p, q: p*q/(s*(p+q))*np.exp(np.where(
                    away[:, None] < 0, p*np.minimum(away, 0)[:, None], -q*np.maximum(away, 0)[:, None])), f, top)
                most = max(most, 100*np.abs(away*slope).max())
            self.assertLess(most, contact_reach.aside(100., top)*(1+1e-9))
            self.assertGreater(most, (.4 if top < 100 else 0)*contact_reach.aside(100., top))

    def test_the_lean_is_charged_but_small(self):
        """The base takes nothing away. The trench alone would conduct a little through it, by its lean and curve."""
        still = 2*contact_reach.first(layer(), [(collar((0, 0, 0)), 0., 0.)]).rest
        true = 100/math.sqrt(2*math.pi*math.e)/5891e3*math.sqrt(4*D/math.pi)           # K, from the greatest slope there
        self.assertGreater(still, true)
        self.assertLess(still, .01)

    def test_rock_that_moves_fast_along_x_passes_the_turned_contact(self):
        """That part isn't in ``apart`` but in ``rest``, with the lean: the split is along y and x, not across the contact."""
        inside = collar((-1e5, TURN*6191e3, 0))
        some = contact_reach.first(layer(), [(inside, 0., TURN)])
        x = np.linspace(5891e3, 6191e3, 7)
        past = np.abs(TURN*6191e3*math.cos(TURN)+1e5*math.sin(TURN)-TURN*x*math.cos(TURN)).max()        # m across it, at y = 0
        self.assertGreater(past, some.apart)
        self.assertLess(past*some.steep, some.apart*some.steep+some.rest)

    def test_no_place_between_the_nodes_moves_faster(self):
        """Along y, which is what ``apart`` is for."""
        rng, fields = np.random.default_rng(1), []
        for far in ([1, 1, 0, 0, 0], [0, 0, 0, 1, 1]):          # fastest between two nodes, on one side of the contact
            v = np.zeros((5, 5, 5, 3))
            v[..., 1] = 400*np.multiply.outer([0, 1, .9, 0, 0], far)[..., None]
            fields.append(v)
        for speed in (*fields, *rng.normal(size=(3, 5, 5, 5, 3))*40):
            inside = collar(speed)
            x, y, z = (m+s*rng.uniform(-1, 1, 20000) for m, s in zip(inside.middle, inside.step, strict=True))
            v = inside.rock(x, y, z, 0.)*S
            for spin, here in ((TURN, y > x*math.tan(TURN)), (TURN+TOP/6371e3, y < 0)):
                self.assertLess(np.abs(v[:, 1]-spin*x)[here].max(), contact_reach.first(layer(), [(inside, TOP, TURN)]).apart)

    def test_the_area_is_that_of_the_shares(self):
        wide, near, d = math.sqrt(4*D), 300., 10.
        x, z = np.arange(-6e3+d/2, 14e3, d), np.arange(-9e3+d/2, 9e3, d)        # beside a collar of 8 by 6 km
        away = np.maximum(np.maximum(-x, x-8e3)[:, None], np.abs(z)-3e3)
        shares = np.where((away > 0) & ((x > 0)[:, None] | (np.abs(z) > 3e3)), erfc(np.maximum(away-near, 0)/wide), 0)
        self.assertAlmostEqual(contact_reach._area(8e3, 6e3, near)/(shares.sum()*d*d), 1, 4)


class Terms(unittest.TestCase):
    booked = dict(dX={'a': Q(-3), 'b': Q(5)}, dS={'c': Q(-2)})

    def test_it_holds_what_the_accepted_section_found(self):
        """`test_contact_field.KNOWN`: J on 2 m of wall in the first interval, by another method."""
        found = contact_reach.field_terms('t', layer(), [(collar((0, 14.549, 0)), TOP, TURN)], self.booked)
        cross, sink = (found['t', kind, None]['field'] for kind in ('crossing', 'sink'))
        self.assertTrue(cross.bound and sink.bound)
        self.assertGreater(cross.interval_j, 3.0318e11/2*9e5)
        self.assertGreater(sink.interval_j, 1.0359e9/2*9e5)
        self.assertLess(cross.interval_j, 7.98e20)          # 0.1% of what the saved run's trench passed
        self.assertLess(sink.interval_j, 9.08e19)

    def test_what_was_booked_counts_without_signs(self):
        most = contact_reach.most(layer(), [(collar((0, 14.549, 0)), TOP, TURN)])
        found = contact_reach.field_terms('t', layer(), [(collar((0, 14.549, 0)), TOP, TURN)], self.booked)
        self.assertEqual(found['t', 'crossing', None]['field'].interval_j, Q(most.crossing_j)+8)
        self.assertEqual(found['t', 'sink', None]['field'].interval_j, Q(most.sink_j)+2)

    def test_the_parts_of_the_weight_add_up_to_no_more(self):
        """Its angle and slope across the edge, against sums. The bounds of its cut hold for the cubic 1-3s^2+2s^3."""
        some = SimpleNamespace(spread=D, drift=0., start=0., high=1., low=0., top=0., across=0., stretch=0., lean=0., sideways=0., entered=0.,
                               rest=0., middle=0., quick=0., dy=150e3, count=1, relative_y=0., stock=0.,
                               inflow_strips=(), spin=0., reach=0., contrast=1., apart=1., apart_last=1., apart_int=1., prev=None)
        cut, edge = 3.2*math.sqrt(4*D), 6*150e3
        dense = lambda y: 2*contact_reach._dense(some, y)[0]
        angle = quad(lambda y: dense(y)*quad(lambda n: math.atan2(y, n)/2/math.pi, 0, 2*cut)[0], 0, 2*cut, epsrel=1e-6)[0]
        slope = quad(lambda y: dense(y)*math.asinh(2*cut/max(y, 1e-9))/math.pi, 0, 2*cut, epsrel=1e-6)[0]
        # What is there at the end, what was made and what slid past the slope at 1 m an interval.
        least = (2*angle+math.sqrt(4*D/math.pi)/2+slope)*edge
        found = contact_reach._crossed(some, 150e3, 150e3)[0]
        self.assertGreater(found, least)
        self.assertLess(found, 1.4*least)  # The shorter cut charges more at its far edge.
        some.high = 1e3
        self.assertGreater(contact_reach._crossed(some, 150e3, 150e3)[0]-found, 999*slope*edge)
        some.high, some.start = 1., .5                                              # half of the time, and what was there at both ends
        some.prev = SimpleNamespace(**(vars(some) | dict(apart=.5)))
        some.apart_last = .5
        half = contact_reach._crossed(some, 150e3, 150e3)[0]
        self.assertGreater(half, (1.5*(angle+math.sqrt(4*D/math.pi)/2)+.5*angle+.5*slope)*edge)
        s = np.linspace(0, 1, 1001)
        self.assertLessEqual(np.abs(6*s*s-6*s).max(), 1.5)
        self.assertLessEqual(np.abs(12*s-6).max(), 6)

    def test_heat_past_the_weight_counts_with_its_last_value(self):
        """Rock that went further than the weight reaches: what the first part held there now is in the sums, twice over y and
        for all of the interval, along the whole edge."""
        flows = [(collar((0, 800., 0)), 0., 0.)]*100
        some = contact_reach.first(layer(age=99), flows)
        cut = 3.2*math.sqrt(4*some.spread)
        beyond = 2*some.warm*np.diff(contact_reach._dense(some, [2*cut, 1e12])[1])[0]
        self.assertGreater(beyond, .1*2*some.warm*contact_reach._dense(some, 1e12)[1])
        near = contact_reach._dense
        with patch.object(contact_reach, '_dense', lambda some, y: (near(some, y)[0], np.zeros_like(np.asarray(y, float)))):
            without = contact_reach._crossed(some, 150e3, 150e3)[0]
        angle = 2*cut*(math.pi/4+math.log(2)/2)/(2*math.pi)
        self.assertGreater(contact_reach._crossed(some, 150e3, 150e3)[0]-without, beyond*angle*(4+2)*150e3*(1+some.start))

    def test_what_a_wall_changes_at_the_trench_is_within_it(self):
        """`beside_a_wall`, against plates alone: the crossing in the last interval and what a plate cell there keeps."""
        for speeds in ((60.,), (60., 25.), (60., -60.)):
            flows, still = [(collar((0, v, 0)), 0., 0.) for v in speeds], (0.,)*len(speeds)
            (now, y, z, crossed), (alone, _, _, before) = beside_a_wall(speeds), beside_a_wall(still)
            true = C*abs(crossed-before)*900e3                                      # J, all the way round
            self.assertGreater(true, 1e15)                                          # small: e is nearly even across the contact
            found = contact_reach.most(layer(age=len(speeds)-1), flows).crossing_j
            self.assertGreater(found, true)
            row = np.abs(now-alone)[z > 0].sum()*(z[1]-z[0])*(y[1]-y[0])*300e3*C
            box = np.concatenate(Plates().box((5891e3, 6191e3), (-2500, 2500), (150e3, 153e3)))
            cell = contact_reach.plate_terms(layer(age=len(speeds)-1), flows, nothing(dict(a=None)), {'f': (box, (('a', 1),))}, Cells.INDEX)
            self.assertNotIn('shares', cell[None, 'cell', 'a'])        # `contact_shares` has those
            found = float(cell[None, 'cell', 'a']['field'].interval_j)
            self.assertGreater(found, row)
            self.assertLess(found, 12*row)

    def test_rock_that_enters_at_the_base_counts_beside_it(self):
        """Of 1 m an interval with the other plate's temperature, still rock keeps up to 2 sqrt(1/pi D) of it at the base. K"""
        v = np.zeros((5, 5, 5, 3))
        v[:2, :, :, 0] = [[[1.]], [[.5]]]
        flows, none = [(collar(v), 0., 0.)], [(collar(-v), 0., 0.)]
        some = contact_reach.first(layer(), flows)
        self.assertGreater(some.entered, 100*2/math.sqrt(math.pi*D))
        self.assertLess(some.entered, 3*100*2/math.sqrt(math.pi*D))
        for kind in (0, 1):
            self.assertGreaterEqual(contact_reach.most(layer(), flows)[kind], contact_reach.most(layer(), none)[kind])
        self.assertGreater(contact_reach.most(layer(), flows).crossing_j, contact_reach.most(layer(), none).crossing_j)
        ring = lambda x: np.concatenate(Plates().box(x, (-19, 0), (150e3, 160e3)))
        for x, more in (((5891e3, 5893e3), True), ((6100e3, 6102e3), False)):
            into, out = (contact_reach.plate_terms(layer(), f, nothing(dict(a=None)), {'f': (ring(x), (('a', 1),))}, Cells.INDEX)[
                None, 'cell', 'a']['field'].interval_j for f in (flows, none))
            self.assertEqual(into > out*Q(1001, 1000), more)

    def test_a_stock_may_be_off_by_more_than_the_plates(self):
        """Then only what comes in by the base grows with it, whatever the contrast is. The heating comes on top."""
        v = np.zeros((5, 5, 5, 3))
        v[:2, :, :, 0] = [[[1.]], [[.5]]]
        plate = (np.concatenate(Plates().box((5891e3, 5893e3), (-19, 0), (150e3, 160e3))), (('a', 1),))
        for count in (1, 2):
            into, out = ([(collar(sign*v, 3e-7), TOP, 0.)]*count for sign in (1, -1))
            for contrast in (0, 100):
                record = layer(contrast, count-1)
                plain = contact_reach.first(record, into)
                same, more = (contact_reach.first(record, into, stock_k=k) for k in (contrast, 150))
                warm = 3e-7*S/C*count
                self.assertEqual(vars(same).keys(), vars(plain).keys())
                self.assertEqual(same.entered, plain.entered)
                self.assertAlmostEqual(more.entered/plain.entered, (150+warm)/(contrast+warm), 9)
                self.assertAlmostEqual(contact_reach.first(record, into, stock_k=0).entered/plain.entered, warm/(contrast+warm), 9)
                # K at the base from still rock, with ``count`` m that came in all the time
                self.assertGreater(more.entered, 150*2*math.sqrt(count/math.pi/D))
                self.assertEqual({k for k in vars(more) if k not in ('prev', 'speeds')
                                  and np.any(vars(more)[k] != vars(plain)[k])}, {'entered', 'stock'})
                for terms in (lambda some: contact_reach.field_terms('t', record, into, Terms.booked, some=some),
                              lambda some: contact_reach.plate_terms(record, into, nothing(dict(a=None)), {'f': plate}, Cells.INDEX, some=some)):
                    low, high = (np.array([float(row['field'].interval_j) for row in terms(some).values()]) for some in (plain, more))
                    self.assertTrue((high > low).all())
                # None comes in by the base: none of it counts.
                self.assertEqual(contact_reach.first(record, out, stock_k=150).entered, 0)

    def test_a_missing_interval_is_refused(self):
        flows = [(collar((0, 40., 0)), TOP, TURN)]
        for age, given in ((1, flows), (0, flows*2)):
            with self.assertRaisesRegex(contact_reach.Refused, 'every interval'):
                contact_reach.most(layer(age=age), given)

    def test_a_contact_that_leaves_the_block_is_refused(self):
        """By the turn, by its own way, or because conduction got too far."""
        # Each side alone fits at .012 radians, but their relative displacement does not.
        for flow, count in (((collar(0.), 0., .012), 1), ((collar((0, 6000., 0)), 0., 0.), 25), ((collar(0.), 0., 0.), 1200)):
            with self.assertRaisesRegex(contact_reach.Refused, 'too far'):
                contact_reach.first(layer(age=count-1), [flow]*count)
        contact_reach.most(layer(age=331), [(collar(0.), 0., 0.)]*332)
        thin = collar(0.)
        thin.step = np.array([3000., 150e3, 150e3])
        with self.assertRaisesRegex(contact_reach.Refused, 'wider block'):
            contact_reach.most(layer(), [(thin, 0., 0.)])

    def test_an_interval_gets_what_was_there_at_both_its_ends(self):
        flows = [(collar((0, 40., 0)), TOP, TURN)]
        one, two = contact_reach.most(layer(), flows), contact_reach.most(layer(age=1), flows*2)
        self.assertGreater(two.crossing_j, 2*one.crossing_j)
        self.assertLess(two.crossing_j, 6*one.crossing_j)
        self.assertGreater(two.sink_j, one.sink_j)


class Cells(unittest.TestCase):
    """The eight cells of a collar: 4 Y half + 2 Z half + X half."""
    INDEX = {f'c{i}': i for i in range(8)}
    ALONE = C*100*math.sqrt(D/math.pi)*150e3**2                             # J through a tile, if it doesn't move
    LIMIT = .1*C*150e3**3

    def terms(self, flows, share=None, contrast=100, stock_k=None, **more):
        """``share`` is what the left cells hold beyond their plate's temperature, and what the right ones lack. J"""
        share = np.broadcast_to(self.ALONE if share is None else share, 8)
        size = _enc(Q(C*150e3**3))
        fields = nothing(dict.fromkeys(self.INDEX, size), birth_temperature_k={c: _enc(Q(contrast if i > 3 else 0)) for c, i in self.INDEX.items()},
                         Hfinal={c: _enc(Q(float(share[i]))*(-1 if i > 3 else 1)) for c, i in self.INDEX.items()})
        record = layer(contrast, len(flows)-1)
        some = None if stock_k is None else contact_reach.first(record, flows, stock_k=stock_k)
        found = contact_reach.cell_terms(record, flows, fields | more, self.INDEX, some=some)
        self.assertEqual({key[:2] for key in found}, {(None, 'cell')})
        self.assertTrue(all(row['sink payment'] == row['shares'] == (0, 0, True) for row in found.values()))
        self.assertTrue(all(row['field'].bound and row['field'].since_birth_j == row['field'].interval_j for row in found.values()))
        return np.array([float(found[None, 'cell', c]['field'].interval_j) for c in self.INDEX])

    def test_cells_of_the_saved_run_would_be_within_their_limit(self):
        """The rock spreads along y by as much as the saved run's, with the plates' speed at the walls, and sinks."""
        part = np.linspace(-1, 1, 5)
        mean = (TURN+TOP/2/6371e3)*(6041e3+150e3*part)
        v = np.zeros((5, 5, 5, 3))
        v[..., 1] = (mean[:, None]+15*(1-part[:, None])*(1-part**2))[:, None]
        v[..., 0] = -80*(1-part[:, None, None])
        for count, most in ((1, .03), (2, .08)):
            found = self.terms([(collar(v, 3e-7), TOP, TURN)]*count, self.held([v]*count))
            self.assertLess(found.max(), most*self.LIMIT)
            self.assertGreater(found.min(), 1e18)

    def held(self, flows):
        """J: the layer of each cell, added up over a fine grid. Along x and z the speeds are quadratics in each half."""
        fine, wide = (np.arange(200)+.5)/200, math.sqrt(4*D*len(flows))
        shape = np.stack(((1-fine)*(1-2*fine), 4*fine*(1-fine), fine*(2*fine-1)))
        found = []
        for i in range(8):
            x, z = 2*(i % 2), 2*(i//2 % 2)
            a = shape.T@sum(v[x:x+3, 2, z:z+3, 1] for v in flows)@shape*(-1 if i > 3 else 1)
            found.append(C*100*150e3**2*(wide/2/math.sqrt(math.pi)*np.exp(-(a/wide)**2)-a/2*erfc(a/wide)).mean())
        return np.array(found)

    def test_the_layer_goes_with_the_rock(self):
        """At another speed along y in each interval and at each place, against the layer added up by hand. What was
        booked beyond it counts for each J."""
        shapes = [np.zeros((5, 5, 5, 3)) for _ in range(2)]
        part = np.linspace(-1, 1, 5)
        shapes[0][..., 1], shapes[1][..., 1] = 60*part[:, None, None]+10, 90*part**2-30            # along x, along z
        exact = self.held(shapes)
        flows = [(collar(v), 0., 0.) for v in shapes]
        right = self.terms(flows, exact)
        self.assertGreater(np.ptp(exact), .05*self.ALONE)
        for more in (.3, -.3):
            np.testing.assert_allclose((self.terms(flows, exact+more*self.ALONE)-right)/self.ALONE, .3, atol=1e-5)

    def test_what_a_wall_changes_is_within_it(self):
        """`beside_a_wall`: what the rock beside it holds, against rock without a wall."""
        speeds = 60., 25.
        now, y, z, _ = beside_a_wall(speeds)
        warm, dy = now[z < 0], y[1]-y[0]
        left = (warm[:, y < 0].sum(1)+warm[:, y == 0][:, 0]/2)*dy                       # K m beyond the left plate's 0 K
        apart = C*np.abs(left-left[0]).sum()*(z[1]-z[0])*150e3                      # J
        self.assertGreater(apart, 1e17)
        found = self.terms([(collar((0, v, 0)), 0., 0.) for v in speeds], C*150e3**2*left[0])[0]
        self.assertGreater(found, apart)

    def test_a_faster_trench_is_charged_beside_all_walls(self):
        """The plates close as fast from either side, so the contact and its rock stay."""
        gentle, sharp = (self.terms([(collar(0.), top, -top/2/6371e3)]) for top in (10., 60.))
        self.assertGreater((sharp-gentle).min(), C*100*25*9e5*math.sqrt(4*D/math.pi)*2/3)

    def test_what_enters_at_the_base_is_charged(self):
        """It has its own temperature: C times its volume times the most they differ by."""
        v = np.zeros((5, 5, 5, 3))
        v[:2, 3:, :, 0], v[3:, 3:, :, 0] = [[1.], [2.]], [[-1.], [-2.]]     # up at the base, on one side of the contact
        into, out = self.terms([(collar(v), 0., 0.)]), self.terms([(collar(-v), 0., 0.)])
        self.assertGreater((into-out).min(), C*100*300e3*150e3*1)
        self.assertLess((into-out).max(), 1.001*C*100*300e3*150e3*1)

    def test_a_stock_that_is_off_by_more_is_charged_with_that(self):
        """Its volume times how far it is off, also between plates of one temperature."""
        v = np.zeros((5, 5, 5, 3))
        v[:2, :, :, 0] = [[[1.]], [[.5]]]
        for count in (1, 2):
            flows, m3 = [(collar(v), 0., 0.)]*count, count*300e3**2
            for contrast in (0, 100):
                plain, same, more = (self.terms(flows, contrast=contrast, stock_k=k) for k in (None, contrast, 150))
                np.testing.assert_array_equal(plain, same)
                self.assertGreaterEqual((more-plain).min(), C*(150-contrast)*m3*(1-1e-9))
                self.assertLess((more-plain).max(), 1.01*C*(150-contrast)*m3)

    def test_heat_made_in_another_cell_is_charged_beside_their_faces(self):
        """A warm cell beside others that aren't: what conduction takes through one face, and rock."""
        for speed in (0., 200.):
            none, some = (self.terms([(collar((0, 0, speed), power), 0., 0.)], 0., 0) for power in (0., 3e-7))
            warm = 3e-7*S/C                                                   # K
            self.assertGreater((some-none).min(), C*warm*150e3**2*(2/3*math.sqrt(D/math.pi)+speed/2))
            self.assertLess((some-none).max(), .1*C*warm*150e3**3)

    def test_shear_and_rock_across_the_layer_are_charged(self):
        v, part = np.zeros((5, 5, 5, 3)), np.linspace(-1, 1, 5)
        base = self.terms([(collar(v), 0., 0.)])
        v[..., 1] = 100*part[:, None]                                             # along y
        self.assertGreater((self.terms([(collar(v), 0., 0.)])-base).min(), C*100*150e3**2*100/150e3*2/3*math.sqrt(4*D/math.pi))
        v[..., 1] = 100*part[:, None, None]                                 # along x, and rock that goes that way
        flat = self.terms([(collar(v), 0., 0.)])
        v[..., 0] = -150                                                    # past the wall it leaves a slope of 100 m by sqrt(pi D)
        self.assertGreater((self.terms([(collar(v), 0., 0.)])-flat).min(), C*100*150e3**2*150*100/math.sqrt(math.pi*D)*2/3)

    def test_the_walls_heat_counts_as_it_is_now(self):
        """All since birth, with this interval's. What went to pay a sink is in there, so it has no cause of its own."""
        flows, exact = [(collar(0.), 0., 0.)], self.ALONE
        none = self.terms(flows, exact)
        some = self.terms(flows, exact, Rpre={'c0': _enc(Q(3e19)), 'c4': _enc(Q(-5e19))}, DP={'c0': _enc(Q(-4e19))}, k={'c4': _enc(Q(5e19))})
        self.assertAlmostEqual((some-none)[0]/7e19, 1, 5)
        self.assertAlmostEqual((some-none)[4]/5e19, 1, 5)
        np.testing.assert_allclose(np.delete(some, [0, 4]), np.delete(none, [0, 4]), rtol=1e-12)

    def test_a_cell_without_a_share_holds_none(self):
        """The builder leaves out shares of nothing."""
        flows, birth = [(collar(0.), 0., 0.)], _enc(Q(3))
        given = {c: birth for c in self.INDEX}
        zero = self.terms(flows, np.zeros(8), birth_temperature_k=given)
        np.testing.assert_array_equal(self.terms(flows, birth_temperature_k=given, Hfinal={}), zero)


class Plates(unittest.TestCase):
    """Cells outside the collar, which ends at x = 6191 km and z = 150 km."""

    def box(self, x, y, z):
        corners = np.array(np.meshgrid(x, y, z, indexing='ij'), float).reshape(3, -1).T
        return corners[[0, 1, 3, 2]], corners[[4, 5, 7, 6]]

    def terms(self, inside, boxes, booked=None, contrast=100, top=TOP, turn=TURN):
        faces = {f'{name}{i}': (ring, ((name, 1),)) for name, box in boxes.items() for i, ring in enumerate(self.box(*box))}
        faces['w'] = self.box(*next(iter(boxes.values())))[0], (('c1', 1), (next(iter(boxes)), -1))
        flows = inside if isinstance(inside, list) else [(inside, top, turn)]
        found = contact_reach.plate_terms(layer(contrast, len(flows)-1), flows, nothing(dict.fromkeys(boxes), **booked or {}), faces, Cells.INDEX)
        self.assertEqual({key[2] for key in found}, set(boxes))
        self.assertTrue(all(row['field'].bound and row['sink payment'] == (0, 0, True) for row in found.values()))
        return {key[2]: float(row['field'].interval_j) for key, row in found.items()}

    def test_a_warm_collar_beside_it_is_within_it(self):
        """Even heating that spreads into rock at rest: at n it is the time's integral of half erfc(n/sqrt(4Ds))."""
        power = 3e-7
        found = self.terms(collar(0., power), dict(a=((6191e3, 6371e3), (-19, 0), (0, 150e3))), contrast=1e-6)['a']
        self.assertGreater(found, power*S*2/3*math.sqrt(D/math.pi)*19*150e3)

    def test_rock_of_another_speed_beside_it_is_within_it(self):
        """The collar goes on along y at V beside a plate at rest. Beside the contact e is steepest*V*f/2 on the wall."""
        speed, count = 40., 60
        inside = collar((0, speed, 0))
        found = self.terms(inside, dict(a=((6191e3, 6371e3), (-10, 10), (0, 150e3))))['a']
        # Paths that start n outside and are inside for a part s of the time were shifted by V s: less than this is there.
        n = (np.arange(400)+.5)*8
        part = np.array([np.mean([.5*erfc(v/math.sqrt(4*D*f)) for f in (np.arange(count)+.5)/count]) for v in n])
        self.assertGreater(found, C*speed*100/math.sqrt(4*math.pi*D)*part.sum()*8*20*150e3)

    def test_the_slivers_of_the_saved_run_are_within_their_limit(self):
        """0.1 K. They lie between the contact and where it was, 18 to 19 m thick, and one touches 2.8e6 m2 of wall."""
        v = np.zeros((5, 5, 5, 3))
        v[..., 1] = np.array([44.6, 27.3, 10., -3.1, -16.2])[:, None]
        v[..., 0] = -80
        found = self.terms(collar(v, 3e-7), dict(x=((6191e3, 6371e3), (-19, 0), (0, 150e3)),
                                                 z=((5891e3, 6041e3), (-18, 0), (150e3, 1750e3))))
        self.assertLess(found['x'], .1*C*180e3*18.5*150e3)
        self.assertLess(found['z'], .1*C*150e3*18*1600e3)

    def test_without_a_contrast_or_motion_only_the_rest_is_left(self):
        box = dict(a=((6191e3, 6371e3), (-19, 0), (0, 150e3)))
        for contrast, top, turn in ((0, TOP, TURN), (100, 0., 0.)):
            inside = collar(0., 3e-7)
            none, some = (self.terms(inside, box, dict(Rpre={'a': _enc(Q(w))}), contrast, top, turn)['a'] for w in (0, 5e18))
            self.assertGreater(none, 3e-7*S*2/3*math.sqrt(D/math.pi)*19*150e3)
            self.assertAlmostEqual((some-none)/5e18, 1, 9)

    def test_plates_that_go_the_same_way_carry_it_past_the_ends(self):
        """Both plates go off along y, 1,500 and 1,990 m, from a warm collar at rest. The way they go counts, not only
        how they differ. Paths that got in stay inside for at least half of the time left."""
        turn, top, power, n = 1500/6371e3, 490., 3e-7, 5800.
        found = self.terms(collar(0., power), dict(a=((6041e3, 6042e3), (150e3+n, 150e3+n+1), (0, 1e3))), contrast=1e-9, top=top, turn=turn)['a']
        speed, f = (turn+top/6371e3)*6041e3, (np.arange(4000)+.5)/4000
        inside = np.mean([math.erfc((n+1-speed*s)/math.sqrt(4*D*s)) for s in f])/4
        self.assertGreater(found, power*S*inside*1e3*1e3)

    def test_the_cells_share_what_they_need_of_the_rock(self):
        box = dict(a=((6191e3, 6371e3), (-19, 0), (0, 150e3)))
        inside = collar((0, 40., 0))
        flows, fields = [(inside, TOP, TURN)], nothing(dict(a=None))
        some = contact_reach.first(layer(), flows)
        faces = {'a': (self.box(*box['a'])[0], (('a', 1),)), 'b': (self.box(*box['a'])[1], (('a', 1),))}
        with patch.object(contact_reach, '_once', side_effect=AssertionError('worked out twice')):
            again = contact_reach.plate_terms(layer(), flows, fields, faces, Cells.INDEX, some=some)
            crossing = contact_reach.field_terms('t', layer(), flows, Terms.booked, some=some)
        self.assertEqual(again, contact_reach.plate_terms(layer(), flows, fields, faces, Cells.INDEX))
        self.assertEqual(crossing, contact_reach.field_terms('t', layer(), flows, Terms.booked))

    def test_it_dies_away_from_the_collar_and_from_the_contact(self):
        near, far, side, thin = self.terms(collar((0, 40., 0)), dict(
            near=((6191e3, 6201e3), (-19, 0), (0, 150e3)), far=((6201e3, 6211e3), (-19, 0), (0, 150e3)),
            side=((6191e3, 6201e3), (-9019, -9000), (0, 150e3)), thin=((6191e3, 6201e3), (-9.5, 0), (0, 150e3)))).values()
        self.assertLess(far, 1e-20*near)
        self.assertLess(side, 2e-3*near)
        self.assertAlmostEqual(thin/near, .5, 9)

    def test_heating_doesn_t_reach_past_the_ends_of_the_collar(self):
        """It ends at y = +-150 km too. Real cells there are thin and slanted, and fill little of their box."""
        beside, beyond, at = self.terms(collar(0., 3e-7), dict(
            beside=((6191e3, 6371e3), (-140e3, -139e3), (0, 150e3)), beyond=((6191e3, 6371e3), (-1e6, -155e3), (0, 150e3)),
            at=((5891e3, 6191e3), (-1e6, -150e3), (0, 150e3)))).values()
        self.assertLess(beyond, 1e-18*beside)                                 # what conduction hardly ever does is charged in full
        self.assertLess(at, 310*beside)                                       # its wall is 300 times as large

    def test_the_area_by_its_share(self):
        """A box across a corner of the collar, against even points."""
        d, wide = 5., math.sqrt(4*D)
        low, high = np.array([0., 0.]), np.array([8e3, 6e3])
        for box in (((8e3, 14e3), (0, 6e3)), ((7e3, 14e3), (5e3, 12e3)), ((8.3e3, 14e3), (6.2e3, 12e3)), ((-5e3, 14e3), (-7e3, 9e3))):
            x, z = (np.arange(a+d/2, b, d) for a, b in box)
            away = np.maximum(np.maximum(-x, x-8e3)[:, None], np.maximum(-z, z-6e3))
            shares = erfc(np.maximum(away-300., 0)/wide).sum()*d*d
            found = contact_reach._share(np.array(box).T, low, high, 300., D)
            self.assertGreaterEqual(found, shares*(1-1e-4))
            self.assertLess(found, shares*1.02)

    def test_all_that_the_walls_left_in_it_counts_as_one_sum(self):
        boxes = dict(a=((6191e3, 6371e3), (-19, 0), (0, 150e3)), b=((6191e3, 6371e3), (-19, 0), (-150e3, 0)))
        none = self.terms(collar(0.), boxes)
        some = self.terms(collar(0.), boxes, dict(Rpre={'a': _enc(Q(5e18))}, DP={'a': _enc(Q(2e18))}, k={'a': _enc(Q(1e18))}))
        self.assertAlmostEqual((some['a']-none['a'])/3e18, 1, 9)                # 5 were there after 1 was paid, 2 went out
        self.assertEqual(some['b'], none['b'])

    def test_a_cell_without_a_row_gets_none(self):
        faces = {'a': (self.box((6191e3, 6371e3), (-19, 0), (0, 150e3))[0], (('a', 1), ('b', -1)))}
        found = contact_reach.plate_terms(layer(), [(collar(0.), TOP, TURN)], nothing(dict(a=None)), faces, Cells.INDEX)
        self.assertEqual(set(found), {(None, 'cell', 'a')})

    def test_a_cell_that_the_contact_has_been_in_gets_the_most(self):
        """The rock and the right plate went 127 m in each of two intervals. The contact went with them."""
        found = self.terms([(collar((0, 127., 0)), 0., 2e-5)]*2, {k: ((6191e3, 6371e3), v, (0, 150e3)) for k, v in dict(
            at=(-19, 0), was=(-250, -231), off=(1519, 1538)).items()})
        self.assertAlmostEqual(found['was'], found['at'], delta=1e-9*found['at'])
        self.assertLess(found['off'], .3*found['at'])


if __name__ == '__main__':
    unittest.main()
