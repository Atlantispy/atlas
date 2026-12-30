from fractions import Fraction as Q
import math
import unittest

import numpy as np
from scipy.special import erf, erfc

from atlas_tectonics._private.integration.heat import contact_field, contact_layer, contact_outer
from atlas_tectonics._private.integration.heat.contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused
from atlas_tectonics.integration.heat.mimetic_heat import _enc

D, C, S = float(DIFFUSED), float(HEAT_CAPACITY), float(DURATION)
BASE, TOP, SIDE = 5891e3, 6191e3, 150e3
SPEED, TURN, RISE = Q('68.039'), -2.99e-6, 14.549       # m and rad an interval; the inner contact moves the other way


def trench(left=0, right=100, opening=(5891000, 6191000, 300000)):
    record = contact_layer.birth_moving('trench', 0, 100, low=0, high=100, inner_m=3480000, outer_m=6371000, opening=opening)
    return dict(record, T_L=_enc(Q(left)), T_R=_enc(Q(right)))


def carried(since, rise=RISE):
    """A contact by itself that the rock inside carries along."""
    def inner(x, y, z, f, only=None):
        t = since+f
        y = np.broadcast_arrays(x, y, z)[1]
        up = (y-rise*t)/math.sqrt(4*D*t)
        slope = np.zeros((*y.shape, 3))
        slope[..., 1] = 100*np.exp(-up**2)/math.sqrt(4*math.pi*D*t)
        return 50*(1+erf(up)), slope
    return inner


def flat(kelvin, slope=(0, 0, 0)):
    """The same temperature everywhere inside, but for a slope in K/m from the collar's middle."""
    def inner(x, y, z, f, only=None):
        x, y, z = np.broadcast_arrays(x, y, z)
        return kelvin(f)+slope[0]*(x-6041e3)+slope[1]*y+slope[2]*z, np.broadcast_to(np.array(slope, float), (*x.shape, 3))
    return inner


def moving(*speed):
    return lambda x, y, z, f: np.broadcast_to(np.array(speed)/S, (*np.broadcast(x, y, z).shape, 3))


class Memory:
    def resize(self, count):
        self.count = count


def patch(kind, **where):
    return dict(dict(kind=kind, window=(0, 1), key=kind), **where)


def solve(since, prior, inner, rock, *, record=None, top=SPEED, turn=TURN, tilt=0., patches=(), watch=None, cancel=None):
    return contact_field.solve(record or trench(), prior=prior, since=since, top_m=top, turned=lambda f: tilt+turn*(since+f),
                               inner=inner, rock=rock, patches=patches, watch=watch, lease=Memory(), cancel=cancel)


class Exact(unittest.TestCase):
    """No trench, still rock, and an inside that warms evenly: near a corner the answer is a product of two others."""

    @classmethod
    def setUpClass(cls):
        cls.seen = []
        faces = [patch('wall', wall=wall, y_m=(-6.9e4, 6.9e4), span_m=span, key=(wall, span)) for wall, span in (
            ('x+', (-3e4, 3e4)), ('z-', (6.02e6, 6.06e6)), ('z+', (6.02e6, 6.06e6)))]
        faces.append(patch('wall', wall='z+', y_m=(-1e4, 5e3), span_m=(6.02e6, 6.06e6), window=(.25, .75), key='part'))

        def watch(step):
            if step.start < .5 <= step.end:
                cls.half = [np.array(v) for v in cls.look(step, .5)]
            cls.last, cls.seen = step, cls.seen+[(step.start, step.end)]
        cls.found = solve(0, None, flat(lambda f: 50+100*f), moving(0, 0, 0), record=trench(50, 50), top=0, turn=0, patches=faces, watch=watch)

    x = TOP+np.array([-9000., -500., -500., 700., 5000., 300., 5000., 1000.])
    z = SIDE+np.array([-300., -500., 700., -500., -100., 300., 900., -90000.])

    @classmethod
    def look(cls, step, f):
        return step.at(cls.x, np.full(8, 1234.), cls.z, f)

    def exact(self, f):
        """The whole change from the start, by the time since each bit of heat came in, and its slope along x."""
        q, w = np.polynomial.legendre.leggauss(80)
        root = (1+q)/2*math.sqrt(f)
        spread, w = np.sqrt(4*D)*root, w*math.sqrt(f)*root*100
        a, b = self.x-TOP, self.z-SIDE
        half = lambda v: erfc(v[:, None]/spread)/2
        inside = (a < 0) & (b < 0)
        slope = -np.exp(-(a[:, None]/spread)**2)/(spread*math.sqrt(math.pi))
        return (half(a)*half(b))@w-100*f*inside, (slope*half(b))@w

    def test_the_known_answer_round_a_corner(self):
        for f, (value, slope) in ((.5, self.half), (1., self.look(self.last, 1.))):
            true, along = self.exact(f)
            self.assertLess(np.abs(value-true).max(), .02)
            self.assertLess(np.abs(slope[:, 0]-along).max(), 5e-4)            # of 0.1 K/m at the wall
            self.assertLess(np.abs(slope[:, 1]).max(), 1e-9)

    def test_corners_share_heat_by_their_angles(self):
        at = lambda x, z: self.last.at(x, 0., z, 1.)[0]
        self.assertAlmostEqual(at(TOP, SIDE), 25, 4)                        # a quarter of the rock there is inside
        self.assertAlmostEqual(at(TOP, -SIDE), 25, 4)
        self.assertAlmostEqual(at(BASE, SIDE), 100/3, 4)                    # one third where the block is missing
        self.assertAlmostEqual(at(BASE, -SIDE), 100/3, 4)
        self.assertAlmostEqual(at(TOP, 0), 50, 4)                           # the walls count as outside
        self.assertAlmostEqual(at(BASE, 0), 0, 4)                           # and the base as inside

    def test_the_slope_on_a_wall_is_the_one_outside(self):
        for z in (SIDE, -SIDE):
            on, out = (self.last.at(6.04e6, 0., z*k, 1.)[1][2]*np.sign(z) for k in (1, 1+1e-10))
            self.assertAlmostEqual(on, out, 6, z)
            self.assertLess(abs(on+100/math.sqrt(math.pi*D)), 5e-4, z)

    def test_what_passes_each_wall(self):
        known = 100*math.sqrt(D/math.pi)*2/3*C                              # J a m2, half as much as with a held wall
        for (wall, (low, high)), heat in list(self.found.patches.items())[:3]:
            self.assertLess(abs(heat/(known*1.38e5*(high-low))-1), 1e-3, wall)
        part = 100*math.sqrt(D/math.pi)*2/3*(.75**1.5-.25**1.5)*C*1.5e4*4e4
        self.assertLess(abs(self.found.patches['part']/part-1), 1e-3)

    def test_the_steps_follow_each_other(self):
        self.assertEqual([self.seen[0][0], self.seen[-1][1]], [0, 1])
        self.assertEqual([a for a, _ in self.seen[1:]], [b for _, b in self.seen[:-1]])


class Moving(unittest.TestCase):
    """The trench moves outside and the contact inside, as in the saved run."""

    @classmethod
    def setUpClass(cls):
        cls.found, cls.steps, prior = [], [], None
        faces = [patch('wall', wall='x+', y_m=(-6.9e4, 6.9e4), span_m=(-1, 1), key='x+'),
                 patch('contact', x_m=(TOP, TOP+5.9e4), z_m=(-1, 1)), patch('sink', x_m=(TOP, TOP+5.9e4), z_m=(-1, 1))]
        faces += [patch('wall', wall=w, y_m=(-6.9e4, 6.9e4), span_m=(6041e3-1, 6041e3+1), key=w) for w in ('z-', 'z+')]
        faces += [patch(kind, x_m=(6041e3-1, 6041e3+1), z_m=(SIDE, SIDE+5.9e4), key='z '+kind) for kind in ('contact', 'sink')]
        for since in range(2):
            cls.found.append(solve(since, prior, carried(since), moving(0, RISE, 0), patches=faces, watch=cls.steps.append))
            prior = cls.found[-1].profile

    def test_far_from_a_corner_it_is_the_wall_alone(self):
        """The two-dimensional solution of the same case, found by another method at degree 10."""
        for found, known, rough in zip(self.found, KNOWN, (1e-2, 2e-3), strict=True):
            for key, heat in known.items():         # the slope across the trench takes more points than the rest
                self.assertLess(abs(found.patches[key]/heat-1), rough if 'contact' in key else 3e-4, key)


# J on 2 m of wall, by interval. The first line is beside 'x+' at z = 0, the second beside the other two at x = 6,041 km.
KNOWN = [{'x+': -1.0820631e11, 'contact': 3.0318163e11, 'sink': -9.8137018e7,
          'z-': -1.3280977e11, 'z+': -1.3280977e11, 'z contact': 2.9587699e11, 'z sink': -1.035874e9},
         {'x+': -3.2404572e11, 'contact': 5.645115e11, 'sink': -6.6192629e8,
          'z-': -3.6333396e11, 'z+': -3.6333396e11, 'z contact': 5.5102332e11, 'z sink': -3.42156e9}]


LEAN, FAST = .03, (90., 400., -150.)


def leaning(x, y, z, f, only=None):
    """Both contacts lie askew from the start. This one is carried by fast rock that also crosses the walls and the base,
    and lies in rock that is warmer along the axis."""
    x, y, z = np.broadcast_arrays(x, y, z)
    tan, slope = math.tan(LEAN), np.zeros((*x.shape, 3))
    wide = math.sqrt(4*D*(1+tan**2)*f)
    up = (y-x*tan-(FAST[1]-FAST[0]*tan)*f)/wide
    steep = 100*np.exp(-up**2)/(wide*math.sqrt(math.pi))
    slope[..., 0], slope[..., 1], slope[..., 2] = -tan*steep, steep, WARM
    return 50*(1+erf(up))+WARM*(z-FAST[2]*f), slope


WARM, TILT = 1e-4, lambda f: LEAN+TURN*f


class Leaning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record, cls.steps = trench(), []
        cls.y = TOP*math.tan(TILT(.8))+np.array([-600., 0.])
        cls.found = solve(0, None, leaning, moving(*FAST), tilt=LEAN, watch=cls.steps.append, patches=[
            patch('wall', wall='x+', y_m=cls.y.tolist(), span_m=(-1, 1), window=(.6, .9)),
            patch('contact', x_m=(TOP, TOP+500), z_m=(-1, 1), window=(.6, .9)),
            patch('contact', key='section', x_m=(TOP, TOP+500), z_m=(-1, 1), window=(.6, .9), section=lambda f: (
                ((TOP, -1.), (TOP+500, -1.), (TOP+500, 1.), (TOP, 1.)), 0., 1e20, 1.))])
        cls.step = cls.steps[-1]

    def total(self, x, y, z, f):
        """The whole temperature and its slope, by the change and what each side is alone."""
        x, y, z = np.broadcast_arrays(*(np.asarray(v, float) for v in (x, y, z)))
        value, slope = self.step.at(x, y, z, f)
        inside = (x >= BASE) & (x < TOP) & (np.abs(z) < SIDE)
        alone = lambda x, y: contact_outer.temperature(self.record, x, y, SPEED, f, TILT(f))
        d = 5.
        out = np.stack([(alone(x+d, y)-alone(x-d, y))/(2*d), (alone(x, y+d)-alone(x, y-d))/(2*d), 0*x], -1)
        kelvin, own = leaning(x, y, z, f)
        return value+np.where(inside, kelvin, alone(x, y)), slope+np.where(inside[..., None], own, out)

    def test_the_two_sides_meet_at_every_wall_and_nothing_passes_the_base(self):
        s, f = np.array([-900., -350., 150., 700.]), .8
        tan = math.tan(TILT(f))
        for axis, x, z in ((0, TOP, -4e4), (0, TOP, SIDE-300), (2, 6e6, SIDE), (2, BASE+300, SIDE), (2, 6e6, -SIDE), (2, TOP-300, -SIDE)):
            out = 1e-3*(np.array([1, 0, 0]) if axis == 0 else np.array([0, 0, math.copysign(1, z)]))
            here, there = (self.total(x+k*out[0], s+x*tan, z+k*out[2], f) for k in (1, -1))
            self.assertLess(np.abs(here[0]-there[0]).max(), .02, (x, z))
            self.assertLess(np.abs(here[1][:, axis]-there[1][:, axis]).max(), 2e-4, (x, z))
        self.assertLess(np.abs(self.total(BASE, s+BASE*tan, 3e4, f)[1][:, 0]).max(), 2e-4)
        beside = self.total(BASE-9e3, s+(BASE-9e3)*tan, SIDE, f)[1][:, 2]
        self.assertLess(np.abs(beside).max(), 2e-4)

    def test_a_patch_that_ends_beside_a_corner_passes_what_the_slope_says(self):
        q, w = np.polynomial.legendre.leggauss(40)
        wall = contact = 0.
        for self.step in self.steps:
            start, end = max(self.step.start, .6), min(self.step.end, .9)
            if end > start:
                for f, share in zip((start+end)/2+(end-start)/2*q, w*(end-start)/2, strict=True):
                    wall -= share*np.ptp(self.y)*(w@self.total(TOP, self.y.mean()+np.ptp(self.y)/2*q, 0., f)[1][:, 0])
                    x, tan = TOP+250+250*q, math.tan(TILT(f))
                    slope = self.step.at(x, x*tan, 0., f)[1]
                    contact -= share*500*(w@(slope[:, 1]-tan*slope[:, 0]))
        self.assertLess(abs(self.found.patches['wall']/(wall*D*C)-1), 1e-4)
        self.assertLess(abs(self.found.patches['contact']/(contact*D*C)-1), 1e-2)

    def test_a_section_passes_the_same_heat_as_its_rectangle(self):
        self.assertLess(abs(self.found.patches['section']/self.found.patches['contact']-1), 1e-12)

    def test_the_change_obeys_the_heat_equation_on_both_sides(self):
        """The rock keeps its heat but for what is conducted. By differences of the change itself."""
        f, d, e = .8, 20., 1e-4
        x = np.array([TOP+350, TOP+350, TOP-350, 6e6, BASE+500, TOP+900])
        z = np.array([1e4, SIDE+350, SIDE-350, -SIDE-350, SIDE+500, -SIDE+350])
        y = np.array([-450., 300., 300., 600., -300., 400.])+x*math.tan(TILT(f))
        value = lambda dx=0., dy=0., dz=0., df=0.: self.step.at(x+dx, y+dy, z+dz, f+df)[0]
        inside = (x < TOP) & (np.abs(z) < SIDE)
        turning = np.where(y > x*math.tan(TILT(f)), TURN, TURN+68.039/6371e3)
        speed = np.where(inside, np.array(FAST)[:, None], np.array([-y*turning, x*turning, 0*x]))
        bend = (sum(value(**{k: v}) for k in ('dx', 'dy', 'dz') for v in (d, -d))-6*value())/d**2
        slope = self.step.at(x, y, z, f)[1]
        grown = (value(df=e)-value(df=-e))/(2*e)
        size = np.abs(grown)+np.abs(speed.T*slope).sum(1)+D*np.abs(bend)
        self.assertGreater(size.max(), 10)                              # K an interval
        self.assertLess(np.abs(grown+(speed.T*slope).sum(1)-D*bend).max(), .1)

    def test_the_gradient_is_that_of_the_change(self):
        f, d, tan = .8, 1., math.tan(TILT(.8))
        x, z = np.array([TOP+350, TOP-350, 6e6]), np.array([SIDE+350, SIDE-350, -SIDE-350])
        y, slope = np.array([300., -300., 600.])+x*tan, []
        for axis in range(3):
            step = np.eye(3)[axis]*d
            slope.append((self.step.at(x+step[0], y+step[1], z+step[2], f)[0]-self.step.at(x-step[0], y-step[1], z-step[2], f)[0])/(2*d))
        self.assertLess(np.abs(np.array(slope).T-self.step.at(x, y, z, f)[1]).max(), 1e-6)


class Changing(unittest.TestCase):
    """A trench whose speed changed after one interval."""

    def test_wall_heat_after_speed_and_heating_drop(self):
        """On a flat heated wall tangential motion leaves the normal heat flux unchanged."""
        record = trench(50, 50)
        prior = solve(0, None, flat(lambda f: 50+100*f), moving(0, RISE, 0), record=record, turn=0).profile
        faces = [patch('wall', wall='z+', y_m=(-1e4, 1e4), span_m=(6.02e6, 6.06e6),
                       window=(0., end), key=end) for end in (1/64, 1.)]
        found = solve(1, prior, flat(lambda f: 150+50*f), moving(0, .6*RISE, 0),
                      record=record, top=3*SPEED/5, turn=0, patches=faces)
        # Continue the birth ramp, then subtract the missing half from the restart onwards.
        scale = C*math.sqrt(D/math.pi)*2/3*2e4*4e4
        for face in faces:
            end = face['key']
            expected = scale*(100*((1+end)**1.5-1)-50*end**1.5)
            self.assertLess(abs(found.patches[end]/expected-1), 1e-3, end)

    def test_the_same_trench_on_both_sides_leaves_nothing_to_put_right(self):
        record, tops, course, prior = trench(), (SPEED, Q(120)), None, None
        faces = [patch('wall', wall='x+', y_m=(-6e4, 6e4), span_m=(-1e4, 1e4), key='x+'), patch('wall', wall='z+', y_m=(-6e4, 6e4), span_m=(6.03e6, 6.05e6), key='z+')]
        for since, top in enumerate(tops):
            course = contact_outer.changed(tops[0], since, top)

            def inner(x, y, z, f, only=None, since=since, top=top, course=course):
                kelvin = lambda x, y: contact_outer.temperature(record, x, y, float(top), since+f, TURN*(since+f), course)
                x, y, z = np.broadcast_arrays(x, y, z)
                slope = [(kelvin(x+100, y)-kelvin(x-100, y))/200, (kelvin(x, y+100)-kelvin(x, y-100))/200, 0*x]
                return kelvin(x, y), np.stack(slope, -1)
            top_seen = []
            found = solve(since, prior, inner, moving(0, 0, 0), top=top, patches=faces, watch=top_seen.append)
            prior = found.profile
            off = [np.abs(step.at(np.full(9, x), np.linspace(-2e3, 2e3, 9), np.full(9, z), 1.)[0]).max()
                   for step in top_seen[-1:] for x, z in ((TOP, 0.), (6.04e6, SIDE))]
            self.assertLess(max(off), 1e-6)

    def test_a_change_of_almost_nothing_changes_almost_nothing(self):
        faces = [patch('wall', wall=w, y_m=(-6e4, 6e4), span_m=s, key=w) for w, s in (('x+', (-SIDE, SIDE)), ('z-', (BASE, TOP)))]
        faces += [patch(kind, x_m=(TOP, TOP+5e4), z_m=(-1e4, 1e4)) for kind in ('contact', 'sink')]
        prior = solve(0, None, carried(0), moving(0, RISE, 0)).profile
        same, other = (solve(1, prior, carried(1), moving(0, RISE, 0), top=top, patches=faces) for top in (SPEED, float(SPEED)+1e-7))
        for key, heat in same.patches.items():
            self.assertLess(abs(other.patches[key]/heat-1), 3e-5, key)       # by the elements of the trench alone
        self.assertEqual(same.profile['outer'], SPEED)
        self.assertGreater(np.ptp(other.profile['outer']), .9)


class WallCuts(unittest.TestCase):
    def test_moving_edge_splits_each_wall_at_its_own_radius(self):
        from types import SimpleNamespace

        case = contact_field._Case(trench(50, 50), 0, SPEED, None, lambda f: TURN*f, None, None, 2)
        # X + Y + Z has unit physical X slope only after the skew term cancels.
        x = case.x.x[:, None, None]
        field = (x-TOP)+case.s.x[None, :, None]+case.z.x
        step = SimpleNamespace(case=case, start=0., end=1., common=lambda f: field+x*math.tan(TURN*f))
        mean_tan = -math.log1p(-2*math.sin(TURN/2)**2)/TURN
        for wall, span, sign in (('x+', (-SIDE, 0.), -1), ('z-', (BASE, 6041e3), 1), ('z+', (6041e3, TOP), -1)):
            radius = TOP if wall == 'x+' else sum(span)/2
            swept = -radius*mean_tan
            cuts = [patch('wall', wall=wall, span_m=span, key=k, y_m=ends)
                    for k, ends in enumerate(((-60., None), (None, 0.), (-60., 0.)))]
            self.assertTrue(all(contact_field._covered(case, cut) for cut in cuts))
            self.assertFalse(contact_field._covered(case, dict(cuts[0], y_m=(-10., None))))
            found = dict.fromkeys(range(3), 0.)
            contact_field._pass((0., 1.), cuts, step, found)
            for k, width in enumerate((60-swept, swept, 60.)):
                self.assertAlmostEqual(found[k]/(sign*D*(span[1]-span[0])), width, 6, wall)


class Refusals(unittest.TestCase):
    def test_what_it_does_not_cover(self):
        whole = patch('wall', wall='z+', y_m=(-1e3, 1e3), span_m=(BASE, TOP))
        cases = [dict(since=1), dict(prior=dict(outer=SPEED))]
        cases.append(dict(since=1, prior=dict(outer=SPEED, change=np.empty((129, 65, 133)))))
        cases += [dict(patches=[p]) for p in (
            dict(whole, y_m=(-7.1e4, 0)), dict(whole, span_m=(BASE-1, TOP)), dict(whole, wall='x+', span_m=(-SIDE-1, 0)),
            patch('sink', x_m=(TOP-1, TOP+1), z_m=(0, 1)), patch('contact', x_m=(TOP, TOP+6.1e4), z_m=(0, 1)))]
        cases.append(dict(record=trench(opening=(6091000, 6191000, 300000))))
        for case in cases:
            with self.subTest(case=case), self.assertRaises(Refused):
                solve(**{**dict(since=0, prior=None, inner=None, rock=None), **case})

if __name__ == '__main__':
    unittest.main()
