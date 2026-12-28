"""Heat made in the collar that leaves through its walls, against cases that are solved another way."""
import math
import unittest
from unittest.mock import patch

import numpy as np
from scipy.integrate import quad
from scipy.linalg import solve_banded
from scipy.special import erfc, erfcx, ndtr

from atlas_tectonics._private.integration.heat import contact_outer
from atlas_tectonics._private.integration.heat.contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY
from atlas_tectonics._private.integration.heat.contact_interior import Interior
from .test_contact_interior import source

D, S, C = float(DIFFUSED), float(DURATION), float(HEAT_CAPACITY)
LOW, HIGH, NEAR, FAR = (5891e3, 6041e3), (6041e3, 6191e3), (-150e3, 0.), (0., 150e3)
POWER = 3e-7
KELVIN = POWER*S/C
PART = np.linspace(-1, 1, 5)
CENTRE = np.array([6041e3, 0., 0.])


def rock(speed, power=POWER):
    """``speed(x, y, z)``, m an interval, for places in half widths of 150 km from the middle."""
    self = Interior(source())
    self.step, self.power = np.full(3, 150e3), np.broadcast_to(np.asarray(power, float), (2, 2, 2))
    v = np.stack(np.broadcast_arrays(*speed(*np.meshgrid(PART, PART, PART, indexing='ij')), np.zeros((5, 5, 5)))[:3], -1)
    self.nodes = np.lib.stride_tricks.sliding_window_view(v/S, (3, 3, 3), axis=(0, 1, 2))[::2, ::2, ::2]
    self.middle = tuple(CENTRE)
    return self


def even(*v):
    return lambda *_: v


def patches():
    for wall in ('y-', 'y+'):
        for x in (LOW, HIGH):
            for z in (NEAR, FAR):
                yield dict(wall=wall, x_m=x, z_m=z)
    for y in ((-150e3, -60e3), (60e3, 150e3)):
        for z in (NEAR, FAR):
            yield dict(wall='x+', y_m=y, span_m=z)
        for wall in ('z-', 'z+'):
            for x in (LOW, HIGH):
                yield dict(wall=wall, y_m=y, span_m=x)


def spans(patch):
    axis = 'xyz'.index(patch['wall'][0])
    return axis, (patch.get('x_m') or (patch['span_m'] if axis == 2 else None), patch.get('y_m'),
                  patch.get('z_m') or (patch['span_m'] if axis == 0 else None))


def boxes(patch, drift, power):
    """J outwards if all rock moves alike: where the rock at each place has been is a drift and a normal spread. The
    base is a mirror for all rock, which it isn't beside the block."""
    axis, ends = spans(patch)
    side = 1 if patch['wall'][1] == '+' else -1
    bell = lambda v: math.exp(-v*v/2)/math.sqrt(2*math.pi)
    rest = lambda v: v*ndtr(v)+bell(v)
    total, (roots, weights) = 0., np.polynomial.legendre.leggauss(30)
    for root, weight in zip((roots+1)/2, weights/2, strict=True):
        age, spread = root*root, root*math.sqrt(2*D)
        for box in np.ndindex(3, 2, 2):
            part = 1.
            for a, half in enumerate(box):
                low = CENTRE[a]+(half-(2 if a == 0 else 1))*150e3+drift[a]*age
                wide = 150e3
                if a == 0 and half == 0:                    # the mirror of the two above it
                    low, wide = 5891e3-300e3, 300e3
                if a == axis:
                    at = CENTRE[a]+side*150e3
                    part *= side*(bell((at-low-wide)/spread)-bell((at-low)/spread))/spread
                else:
                    part *= spread*np.subtract(*(np.subtract(*(rest((v-e)/spread) for v in ends[a][::-1])) for e in (low, low+wide)))
            total += weight*2*root*(1-age)*part*power
    return total*D*S


def line(inside, outside, h=5., steps=400):
    """K m2 through a wall at 0 from rock below it that warms by 1 K an interval, by finite differences."""
    n = np.arange(-3000+h/2, 3000, h)
    v, warm, k = np.where(n < 0, inside(n), outside), (n < 0)*1., len(n)//2
    t = np.linspace(0, 1, steps+1)**2
    e, out = np.zeros(len(n)), 0.
    for a, b in zip(t[:-1], t[1:], strict=True):
        dt = b-a
        lower, upper = -D/h**2-v/(2*h), -D/h**2+v/(2*h)
        for part in (1., .5):                               # Euler, then the middle of it: second order by both
            m = np.zeros((3, len(n)))
            m[0, 1:], m[1], m[2, :-1] = part*dt*upper[:-1], 1+part*dt*2*D/h**2, part*dt*lower[1:]
            m[1, 0] += part*dt*lower[0]
            m[1, -1] += part*dt*upper[-1]
            done = solve_banded((1, 1), m, e+part*dt*warm)
        middle, e = done, 2*done-e
        out += dt*D*(middle[k-1]-middle[k])/h
    return out


class Warmed(unittest.TestCase):
    def find(self, inside, plates, patch):
        beyond = contact_outer.Beyond(self.record, inside, plates=lambda right, x, y, z: plates, entry_k=0.)
        return beyond.warmed(patch)

    @classmethod
    def setUpClass(cls):
        from .test_contact_outer import trench
        cls.record = trench()

    def test_all_rock_that_moves_alike(self):
        """Every wall and edge, against the exact heat. The block under the collar is a case of its own."""
        with patch.object(contact_outer, '_CORNER', (0., 0.)):
            for drift in ((0., 0., 0.), (0., -47., 20.), (0., 18., -30.)):
                for case in patches():
                    heat, error = self.find(rock(even(*drift)), drift, case)
                    true = boxes(case, drift, POWER)
                    with self.subTest(drift=drift, **case):
                        self.assertLessEqual(abs(heat-true), error)
                        self.assertLess(abs(heat-true), 6e-5*true)
                        self.assertLess(error, 1e-3*true)

    def test_a_seam_between_two_powers(self):
        """Each half is the full slab less what the seam moves, and both together are the slab."""
        power = np.full((2, 2, 2), POWER)
        power[:, :, 1] = 0.
        inside = rock(even(0., 0., 0.), power)
        warm, cold = (self.find(inside, (0., 0., 0.), dict(wall='y+', x_m=HIGH, z_m=z))[0] for z in (NEAR, FAR))
        edge = KELVIN*C*D/(4*math.pi)*150e3
        self.assertAlmostEqual(cold/edge, 1, 9)
        slab = KELVIN*C*150e3*2/3*math.sqrt(D/math.pi)*150e3
        self.assertAlmostEqual((slab-warm)/edge, 3, 6)                     # that seam, X+ and z = -150 km

    def test_rock_and_plate_that_cross_at_different_speeds(self):
        for speed, plate in ((3., -3.), (0., 6.), (-44., -50.)):
            heat, error = self.find(rock(even(0., speed, 0.)), (0., plate, 0.), dict(wall='y+', x_m=HIGH, z_m=FAR))
            same, _ = self.find(rock(even(0., speed, 0.)), (0., speed, 0.), dict(wall='y+', x_m=HIGH, z_m=FAR))
            scale = C*KELVIN*150e3**2
            true = (line(lambda n: speed, plate)-line(lambda n: speed, speed))*scale
            with self.subTest(speed=speed, plate=plate):
                self.assertGreater(abs(true), 2e-3*heat)
                self.assertAlmostEqual((heat-same)/true, 1, delta=.02)
                self.assertGreater(error, abs(heat-same-true))

    def test_rock_that_spreads_beneath_the_wall(self):
        """The wall itself doesn't move, but deeper rock does: no slope along the wall shows that."""
        still = line(lambda n: 0*n, 0.)
        for spread in (100., -100.):
            inside = rock(lambda x, y, z: (0*x, np.maximum(y, 0)*(1-y)*spread, 0*x))
            true = line(lambda n: spread*-n/150e3*(1+n/150e3), 0.)-still
            _, error = self.find(inside, (0., 0., 0.), dict(wall='y+', x_m=HIGH, z_m=FAR))
            _, less = self.find(rock(even(0., 0., 0.)), (0., 0., 0.), dict(wall='y+', x_m=HIGH, z_m=FAR))
            self.assertGreater(abs(true)/still, 2e-5)
            self.assertGreater((error-less)/(C*KELVIN*150e3**2), abs(true))

    def test_the_edge_of_the_block(self):
        """Rock outside goes on below the base, so more leaves there. Finite differences round that edge, twice as fine."""
        def edge(u, h, size=6., above=0):
            n = round(size/h)
            x, steps = (np.arange(2*n)-n+.5)*h, math.ceil(1/(.2*h*h))
            e, one, total = np.zeros((2*n, 2*n)), np.zeros(2*n), 0.
            there = (x[:, None] > 0) | (x > 0)
            warm = (x[:, None] > 0) & (x < 0)
            up, on = there[1:] & there[:-1], there[:, 1:] & there[:, :-1]
            for _ in range(steps):
                gx, gn = np.diff(e, axis=0)/h*up, np.diff(e, axis=1)/h*on
                gx, gn = np.pad(gx, ((1, 1), (0, 0))), np.pad(gn, ((0, 0), (1, 1)))
                g = np.pad(np.diff(one)/h, 1)
                total += (g[n]-gn[n+above:, n]).sum()*h/steps
                e += (np.diff(gx, axis=0)/h+np.diff(gn, axis=1)/h-u*(gn[:, 1:]+gn[:, :-1])/2+warm)*there/steps
                one += (np.diff(g)/h-u*(g[1:]+g[:-1])/2+(x < 0))/steps
            return total
        for speed in (0., 40., -40.):
            coarse, fine = (edge(speed/math.sqrt(D), h) for h in (.2, .1))
            true = (fine+(fine-coarse)/(2**(4/3)-1))*D*150e3*KELVIN*C
            for wall, sign in (('y+', 1), ('y-', -1)):
                case = dict(wall=wall, x_m=LOW, z_m=FAR)
                found, error = self.find(rock(even(0., sign*speed, 0.)), (0., sign*speed, 0.), case)
                with patch.object(contact_outer, '_CORNER', (0., 0.)):
                    none, _ = self.find(rock(even(0., sign*speed, 0.)), (0., sign*speed, 0.), case)
                self.assertAlmostEqual((found-none)/true, 1, delta=.02)
                self.assertGreater(error, abs(found-none-true))
        # A cut 112 m above that edge: this part of it goes through the upper piece, and none of that is booked there.
        true, inside, cut = edge(0., .2, above=2)*D*150e3*KELVIN*C, rock(even(0., 0., 0.)), LOW[0]+.4*math.sqrt(D)
        for x in (LOW[0], cut), (cut, LOW[1]):
            _, error = self.find(inside, (0., 0., 0.), dict(wall='y+', x_m=x, z_m=FAR))
            self.assertGreater(error, true)

    def test_a_cut_beside_other_rock(self):
        """Only the rock past z = 0 warms, and the cut is 100 m away from there. That heat isn't booked, or in the wrong piece."""
        power, near = np.zeros((2, 2, 2)), 100.
        power[:, :, 0] = POWER
        true = C*KELVIN*150e3*quad(lambda s: (1-s)*D/(2*math.sqrt(math.pi))*(math.exp(-near**2/(4*D*s))/math.sqrt(math.pi)
                                   - near/(2*math.sqrt(D*s))*erfc(near/(2*math.sqrt(D*s)))), 0, 1)[0]
        for z in (0., near), (near, FAR[1]):
            heat, error = self.find(rock(even(0., 0., 0.), power), (0., 0., 0.), dict(wall='y+', x_m=HIGH, z_m=z))
            missed = true-heat if z[0] else heat-(C*KELVIN*150e3*D/(4*math.pi)-true)
            self.assertGreater(missed, 0)
            self.assertGreater(error, missed)
        # Even 10 cm: no edge is booked, and all of it is charged.
        heat, error = self.find(rock(even(0., 0., 0.), power), (0., 0., 0.), dict(wall='y+', x_m=HIGH, z_m=(.1, FAR[1])))
        self.assertEqual(heat, 0.)
        self.assertGreater(error, C*KELVIN*150e3*D/(4*math.pi))

    def test_rock_that_turns_round_along_the_edge(self):
        """The largest speed counts, as one that leaves the collar if any does."""
        def pace(*v):
            asked[:] = np.array(v)*math.sqrt(D)
            return 0.
        for low, high, want in (-100, 80, 50), (-80, 100, 50), (-80, 80, 40), (-100, -80, -50), (80, 100, 50):
            asked, turns = [], rock(lambda x, y, z, low=low, high=high: (0*x, low+(high-low)*np.clip(z, 0, 1), 0*x))
            with patch.object(contact_outer, '_beside', pace):
                contact_outer.Beyond(self.record, turns, plates=lambda *_: (0., 0., 0.), entry_k=0.).warmed(dict(wall='y+', x_m=LOW, z_m=FAR))
            with self.subTest(low=low, high=high):
                self.assertAlmostEqual(asked[0], want, 9)

    def test_other_speeds_beside_the_block(self):
        """What the block's edge does, with rock and plate that cross at different speeds or slide along the wall, by finite
        differences less the same with a mirror at the base. In sqrt(D) an interval."""
        def edge(inner, outer, up, h=.2, size=6.):
            n = round(size/h)
            x, steps = (np.arange(2*n)-n+.5)*h, math.ceil(1/(.2*h*h))
            above, inside = x[:, None] > 0, x < 0
            across, total = np.where(inside, inner, outer), []
            for there in (above | ~inside, above | (x > 9)):
                e, sent = np.zeros((2*n, 2*n)), 0.
                a, b = there[1:] & there[:-1], there[:, 1:] & there[:, :-1]
                for _ in range(steps):
                    gx, gn = np.pad(np.diff(e, axis=0)/h*a, ((1, 1), (0, 0))), np.pad(np.diff(e, axis=1)/h*b, ((0, 0), (1, 1)))
                    sent -= gn[n:, n].sum()*h/steps
                    e += (np.diff(gx, axis=0)/h+np.diff(gn, axis=1)/h-across*(gn[:, 1:]+gn[:, :-1])/2
                          - up*(gx[1:]+gx[:-1])/2+(above & inside))*there/steps
                total.append(sent)
            return total[0]-total[1]
        booked, still = contact_outer._CORNER, edge(0., 0., 0.)
        for inner, outer, up in (.3, -.3, 0.), (0., 0., .3), (0., 0., -.3), (.5, .1, .2), (.4, .4, 0.), (-.4, -.4, 0.):
            pace, jump = (inner+outer)/2, abs(inner-outer)
            moved = edge(inner, outer, up)-still-booked[1]*pace
            with self.subTest(inner=inner, outer=outer, up=up):
                self.assertLess(abs(moved), contact_outer._beside(pace, jump, jump/2, abs(up), 0.))
        # By hand, for little speeds, each by itself.
        first = lambda *v: contact_outer._beside(*(1e-6*np.array(v)))/1e-6
        for v, slope in ((0, 0, 1, 0, 0), .7068), ((0, 0, 0, 1, 0), 0.5357), ((0, 1, 0, 0, 0), .1200), ((0, 0, 0, 0, 1), .6018), (
                (1, 0, 0, 0, 0), .00025):
            self.assertAlmostEqual(first(*v), slope, 3)
        self.assertAlmostEqual(contact_outer._beside(1., 0., 0., 0., 0.), 1.42713, 4)
        self.assertAlmostEqual(contact_outer._beside(.3, .05, .1, .2, 0.), 1.5755, 3)  # all but the plate's together
        # What it's asked for: 40 m an interval at the middle of the edge, for which 80 is the hull.
        asked, inside = [], rock(lambda x, y, z: (0*x, 40*(1-4*(z-.5)**2)*(z > 0), 0*x))
        def keep(*v):
            asked[:] = np.array(v)*math.sqrt(D)
            return 1e3
        case, charged = dict(wall='y+', x_m=LOW, z_m=FAR), []
        for beside in keep, lambda *_: 0.:
            with patch.object(contact_outer, '_beside', beside):
                charged.append(contact_outer.Beyond(self.record, inside, plates=lambda *_: (0., 0., 0.), entry_k=0.).warmed(case)[1])
        deep = 160/150e3*2000
        np.testing.assert_allclose(asked, (40, 80, 40+deep, 0, 0), atol=1e-9)
        self.assertAlmostEqual((charged[0]-charged[1])/(C*KELVIN*150e3*D*1e3), 1, 9)

    def test_a_wall_cut_in_two_is_still_the_same_wall(self):
        inside = rock(lambda x, y, z: (0*x, 30*(1+x)*y, 9*z))
        whole, left, right = (self.find(inside, (0., 20., 0.), dict(wall='y+', x_m=x, z_m=FAR))
                              for x in (HIGH, (HIGH[0], 6.1e6), (6.1e6, HIGH[1])))
        self.assertAlmostEqual((left[0]+right[0])/whole[0], 1, 12)
        self.assertLess(left[1]+right[1], 1.2*whole[1])

    def test_faster_rock_beside_an_edge_costs_more(self):
        case = dict(wall='y+', x_m=HIGH, z_m=FAR)
        none = self.find(rock(even(0., 0., 0.)), (0., 0., 0.), case)
        slips = self.find(rock(even(0., 0., 0.)), (0., 0., 5.), case)
        # Half of 5 m past an edge of 150 km, and the most of either side by itself moves the heat there by this. What the
        # motion does to the chances costs three times more.
        self.assertGreater(slips[1]-none[1], 4*C*KELVIN*150e3*2.5*math.sqrt(D/4/math.pi)*2/15)

    def test_the_ends_of_a_run_like_the_saved_one_are_within_the_limit(self):
        turn, left = -2.99e-6, -2.99e-6+68.039/6191e3
        def speed(x, y, z):
            mean = np.where(y < 0, left, turn)*(CENTRE[0]+150e3*x)
            wave = np.array([0, 1, -1.4, 1, 0])[np.rint((z+1)*2).astype(int)]
            return -40*(1-x)*(1-z*z)*(1-y*y), 14*(1-abs(y))+mean*abs(y)+4*wave*abs(y), 0*x
        beyond = contact_outer.Beyond(self.record, rock(speed), plates=contact_outer.rigid(self.record, 68.039, turn), entry_k=0.)
        for case in patches():
            if case['wall'][0] == 'y':
                heat, error = beyond.warmed(case)
                with self.subTest(**case):
                    self.assertLess(error, 1e-3*(heat-error))

    def test_plates_turn_about_the_axis(self):
        speed = contact_outer.rigid(self.record, 60., -3e-6)
        ring = 6191e3                                                       # of this record
        np.testing.assert_allclose(speed(1, 6e6, 2e3, 0.), (6e-3, -18., 0.), rtol=1e-12)
        np.testing.assert_allclose(speed(0, 6e6, 2e3, 0.), np.array((-2e3, 6e6, 0.))*(60/ring-3e-6), rtol=1e-12)

    def test_where_two_edges_meet(self):
        """Warm on one side of both. At rest they send unit^3 2/15 more than each by itself, by a product of three."""
        unit, one = math.sqrt(D/math.pi), np.array([[1., 0.], [0., 0.]])
        still = contact_outer._meet(one, [0., 0., 0.])
        self.assertAlmostEqual(still/(3*(2*unit)**3*2/5), 1, 6)
        self.assertGreater(still, 2/15*unit**3)
        power = np.zeros((2, 2, 2))
        power[1, 1, 1] = POWER
        case = dict(wall='x+', y_m=FAR, span_m=FAR)
        heat, error = self.find(rock(even(0., 0., 0.), power), (0., 0., 0.), case)
        side = 150e3
        true = KELVIN*C*(2/3*unit*side**2-4*side*D/(4*math.pi)+4*2/15*unit**3)
        self.assertLess(abs(true-heat), 1e-4*error+4*KELVIN*C*2/15*unit**3)
        self.assertGreater(error, 4*KELVIN*C*still/2)       # no block, so half of what gets there
        self.assertGreater(contact_outer._meet(one, [50., 0., 0.]), 1.05*still)
        for same in np.ones((2, 2)), np.array([[1., 0.], [1., 0.]]), np.array([[1., 1.], [0., 0.]]):
            self.assertEqual(contact_outer._meet(same, [9., 9., 9.]), 0.)

    @patch.object(contact_outer, '_strays', lambda *_: 0.)
    def test_the_other_plate_beside_the_trench(self):
        """Only one side of y = 0 warms, and outside the left plate comes towards it. By finite differences in y and depth."""
        def right_half(speed, ours, h=.2):
            c = (np.arange(64)-31.5)*h
            v = np.where((c[:, None] > 0) & (c < 0), speed/math.sqrt(D), 0.)
            warm, e, sent, steps = (c[:, None] < 0) & ((c > 0) == ours), np.zeros((64, 64)), 0., math.ceil(5/h**2)
            for _ in range(steps):
                p = np.pad(e, 1, mode='edge')
                sent -= (e[32]-e[31])[32:].sum()/steps
                e = e+((p[2:, 1:-1]+p[:-2, 1:-1]+p[1:-1, 2:]+p[1:-1, :-2]-4*e)/h**2-v*(p[1:-1, 2:]-p[1:-1, :-2])/(2*h)+warm)/steps
            return sent*D*C*KELVIN*150e3
        for speed in 68., 600., 1200.:
            for ours in True, False:
                power = np.zeros((2, 2, 2))
                power[:, int(ours)] = POWER
                found = [contact_outer.Beyond(self.record, rock(even(0., 0., 0.), power), plates=plates, entry_k=0.).warmed(
                    dict(wall='x+', y_m=FAR, span_m=FAR)) for plates in (lambda *_: (0., 0., 0.),
                                                                         lambda right, *_: (0., 0. if right else speed, 0.))]
                moved = right_half(speed, ours)-right_half(0., ours)
                with self.subTest(speed=speed, ours=ours):
                    self.assertLess(abs(moved-(found[1][0]-found[0][0])), found[1][1]/3)

    def test_rock_that_enters_at_the_base(self):
        """It rises beside the wall at 2 m an interval, 3 K off. By finite differences in the depth and across the wall."""
        rise, off, h, steps = 2., 3., 20., 4000
        n = np.arange(-1500+h/2, 1500, h)
        e, sent = np.zeros((len(n)//2, len(n))), 0.
        for _ in range(steps):
            across, up = np.diff(e, axis=1)/h, np.diff(e, axis=0)/h
            sent -= D*across[:, len(n)//2-1].sum()*h/steps
            e += D/steps*(np.diff(np.pad(across, ((0, 0), (1, 1))), axis=1)+np.diff(np.pad(up, ((1, 1), (0, 0))), axis=0))/h
            e[0] += (n < 0)*rise*off/h/steps
        inside = rock(lambda x, y, z: (rise*(1-x)/2, 0*x, 0*x))
        still = lambda right, x, y, z: (0., 0., 0.)
        case = dict(wall='y+', x_m=LOW, z_m=FAR)
        errors = [contact_outer.Beyond(self.record, inside, plates=still, entry_k=k).warmed(case)[1] for k in (0., off)]
        self.assertGreater(errors[1]-errors[0], C*150e3*sent)
        self.assertLess(errors[1]-errors[0], 3*C*150e3*sent)
        away = [contact_outer.Beyond(self.record, inside, plates=still, entry_k=k).warmed(dict(case, x_m=HIGH))[1]
                for k in (0., off)]
        self.assertEqual(*away)

    @patch.object(contact_outer, '_strays', lambda *_: 0.)
    def test_rock_that_enters_past_an_end_of_the_patch(self):
        """It rises beside the wall, but only at z < 0. Some of its heat spreads past z = 0, and leaves there. Exact for heat
        that spreads alone, with a mirror at the base."""
        rise, off = 40., 3.
        still = lambda *_: (0., 0., 0.)
        inside = rock(lambda x, y, z: (rise*np.maximum(-z, 0)*(1-x)/2, 0*x, 0*x), 0.)
        def through(near):
            return C*off*rise/150e3*quad(lambda s: (1-s)*math.sqrt(D/(4*math.pi*s))*quad(
                lambda z: z/2*erfc((z+near)/(2*math.sqrt(D*s))), 0, 4000)[0], 0, 1)[0]
        self.assertAlmostEqual(through(0.)/(C*off*rise/150e3*D**1.5/(15*math.sqrt(math.pi))), 1, 6)
        for z, near in (FAR, 0.), ((100., 150e3), 100.):
            _, error = contact_outer.Beyond(self.record, inside, plates=still, entry_k=off).warmed(
                dict(wall='y+', x_m=LOW, z_m=z))
            with self.subTest(near=near):
                self.assertGreater(error, through(near))
                self.assertLess(error, 16*through(0.))
        for x in (LOW[0]+100., LOW[1]), HIGH:                               # the same for a cut above the base
            _, error = contact_outer.Beyond(self.record, inside, plates=still, entry_k=off).warmed(dict(wall='y+', x_m=x, z_m=FAR))
            (self.assertGreater if x[0] < HIGH[0] else self.assertLess)(error, 1e-3*through(0.))

    def test_rock_that_leaves_the_block_past_an_end_of_the_wall(self):
        """The plate comes out of the block at z = 150 km, 3 K off. That rock can get round the corner to y = 150 km: no more
        than 2/3 of what spreads up to the base and also to that wall."""
        fast, off, inside = 5., 3., rock(even(0., 0., 0.), 0.)
        most = 2/3*C*off*fast*2*D/math.pi
        for plate, near in ((0., 0., fast), True), ((0., 0., -fast), False):
            _, error = contact_outer.Beyond(self.record, inside, plates=lambda *_: plate, entry_k=off).warmed(
                dict(wall='y+', x_m=LOW, z_m=FAR))
            self.assertGreaterEqual(error, near*most)
            self.assertLess(error, 1.1*most if near else 1e-9*most)

    def test_what_counts_again_goes_by_the_speeds_at_the_wall(self):
        """Through it, out of the block's side below it and along it. No block lies past the ends of the wall on top."""
        speed, root = (1., 2., 3.), math.sqrt(D)
        beyond = contact_outer.Beyond(self.record, rock(even(*speed)), plates=lambda *_: speed, entry_k=0.)
        for case, *moves, block in ((dict(wall='y+', x_m=LOW, z_m=FAR), 2, 1, 3, True), (dict(wall='z+', y_m=FAR, span_m=LOW), 3, 1, 2, True),
                                    (dict(wall='x+', y_m=FAR, span_m=FAR), 1, 0, 5, False)):
            with patch.object(contact_outer, '_count', wraps=contact_outer._count) as count:
                beyond.warmed(case)
            for one, v in zip(count.call_args.args, (*(v/root for v in moves), block), strict=True):
                self.assertAlmostEqual(one, v, 12)
        # The kernel's slope beside the block adds up to 1.1113 at most, times 1/sqrt(pi D s).
        chain = 2/3*erfcx(-1.1113*.3-.3)*math.prod(erfcx(-v)*math.exp(v*v) for v in (.1, .2))
        self.assertGreater(contact_outer._count(.1, .2, .3), chain)
        self.assertLess(contact_outer._count(.1, .2, .3), 1.05*chain)

    def test_paths_that_get_far_away_count_too(self):
        """Fast rock takes heat out of the 2 km that the speeds beside the wall hold for."""
        slow, fast = (contact_outer._strays([v, 0., 0.], (150e3, 150e3)) for v in (0., 900.))
        self.assertLess(slow, 2e-6*150e3**2*2/3*math.sqrt(D/math.pi))
        self.assertGreater(fast, 150e3**2*50.)
        case = dict(wall='y+', x_m=LOW, z_m=FAR)
        for across in 0., 40.:
            inside, errors = rock(lambda x, y, z, across=across: (4*(1-x)/2, across+0*x, 0*x)), []
            for stray in 0., 1e12:
                with patch.object(contact_outer, '_strays', lambda *_, stray=stray: stray):
                    errors.append(contact_outer.Beyond(self.record, inside, plates=lambda *_, across=across: (0., across, 0.),
                                                       entry_k=5.).warmed(case)[1])
            # Heat that is carried through the wall and conducted back counts more than once, also beside the block and round an end.
            grows = contact_outer._count(across/math.sqrt(D), 4/math.sqrt(D), 0.)
            self.assertAlmostEqual((errors[1]-errors[0])/(C*1e12*(KELVIN+3*max(4, across)*5/16e3)*grows), 1, 9)

    def test_the_booking_says_that_it_is_certain(self):
        inside, still = rock(even(0., 0., 0.)), lambda right, x, y, z: (0., 0., 0.)
        case = dict(wall='y+', x_m=HIGH, z_m=FAR, window=(0., 1.), target='end')
        beyond = contact_outer.Beyond(self.record, inside, plates=still)
        heat = beyond(case)
        self.assertFalse(beyond.guessed)
        beyond(dict(case, x_m=LOW, target='base'))
        self.assertIsNone(beyond.error_j['base'])               # nobody said how warm the rock below is
        beyond(dict(case, target='base'))
        self.assertIsNone(beyond.error_j['base'])               # and the rest of the face doesn't change that
        self.assertEqual(beyond.warmed(dict(case, x_m=LOW))[1], None)
        self.assertEqual(beyond.warmed(dict(case, x_m=(LOW[0]+100., LOW[1])))[1], None)
        self.assertFalse(beyond.guessed)
        known = contact_outer.Beyond(self.record, inside, plates=still, entry_k=0.)
        known(dict(case, x_m=LOW, target='base'))
        self.assertFalse(known.guessed)
        self.assertEqual(heat, beyond.warmed(case)[0])
        self.assertAlmostEqual(beyond.error_j['end']/beyond.warmed(case)[1], 1, 12)
        plain = contact_outer.Beyond(self.record, inside)
        plain(case)
        self.assertEqual(plain.guessed, {'end'})
        none = contact_outer.Beyond(self.record, rock(even(0., 0., 0.), 0.), plates=still)
        self.assertEqual(none.warmed(case), (0., 0.))


if __name__ == '__main__':
    unittest.main()
