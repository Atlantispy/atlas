from concurrent.futures import CancelledError
from decimal import Decimal, localcontext
from fractions import Fraction as Q
import math
import unittest

import numpy as np
from scipy.special import ndtr

from atlas_tectonics._private.integration.heat import contact_layer, contact_outer
from atlas_tectonics._private.integration.heat.contact_interior import Interior
from atlas_tectonics._private.integration.heat.contact_layer import (
    CONDUCTIVITY, COUNT, DIFFUSED, DURATION, HEAT_CAPACITY, NODES, Refused, WIDTHS, _EDGES)
from .test_contact_interior import source

ROCK = dict(duration_s=DURATION, conductivity=CONDUCTIVITY, heat_capacity=HEAT_CAPACITY)
OUTER = 6191000.
TOP, TURN = 60, -3e-6                                    # rad per interval, about 18.6 m at the outer radius


def trench(left=20, right=120):
    return contact_layer.birth_moving('trench', left, right, low=min(left, right), high=max(left, right),
                                      inner_m=3480000, outer_m=OUTER, opening=(5853500, OUTER, 300000))


def at(depth, radius, since):
    """World place of this depth from the contact at this time, in m."""
    angle = TURN*since+depth/radius
    return radius*np.cos(angle), radius*np.sin(angle)


class Outer(unittest.TestCase):
    def test_heat_that_crosses_and_sinks_lies_within_the_bounds_of_the_exact_solution(self):
        record = trench()
        for share in (Q(0), Q(1, 1000), Q(1, 2), Q(1)):
            for since in (1, 17, 333):
                moment = lambda n, share=share: (share**n, share**n)
                crossed, sunk = contact_outer.passed(record, float(share)*OUTER, TOP, since)
                for name, found, sign in (('trench', crossed, -1), ('sink', sunk, 1)):
                    low, high = sorted(float(v)*100*sign for v in contact_layer.since_birth(name, Q(60), since, moment))
                    with self.subTest(name=name, share=share, since=since):
                        self.assertLess(max(low-found, found-high), 1e-10*max(1, abs(low)))

    def test_the_temperature_is_that_of_the_layer_that_is_booked(self):
        record = trench()
        for age in range(1, 18):
            record, _ = contact_layer.move(record, TOP, **ROCK)
            if age not in (1, 17):
                continue
            for node, elements in list(zip(NODES, record['profiles'], strict=True))[1:]:
                depth = np.array([float(edge+width*k/2) for edge, width in zip(_EDGES, WIDTHS, strict=False) for k in range(3)])
                samples = np.array([v+(120 if i >= COUNT else 20) for i, e in enumerate(elements) for v in e[1]])
                found = contact_outer.temperature(record, *at(depth, float(node)*OUTER, age), TOP, age, TURN*age)
                self.assertLess(np.abs(found-samples).max(), .02 if age == 1 else .001)

    def test_rock_that_stands_still_has_the_known_solution(self):
        depth, since = np.array([-900., -300., -1., 0., 1., 300., 900.]), .3
        found = contact_outer.temperature(trench(), *at(depth, 6e6, since), 0, since, TURN*since)
        want = [70+50*math.erf(d/math.sqrt(4*float(DIFFUSED)*since)) for d in depth]
        np.testing.assert_allclose(found, want, atol=1e-7)              # a place 6e6 m out is known to 1e-9 m

    def test_far_rock_and_the_first_moment_have_the_plates_own_temperatures(self):
        record = trench()
        for since in (1e-9, 1e-3, 1., 332.5):
            far = contact_outer.temperature(record, *at(np.array([-1e6, 1e6]), 6e6, since), TOP, since, TURN*since)
            np.testing.assert_allclose(far, [20, 120], atol=1e-9)
        np.testing.assert_allclose(contact_outer.temperature(record, *at(np.array([-9., 9.]), 6e6, 1e-9), TOP, 1e-9, TURN*1e-9),
                                   [20, 120], atol=1e-9)
        self.assertEqual(contact_outer.passed(record, 6e6, TOP, 0), (0, 0))

    def test_the_slowest_and_the_fastest_speed_so_far_bound_a_trench_that_changed_speed(self):
        node = contact_layer.NODES[-1]
        depth = np.array([float(edge+width*k/2) for edge, width in zip(_EDGES, WIDTHS, strict=False) for k in range(3)])
        near, speeds = np.abs(depth) < 700, [60, 20, 90, 45, 70, 15]
        for order in (speeds, speeds[::-1]):
            record, elements, crossed = trench(), contact_layer._blank(), 0.
            for age, top in enumerate(order, 1):
                elements, more, *_ = contact_layer._conduct(record, elements, Q(top)*node)
                crossed += float(more)
            found = np.array([v+(120 if i >= COUNT else 20) for i, e in enumerate(elements) for v in e[1]])
            slow, fast = (contact_outer.temperature(record, *at(depth, OUTER, age), t, age, TURN*age) for t in (15, 90))
            self.assertTrue(np.all(found < slow+.01) and np.all(found > fast-.01))
            self.assertGreater((slow-fast)[near].min(), .2)
            less, more = (contact_outer.passed(record, OUTER, t, age)[0] for t in (15, 90))
            self.assertTrue(more < crossed < less)

    def test_after_a_change_of_speed_the_temperature_is_that_of_the_layer_that_is_booked(self):
        depth = np.array([float(edge+width*k/2) for edge, width in zip(_EDGES, WIDTHS, strict=False) for k in range(3)])
        record, course = trench(), 60
        for age, top in enumerate((60, 20, 90, 45, 0, 70), 1):
            record, _ = contact_layer.move(record, top, **ROCK)
            before, course = course, contact_outer.changed(getattr(course, 'end', course), age-1, top)
            if age == 1:
                self.assertIsNone(course)
                course = top
                continue
            for node, elements in list(zip(NODES, record['profiles'], strict=True))[1:]:
                samples = np.array([v+(120 if i >= COUNT else 20) for i, e in enumerate(elements) for v in e[1]])
                found = contact_outer.temperature(record, *at(depth, float(node)*OUTER, age), top, age, TURN*age, course)
                self.assertLess(np.abs(found-samples).max(), .01)
            start = [contact_outer.temperature(record, *at(depth, 6e6, age-1), top, age-1, TURN*(age-1), c)
                     for c in (None if age == 2 else before, course)]
            np.testing.assert_allclose(*(start if age > 2 else (start[1], contact_outer.temperature(
                record, *at(depth, 6e6, 1), 60, 1, TURN))), atol=1e-4 if age == 2 else 1e-9)

    def test_a_change_of_almost_nothing_keeps_the_known_solution_all_through_the_interval(self):
        record, depth = trench(), np.array([[-7.9e4], [-9e3], [-300.], [-7.], [0.], [40.], [1e3], [2e4], [3e5]])
        for age in (1, 40, 332):
            since = age+np.array([0., 1e-4, .01, .3, .77, 1.])
            x, y = at(depth, 5.99e6, since)
            course = contact_outer.changed(TOP, age, TOP+1e-9)
            found, known = (contact_outer.temperature(record, x, y, TOP, since, TURN*since, c) for c in (course, None))
            self.assertLess(np.abs(found-known).max(), 1e-4)

    def test_a_change_of_speed_can_be_called_off_between_its_steps(self):
        calls = []

        def stop():
            calls.append(1)
            return len(calls) == 3
        with self.assertRaises(CancelledError):
            contact_outer.changed(TOP, 1, TOP+30, stop)
        self.assertEqual(len(calls), 3)

    def test_many_places_and_times_at_once_give_what_each_gives_alone(self):
        record, depth, since = trench(), np.array([[-500.], [40.], [700.]]), np.array([.01, 1.5, 200.])
        x, y = at(depth, 6e6, since)
        together = contact_outer.temperature(record, x, y, TOP, since, TURN*since)
        for i in range(3):
            for j in range(3):
                self.assertAlmostEqual(together[i, j], contact_outer.temperature(record, x[i, j], y[i, j], TOP, since[j], TURN*since[j]), 10)
        np.testing.assert_allclose(contact_outer.passed(record, 6e6, TOP, since)[1],
                                   [contact_outer.passed(record, 6e6, TOP, t)[1] for t in since], rtol=1e-12)

    def test_no_place_is_further_from_its_birth_temperature_than_the_bound(self):
        record, depth = trench(), np.array([[d*side] for d in (0, 1, 900, 9e3, 3e4) for side in (-1, 1)])
        since = np.array([.01, 1., 40., 333.])
        x, y = at(depth, 6e6, since)
        most, birth = contact_outer.disturbed(record, x, y, since, TURN*since), np.where(depth < 0, 20, 120)
        for top in (0, 1, 60, 136):
            off = np.abs(contact_outer.temperature(record, x, y, top, since, TURN*since)-birth)
            self.assertTrue(np.all(off <= most+1e-9))
        node, elements = contact_layer.NODES[-1], contact_layer._blank()            # and when the speed changes
        for top in (136, 5, 90, 1, 136, 30):
            elements, *_ = contact_layer._conduct(record, elements, Q(top)*node)
        edges = np.array([float(edge) for edge in _EDGES[:-1]])
        off = np.abs([e[1][0] for e in elements])
        self.assertTrue(np.all(off <= contact_outer.disturbed(record, *at(edges, OUTER, 6), 6, TURN*6)+1e-3))

    def test_a_wall_counts_the_turn_that_both_plates_share(self):
        record, x = trench(), math.sqrt(OUTER**2-150e3**2)
        gone = float(Q(545, 4)*333/6191000)                             # 45.4 km towards y > 0, and 104.6 km are left
        with localcontext() as context:
            context.prec = 40
            z = (Decimal(OUTER)*Decimal(math.asin(150e3/OUTER))-Decimal('45371.25'))/Decimal(4*float(DIFFUSED)*333).sqrt()
            most = 100*(-z*z).exp()
        near, far = (contact_outer.disturbed(record, x, y, 333, gone) for y in (150e3, -150e3))
        self.assertGreater(near, most)
        self.assertLess(near, float(most)*1.000001)
        self.assertLess(far, 1e-150)
        self.assertGreater(contact_outer.disturbed(record, x, 150e3, 333, .9*150e3/OUTER), 1)       # nearly there
        self.assertGreater(contact_outer.disturbed(record, x, 150e3, 333, 150e3/6.1e6), 95)         # just past it
        self.assertGreater(contact_outer.disturbed(record, x, 150e3, 1e-3, 0), 0)                   # too small to store

    def test_rock_at_the_collars_ends_is_its_plates_own_within_the_bound(self):
        record, ends = trench(), (5891e3, 6191e3)
        # how far the contact has come at the outer radius, m: far off, near either wall, and leaning so that the
        # nearest place is inside the patch
        for side, gone in ((1, -5e3), (-1, -5e3), (1, 144e3), (-1, -140e3), (1, 146e3)):
            for since, window in ((0, (0., .3)), (1, (.2, .9)), (332, (0., 1.))):
                turned = lambda f, gone=gone: (gone-18.5*f)/OUTER
                birth, most = contact_outer.inlet(record, side=side, x_m=ends, since=since, window=window, turned=turned)
                self.assertEqual(birth, 20 if side < 0 else 120)
                x, f = np.meshgrid(np.linspace(*ends, 41), np.linspace(*window, 9))
                place = record, x, side*150e3
                known = contact_outer.disturbed(*place, since+f, turned(f)).max()
                self.assertLessEqual(known, most)
                self.assertLessEqual(most, 1.01*known+1e-9)
                for top in (0, 136):
                    off = np.abs(contact_outer.temperature(*place, top, since+f, turned(f))-float(birth))
                    self.assertLessEqual(off.max(), most+1e-9)

    def test_the_ends_are_answered_until_the_contact_reaches_them_and_again_once_it_has_passed(self):
        across = lambda **k: contact_outer.inlet(trench(), **dict(dict(side=1, since=5, window=(0., 1.)), **k))
        angle = [math.atan2(150e3, x) for x in (5891e3, 6191e3)]                    # the outer end is reached first
        for x, start, end in (((5891e3, 6191e3), angle[1]-1e-3, angle[0]+1e-3),     # it passes between the two moments
                              ((5891e3, 6191e3), angle[1]-1e-3, angle[1]+1e-6),     # it has only reached the outer end
                              ((5891e3, 6191e3), angle[0]-1e-6, angle[0]+1e-3),     # it is still at the inner end
                              ((6e6, 6e6), math.atan2(150e3, 6e6), 0.)):
            for first, last in ((start, end), (end, start)):
                with self.assertRaisesRegex(Refused, 'reaches'):
                    across(x_m=x, turned=lambda f, first=first, last=last: first+f*(last-first))
        self.assertEqual(across(x_m=(5891e3, 6191e3), turned=lambda f: angle[1]-1e-4*(2-f))[0], 120)
        self.assertEqual(across(x_m=(5891e3, 6191e3), turned=lambda f: angle[0]+1e-4*(1+f))[0], 20)

    def test_the_contact_itself_can_be_off_by_the_whole_contrast_from_its_birth_on(self):
        with np.errstate(all='raise', under='ignore'):
            for since in (0, 1e-19, 1e-9, 1, 333):
                at_contact, beside = contact_outer.disturbed(trench(), 6e6, np.array([0., 9.]), since, 0)
                self.assertGreaterEqual(at_contact, 100)
                if since < 1e-9:
                    self.assertLess(beside, 1e-290)

    def test_only_a_trench_within_the_tested_time_and_the_other_half_turn_are_answered(self):
        ridge = contact_layer.birth_moving('ridge', 0, 100, low=0, high=100, inner_m=3480000, outer_m=OUTER, new_k=50)
        for record, x, since in ((ridge, 6e6, 1), (trench(), 6e6, 333.1), (trench(), 6e6, -1), (trench(), -6e6, 1)):
            with self.assertRaises(Refused):
                contact_outer.temperature(record, x, 0., TOP, since, TURN*since)


class Beyond(unittest.TestCase):
    """The collar's walls away from the trench, against the exact heat of eight warming boxes that drift."""
    POWER, DRIFT = np.arange(1., 9).reshape(2, 2, 2)*1e-7, np.array([1., -47., 160.])         # W/m3, m an interval

    def rock(self, power=POWER):
        """A collar of 2x2x2 cells of 150 km in which all rock moves alike."""
        field = Interior(source())
        field.step, field.power = np.full(3, 150e3), power
        field.nodes = np.broadcast_to(self.DRIFT[:, None, None, None]/float(DURATION), field.nodes.shape)
        return field

    def exact(self, wall, spans):
        """J outwards, from where the rock at each place has been: its way back is a drift and a normal spread."""
        axis, side = 'xyz'.index(wall[0]), 1 if wall[1] == '+' else -1
        middle, total = np.array([6041e3, 0, 0]), 0.
        phi, bell = (lambda v: ndtr(v)), (lambda v: math.exp(-v*v/2)/math.sqrt(2*math.pi))
        rest = lambda v: v*phi(v)+bell(v)                                                   # adds phi up
        roots, weights = np.polynomial.legendre.leggauss(40)
        for root, weight in zip((roots+1)/2, weights/2, strict=True):
            age, spread = root*root, root*math.sqrt(2*float(DIFFUSED))
            for box in np.ndindex(2, 2, 2):
                part = 1.
                for a, half in enumerate(box):
                    low = middle[a]+(half-1)*150e3+self.DRIFT[a]*age
                    if a == axis:
                        at = middle[a]+side*150e3
                        part *= side*(bell((at-low-150e3)/spread)-bell((at-low)/spread))/spread
                    else:
                        part *= spread*np.subtract(*(np.subtract(*(rest((v-edge)/spread) for v in spans[a][::-1])) for edge in (low, low+150e3)))
                total += weight*2*root*(1-age)*part*self.POWER[box]
        return total*float(DIFFUSED)*float(DURATION)

    def test_heat_through_each_kind_of_wall_is_out_by_less_than_it_says(self):
        beyond = contact_outer.Beyond(trench(), self.rock())
        low, high, up, down, near, far = (5891e3, 6041e3), (6041e3, OUTER), (0, 150e3), (-150e3, 0), (60e3, 150e3), (-150e3, -60e3)
        cases = [(wall, dict(y_m=y, span_m=x), (x, y, None)) for wall in ('z-', 'z+') for x in (low, high) for y in (near, far)]
        cases += [('x+', dict(y_m=y, span_m=z), (None, y, z)) for z in (up, down) for y in (near, far)]
        cases += [(wall, dict(x_m=x, z_m=z), (x, None, z)) for wall in ('y-', 'y+') for x in (low, high) for z in (up, down)]
        for key, (wall, where, spans) in enumerate(cases):
            found, exact = beyond(dict(where, wall=wall, window=(0., 1.), target=key)), self.exact(wall, spans)
            with self.subTest(wall=wall, spans=spans):
                self.assertGreater(exact, 0)
                self.assertLessEqual(abs(found-exact), beyond.error_j[key])
                self.assertLess(beyond.error_j[key], .3*exact)
        once = beyond.error_j[key]
        beyond(dict(where, wall=wall, window=(0., 1.), target=key))
        self.assertEqual(beyond.error_j[key], 2*once)                                       # cuts of one face add up

    def test_without_warming_nothing_passes_and_the_trench_must_stay_away(self):
        beyond = contact_outer.Beyond(trench(), self.rock(np.zeros((2, 2, 2))))
        tail = dict(wall='x+', y_m=(60e3, 150e3), span_m=(0, 150e3), window=(0., 1.), target='tail')
        self.assertEqual(beyond(tail), 0)
        self.assertLess(beyond.error_j['tail'], 1e-250)
        with self.assertRaisesRegex(Refused, 'too near'):
            beyond(dict(tail, y_m=(100., 150e3)))
        moved, _ = contact_layer.move(trench(), TOP, **ROCK)
        with self.assertRaisesRegex(Refused, 'first interval'):
            contact_outer.Beyond(moved, self.rock())

    def _exact_multi(self, wall, spans, stage_powers, drifts):
        """Independent multi-interval Gaussian Duhamel integral with per-stage drift vectors."""
        d_val, t_sec = float(DIFFUSED), float(DURATION)
        axis, side = 'xyz'.index(wall[0]), 1 if wall[1] == '+' else -1
        middle, total = np.array([6041e3, 0., 0.]), 0.
        bell = lambda v: math.exp(-.5*v*v)/math.sqrt(2*math.pi)
        rest = lambda v: v*ndtr(v)+bell(v)
        roots, weights = np.polynomial.legendre.leggauss(20)
        since = len(stage_powers)-1
        for root, weight in zip((roots+1)/2, weights/2, strict=True):
            tau = since+root
            for k, power in enumerate(stage_powers):
                t_hi, t_lo = min(tau, float(k+1)), float(k)
                if t_hi <= t_lo:
                    continue
                for r2, w2 in zip((roots+1)/2, weights/2, strict=True):
                    t_emit = t_lo+(t_hi-t_lo)*r2
                    age = tau-t_emit
                    shift = np.zeros(3)
                    for m in range(k, since+1):
                        dt_m = min(tau, float(m+1))-max(t_emit, float(m))
                        if dt_m > 0:
                            shift += drifts[m]*dt_m
                    spread = math.sqrt(2*d_val*age)
                    for box in np.ndindex(2, 2, 2):
                        part = 1.
                        for a, half in enumerate(box):
                            low = middle[a]+(half-1)*150e3+shift[a]
                            if a == axis:
                                at_w = middle[a]+side*150e3
                                part *= side*(bell((at_w-low-150e3)/spread)-bell((at_w-low)/spread))/spread
                            else:
                                part *= spread*np.subtract(*(
                                    np.subtract(*(rest((v-edge)/spread) for v in spans[a][::-1]))
                                    for edge in (low, low+150e3)))
                        total += weight*w2*(t_hi-t_lo)*part*power[box]
        return total*d_val*t_sec

    def _rock_with_drift(self, power, drift):
        st = self.rock(power)
        st.nodes = np.broadcast_to(np.asarray(drift, float)[:, None, None, None]/float(DURATION), st.nodes.shape)
        return st

    def test_multi_interval_duhamel_telescoping_and_bounds(self):
        rec0, st0 = trench(), self.rock()
        patch = dict(wall='x+', y_m=(60e3, 150e3), span_m=(0., 150e3), window=(0., 1.), target='t')
        b0, b0_exp = contact_outer.Beyond(rec0, st0), contact_outer.Beyond(rec0, st0, prior_stages=())
        self.assertEqual(b0(patch), b0_exp(patch))
        self.assertEqual(b0.error_j, b0_exp.error_j)

        p_stages = [self.POWER, self.POWER*2.5, self.POWER*.5]
        ints = [self.rock(p) for p in p_stages]
        rec2 = dict(trench(), age=2)
        turns2 = (Q(0), Q(-1, 300000), Q(-2, 300000), Q(-3, 300000))
        beyond = contact_outer.Beyond(rec2, ints[2], ints[:2], turns=turns2)
        cases = (
            ('y+', dict(x_m=(5891e3, 6041e3), z_m=(0., 150e3)), ((5891e3, 6041e3), None, (0., 150e3))),
            ('x+', dict(y_m=(60e3, 150e3), span_m=(0., 150e3)), (None, (60e3, 150e3), (0., 150e3))),
            ('z+', dict(y_m=(-150e3, -60e3), span_m=(6041e3, OUTER)), ((6041e3, OUTER), (-150e3, -60e3), None)),
        )
        for wall, where, spans in cases:
            key = f"k_{wall}"
            found = beyond({**where, 'wall': wall, 'window': (0., 1.), 'target': key})
            exact = self._exact_multi(wall, spans, p_stages, [self.DRIFT]*3)
            with self.subTest(wall=wall):
                self.assertGreater(exact, 0.)
                self.assertLessEqual(abs(found-exact), beyond.error_j[key])

        uni = np.full((2, 2, 2), 1e-7)
        s0, s1 = self.rock(uni), self.rock(uni)
        p_y = dict(wall='y+', x_m=(5891e3, 6041e3), z_m=(0., 150e3), window=(0., 1.), target='y')
        q0 = contact_outer.Beyond(dict(trench(), age=0), s0)(p_y)
        q1 = contact_outer.Beyond(dict(trench(), age=1), s1, [s0], turns=(0., 0., 0.))(p_y)
        self.assertAlmostEqual(q1/q0, 2.**1.5-1., places=12)

    def test_suffix_transverse_drift_bounds_later_stage_motion(self):
        # Stage 0 stationary below z=0, stage 1 zero power with +Z drift (3000 m and 300 m cases).
        p0 = np.zeros((2, 2, 2))
        p0[:, :, 0] = 1e-7
        p1 = np.zeros((2, 2, 2))
        for dz in (3000., 300.):
            drifts = [np.zeros(3), np.array([0., 0., dz])]
            s0, s1 = self._rock_with_drift(p0, drifts[0]), self._rock_with_drift(p1, drifts[1])
            beyond = contact_outer.Beyond(dict(trench(), age=1), s1, [s0], turns=(0., 0., 0.))
            found = beyond(dict(wall='x+', y_m=(60e3, 150e3), span_m=(0., 150e3), window=(0., 1.), target='z'))
            exact = self._exact_multi('x+', (None, (60e3, 150e3), (0., 150e3)), [p0, p1], drifts)
            with self.subTest(dz=dz):
                self.assertGreater(exact, 0.)
                self.assertLessEqual(abs(found-exact), beyond.error_j['z'])

    def test_opposite_sign_stage_powers_keep_positive_deformation_bound(self):
        c0 = contact_outer._duhamel_coeff(1, 0)
        c1 = contact_outer._duhamel_coeff(1, 1)
        p0 = np.full((2, 2, 2), 1e-7)
        p1 = np.full((2, 2, 2), -1e-7*c0/c1)
        s0_still, s1_still = self._rock_with_drift(p0, np.zeros(3)), self._rock_with_drift(p1, np.zeros(3))
        normal_only = np.array([200., 0., 0.])
        s0_drift, s1_drift = self._rock_with_drift(p0, normal_only), self._rock_with_drift(p1, normal_only)
        rec1 = dict(trench(), age=1)
        patch = dict(wall='x+', y_m=(60e3, 150e3), span_m=(0., 150e3), window=(0., 1.), target='opp')
        b_still = contact_outer.Beyond(rec1, s1_still, [s0_still], turns=(0., 0., 0.))
        b_drift = contact_outer.Beyond(rec1, s1_drift, [s0_drift], turns=(0., 0., 0.))
        self.assertAlmostEqual(b_still(patch), 0., places=12)
        self.assertAlmostEqual(b_drift(patch), 0., places=12)
        self.assertGreater(b_drift.error_j['opp'], b_still.error_j['opp'])

    def test_multi_interval_refusals_history_turns_drift_and_out_and_back_crossing(self):
        st = self.rock()
        with self.assertRaisesRegex(Refused, 'stage history length'):
            contact_outer.Beyond(dict(trench(), age=2), st, prior_stages=[st], turns=(0., 0., 0., 0.))
        with self.assertRaisesRegex(Refused, 'turns history required'):
            contact_outer.Beyond(dict(trench(), age=1), st, prior_stages=[st])
        with self.assertRaisesRegex(Refused, 'turns history length'):
            contact_outer.Beyond(dict(trench(), age=1), st, prior_stages=[st], turns=(0., 0.))
        s0, s1 = self._rock_with_drift(self.POWER, [0., 3000., 0.]), self._rock_with_drift(self.POWER, [0., 3000., 0.])
        b = contact_outer.Beyond(dict(trench(), age=1), s1, [s0], turns=(0., 0., 0.))
        self.assertEqual(b.total_moves, b.prior_moves+b.moves)
        # age >= 1 refuses only when away <= 0 (cumulative drift reaches or crosses the wall).
        with self.assertRaisesRegex(Refused, 'too near the trench'):
            b(dict(wall='x+', y_m=(b.total_moves*.5, 150e3), span_m=(0., 150e3), window=(0., 1.), target='t'))
        # Out-and-back turn (0 -> 0.02 -> 0 rad) crosses y_m=[60e3, 150e3] at x=6191e3 (6191e3*tan(0.02) ~ 123.8 km).
        s_still = self._rock_with_drift(self.POWER, np.zeros(3))
        b_cross = contact_outer.Beyond(dict(trench(), age=1), s_still, [s_still], turns=(0., 0.02, 0.))
        with self.assertRaisesRegex(Refused, 'crossed by the trench history'):
            b_cross(dict(wall='x+', y_m=(60e3, 150e3), span_m=(0., 150e3), window=(0., 1.), target='t'))

    def test_older_heat_normal_drift_factor_and_interval5_60km_patch(self):
        # 3-interval y+ normal-drift: stage 0 heats uniformly, stage 1 drifts 200 m / 250 m through y+, stage 2 booked.
        p0 = np.full((2, 2, 2), 1e-7)
        p_zero = np.zeros((2, 2, 2))
        for dy in (200., 250.):
            drifts = [np.zeros(3), np.array([0., dy, 0.]), np.zeros(3)]
            sts = [self._rock_with_drift(p, dr) for p, dr in zip((p0, p_zero, p_zero), drifts, strict=True)]
            beyond = contact_outer.Beyond(dict(trench(), age=2), sts[2], sts[:2], turns=(0., 0., 0., 0.))
            found = beyond(dict(wall='y+', x_m=(5891e3, 6041e3), z_m=(0., 150e3), window=(0., 1.), target='n'))
            exact = self._exact_multi('y+', ((5891e3, 6041e3), None, (0., 150e3)), [p0, p_zero, p_zero], drifts)
            with self.subTest(dy=dy):
                self.assertGreater(exact, 0.)
                self.assertLessEqual(abs(found-exact), beyond.error_j['n'])
        # Interval 5 (age=5): 60 km patch is inside 100*sqrt(DIFFUSED*6), must be accepted and bounded by _off.
        st_still = self._rock_with_drift(p_zero, np.zeros(3))
        b5 = contact_outer.Beyond(dict(trench(), age=5), st_still, [st_still]*5, turns=(0.,)*7)
        q5 = b5(dict(wall='x+', y_m=(60e3, 150e3), span_m=(0., 150e3), window=(0., 1.), target='i5'))
        self.assertEqual(q5, 0.)
        self.assertGreater(b5.error_j['i5'], 0.)

if __name__ == '__main__':
    unittest.main()
