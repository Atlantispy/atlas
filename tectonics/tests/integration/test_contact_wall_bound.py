"""What leaves through the collar's walls beside the trench, against finite differences, and what it says it can be off."""
from fractions import Fraction as Q
from functools import lru_cache
from types import SimpleNamespace
import math
import unittest
from unittest import mock

import numpy as np
from scipy.integrate import quad
from scipy.interpolate import CubicSpline

from atlas_tectonics._private.integration.heat import contact_later_far_walls, contact_outer, contact_wall_bound as walls
from .test_contact_outer import trench
from .test_contact_warmed import C, D, KELVIN, POWER, even, rock

UNIT, FACES = math.sqrt(D), ((-60e3, None), (None, 0.), (0., 60e3))
LOW, HIGH, FAR = (5891e3, 6041e3), (6041e3, 6191e3), 150e3
SAVED = dict(rock=(.02, .03, .118), left=.236, seam=.066)
SLOPES = (0, 2, 2, -.02), (1, 2, 2, -.03), (0, 2, 0, .02), (1, 2, 0, .02), (0, 0, 0, .04), (1, 0, 0, .04)
LONG = 20.


def flow(rock=(0., 0., 0.), left=0., seam=0., slopes=()):
    """Speeds n, w, y of the rock, V of the left plate, and (side, component, direction, slope)."""
    speeds, plate = np.zeros((2, 3, 3, 3, 3)), np.zeros((3, 3, 3, 3))
    speeds[:, :, 0, 0, 0], plate[2, 0, 0, 0] = rock, left
    for side, component, direction, slope in slopes:
        speeds[side, component][tuple(np.eye(3, dtype=int)[direction])] = slope
    return walls._Flow(speeds, plate, seam)


def moved(case, w, back=False):
    """The speeds as they are from this place along the wall. ``back``: seen the other way."""
    speeds = case.rock.copy()
    speeds[:, :, 0, 0, 0] += w*speeds[:, :, 0, 1, 0]
    if back:
        speeds[:, 1] *= -1
        speeds[:, :, :, 1] *= -1
    return case._replace(rock=speeds)


def leaves(case, h, size=6., edge=None, first=None):
    """Finite differences in n, y and, beside an ``edge``, w. What leaves left of the contact, right of it, and between it and
    y = 0. With an edge: what that adds to the same wall without it. ``first``: how it goes for the first half of the time, which
    isn't counted then."""
    m = round(size/h)
    x = (np.arange(2*m)-m+.5)*h
    n, w, y = np.meshgrid(x, x if edge else [0.], x, indexing='ij', sparse=True)
    steps, found, first = 2*math.ceil(.5/((.14 if edge else .2)*h*h)), [], first or case
    counted, last = first is not case, case
    for kind in dict.fromkeys((edge, None)):
        inside, solid = (n < 0) & (w < (0 if kind else size)), ~((n < 0) & (w > 0)) if kind == 'base' else np.ones(1, bool)
        e, sent = np.zeros(np.broadcast_shapes(n.shape, w.shape, y.shape)), 0.
        whole = np.broadcast_to(solid, e.shape)
        for k in range(steps):
            t = (k+.5)/steps
            case, seam = (first if t < .5 else last), first.seam*min(t, .5)+last.seam*max(t-.5, 0.)
            at = [n, w, y-seam]
            speeds = []
            for c in range(3):
                mine = [sum(a[c][p]*math.prod(v**q for v, q in zip(at, p, strict=True)) for p in np.ndindex(3, 3, 3) if a[c][p])
                        for a in case.rock]
                speeds.append(np.where(inside, np.where(at[2] < 0, *mine), np.where(y < 0, case.left[c, 0, 0, 0], 0.)))
            rate = -speeds[2]*np.exp(-y*y/4/t)/math.sqrt(4*math.pi*t)*whole
            for axis, v in enumerate(speeds):
                if e.shape[axis] == 1:
                    continue
                step, rows = (np.moveaxis(a, axis, 0) for a in (np.diff(e, axis=axis), whole))
                step = step*(rows[1:] & rows[:-1])/h
                zero = np.zeros((1, *step.shape[1:]))
                back, on = (np.moveaxis(np.concatenate(p), 0, axis) for p in ((zero, step), (step, zero)))
                rate += (on-back)/h-v*(on+back)/2
            out = -(e[m]-e[m-1])                     # over h, times h
            between = np.concatenate([np.zeros((len(out), 1)), np.cumsum(out, 1)], 1)
            ends = np.r_[x-h/2, x[-1]+h/2]
            sent = sent+(not counted or t > .5)*np.stack([between[:, m], between[:, -1]-between[:, m],
                                                          CubicSpline(ends, between, axis=1)(seam)-between[:, m]], 1)/steps
            e = e+rate/steps
        found.append(sent)
    return (found[0]-found[1])[:m].sum(0)*h if edge else found[0][0]


def true(case, h, **kw):
    """And how far that can be off, by a second grid: twice what a third would change."""
    coarse, fine = leaves(case, 1.5*h, **kw), leaves(case, h, **kw)
    return fine+(fine-coarse)/1.25, 2*np.abs(fine-coarse)/1.25


def twice(case, first):
    """The flow for each part of the time, both intervals together one unit of it."""
    return [first._replace(clock=walls._FIRST), *(case._replace(clock=v, start=(first.seam-case.seam)/2) for v in walls._LATER)]


def faster(case, by):
    return case._replace(rock=by*case.rock, left=by*case.left, seam=by*case.seam)


def all_counts(near, base=None):
    """For walls by part of the time."""
    first, *later = [([w.flows for w in v], None if base is None else base[i].flows) for i, v in enumerate(near)]
    return walls._Counts(*first, later)


def endless(case, first=None):
    """A wall's R, by a sqrt(D) of it, and the most that it can be off. ``first`` is for `twice`."""
    found, last = [], None
    for one in twice(case, first) if first else [case]:
        found.append(last := walls._Wall(lambda v, one=one: moved(one, v-LONG), LONG, last))
    counts = all_counts([[v] for v in found])
    for v in found:
        v.charge(counts, 0., 1)
    return sum(v.out(0.) for v in found[first is not None:]), sum(v.off for v in found)


def ends(case, edge, first=None):
    """The same for what an edge adds. The walls themselves are `endless`'s."""
    base, wall, past, last, near, below, out, off = edge == 'base', None, None, None, [], [], [], 0.
    flows = twice(case, first) if first else [case]
    for one in flows:
        near.append(wall := walls._Wall(lambda v, one=one: moved(one, -v, True) if base else moved(one, v-LONG), LONG, wall))
        below.append(past := walls._Wall(lambda v, one=one: moved(one, v).plates(), 9., past))
    counts = all_counts([[v] for v in near], below) if base else all_counts(list(zip(near, below, strict=True)))
    for one, wall, past in zip(flows, near, below, strict=True):
        for v in wall, past:
            v.charge(counts, 0., 1)
        more, less, last = walls._base(wall, 0., past, one, counts, 0., last) if base else walls._corner(wall, LONG, past, one, counts, 0., 1, 0., last)
        out.append(more)
        off = off+less
    return sum(out[first is not None:]), off


def sends(case, h, size=5., base=False, front=0., first=None):
    """What a unit of heat at n and y sends through y < 0, through y > 0 and between the contact and y = 0: finite differences,
    back from the end. ``base``: at n and w, through the whole wall. ``front``: all rock past the wall goes along y at it. ``first``: how it
    goes for the first half of the time."""
    m = round(size/h)
    x = (np.arange(2*m)-m+.5)*h
    n, y = np.meshgrid(x, x, indexing='ij')
    solid, across = ~((n < 0) & (y > 0)) if base else np.ones_like(n, bool), y[0]
    steps, last, first = math.ceil(1/(.2*h*h)), case, first or case
    found = np.zeros((3, 2*m, 2*m))
    for k in range(steps):
        t = 1-(k+.5)/steps
        case, seam = (first if t < .5 else last), first.seam*min(t, .5)+last.seam*max(t-.5, 0.)
        rate = np.zeros_like(found)
        for axis, c in (0, 0), (1, 1 if base else 2):
            v = case.rock[0, c, 0, 0, 0]*((n < 0) & (y < 0 if base else True))+case.left[c, 0, 0, 0]*((n > 0) & (y < 0) & (not base))+front*axis*(n > 0)
            step = np.moveaxis(np.diff(found, axis=axis+1), axis+1, 0)*np.moveaxis(solid[1:] & solid[:-1] if axis == 0 else (
                solid[:, 1:] & solid[:, :-1]).T[:, None], 1, 1).reshape(2*m-1, 1, 2*m)
            zero = np.zeros((1, *step.shape[1:]))
            back, on = np.concatenate((zero, step)), np.concatenate((step, zero))
            rate += np.moveaxis((on-back)/h**2+np.moveaxis(v, axis, 0)[:, None]*(on+back)/2/h, 0, axis+1)
        strip = np.clip(np.minimum(across+h/2, max(seam, 0))-np.maximum(across-h/2, min(seam, 0)), 0, None)/h
        for i, part in enumerate(((across < 0), (across > 0) & (not base), strip)):
            rate[i, m-1] += part/h**2
            rate[i, m] -= part/h**2
        found = found+rate/steps
    return n, y, np.abs(found)*solid


@lru_cache
def saved(wall):
    """A wall much like the saved rock's, both halves of it."""
    record = trench()
    inside = rock(lambda x, y, z: (-6-2*x*z, 33+2*x+2*y, 6*z+3*x*z), np.full((2, 2, 2), POWER))
    plates = contact_outer.rigid(record, 68., -3e-6)
    beyond = contact_outer.Beyond(record, inside, plates=plates, entry_k=2.3e-4)
    near = [dict(target=(wall, v[0], y), wall=wall, span_m=v, y_m=y) for v in ((LOW, HIGH) if wall[0] == 'z' else ((-FAR, 0.), (0., FAR))) for y in FACES]
    return record, beyond, near, walls.known_walls(record, beyond, near)


def parts(*ends):
    """`_LATER` in these parts: where each ends, of the root of the time, and its degree."""
    lows = 0., *(v for v, _ in ends[:-1])
    return mock.patch.object(walls, '_LATER', [walls._Later(walls._CHANGE*low, walls._CHANGE*high, k) for low, (high, k) in zip(lows, ends, strict=True)])


class TwoIntervals(unittest.TestCase):
    """The speeds change after the first."""

    def test_the_same_speeds_again_are_one_run(self):
        case = flow(**SAVED, slopes=SLOPES)
        whole, half = (case._replace(clock=walls._Birth(v, walls._MORE)) for v in (1., walls._CHANGE))
        for find in endless, lambda *v: ends(v[0], 'corner', *v[1:]), lambda *v: ends(v[0], 'base', *v[1:]):
            with parts((1., 6)):
                again, off = find(case, case)
            (one, less), (before, _) = find(whole), find(half)
            np.testing.assert_allclose(again, one-before, atol=5e-8)
            self.assertLess((np.abs(again-one+before)/off[[0, 0, 1]]).max(), .01)
            self.assertLess((off/less).max(), 5)      # one part of the sixth degree here

    def test_other_speeds_away_from_the_edges(self):
        fast = flow(**SAVED, slopes=SLOPES)
        slow = faster(fast, .5)
        for first, case in (slow, fast), (fast, slow):
            coarse, fine = (leaves(case, h, first=first) for h in (.18, .12))
            want, unsure = fine+(fine-coarse)/1.25, 2*np.abs(fine-coarse)/1.25
            found, off = endless(case, first)
            for a, b, more, most in zip(found, want, unsure, off[[0, 0, 1]], strict=True):
                self.assertLess(abs(a-b), most+min(more, 1e-6+.02*abs(b)))
            self.assertGreater((np.abs(found-endless(case, case)[0])/off[[0, 0, 1]]).min(), 3)      # it does matter

    def test_other_speeds_at_the_edges(self):
        case = flow(**SAVED)
        first = faster(case, 2.)
        for edge in 'corner', 'base':
            coarse, fine = (leaves(case, h, 4.5, edge, first) for h in (.375, .25))
            want, unsure = fine+(fine-coarse)/1.25, 2*np.abs(fine-coarse)/1.25
            with parts((.1, 4), (1., 6)):
                found, off = ends(case, edge, first)
            for a, b, most, more in zip(found, want, off[[0, 0, 1]], unsure, strict=True):
                self.assertLess(abs(a-b), min(most, 1e-4)+more+.02*abs(b))

    def test_a_worse_solution_says_so(self):
        """Fewer parts and lower degrees are off by less than what they are charged, and that is less the better they are."""
        case = flow(**SAVED, slopes=SLOPES)
        first, last = faster(case, 2.), None
        best, least = endless(case, first)
        for poor in ((1., 2),), ((1., 4),), ((.2, 4), (1., 5)):
            with parts(*poor):
                found, off = endless(case, first)
            self.assertLess((np.abs(found-best)/off[[0, 0, 1]]).max(), 1)
            self.assertGreater(np.abs(found-best).max(), 1e-9)
            if last is not None:
                self.assertLess((off/last).max(), .7)
            last = off
        with mock.patch.object(walls, '_FIRST', walls._Birth(walls._CHANGE, -1.5)):         # fewer powers in the first interval
            found, off = endless(case, first)
        self.assertLess((np.abs(found-best)/off[[0, 0, 1]]).max(), 1)
        self.assertGreater((off/least).min(), 2)
        with parts((.2, 4), (1., 5)):
            better = ends(case, 'corner', first), ends(case, 'base', first)
        with parts((1., 2)):
            for (known, less), edge in zip(better, ('corner', 'base'), strict=True):
                found, off = ends(case, edge, first)
                self.assertLess((np.abs(found-known)/(off+less)[[0, 0, 1]]).max(), 1)
                self.assertGreater(np.abs(found-known).max(), 1e-8)

    def test_no_heat_sends_more_than_it_counts(self):
        for first, last in (flow(**SAVED), flow((.05, 0., -.3), -.4, .3)), (flow((-.15, .1, .3), .4, .3), flow(**SAVED)), (flow(seam=.3), flow(seam=.01)):
            for base in False, True:
                n, y, found = sends(last, .1, base=base, first=first)
                (one, *_, two), many = twice(last, first), len(walls._CHEB)
                counts = walls._Counts([[one]*many], [one]*many if base else None, [([[two]*many], [two]*many if base else None)])
                most = 1000*counts.sums(999., np.abs(n), np.maximum(y, 0.)*base, np.abs(y)*(not base))
                inner = (np.abs(n) < 3.5) & (np.abs(y) < 3.5)
                for by, limit in (found[:2].max(0), most[0]), (found[2]*(not base), most[1]):
                    self.assertLess((by-limit)[inner].max(), 0)
                for alone in one, two:              # no less than if either went on for both
                    less = walls._Counts([[alone]*many], [alone]*many if base else None).sums(999., np.abs(n), np.maximum(y, 0.)*base, np.abs(y)*(not base))
                    self.assertGreaterEqual(min((1000*b-(1-1e-12)*1000*a).min() for a, b in zip(less, np.array(most)/1000, strict=True)), 0)

    def test_stationary_strip_after_motion(self):
        """Heat at rest can still leave through the entire strip opened before the change."""
        first, *_, last = twice(flow(), flow(seam=.2))
        group = lambda f: [[f]*len(walls._CHEB)]
        history = walls._Counts(group(first), later=[(group(last), None)])
        counts = walls._Counts(group(last), history=history)
        for distance in (.3, .8, 2.):
            square = 0.
            for low, _, weight in last.clock.steps(None):
                n, time = distance*low, 1-low*low
                def flux(y):
                    r2 = n*n+y*y
                    return n*math.exp(-r2/(4*time))/(2*math.pi*r2)
                square += weight*quad(flux, 0., .1)[0]**2
            self.assertGreaterEqual(counts.sums(None, distance, 0., 0., last.clock)[1], math.sqrt(square))

    def test_what_counts_in_a_part_of_the_time(self):
        """The root of the sum of p^2: no less than it is by many short steps, and no more than for p at its start."""
        counts, far = walls._Counts([[flow(**SAVED)]*len(walls._CHEB)]), np.linspace(.1, 4., 30)
        at = SimpleNamespace(begin=1., steps=lambda _: [(1., 1., 1.)])
        for clock in walls._LATER:
            time = clock.end**2-clock.begin**2
            low = counts.sums(None, clock.begin*far, 0., clock.begin*far, at)
            places = np.sqrt(clock.begin**2+time*(np.arange(200)+.5)/200)
            mean = np.sqrt(np.mean([counts.sums(None, v*far, 0., v*far, at)**2 for v in places], 0))
            found = counts.sums(None, far, 0., far, clock)/math.sqrt(time)
            self.assertLess((found-(1+1e-12)*low).max(), 0)
            self.assertGreater((found-(1-1e-9)*mean).min(), 0)

    def test_a_wall_that_has_turned(self):
        """After the change it's charged for how far it has turned by then, no more and no less."""
        first, *_, last = twice(flow(**SAVED), flow(**SAVED))
        early, late = (.01/v**2 for v in (last.clock.begin, last.clock.end))

        def off(turn, begun=0., x=0):
            wall = walls._Wall(lambda _: last._replace(begun=begun), LONG, before)
            return wall.charge(walls._Counts([wall.flows]), turn, x).off
        before = walls._Wall(lambda _: first, LONG)
        for x in 0, 1:                              # a wall along z isn't tilted by it
            low, mid, high, other = off(late, 0., x), off(0., .01, x), off(early, 0., x), off(early+late, -.01, x)
            self.assertGreater((mid/low).min(), 1)
            self.assertLess((mid/high).max(), 1)
            self.assertGreater((high/low).min(), 1.02)
            self.assertGreater((other/low).min(), 1)
            self.assertLess((other/high).max(), 1+1e-12)

    def later(self, first=1., power=POWER, before=None, entry=0., speed=(.1, .12), turn=-3e-6):
        """A trial of the second interval: rock that goes to the wall and along it, and in the first at ``first`` times that."""
        record = trench()
        record['age'] = 1
        inside = [rock(even(v*speed[0]*UNIT, v*speed[1]*UNIT, 0.), p) for v, p in ((first, power if before is None else before), (1., power))]
        plates = [contact_outer.rigid(record, 68.*v, turn*v) for v in (first, 1.)]
        return record, contact_later_far_walls.LaterBeyond(record, inside[1], inside[:1], turns=(0., turn*first, turn*(1+first)), plates=plates, entry_k=entry)

    def test_faces_are_put_together(self):
        """Their sizes, signs and how the wall turns, by finite differences for the wall."""
        record, beyond = self.later(2., speed=(.02, .2))
        near = [dict(target=y, wall='x+', span_m=(0., FAR), y_m=y) for y in FACES]
        moves = list(zip(beyond.stages, beyond.plates_list, strict=True))
        case = [walls._flow(*v, 0, True, FAR/2, 1, count=2) for v in moves]
        coarse, fine = (leaves(case[1], h, first=case[0]) for h in (.2, .12))
        wall = fine+(fine-coarse)/1.78
        seam = lambda t: case[0].seam*min(t, .5)+case[1].seam*max(t-.5, 0.)
        turned, times = lambda t: -6e-6*(2*min(t, .5)+max(t-.5, 0.)), np.linspace(.5, 1., 1001)
        lean = np.trapezoid([[turned(t)/2, turned(t)/2, turned(t)*seam(t)/math.sqrt(4*math.pi*t)] for t in times], times, axis=0)
        contrast = float(walls._q(record['T_R'])-walls._q(record['T_L']))
        left, right, between = 2*C*contrast*D*FAR*(wall+lean)
        charge, charged, out, leans = walls._Wall.charge, [], walls._Wall.out, []
        with (mock.patch.object(walls, '_corner', side_effect=lambda *_: (np.zeros(3), np.zeros(2), None)), parts((.2, 4), (1., 5))):
            with mock.patch.object(walls._Wall, 'charge', lambda self, *a: charged.append((self.flows[0], a[1])) or charge(self, *a)), \
                    mock.patch.object(walls._Wall, 'out', lambda self, lean: leans.append((self.clock, lean)) or out(self, lean)):
                found = walls.known_walls(record, beyond, near)
            for case_, turn in charged:             # but for the plates past the edges, which turn as our frame does
                for u in (case_.clock.begin, case_.clock.end) if turn else ():
                    self.assertAlmostEqual(case_.turned(turn, u)*u*u/turned(u*u) if u else -1, -1, 6)
            self.assertEqual(sum(turn > 0 for _, turn in charged), 6)
            for clock, lean in leans:
                self.assertAlmostEqual((lean(clock.end) if clock.begin else lean)*clock.end**2/turned(clock.end**2), 1, 6)
            again = [moves[1]]*2
            both = walls._side(again, 0, True)[0][1][3]
            with mock.patch.object(walls, '_FIRST', walls._Birth(1., walls._MORE)), mock.patch.object(walls, '_LATER', []):
                one = walls._side(again, 0, True)[0][1][3]
        np.testing.assert_allclose(both, one, rtol=1e-4)
        for y, cold in zip(FACES, (left, between, right-between), strict=True):
            self.assertAlmostEqual(found[y].contrast_j/cold, 1, 2)
            self.assertGreater(abs(found[y].since_birth.contrast_j), abs(found[y].contrast_j))
            self.assertLessEqual(found[y].contrast_error_j, found[y].since_birth.contrast_error_j)
        warm = [beyond.warmed(dict(wall='x+', span_m=(0., FAR), y_m=y))[0] for y in ((-FAR, 0.), (0., FAR))]
        self.assertAlmostEqual(sum(v.heating_j for v in found.values())/sum(warm), 1, 12)

    def test_the_strips_heating(self):
        """Against finite differences, for rock that changes its speed or its heating, in the second interval and since birth. What the
        band's own bound doesn't hold is charged, so with none for that the rest still holds."""
        self._strip_difference(((1., .3, .12, (1, 1), (1, 1)), (2., .3, .12, (0, 1), (0, 1)),
                                (.5, -.3, 0., (1, .4), (1, .4)), (1., 0., .12, (1, 1), (.5, .5))))

    def test_mirrored_strip_heating(self):
        """Reflect the moving trench and the two power sources in the finite difference comparison."""
        self._strip_difference(((1., 0., .12, (0, 1), (0, 1)),), mirror=True)

    def _strip_difference(self, cases, mirror=False):
        h, m, self_ = .1, 60, self
        x, steps = (np.arange(2*m)-m+.5)*h, 2*math.ceil(.5/(.2*h*h))
        n, y = np.meshgrid(x, x, indexing='ij')
        inside = n < 0
        for first, speed, along, power, before in cases:
            power, before = (POWER*np.array(v)[:, None]*np.ones((2, 2, 2)) for v in (power, before))
            angle = 3e-5 if mirror else 3e-6
            turn, warm, sent = 6191e3*angle/UNIT/math.sqrt(2), np.zeros_like(n), np.zeros(2)
            for k in range(steps):
                t = (k+.5)/steps
                v, now = (2*first, before) if t < .5 else (2, power)
                seam = 2*turn*(first*min(t, .5)+max(t-.5, 0))
                rate = inside*(now[0, 0, 0]+(now[0, 1, 0]-now[0, 0, 0])*np.clip((y-seam)/h+.5, 0, 1))
                # In the contact frame the seam moves through both sides of the wall.
                for axis, u in (0, v*speed/math.sqrt(2)*inside), (1, v*(along/math.sqrt(2)+turn)):
                    on = np.pad(np.diff(warm, axis=axis)/h, [(1, 1) if a == axis else (0, 0) for a in (0, 1)])
                    if not axis:
                        out = -np.interp(seam, np.r_[0, x[m:]], np.r_[0, np.cumsum(on[m, m:])*h-h*on[m, m:]/2])/steps
                        sent += out*np.array([t > .5, 1])
                    rate = rate+np.diff(on, axis=axis)/h-u*(np.take(on, range(1, 2*m+1), axis)+np.take(on, range(2*m), axis))/2
                warm = warm+rate/steps
            want = sent*4*C*KELVIN/POWER*D*FAR
            patch = dict(wall='x+', span_m=(0., FAR))

            def trial(sign):
                _, beyond = self.later(first, power[:, ::sign], before[:, ::sign], speed=(speed, sign*along), turn=-sign*angle)
                moves = list(zip(beyond.stages, beyond.plates_list, strict=True))
                flows = [[walls._flow(*v, 0, True, FAR/2, 1, count=2)]*len(walls._CHEB) for v in moves]
                return beyond, moves, walls._Counts(flows)

            if mirror:
                # Reflect the same reference solution. The band allowance alone can hide a reversed strip.
                for sign in (1, -1):
                    beyond, moves, counts = trial(sign)
                    for since, value in zip((False, True), sign*want, strict=True):
                        with self.subTest(sign=sign, since=since):
                            found, _ = walls._strip(beyond, moves, patch, True, 1, counts, since)
                            self.assertLess(abs(found-value), .05*abs(value))
                continue
            beyond, moves, counts = trial(1)
            kept, real = {}, type(beyond).warmed

            def warmed(self, patch, since_birth=False):
                self_.assertTrue(all((v.power == np.asarray(v.power)[:, ::-1]).all() for v in self.stages))     # by the sides' mean
                key = patch['y_m'], since_birth, self.entry_k, np.array([v.power for v in self.stages]).tobytes()
                if key not in kept:
                    kept[key] = real(self, patch, since_birth=since_birth)
                return kept[key][0], 0. if exact else kept[key][1]
            for exact in False, True:
                with mock.patch.object(type(beyond), 'warmed', warmed):
                    for since, value in zip((False, True), want, strict=True):
                        with self.subTest(first=first, speed=speed, along=along, since=since, exact=exact):
                            found, off = walls._strip(beyond, moves, patch, True, 1, counts, since)
                            self.assertLess(abs(found-value), off+.002*abs(value))
                            if exact and first == 1. and speed and power is not before:
                                self.assertLess(off, .2*abs(value))

    def test_the_strips_shares_of_its_band(self):
        """Against sums by many short steps, for a contact that turns faster, slower or back."""
        for before, now in (2., 1.), (.5, 1.), (1., -.5):
            one, *_, two = twice(flow(seam=now), flow(seam=before))
            self.assertAlmostEqual(walls._reaches([one, two]), max(abs(before)/2, abs(before+now)/2), 12)
            for begin in 0., walls._CHANGE:
                t = np.linspace(begin**2, 1., 200001)
                s = np.abs(before*np.minimum(t, .5)+now*np.maximum(t-.5, 0))
                s, over = s/max(abs(before)/2, abs(before+now)/2), lambda v: np.trapezoid(v, t)
                whole, even = over(np.sqrt(t)), over(s*t)/over(t)
                want = over(s*np.sqrt(t)), even, *(math.sqrt(math.pi)*over(v) for v in (t**1.5*np.abs(s-even), t*np.abs(s-even), s*t))
                weights, still, steady, share, loose, bends, _ = walls._shares([one, two], begin)
                found = weights@still/weights.sum(), share, loose, bends, steady.sum()
                np.testing.assert_allclose(found[:2]+found[4:], (want[0]/whole, even, want[4]/whole), rtol=1e-6)
                for a, b in zip(found[2:4], want[2:4], strict=True):
                    self.assertGreater(a*whole/b, 1)
                    self.assertLess(a*whole/b, 1.02)

    def test_a_contact_that_stays(self):
        """If the right plate doesn't turn there is no strip, and nothing of it to be off."""
        record, beyond = self.later()
        plates = contact_outer.rigid(record, 68., 0.)
        beyond.turns, beyond.plates_list = (0., 0., 0.), [plates]*2
        moves = [(v, plates) for v in beyond.stages]
        for wall, axis, up, half, span in ('x+', 0, True, 1, (0., FAR)), ('z-', 2, False, 0, LOW):
            flows = [walls._during(moves, v, axis, up, sum(span)/2, half) for v in (walls._FIRST, walls._LATER[-1])]
            counts = walls._Counts([[v]*len(walls._CHEB) for v in flows])
            for since in False, True:
                self.assertEqual(walls._strip(beyond, moves, dict(wall=wall, span_m=span), up, half, counts, since), (0., 0.))

    def test_the_strip_when_only_the_rocks_speed_changes(self):
        """What goes by t can be off by t times that change where the strip isn't as wide as the share that is booked."""
        record, beyond = self.later(speed=(.2, 0.))
        moves, patch = list(zip(beyond.stages, beyond.plates_list, strict=True)), dict(wall='x+', span_m=(0., FAR))
        slow = rock(even(.1*UNIT, 0., 0.)), beyond.plates_list[0]
        counts = walls._Counts([[walls._flow(*moves[1], 0, True, FAR/2, 1, count=2)]*len(walls._CHEB)])
        with mock.patch.object(type(beyond), 'warmed', lambda *_, **__: (0., 0.)):
            for since in False, True:
                same, other = (walls._strip(beyond, v, patch, True, 1, counts, since)[1] for v in (moves, [slow, moves[1]]))
                t = np.linspace(0. if since else .5, 1., 100001)
                loose = np.trapezoid(t*np.abs(t-np.trapezoid(t*t, t)/np.trapezoid(t, t)), t)
                want = C*2*KELVIN*FAR*6191e3*6e-6*math.sqrt(2*D)*.1*math.sqrt(2)*loose
                self.assertGreater((other-same)/want, 1)
                self.assertLess((other-same)/want, 1.6)

    def test_terms_since_birth(self):
        record, beyond = self.later()
        near = [dict(target=y, wall='x+', span_m=(0., FAR), y_m=y) for y in FACES]
        far = [dict(target='y', wall='y+', x_m=LOW, z_m=(0., FAR))]
        known = {y: walls.Known(3e15, 1e12, -1e15, 2e12, walls.Known(5e15, 1e12, -4e15, 3e12)) for y in FACES}
        owners = dict.fromkeys([*FACES, 'y'], (None, (('in', 1), ('out', -1))))
        booked, total = ({'W': {**dict.fromkeys(FACES, Q(v)), 'y': Q(beyond.warmed(far[0], since_birth=since)[0])}}
                         for v, since in ((2*10**15+10**13, False), (10**15-10**13, True)))
        with mock.patch.object(walls, 'known_walls', return_value=known):
            for more, want in ((total,), 1.4e13), ((), None):
                terms, _ = walls.wall_terms('one', record, beyond, near, far, booked, owners, {'in': 0}, *more)
                for y in FACES:
                    term = terms['one', 'wall', y]['field']
                    self.assertAlmostEqual(float(term.interval_j)/1.3e13, 1, 9)
                    self.assertAlmostEqual(want and float(term.since_birth_j)/want, want and 1, 9)
                self.assertEqual(terms['one', 'wall', 'y']['field'].since_birth_j, want and 0)

    def test_strip_widest_equals_wide_dedup_and_upper_z_negative_control(self):
        """Equal-width x+ strip halves warmed() calls bit-for-bit; unequal-width upper-Z still makes 4 calls."""
        import struct

        fhex = lambda pair: tuple(struct.pack('<d', float(v)).hex() for v in pair)
        # With fsum the two x+ heats move -1 and -2 ULP from the dev808 SkylakeX references.
        want_x = {
            False: ('df4f4b38c0cfb542', '4d0a1b5f0b31c142'),
            True: ('d1eb4dc98574ba42', '5ac7981cec26c442'),
        }
        want_z = ('f131bcd4f2f8b442', '65c69b3f729a2742')

        record, beyond = self.later()
        moves = list(zip(beyond.stages, beyond.plates_list, strict=True))
        orig_warmed = type(beyond).warmed

        # Equal widths let x+ reuse both warmed bands while preserving the exact heat and error.
        x_patch = dict(wall='x+', span_m=(0., FAR))
        x_flows = [walls._during(moves, v, 0, True, FAR/2, 1) for v in (walls._FIRST, walls._LATER[-1])]
        x_counts = walls._Counts([[v]*len(walls._CHEB) for v in x_flows])
        for since in (False, True):
            calls = []

            def spy_warmed(self_b, p, **kw):
                calls.append((p['wall'], p['y_m'], kw))
                return orig_warmed(self_b, p, **kw)

            with mock.patch.object(type(beyond), 'warmed', spy_warmed):
                got = walls._strip(beyond, moves, x_patch, True, 1, x_counts, since)
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][1][1], 0.)
            self.assertEqual(calls[1][1][0], 0.)
            self.assertEqual(calls[0][1][0], -calls[1][1][1])
            self.assertEqual(fhex(got), want_x[since], msg=f'x+ strip mismatch for since={since}')

        # Negative control: nonzero, unequal-width upper-Z (half == 1, no enters) must make all 4 warmed() calls.
        z_span = HIGH
        z_patch = dict(wall='z+', span_m=z_span)
        z_mid = [walls._during(moves, v, 2, True, sum(z_span)/2, 1) for v in (walls._FIRST, walls._LATER[-1])]
        z_hi = [walls._during(moves, v, 2, True, z_span[1], 1) for v in (walls._FIRST, walls._LATER[-1])]
        self.assertNotEqual(z_mid[-1].away(1.), 0.)
        self.assertGreater(walls._reaches(z_hi), walls._reaches(z_mid))
        z_counts = walls._Counts([[v]*len(walls._CHEB) for v in z_mid])
        z_calls = []

        def spy_z(self_b, p, **kw):
            z_calls.append(p['y_m'])
            return orig_warmed(self_b, p, **kw)

        with mock.patch.object(type(beyond), 'warmed', spy_z):
            z_got = walls._strip(beyond, moves, z_patch, True, 1, z_counts, False)
        self.assertEqual(len(z_calls), 4)
        self.assertNotEqual(z_calls[1], z_calls[3])
        self.assertEqual(fhex(z_got), want_z)


class Walls(unittest.TestCase):

    def test_element_maps(self):
        line = walls._Line([0., 1., 3.], 3)
        data = np.arange(84.).reshape(7, 3, 4)/84
        for a in data, data[::-1, :, ::2], np.moveaxis(data, 1, 2):
            for m in line.maps:
                expected = np.tensordot(m.dense, a, 1)
                with mock.patch.object(walls._BlockMap, 'apply', wraps=m.apply) as product:
                    actual = walls._apply(a, m)
                    product.assert_called_once()
                np.testing.assert_allclose(actual, expected, atol=1e-14, rtol=0)
        rows = data.transpose(1, 2, 0)
        expected = rows@line.dense[0].T
        np.testing.assert_allclose(walls._apply(rows, np.eye(3), np.eye(4), line.maps[0]), expected, atol=1e-14, rtol=0)
        np.testing.assert_allclose(walls._apply_rows(rows, np.eye(4), line.maps[0]), expected, atol=1e-14, rtol=0)
        single = data[:1, :1]
        self.assertFalse(np.shares_memory(single, walls._apply(single, walls._Flat.mass, walls._Flat.tested)))
        flat = rows[:, :1]
        for m in (*walls._Flat.maps, walls._Flat.stiff, walls._Flat.modes.T):
            np.testing.assert_array_equal(walls._apply_rows(flat, m, np.eye(7)), flat*m[0, 0])

    def test_every_part_is_known_well_enough(self):
        """0.1% of what flows through it, the strips beside the base too."""
        for wall in 'x+', 'z+':
            for face, v in saved(wall)[-1].items():
                self.assertLess(v.error_j, .6e-3*(abs(v.contrast_j)+abs(v.heating_j)), face)

    def test_speeds_that_change_away_from_the_wall(self):
        for case, most in ((flow(**SAVED), 3e-8), (flow(slopes=SLOPES), 3e-5), (flow(**SAVED, slopes=SLOPES), 3e-5),
                           (flow((-.1, 0., .05), -.1, -.1), 3e-8), (flow((.02, .03, .236), .47, .3), 1e-6)):
            want, unsure = true(case, .12)
            found, off = endless(case)
            self.assertLess(max(off[:2]), most)
            for a, b, more, share in zip(found, want, unsure, (1e-3, 1e-3, .02), strict=True):
                self.assertLess(abs(a-b), min(most+more, 2e-6+share*abs(b)))

    def test_the_corner_between_two_walls(self):
        case = flow(**SAVED)
        want, unsure = true(case, .25, size=4.5, edge='corner')
        found, off = ends(case, 'corner')
        for a, b, more, most in zip(found, want, off[[0, 0, 1]], unsure, strict=True):
            self.assertLess(abs(a-b), most+more+.02*abs(b))
        self.assertLess(off[0], 1e-4)
        self.assertLess(off[1], 1e-5)

    def test_the_base(self):
        case = flow(**SAVED)
        want, unsure = true(case, .25, size=4.5, edge='base')
        found, off = ends(case, 'base')
        for a, b, most in zip(found, want, unsure, strict=True):
            self.assertLess(abs(a-b), most+.02*abs(b))
        self.assertLess(max(off), 5e-6)

    def test_speeds_that_change_along_the_wall(self):
        still = {edge: (leaves(flow(**SAVED), .3, 4.5, edge), ends(flow(**SAVED), edge)[0]) for edge in ('corner', 'base')}
        for edge, (before, known) in still.items():
            for c in range(3):
                case = flow(**SAVED, slopes=[(side, c, 1, .003) for side in (0, 1)])
                more, (found, off) = leaves(case, .3, 4.5, edge)-before, ends(case, edge)
                for a, b, most in zip(found-known, more, off[[0, 0, 1]], strict=True):
                    self.assertLess(abs(a-b), most)
                if edge == 'base' and not c:         # heat can't get out there
                    np.testing.assert_allclose(found-known, more, rtol=.25)

    def test_no_heat_sends_more_than_it_counts(self):
        for case in flow(seam=.066), flow(**SAVED), flow((-.15, .1, .3), .4, .3), flow((.05, 0., -.3), -.4, -.3):
            for base in False, True:
                n, y, found = sends(case, .1, base=base)
                counts = walls._Counts([[case]*len(walls._CHEB)], [case]*len(walls._CHEB) if base else None)
                most = 1000*counts.sums(999., np.abs(n), np.maximum(y, 0.)*base, np.abs(y)*(not base))
                inner = (np.abs(n) < 3.5) & (np.abs(y) < 3.5)
                for by, limit in (found[:2].max(0), most[0]), (found[2]*(not base), most[1]):
                    self.assertLess((by-limit)[inner].max(), 0)

    def test_wide_strips_and_fast_rock_count_enough(self):
        """The nearest corner counts most, also where rock goes along the wall faster than heat spreads. And no speed takes from
        what counts, however wide the strip is."""
        far = np.linspace(.05, 6., 120)
        for own in 0., 2.7, 3.5, 6.:
            counts = walls._Counts([[flow((0., 0., own), own, .2)]*len(walls._CHEB)])
            for n, y in (far, .2), (0., far):
                strip = counts.sums(1., n, 0., y)[1]
                self.assertLessEqual(np.diff(strip).max(), 1e-12*strip.max())
        last = 0.
        for seam in .1, 1., 2.3, 2.4, 4., 9.:
            again = walls._Counts([[flow((.3, 0., 0.), 0., seam)]*len(walls._CHEB)]).again
            self.assertGreaterEqual(again, last)
            last = again
        case = flow((.3, 0., 2.5), 0., 2.)
        n, y, found = sends(case, .1)
        most = 1000*walls._Counts([[case]*len(walls._CHEB)]).sums(999., np.abs(n), 0., np.abs(y))
        self.assertLess((found[2]-most[1])[(np.abs(n) < 3.5) & (np.abs(y) < 3.5)].max(), 0)

    def test_the_plate_at_rest_moves_past_the_rock(self):
        """The rock and the left plate come in alike, so only the right plate's speed differs from the rock's."""
        counts = walls._Counts([[flow((0., 0., .5), .5)]*len(walls._CHEB)])
        self.assertAlmostEqual(counts.others[2], .25, 12)
        still, moving = (sends(flow((0., 0., v), v), .1)[2][:2].max() for v in (0., .5))
        self.assertGreater(moving, still)
        self.assertLess(moving, counts.grown/2)

    def test_heat_that_goes_round_an_end_counts_again(self):
        """Rock goes along the wall at V on one side and back at V on the other, so heat can leave by y > 0 over and over."""
        count, seen = contact_outer._count, []
        for speed in 0., .3, 1.:
            sent = sends(flow((0., 0., speed)), .1, front=-speed)[2][1].max()
            seen.append(sent)
            self.assertLess(sent, count(0., 0., speed, False))
        self.assertGreater(seen[0], .48)
        self.assertGreater(seen[2], .56)                # more than ever at rest
        self.assertLess(seen[0], seen[1])
        self.assertAlmostEqual(count(0., 0., 0., False), .5, 15)
        for speed in (0., 0.), (-.3, 0.), (.3, 0.), (0., .3), (0., -.3):
            sent = sends(flow((*speed, 0.)), .1, base=True)[2][0].max()
            self.assertGreater(sent, .55)               # beside the hole it's easier, by 4/3 at the edge
            self.assertLess(sent, count(*map(abs, speed), 0.))
        self.assertAlmostEqual(count(0., 0., 0.), 2/3, 15)
        case = flow((.01, .02, .1), .3)
        beside = walls._Counts([[case]*len(walls._CHEB)], [case.plates()]*len(walls._CHEB))
        self.assertAlmostEqual(beside.most, count(.01, .02, .15), 12)    # shared drift halfway between 0 and .3 along y

    def test_a_worse_solution_says_so(self):
        """Fewer orders, or poor meshes, are off by less than what they are charged."""
        case, line = flow(**SAVED, slopes=SLOPES), walls._line
        lines = dict.fromkeys(('across', 'rough'), walls._Both((0., .5, 2., 9.), 4)), {'along': walls._Both((0., 1., 9.), 3)}
        fewer = [mock.patch.object(walls, '_TOP', .5), mock.patch.object(walls, '_TOP', 1.5)]
        meshes = [mock.patch.object(walls, '_line', lambda kind, these=these: these[kind] if kind in these else line(kind)) for these in lines]
        make = walls._Line
        solve = walls._solve

        def bent(lines, *more):                      # corners at two edges, and little inside
            found = solve(lines, *more)
            if len(lines) == 3:
                n, _, y = (v.places for v in lines)
                found = found+1e-5*np.interp(n, (0, .001, .012), (0, 1, 0))[:, None, None]*np.exp(-y*y/4)
            return found
        kinks = mock.patch.object(walls, '_solve', bent)
        ring = mock.patch.object(walls, '_Line', lambda edges, degree, more: make(edges, 3, degree+more-3))
        for find, poor in ((endless, [*meshes[:1], kinks]), (lambda case: ends(case, 'corner'), meshes), (lambda case: ends(case, 'base'), [ring])):
            best, most = find(case), 0.
            for change in (*fewer, *poor):
                with change:
                    found, off = find(case)
                for a, b, c, d in zip(found, best[0], off[[0, 0, 1]], best[1][[0, 0, 1]], strict=True):
                    self.assertLess(abs(a-b), c+d)
                    most = max(most, abs(a-b))
            self.assertGreater(most, 1e-6)

    def test_a_wall_that_turns_costs_more(self):
        """The block's wall leaves n = 0 by turn t y. In between the rock's speed is wrong, over the step's own slope; half of what
        that sends may leave through one half."""
        turn, case = .01, flow(**SAVED)
        wall = walls._Wall(lambda v: case, LONG)
        counts = walls._Counts([wall.flows])
        still, turned = (wall.charge(counts, v, 0).off for v in (0., turn))
        wrong = turn*.4*(SAVED['rock'][2]+SAVED['left']-SAVED['rock'][2])/math.sqrt(math.pi)
        self.assertGreater((turned-still)[0], wrong/2)
        self.assertLess((turned-still)[0], 3*wrong)

    def test_a_turned_wall_sees_other_rock(self):
        """The rock's polynomial stays where it is as our frame turns, so its speed and its place are both seen turned."""
        rng, turn = np.random.default_rng(1), 1e-5
        case = flow()._replace(rock=rng.normal(size=(2, 3, 3, 3, 3)))
        speed = lambda at, side: np.einsum('cijk,i,j,k->c', case.rock[side], *(v**np.arange(3) for v in at))
        for x, along, c in np.ndindex(2, 2, 3):
            sizes = [np.zeros(len(at := rng.uniform(-2, 2, (60, 3)))) for _ in (0, 1)]
            if not along:
                at[:, 1] = 0.                       # each place of a wall has its own
            for (where, _, component, powers), v in ((v[:4], v[4]) for v in walls._small([case], turn, x, bool(along))):
                if component == c and where in (0, 1):
                    sizes[where] += v*np.prod(np.abs(at)**powers, 1)
            roll = np.eye(3)
            roll[[x, 2], [2, x]] = turn, -turn
            for side in (0, 1):
                for v, most in zip(at, sizes[side], strict=True):
                    self.assertLess(abs((roll.T@speed(roll@v, side)-speed(v, side))[c]), most*(1+1e-3))

    def test_the_turn_hides_nothing_that_grows_along_the_wall(self):
        """One end of a wall sees our frame turn the other way, so no part of that may be taken off what is left out anyway."""
        rng = np.random.default_rng(2)
        case = flow()._replace(rock=rng.normal(size=(2, 3, 3, 3, 3)))
        for x in 0, 1:
            sizes = [{}, {}]
            for found, way in zip(sizes, (.01, -.01), strict=True):
                for *key, v in walls._small([case._replace(begun=way)], way, x, True):
                    found[tuple(key)] = found.get(tuple(key), 0.)+v
            self.assertEqual(sizes[0].keys(), sizes[1].keys())
            for key, v in sizes[0].items():
                self.assertAlmostEqual(v, sizes[1][key], 12)

    def test_rock_that_comes_up_beside_the_base_costs_more(self):
        down, up = (ends(flow((0., w, .118), .236, .066), 'base')[1] for w in (.02, -.02))
        self.assertGreater(min(up-down), .02*2/math.sqrt(math.pi))

    def test_the_rocks_polynomial_is_the_rocks(self):
        def nodes(x, y, z):
            return 30*(1+x*z), 60*(1+y+z*z*x), 30*(z+y*y)
        still = lambda right, x, y, z: (0*x, 0*x, 0*x)
        inside = rock(nodes)
        for axis, up, place, half, out in (0, True, 75e3, 1, 1), (2, False, 5891e3, 0, -1):
            found = walls._flow(inside, still, axis, up, place, half, out)
            at = np.array(inside.middle)
            at[axis] += inside.step[axis]*(1 if up else -1)
            at[1], at[2-axis] = 0., place
            move = np.array([-2., -3., 1.])
            there = at.copy()
            there[axis] += (1 if up else -1)*move[0]*UNIT
            there[2-axis] += out*move[1]*UNIT
            there[1] += move[2]*UNIT
            want = np.ravel(inside.rock(*(np.array([v]) for v in there), None))*float(walls.DURATION)/UNIT
            have = np.einsum('cijk,i,j,k->c', found.rock[1], *(v**np.arange(3) for v in move))
            for a, b in zip(have, (want[axis]*(1 if up else -1), want[2-axis]*out, want[1]), strict=True):
                self.assertAlmostEqual(a, b, 12)

    def test_edges_and_sides_are_put_together(self):
        """Each face, its sign and its size, by finite differences for the wall and its edges."""
        record, beyond, near, found = saved('x+')
        turn, contrast = -3e-6, float(walls._q(record['T_R'])-walls._q(record['T_L']))
        case = walls._flow(beyond.interior, beyond.plates, 0, True, FAR/2, 1)
        wall, corner = (true(case, .12*k, size=4.5+1.5*(k == 1), edge=edge)[0] for k, edge in ((1, None), (2, 'corner')))
        left, right, between = C*contrast*D*(FAR*(wall+turn*np.array([.25, .25, .4*case.seam/math.sqrt(4*math.pi)]))+UNIT*corner)
        warm = [beyond.warmed(dict(wall='x+', span_m=(0., FAR), y_m=y))[0] for y in ((-FAR, 0.), (0., FAR))]
        strip = C*KELVIN*math.sqrt(D/math.pi)*.4*case.seam*UNIT*FAR
        for y, cold, hot in zip(FACES, (left, between, right-between), (warm[0]-strip, strip, warm[1]), strict=True):
            self.assertAlmostEqual(found['x+', 0., y].contrast_j/cold, 1, 2)
            self.assertAlmostEqual(found['x+', 0., y].heating_j/hot, 1, 1)
        self.assertAlmostEqual(sum(found['x+', 0., y].heating_j for y in FACES)/sum(warm), 1, 12)
        self.assertGreater(left, 0)
        self.assertLess(right, 0)

    def test_what_a_face_can_be_off_and_what_surely_went_through_it(self):
        """The same heat, booked from its first owner to its second, and faces of two parts or without the trench."""
        record, beyond, near, known = saved('x+')
        near, far = near[3:], [dict(target=t, wall='y+', x_m=v, z_m=(0., FAR)) for t, v in (('y', LOW), ('y', HIGH))]
        far.append(dict(target=near[0]['target'], wall='x+', span_m=(0., FAR), y_m=(-FAR, -60e3)))
        for out in (1, -1):
            beyond.error_j.clear()
            warm = {}
            for patch in far:
                warm[patch['target']] = warm.get(patch['target'], 0.)+beyond(patch)
            missed = near[0]['target']
            beyond.error_j[missed] += 1e13           # what the trench may do there
            faces = [v['target'] for v in near]+['y']
            parts = {f: known.get(f, walls.Known(0., 0., 0., 0.)) for f in faces}
            booked = {'W': {f: Q(out*(v.contrast_j+v.heating_j+(warm[f] if f == 'y' else 0.))) for f, v in parts.items()}}
            booked['W'][missed] += out*Q(10**15)
            owners = dict.fromkeys(faces, (None, (('in', 1), ('out', -1))[::out]))
            with mock.patch.object(walls, 'known_walls', return_value={f: known[f] for f in faces[:-1]}):
                terms, scales = walls.wall_terms('one', record, beyond, near, far, booked, owners, {'in': 0})
            self.assertEqual(set(scales), set(faces))
            for f, v in parts.items():
                term, error = terms['one', 'wall', f]['field'], beyond.error_j.get(f, 0.)
                self.assertTrue(term.bound)
                self.assertAlmostEqual((float(term.interval_j)-1e15*(f == missed))/(v.error_j or 1e9), int(f != 'y'), 3 if f != missed else -1)
                size = abs(v.contrast_j)+abs(v.heating_j+(warm[f] if f == 'y' else 0.))
                trench = 1e13 if f == missed else (error if f == 'y' else 0.)
                self.assertAlmostEqual((size-float(scales[f]))/(v.error_j+trench), 1, 6)

    def test_the_strips_heating(self):
        """Against finite differences, for rock that moves to the wall or along it faster than any does, that heats by the left or
        the right as much as it likes, and for strips of any width."""
        h, m = .1, 60
        x, steps = (np.arange(2*m)-m+.5)*h, math.ceil(1/(.2*h*h))
        n, y = np.meshgrid(x, x, indexing='ij')
        record, limits = trench(), []
        for turn, speed, along, left, right in ((3e-6, .3, 0., 1, 1), (3e-6, .3, 0., 1, .4), (3e-6, .3, 0., 0, 1), (3e-7, 0., .242, 0, 1),
                                                (1e-7, 0., .12, 0, 1), (3e-8, 0., .12, 0, 1), (3e-6, 0., -.3, 1, -1), (3e-8, .6, .4, 0, 1), (3e-6, 0., 0., 1, 1)):
            seam, warm, want = 6191e3*turn/UNIT, np.zeros_like(n), 0.
            nothing = [(np.zeros(3), 0., 0.)]*2, walls._Counts([[flow((speed, 0., along+seam))]*len(walls._CHEB)])
            for k in range(steps):
                t = (k+.5)/steps
                rate = (n < 0)*(left+(right-left)*np.clip((y-seam*t)/h+.5, 0, 1))
                for axis, v in (0, speed), (1, along+seam):
                    on = np.pad(np.diff(warm, axis=axis)/h, [(1, 1) if a == axis else (0, 0) for a in (0, 1)])
                    if not axis:
                        want -= np.interp(seam*t, np.r_[0, x[m:]], np.r_[0, np.cumsum(on[m, m:])*h-h*on[m, m:]/2])/steps
                    rate = rate+np.diff(on, axis=axis)/h-v*(n < 0)*(np.take(on, range(1, 2*m+1), axis)+np.take(on, range(2*m), axis))/2
                warm = warm+rate/steps
            power = POWER*np.array([left, right])[:, None]*np.ones((2, 2, 2))
            beyond = contact_outer.Beyond(record, rock(even(speed*UNIT, along*UNIT, 0.), power), plates=contact_outer.rigid(record, 68., -turn), entry_k=0.)
            with mock.patch.object(walls, '_side', return_value=nothing):
                found = walls.known_walls(record, beyond, [dict(target=y, wall='x+', span_m=(0., FAR), y_m=y) for y in FACES])[FACES[1]]
            want *= C*KELVIN*UNIT*UNIT*FAR
            with self.subTest(turn=turn, speed=speed, along=along, left=left, right=right):
                self.assertLess(abs(found.heating_j-want), found.heating_error_j)
            limits.append(found.heating_error_j/want)
            if speed or along:         # what else is charged holds the rest, even if `Beyond.warmed` is right
                exact = lambda patch, warmed=beyond.warmed: (warmed(patch)[0], 0.)
                with mock.patch.object(walls, '_side', return_value=nothing), mock.patch.object(contact_outer.Beyond, 'warmed', lambda _, patch: exact(patch)):
                    found = walls.known_walls(record, beyond, [dict(target=y, wall='x+', span_m=(0., FAR), y_m=y) for y in FACES])[FACES[1]]
                self.assertLess(abs(found.heating_j-want), found.heating_error_j)
        self.assertLess(limits[-1], .01)
        self.assertLess(max(limits[:6]), 6)

    def test_rock_that_cools_takes_heat_through_the_strip(self):
        nothing, found = [(np.zeros(3), 0., 0.)]*2, []
        for power in POWER, -POWER:
            beyond = contact_outer.Beyond(trench(), rock(even(.1*UNIT, 0., 0.), power), plates=contact_outer.rigid(trench(), 68., -3e-6), entry_k=0.)
            with mock.patch.object(walls, '_side', return_value=(nothing, walls._Counts([[flow((.1, 0., 0.))]*len(walls._CHEB)]))):
                found.append(walls.known_walls(trench(), beyond, [dict(target=y, wall='x+', span_m=(0., FAR), y_m=y) for y in FACES]))
        for face in FACES:
            warmer, cooler = (v[face] for v in found)
            self.assertNotEqual(warmer.heating_j, 0)
            self.assertAlmostEqual(cooler.heating_j/warmer.heating_j, -1, 9)
            self.assertAlmostEqual(cooler.heating_error_j/warmer.heating_error_j, 1, 9)

    def test_the_strip_can_be_off_by_what_is_near(self):
        """What is off near y = 0 can all be there, so a share of 4 km isn't enough. If only the right plate goes through the wall, y = 0
        gets half of what that does, and the share doesn't hold the other half. What strays or enters isn't in proportion, either."""
        record, slow, nothing = trench(), .02, [(np.zeros(3), 0., 0.)]*2
        turning, wide = contact_outer.rigid(record, 68., -3e-6), 6191e3*3e-6
        plates = lambda right, *at: (0*at[0]+right*slow*UNIT, *turning(right, *at)[1:])

        def off(beyond, speed=0., wall='x+', span=(0., FAR)):
            with mock.patch.object(walls, '_side', return_value=(nothing, walls._Counts([[flow((speed, 0., 0.))]*len(walls._CHEB)]))):
                return walls.known_walls(record, beyond, [dict(target=y, wall=wall, span_m=span, y_m=y) for y in FACES])[FACES[1]].heating_error_j
        beyond = contact_outer.Beyond(record, rock(even(0., 0., 0.), POWER), plates=plates, entry_k=0.)
        share = wide/4e3*beyond.warmed(dict(wall='x+', span_m=(0., FAR), y_m=(0., 4e3)))[1]
        half = C*KELVIN*UNIT*wide*FAR*slow/32
        self.assertGreater(half, share)
        # The mean of both bands is off by a half, and either band by four if the speeds past y = 0 are all the other way.
        self.assertGreater(off(beyond, slow), 9*half+share)
        with mock.patch.object(contact_outer, '_strays', lambda *_: 0.), mock.patch.object(walls, '_strays', lambda *_: 0.):
            none = off(beyond, slow)
        volume = contact_outer._strays([0., 0., 0.], (FAR, wide))
        self.assertGreater(off(beyond, slow)-none, C*KELVIN*volume/2)
        # The smaller of both bounds, each by itself: `Beyond.warmed` has one or the other. And half of what the bands differ.
        unit, found = C*KELVIN*UNIT*wide*FAR, {}
        for name, heat, narrow, speed in ('metre', 0., 1e30, .6), ('fast', 0., 0., .6), ('band', 0., 0., .02), ('still', 0., 0., 0.), ('differ', unit, 0., 0.):
            warmed = lambda _, patch, heat=heat, narrow=narrow: (math.copysign(heat, sum(patch['y_m'])), narrow if np.ptp(patch['y_m']) < 1e3 else 0.)
            with mock.patch.object(contact_outer.Beyond, 'warmed', warmed):
                found[name] = off(beyond, speed)
        self.assertGreater(found['metre']-found['fast'], 2*.6*unit)
        self.assertLess(found['band'], .02/8*unit)
        self.assertAlmostEqual((found['differ']-found['still'])/unit, 1, 6)
        inside, add = rock(lambda x, y, z: (30*np.maximum(-y, 0)*(1-x)/2, 0*x, 0*x), POWER), []
        for entry in 0., 50.:
            beyond = contact_outer.Beyond(record, inside, plates=turning, entry_k=entry)
            add.append((off(beyond, 0., 'z+', LOW), beyond.warmed(dict(wall='z+', span_m=LOW, y_m=(-3e-6*LOW[1], 0.)))[1]))
        self.assertAlmostEqual((add[1][0]-add[0][0])/(add[1][1]-add[0][1]), 1, 6)

    def test_no_contrast_no_heat_and_which_edge(self):
        record = trench()
        record['T_R'] = record['T_L']
        beyond = contact_outer.Beyond(record, rock(even(0., 34., 0.), np.full((2, 2, 2), POWER)),
                                      plates=contact_outer.rigid(record, 68., -3e-6), entry_k=0.)
        nothing = np.ones(3), np.full(2, .1), None
        for wall, spans, kinds in (('z+', (LOW, HIGH), ['base', 'corner']), ('x+', ((-FAR, 0.), (0., FAR)), ['corner']*2)):
            used = []
            with (mock.patch.object(walls, '_base', side_effect=lambda *_: used.append('base') or nothing),
                  mock.patch.object(walls, '_corner', side_effect=lambda *_: used.append('corner') or nothing)):
                found = walls.known_walls(record, beyond, [dict(target=(v, y), wall=wall, span_m=v, y_m=y) for v in spans for y in FACES])
            self.assertEqual(used, kinds)
            for known in found.values():
                self.assertEqual(known[:2], (0., 0.))
                self.assertNotEqual(known.heating_j, 0)

    def test_nobody_said_how_warm_the_rock_below_is(self):
        record = trench()
        faces = [dict(target=y, wall='z+', span_m=LOW, y_m=y) for y in FACES]
        unknown = contact_outer.Beyond(record, rock(even(0., 0., 0.), np.full((2, 2, 2), POWER)),
                                       plates=contact_outer.rigid(record, 0., 0.))
        nothing = [(np.ones(3), .1, .1)]*2, walls._Counts([[flow()]*len(walls._CHEB)])
        booked = {'W': dict.fromkeys(FACES, Q(0))}
        owners = dict.fromkeys(FACES, (None, (('in', 1), ('out', -1))))
        with mock.patch.object(walls, '_side', return_value=nothing):
            terms, scales = walls.wall_terms('one', record, unknown, faces, [], booked, owners, {'in': 0})
        for y in FACES:
            self.assertIsNone(terms['one', 'wall', y]['field'].interval_j)
            self.assertIsNone(scales[y])


def _sleep_worker(conn, delay_s):
    import time
    time.sleep(delay_s)
    conn.send(('ok', ([], (np.zeros(3), 0.0, 0.0, 0.0))))
    conn.close()


class ParallelWallsTests(unittest.TestCase):
    """Focused checks for optional collect-time parallel wall workers (#138)."""

    def _strided_interior(self, *, vx=0., vy=34., vz=0., power=POWER):
        from atlas_tectonics._private.integration.heat.contact_interior import Interior, _node_views
        from atlas_tectonics._private.integration.heat.contact_layer import DURATION

        base = rock(even(vx, vy, vz), np.full((2, 2, 2), power))
        s = float(DURATION)
        local = np.zeros((5, 5, 5, 3), dtype=float)
        local[..., 2] = vx / s
        local[..., 0] = vy / s
        local[..., 1] = vz / s
        world = local.transpose(2, 0, 1, 3)[..., [2, 0, 1]]
        obj = object.__new__(Interior)
        obj.middle = base.middle
        obj.step = base.step.copy()
        obj._world = world
        obj.nodes = _node_views(world)
        obj.power = np.ascontiguousarray(base.power.transpose(1, 2, 0)).transpose(2, 0, 1)
        return obj

    def _fake_machine(self, *, cores=4, available_gib=16):
        return {
            'physical_cores': cores,
            'logical_cpus': cores,
            'load_percent': 0.0,
            'busy_cores': 0.0,
            'available_bytes': available_gib << 30,
            'total_bytes': (available_gib + 4) << 30,
        }

    def _assert_raw_side_equal(self, got, want):
        import struct

        g_ends, g_counts = got
        w_ends, w_counts = want
        self.assertEqual(len(g_ends), len(w_ends))
        for gh, wh in zip(g_ends, w_ends, strict=True):
            self.assertEqual(len(gh), len(wh))
            for ga, wa in zip(gh, wh, strict=True):
                self.assertEqual(np.asarray(ga, dtype=np.float64).tobytes(), np.asarray(wa, dtype=np.float64).tobytes())
        self.assertEqual(np.asarray(g_counts.others, dtype=np.float64).tobytes(),
                         np.asarray(w_counts.others, dtype=np.float64).tobytes())
        self.assertEqual(struct.pack('ddd', g_counts.own, g_counts.most, g_counts.bent),
                         struct.pack('ddd', float(w_counts.own), float(w_counts.most), float(w_counts.bent)))

    def _known_bytes(self, known):
        import struct

        head = (
            struct.pack('ddd', float(known.contrast_j), float(known.contrast_error_j), float(known.heating_j)),
            None if known.heating_error_j is None else struct.pack('d', float(known.heating_error_j)),
        )
        return head, None if known.since_birth is None else self._known_bytes(known.since_birth)

    def test_rigid_picklable_and_interior_strides_preserved(self):
        import pickle

        record = trench()
        fn = contact_outer.rigid(record, 68., -3e-6)
        restored = pickle.loads(pickle.dumps(fn))
        x, y, z = np.array([6e6, 6.1e6]), np.array([-1e3, 2e3]), np.array([0., 1e4])
        for right in (0, 1):
            for a, b in zip(fn(right, x, y, z), restored(right, x, y, z), strict=True):
                np.testing.assert_array_equal(a, b)
        interior = self._strided_interior()
        unpacked = walls._unpack_interior(walls._pack_interior(interior))
        self.assertEqual(unpacked._world.strides, interior._world.strides)
        self.assertEqual(unpacked.power.strides, interior.power.strides)
        np.testing.assert_array_equal(unpacked._world, interior._world)
        np.testing.assert_array_equal(unpacked.power, interior.power)

    def test_real_policy_spawn_birth_and_later_byte_parity(self):
        import os
        import pickle
        from threadpoolctl import threadpool_limits
        from atlas_shared.execution.budgets import WorkBudget
        from atlas_shared.machine import resources_monitor

        record = trench()
        i0 = self._strided_interior(vx=0., vy=34., vz=0.)
        i1 = self._strided_interior(vx=5., vy=28., vz=2.)
        p0 = contact_outer.rigid(record, 68., -3e-6)
        p1 = contact_outer.rigid(record, 52., -2.5e-6)
        one_wall = [dict(target=('x+', y), wall='x+', span_m=(0., FAR), y_m=y) for y in FACES]
        with threadpool_limits(limits=1):
            # 1) Birth (count == 1) with REAL unmocked resources_gate.setting(machine) in adaptive mode
            beyond_birth = contact_outer.Beyond(record, i0, plates=p0, entry_k=0.)
            captured_birth = []
            orig_side = walls._side

            def capture_side(*args, **kwargs):
                out = orig_side(*args, **kwargs)
                captured_birth.append(out)
                return out

            with mock.patch.object(walls, '_side', side_effect=capture_side):
                serial_birth = walls.known_walls(record, beyond_birth, one_wall)
            serial_side = captured_birth[0]
            budget = WorkBudget(8 << 30, rss_cap_bytes=16 << 30)
            session = walls._WallSession(budget)
            env = {'ATLAS_RESOURCES': '', 'RUNQ_TICKET_CORES': '4'}
            order = []
            with (mock.patch.dict(os.environ, env, clear=False),
                  mock.patch.object(resources_monitor, 'launch_load', side_effect=lambda *a, **k: order.append('load') or 0.0),
                  mock.patch.object(resources_monitor, 'reading', side_effect=lambda load=0.0, **k: order.append(('reading', load)) or self._fake_machine(cores=4, available_gib=16)),
                  mock.patch.object(resources_monitor, 'process_rss', side_effect=lambda: order.append('rss') or (200 << 20, 200 << 20)),
                  mock.patch.object(walls, 'WALL_WORKER_BYTES', 64 << 20),
                  mock.patch.object(walls, 'WALL_PARENT_DELTA_BYTES', 64 << 20)):
                try:
                    par_birth = walls.known_walls(record, beyond_birth, one_wall, session=session)
                finally:
                    session.close()
            self.assertEqual(session.spawned_walls, ['x+'])
            self.assertEqual(order[:3], ['load', ('reading', 0.0), 'rss'])
            self.assertEqual(order.count('load'), 1)
            self.assertEqual(budget.reserved_bytes, 0)
            self._assert_raw_side_equal(session._results['x+'], serial_side)
            for key in serial_birth:
                self.assertEqual(self._known_bytes(par_birth[key]), self._known_bytes(serial_birth[key]))

            # 2) Verify real unmocked resources_gate.setting(machine) in manual mode as well
            session_m = walls._WallSession(budget)
            with (mock.patch.dict(os.environ, {'ATLAS_RESOURCES': 'manual,cores=4,memory_gib=12'}, clear=False),
                  mock.patch.object(resources_monitor, 'launch_load', return_value=0.0),
                  mock.patch.object(resources_monitor, 'process_rss', return_value=(200 << 20, 200 << 20)),
                  mock.patch.object(resources_monitor, 'reading', return_value=self._fake_machine(cores=4, available_gib=16)),
                  mock.patch.object(walls, 'WALL_WORKER_BYTES', 64 << 20)):
                room_for_m, core_room_m, _ = session_m._observe()
                room_m = room_for_m(64 << 20)
            self.assertIsNotNone(room_m)
            self.assertEqual(core_room_m, 3)
            self.assertTrue(room_m['admit_open'](2))

            # 3) Later (count == 2, both windows) via _side_worker + pickle under fast parts((1., 2))
            record_later = dict(record, age=1)
            beyond_later = contact_later_far_walls.LaterBeyond(
                record_later, i1, (i0,), turns=(0., -3e-6, -5.5e-6), plates=(p0, p1), entry_k=0.,
            )
            with (parts((1., 2)),
                  mock.patch.object(walls, '_FIRST', walls._Birth(walls._CHANGE, -1.5)),
                  mock.patch.object(walls, '_corner', return_value=(np.zeros(3), np.zeros(2), None))):
                captured_later = []
                orig_side2 = walls._side
                with mock.patch.object(walls, '_side', side_effect=lambda *a, **k: (captured_later.append(r := orig_side2(*a, **k)), r)[1]):
                    serial_later = walls.known_walls(record_later, beyond_later, one_wall)
                serial_later_side = captured_later[0]
                packed_later = [(walls._pack_interior(i), p) for i, p in ((i0, p0), (i1, p1))]
                roundtrip = pickle.loads(pickle.dumps(packed_later))
                sent = []
                conn = SimpleNamespace(send=sent.append, close=lambda: None)
                walls._side_worker(conn, roundtrip, 0, True)
                tag, payload = pickle.loads(pickle.dumps(sent[0]))
                self.assertEqual(tag, 'ok')
                ends, (others, own, most, bent) = payload
                rebuilt = (ends, SimpleNamespace(others=others, own=own, most=most, bent=bent))
                self._assert_raw_side_equal(rebuilt, serial_later_side)
                session2 = walls._WallSession(budget)
                session2._results['x+'] = rebuilt
                try:
                    par_later = walls.known_walls(record_later, beyond_later, one_wall, session=session2)
                finally:
                    session2.close()
            for key in serial_later:
                self.assertEqual(self._known_bytes(par_later[key]), self._known_bytes(serial_later[key]))

    def test_the_collars_helpers_change_no_bit_and_leave_nothing(self):
        import multiprocessing
        import os
        from atlas_tectonics.integration.resources import CancelledError
        from atlas_shared.execution.budgets import WorkBudget
        from atlas_shared.machine import resources_monitor
        from atlas_tectonics._private.integration.heat import contact_field
        from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet
        from atlas_tectonics._private.integration.heat.contact_tiles import FixedTiles

        record, turn = trench(), -3e-6
        interior = self._strided_interior(vx=5., vy=28., vz=2.)
        corners = np.array([[6.0e6, 0., 1e4], [6.1e6, 0., 1e4], [6.1e6, 0., 9e4], [6.0e6, 0., 9e4]])
        patch = dict(kind='wall', wall='x+', y_m=(-1e4, None), span_m=(0., FAR), window=(0, 1), key='x')

        def solve(cancel=None, **faster):
            tiles = FixedTiles({'tile': (corners, [('left', 1), ('right', -1)])}, {'left': 0, 'right': 4}, None)
            got = contact_field.solve(
                sheet.field_record(record), prior=None, since=0, top_m=68., turned=lambda f: f*turn, inner=sheet,
                rock=interior.rock, patches=[patch], watch=tiles, lease=mock.Mock(), cancel=cancel, degree=2, asks=tiles.asks, **faster)
            return [np.asarray(v).tobytes() for v in (got.profile['change'], *got.profile['need'].values())], got.patches, tiles.windows

        two_steps = mock.patch.object(contact_field, '_FIRST', .5)
        two_steps.start()
        self.addCleanup(two_steps.stop)
        sheet = BirthSheet(interior, record, None, incoming=lambda *at: 0.)
        alone, budget, seen = solve(), WorkBudget(8 << 30, rss_cap_bytes=16 << 30), []
        with (mock.patch.dict(os.environ, {'ATLAS_RESOURCES': '', 'RUNQ_TICKET_CORES': '8'}, clear=False),
              mock.patch.object(walls, 'FIELD_ANSWER_BYTES', 1 << 20),             # so that the queue fills and refills
              mock.patch.object(resources_monitor, 'launch_load', return_value=0.),
              mock.patch.object(resources_monitor, 'reading', return_value=self._fake_machine(cores=8)),
              mock.patch.object(resources_monitor, 'process_rss', return_value=(200 << 20, 200 << 20))):
            session = walls._WallSession(budget)
            with session.field_helpers(sheet, 0) as faster:
                self.assertEqual(session._observe()[1], 0)              # four helpers and four threads leave the walls none
                self.assertEqual(solve(**faster), alone)
                self.assertEqual((budget.reserved_bytes, session._observe()[1]), (0, 4))        # the helpers went by themselves
            self.assertEqual(session._observe()[1], 7)

            broken = BirthSheet(interior, record, None)
            broken.left = None
            for sheet_, cancel, error in (broken, None, TypeError), (sheet, lambda: bool(seen), CancelledError):
                session = walls._WallSession(budget, cancel)
                with self.assertRaises(error), session.field_helpers(sheet_, 0) as faster:
                    seen.append(budget.reserved_bytes)
                    solve(**faster)
                self.assertGreater(seen.pop(), 0)
                self.assertEqual((budget.reserved_bytes, session._field_cores, multiprocessing.active_children()), (0, 0, []))

    def test_near_only_standin_interior_fallbacks_and_parent_gate(self):
        import os
        from atlas_shared.execution.budgets import WorkBudget
        from atlas_shared.machine import resources_gate, resources_monitor

        record = trench()
        interior = self._strided_interior()
        beyond = contact_outer.Beyond(record, interior, plates=contact_outer.rigid(record, 68., -3e-6), entry_k=0.)
        patches = [dict(target=y, wall='x+', span_m=(0., FAR), y_m=y) for y in FACES]
        nothing = ([(np.zeros(3), 0., 0.)]*2, walls._Counts([[flow()]*len(walls._CHEB)]))

        # 1) Stand-in interior lacking to_saved stays serial cleanly (regression for resource_restart stand-in).
        standin_moves = [(SimpleNamespace(), contact_outer.rigid(record, 68., -3e-6))]
        session_si = walls._WallSession(WorkBudget(8 << 30))
        with (mock.patch.object(walls, '_side', return_value=nothing) as mock_side,
              mock.patch.object(session_si, '_spawn_one', side_effect=AssertionError('must stay serial'))):
            try:
                out_si = session_si.collect(standin_moves, ['x+'])
            finally:
                session_si.close()
        self.assertEqual(list(out_si.keys()), ['x+'])
        self.assertEqual(mock_side.call_count, 1)

        # 2) Bad ATLAS_RESOURCES raises ResourcesRefused rather than being silently swallowed.
        session_bad = walls._WallSession(WorkBudget(8 << 30))
        with (mock.patch.dict(os.environ, {'ATLAS_RESOURCES': 'bogus'}, clear=False),
              mock.patch.object(resources_monitor, 'launch_load', return_value=0.0),
              mock.patch.object(resources_monitor, 'reading', return_value=self._fake_machine(cores=4, available_gib=16))):
            with self.assertRaises(resources_gate.ResourcesRefused):
                session_bad._observe()

        # 3) Missing budget, missing process_rss, 1-core booking, low RAM -> 0 spawns.
        for budget, rss, machine in (
            (None, (100 << 20, 100 << 20), self._fake_machine(cores=4, available_gib=16)),
            (WorkBudget(8 << 30), None, self._fake_machine(cores=4, available_gib=16)),
            (WorkBudget(8 << 30), (100 << 20, 100 << 20), self._fake_machine(cores=1, available_gib=16)),
            (WorkBudget(8 << 30, rss_cap_bytes=512 << 20), (400 << 20, 400 << 20), self._fake_machine(cores=4, available_gib=1)),
        ):
            session = walls._WallSession(budget)
            env = {'ATLAS_RESOURCES': f'manual,cores={machine["physical_cores"]},memory_gib=1'}
            with (mock.patch.dict(os.environ, env, clear=False),
                  mock.patch.object(resources_monitor, 'launch_load', return_value=0.0),
                  mock.patch.object(resources_monitor, 'process_rss', return_value=rss),
                  mock.patch.object(resources_monitor, 'reading', return_value=machine),
                  mock.patch.object(walls, '_side', return_value=nothing),
                  mock.patch.object(session, '_spawn_one', side_effect=AssertionError('must stay serial'))):
                try:
                    walls.known_walls(record, beyond, patches, session=session)
                finally:
                    session.close()

        # 4) fits_now == False while a child is active -> parent waits & reaps;
        # once active empties, parent immediately runs funded serial path without waiting.
        budget = WorkBudget(8 << 30)
        session = walls._WallSession(budget)
        waits = []
        fake_child = SimpleNamespace(wall='x+', conn=object(), done=False, error=None, result=('ok', None))

        def child_poll():
            if len(waits) >= 1:
                fake_child.done = True
                return True
            return False

        fake_child.poll = child_poll
        session._active['x+'] = fake_child
        room_no_fit = {'admit_open': lambda _: False, 'fits_now': lambda _: False}
        parent_ran = []
        with (mock.patch.object(session, '_observe', return_value=(lambda _: room_no_fit, 0, 100 << 20)),
              mock.patch.object(walls, '_wait_conns', side_effect=lambda conns, timeout: waits.append(timeout)),
              mock.patch.object(walls, '_side', side_effect=lambda *a, **k: parent_ran.append(a[1]) or ('p', None))):
            try:
                out = session.collect([(interior, contact_outer.rigid(record, 68., -3e-6))], ['x+', 'z+'])
            finally:
                session.close()
        self.assertEqual(len(waits), 1)
        self.assertEqual(waits[0], walls._WALL_POLL_TIMEOUT_S)
        self.assertEqual(parent_ran, [2])
        self.assertEqual(list(out.keys()), ['x+', 'z+'])

    def test_shutdown_custody_timeout_all_stopped_drain_and_cancel(self):
        import gc
        import multiprocessing
        import threading
        import time
        from atlas_shared.execution.budgets import WorkBudget, _admit_budgets, _release
        from atlas_tectonics.integration.parallel import dispatch
        from atlas_tectonics.integration.resources import CancelledError

        # 1) Stop running spawned worker via _stop_all_children(active) with NO failure arg; 0 live & 0 reserved.
        budget = WorkBudget(4 << 30)
        session = walls._WallSession(budget)
        charged = _admit_budgets(64 << 20, budget, category='s8-wall-worker', _optional=True)
        self.assertIsNotNone(charged)
        ctx = multiprocessing.get_context('spawn')
        p_conn, c_conn = ctx.Pipe(duplex=False)
        proc = ctx.Process(target=_sleep_worker, args=(c_conn, 30.0))
        proc.start()
        c_conn.close()
        session._active['x+'] = walls._WallChild('x+', proc, p_conn, charged, 64 << 20)
        calls = []
        orig_stop = dispatch._stop_all_children

        def spy_stop(*args, **kwargs):
            calls.append((len(args), kwargs))
            return orig_stop(*args, **kwargs)

        t0 = time.monotonic()
        with mock.patch.object(dispatch, '_stop_all_children', side_effect=spy_stop):
            session.close()
        self.assertLess(time.monotonic() - t0, 5.0)
        self.assertEqual(calls, [(1, {})])
        self.assertFalse(proc.is_alive())
        self.assertEqual(budget.reserved_bytes, 0)

        # 2) Cancel while waiting in collect raises CancelledError quickly and close() cleans up.
        cancel = threading.Event()
        session_c = walls._WallSession(budget, cancel=cancel)
        charged2 = _admit_budgets(64 << 20, budget, category='s8-wall-worker', _optional=True)
        p_conn2, c_conn2 = ctx.Pipe(duplex=False)
        proc2 = ctx.Process(target=_sleep_worker, args=(c_conn2, 30.0))
        proc2.start()
        c_conn2.close()
        session_c._active['x+'] = walls._WallChild('x+', proc2, p_conn2, charged2, 64 << 20)
        timer = threading.Timer(0.15, cancel.set)
        timer.start()
        try:
            with self.assertRaises(CancelledError):
                session_c.collect([(self._strided_interior(), contact_outer.rigid(trench(), 68., -3e-6))], ['x+'])
        finally:
            timer.cancel()
            session_c.close()
        self.assertFalse(proc2.is_alive())
        self.assertEqual(budget.reserved_bytes, 0)

        # 3) Join-timeout custody: still-live sender raises in poll(), stays in _active, keeps charge across gc.collect().
        budget_t = WorkBudget(4 << 30)
        charged_t = _admit_budgets(64 << 20, budget_t, category='s8-wall-worker', _optional=True)
        alive_flag = [True]
        slow_proc = SimpleNamespace(
            pid=None,
            is_alive=lambda: alive_flag[0],
            terminate=lambda: alive_flag.__setitem__(0, False),
            kill=lambda: alive_flag.__setitem__(0, False),
            join=lambda timeout=None: None,
        )
        ready_conn = SimpleNamespace(
            poll=lambda _: True,
            recv=lambda: ('ok', ([], (np.zeros(3), 0., 0., 0.))),
            close=lambda: None,
        )
        session_t = walls._WallSession(budget_t)
        session_t._active['x+'] = walls._WallChild('x+', slow_proc, ready_conn, charged_t, 64 << 20)
        with self.assertRaises(RuntimeError):
            session_t.poll()
        self.assertIn('x+', session_t._active)
        gc.collect()
        self.assertEqual(budget_t.reserved_bytes, 64 << 20)
        session_t.close()
        self.assertFalse(alive_flag[0])
        self.assertEqual(budget_t.reserved_bytes, 0)

        # 4) All-stopped-before-release: child 1 stops, child 2 refuses -> close() raises, BOTH charges stay held after gc.
        budget_u = WorkBudget(4 << 30)
        c1_chg = _admit_budgets(64 << 20, budget_u, category='s8-wall-worker', _optional=True)
        c2_chg = _admit_budgets(64 << 20, budget_u, category='s8-wall-worker', _optional=True)
        ok_alive = [True]
        ok_proc = SimpleNamespace(
            pid=None, is_alive=lambda: ok_alive[0], terminate=lambda: ok_alive.__setitem__(0, False),
            kill=lambda: ok_alive.__setitem__(0, False), join=lambda timeout=None: None,
        )
        stuck_proc = SimpleNamespace(
            pid=None, is_alive=lambda: True, terminate=lambda: None, kill=lambda: None, join=lambda timeout=None: None,
        )
        no_conn = SimpleNamespace(poll=lambda _: False, close=lambda: None)
        session_u = walls._WallSession(budget_u)
        session_u._active['z-'] = walls._WallChild('z-', ok_proc, no_conn, c1_chg, 64 << 20)
        session_u._active['z+'] = walls._WallChild('z+', stuck_proc, no_conn, c2_chg, 64 << 20)
        with self.assertRaises(RuntimeError):
            session_u.close()
        self.assertEqual(len(session_u._active), 2)
        del session_u
        gc.collect()
        self.assertEqual(budget_u.reserved_bytes, 128 << 20)
        _release(c1_chg, 64 << 20)
        _release(c2_chg, 64 << 20)

        # 5) Post-exit drain race: child already exited with valid queued payload -> poll() drains and succeeds.
        budget_d = WorkBudget(4 << 30)
        chg_d = _admit_budgets(64 << 20, budget_d, category='s8-wall-worker', _optional=True)
        exited_proc = SimpleNamespace(pid=None, is_alive=lambda: False, join=lambda timeout=None: None, exitcode=0)
        poll_seq = iter([False, True])
        racy_conn = SimpleNamespace(
            poll=lambda _: next(poll_seq),
            recv=lambda: ('ok', (['ans'], (np.ones(3), 1., 2., 3.))),
            close=lambda: None,
        )
        child_d = walls._WallChild('x+', exited_proc, racy_conn, chg_d, 64 << 20)
        self.assertTrue(child_d.poll())
        self.assertIsNone(child_d.error)
        self.assertEqual(child_d.result[0], ['ans'])
        self.assertEqual(budget_d.reserved_bytes, 0)

        # 6) Pre-launch Pipe failure releases durable charge; post-launch failure retains custody until close().
        budget_p = WorkBudget(4 << 30)
        session_p = walls._WallSession(budget_p)
        session_p._packed_moves = []
        fake_ctx_pipe = SimpleNamespace(Pipe=mock.Mock(side_effect=OSError('no handles')))
        with (mock.patch.object(walls, 'WALL_WORKER_BYTES', 64 << 20),
              mock.patch.object(walls.multiprocessing, 'get_context', return_value=fake_ctx_pipe)):
            with self.assertRaises(OSError):
                session_p._spawn_one('x+')
        self.assertEqual(session_p._active, {})
        self.assertEqual(budget_p.reserved_bytes, 0)

        class _FailAppend:
            def append(self, _):
                raise RuntimeError('post-launch bookkeeping failure')

        session_pl = walls._WallSession(budget_p)
        session_pl._packed_moves = []
        session_pl.spawned_walls = _FailAppend()
        pl_alive = [False]
        pl_proc = SimpleNamespace(
            pid=None,
            start=lambda: (setattr(pl_proc, 'pid', 424242), pl_alive.__setitem__(0, True)),
            is_alive=lambda: pl_alive[0],
            terminate=lambda: pl_alive.__setitem__(0, False),
            kill=lambda: pl_alive.__setitem__(0, False),
            join=lambda timeout=None: None,
        )
        fake_ctx_pl = SimpleNamespace(
            Pipe=lambda duplex=False: (SimpleNamespace(poll=lambda _: False, close=lambda: None), SimpleNamespace(close=lambda: None)),
            Process=lambda target, args: pl_proc,
        )
        with (mock.patch.object(walls, 'WALL_WORKER_BYTES', 64 << 20),
              mock.patch.object(walls.multiprocessing, 'get_context', return_value=fake_ctx_pl)):
            with self.assertRaises(RuntimeError):
                session_pl._spawn_one('x+')
        self.assertIn('x+', session_pl._active)
        self.assertEqual(budget_p.reserved_bytes, 64 << 20)
        session_pl.close()
        self.assertFalse(pl_alive[0])
        self.assertEqual(budget_p.reserved_bytes, 0)

    def test_prefetch_birth_real_worker_byte_parity_and_none_admitted(self):
        import os
        from threadpoolctl import threadpool_limits
        from atlas_shared.execution.budgets import WorkBudget
        from atlas_shared.machine import resources_monitor

        record = trench()
        i0 = self._strided_interior(vx=0., vy=34., vz=0.)
        p0 = contact_outer.rigid(record, 68., -3e-6)
        one_wall = [dict(target=('x+', y), wall='x+', span_m=(0., FAR), y_m=y) for y in FACES]
        beyond_birth = contact_outer.Beyond(record, i0, plates=p0, entry_k=0.)
        moves = walls._wall_moves(beyond_birth)
        with threadpool_limits(limits=1):
            captured = []
            orig_side = walls._side
            with mock.patch.object(walls, '_side', side_effect=lambda *a, **k: (captured.append(r := orig_side(*a, **k)), r)[1]):
                serial_birth = walls.known_walls(record, beyond_birth, one_wall)
            serial_side = captured[0]

            # 1) Birth real early-worker prefetch -> collect adopts without re-packing, byte parity, 0 leaked bytes.
            budget = WorkBudget(8 << 30, rss_cap_bytes=16 << 30)
            session = walls._WallSession(budget)
            env = {'ATLAS_RESOURCES': '', 'RUNQ_TICKET_CORES': '4'}
            with (mock.patch.dict(os.environ, env, clear=False),
                  mock.patch.object(resources_monitor, 'launch_load', return_value=0.0),
                  mock.patch.object(resources_monitor, 'reading', return_value=self._fake_machine(cores=4, available_gib=16)),
                  mock.patch.object(resources_monitor, 'process_rss', return_value=(200 << 20, 200 << 20)),
                  mock.patch.object(walls, 'WALL_WORKER_BYTES', 64 << 20),
                  mock.patch.object(walls, 'WALL_POST_SOLVE_DELTA_BYTES', 64 << 20),
                  mock.patch.object(walls, 'WALL_PARENT_DELTA_BYTES', 64 << 20)):
                try:
                    session.prefetch(moves, ['x+'])
                    self.assertEqual(session.spawned_walls, ['x+'])
                    self.assertIn('x+', session._active)
                    with mock.patch.object(walls, '_pack_interior', side_effect=AssertionError('must reuse packed moves')):
                        par_birth = walls.known_walls(record, beyond_birth, one_wall, session=session)
                finally:
                    session.close()
            self.assertEqual(session.spawned_walls, ['x+'])
            self.assertEqual(budget.reserved_bytes, 0)
            self._assert_raw_side_equal(session._results['x+'], serial_side)
            for key in serial_birth:
                self.assertEqual(self._known_bytes(par_birth[key]), self._known_bytes(serial_birth[key]))

            # 2) "None admitted" early under 1-core room -> collect() still runs normal parallel walls.
            session2 = walls._WallSession(budget)
            with (mock.patch.dict(os.environ, env, clear=False),
                  mock.patch.object(resources_monitor, 'launch_load', return_value=0.0),
                  mock.patch.object(resources_monitor, 'process_rss', return_value=(200 << 20, 200 << 20)),
                  mock.patch.object(walls, 'WALL_WORKER_BYTES', 64 << 20),
                  mock.patch.object(walls, 'WALL_POST_SOLVE_DELTA_BYTES', 64 << 20),
                  mock.patch.object(walls, 'WALL_PARENT_DELTA_BYTES', 64 << 20)):
                try:
                    with mock.patch.object(resources_monitor, 'reading', return_value=self._fake_machine(cores=1, available_gib=16)):
                        session2.prefetch(moves, ['x+'])
                    self.assertEqual(session2.spawned_walls, [])
                    self.assertEqual(session2._active, {})
                    self.assertEqual(budget.reserved_bytes, 0)
                    with (mock.patch.object(resources_monitor, 'reading', return_value=self._fake_machine(cores=4, available_gib=16)),
                          mock.patch.object(walls, '_pack_interior', side_effect=AssertionError('must reuse packed moves'))):
                        par_birth2 = walls.known_walls(record, beyond_birth, one_wall, session=session2)
                finally:
                    session2.close()
            self.assertEqual(session2.spawned_walls, ['x+'])
            self.assertEqual(budget.reserved_bytes, 0)
            self._assert_raw_side_equal(session2._results['x+'], serial_side)
            for key in serial_birth:
                self.assertEqual(self._known_bytes(par_birth2[key]), self._known_bytes(serial_birth[key]))

    def test_birth_trial_prefetch_ordering_and_no_course_tight_budget_guard(self):
        import gc
        from atlas_shared.execution.budgets import WorkBudget
        from atlas_tectonics._private.integration.heat import contact_field, contact_tiles
        from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet
        from atlas_tectonics._private.integration.heat.contact_layer import birth_moving
        from .test_s8_resource_restart import _DummyInterior, _collar_box_faces

        record0 = birth_moving(
            'trench', Q(1500), Q(1600), low=Q(1500), high=Q(1600),
            inner_m=5711000, outer_m=6371000, opening=(5891000, 6191000, 300000),
        )
        faces, graph = _collar_box_faces()
        index = (set(), {}, {}, {}, {}, set())
        home = {'ext_x': 'R', 'ext_y': 'R'}
        contact = SimpleNamespace(faces=[])
        collar = {r['cell_id']: r['index'] for r in graph['cells'] if r['kind'] == 'collar'}
        s0 = _DummyInterior()
        rec_f = BirthSheet(s0, record0, None).field_record(record0)
        max_pts = contact_tiles._max_tile_points(
            contact_tiles.FixedTiles(faces, collar, None), rec_f, contact_field.DEGREE,
        )
        one_prof = contact_field.profile_upper_bytes(rec_f, contact_field.DEGREE)
        birth_above = contact_field.collar_scratch_bytes(rec_f, max_tile_points=max_pts, has_carried_rock=True)

        def make_profile(top_m):
            return dict(
                change=np.zeros((16, 16, 16), dtype=float),
                need={'x+': np.zeros((16, 8)), 'z-': np.zeros((8, 16)), 'z+': np.zeros((8, 16))},
                outer=top_m,
                degree=contact_field.DEGREE,
            )

        def fake_solve(rec, *, prior, since, top_m, turned, inner, rock, patches, watch, lease, cancel,
                       degree=contact_field.DEGREE, course=contact_field._UNSET):
            if lease is not None:
                lease.resize(contact_field.WORKSPACE)
            return contact_field.Solved({p['key']: 0. for p in patches}, make_profile(top_m))

        # 1) Normal birth (retained <= profile_lease.count): profile_lease.resize(retained) runs BEFORE prefetch
        # while WORKSPACE is still held, and _admit_more receives WALL_POST_SOLVE_DELTA_BYTES.
        budget1 = WorkBudget(contact_field.WORKSPACE + birth_above)
        birth1 = contact_tiles.BirthTrial(s0, (), lambda *_: ({}, {}), Q(100), None, None, plates='LR', budget=budget1)
        session1 = walls._WallSession(budget1)
        birth1.wall_session = session1
        seen_in_prefetch = []
        orig_prefetch = session1.prefetch

        def spy_prefetch(moves, unique_walls):
            seen_in_prefetch.append((budget1.reserved_bytes, list(unique_walls)))
            return orig_prefetch(moves, unique_walls)

        with (mock.patch.object(contact_field, 'solve', side_effect=fake_solve),
              mock.patch.object(session1, 'prefetch', side_effect=spy_prefetch)):
            birth1.solve(record0, Q(60), Q(-1, 1_000_000), contact, graph, index, home, faces, {}, stock_outlet_k={})
        retained1 = contact_field.profile_bytes(birth1.solved.profile)
        self.assertLessEqual(retained1, one_prof)
        self.assertEqual(len(seen_in_prefetch), 1)
        # During prefetch: WORKSPACE + (birth_above - one_prof) + retained1 are held.
        self.assertEqual(seen_in_prefetch[0][0], contact_field.WORKSPACE + (birth_above - one_prof) + retained1)
        self.assertEqual(seen_in_prefetch[0][1], ['x+'])
        del birth1.solved
        gc.collect()
        self.assertEqual(budget1.reserved_bytes, 0)

        # Verify WALL_POST_SOLVE_DELTA_BYTES reaches _admit_more.
        session_d = walls._WallSession(budget1)
        admit_deltas = []
        with mock.patch.object(session_d, '_admit_more', side_effect=lambda delta, **k: admit_deltas.append((delta, k))):
            session_d.prefetch([(self._strided_interior(), contact_outer.rigid(trench(), 68., -3e-6))], ['x+'])
        self.assertEqual(admit_deltas, [(walls.WALL_POST_SOLVE_DELTA_BYTES, {'parent_idle_if_all_taken': False})])

        # 2) No-course tight-budget guard (not keep_course and retained > profile_lease.count):
        # releases field_lease FIRST so exact-peak budget does NOT refuse, and skips prefetch.
        budget2 = WorkBudget(contact_field.WORKSPACE + birth_above)
        birth2 = contact_tiles.BirthTrial(_DummyInterior(), (), lambda *_: ({}, {}), Q(100), None, None, plates='LR', budget=budget2)
        session2 = walls._WallSession(budget2)
        birth2.wall_session = session2
        with (mock.patch.object(contact_field, 'solve', side_effect=fake_solve),
              mock.patch.object(contact_field, 'profile_bytes', return_value=one_prof + 128),
              mock.patch.object(session2, 'prefetch', side_effect=AssertionError('must skip prefetch when retained > profile_lease.count'))):
            birth2.solve(record0, Q(60), Q(-1, 1_000_000), contact, graph, index, home, faces, {}, stock_outlet_k={})
        del birth2.solved
        gc.collect()
        self.assertEqual(budget2.reserved_bytes, 0)

    def test_produce_refusal_after_prefetch_closes_workers_and_releases_budget(self):
        import os
        from atlas_shared.execution.budgets import WorkBudget, _ResizableLease
        from atlas_tectonics._private.integration.heat import contact_build, contact_origins, contact_tiles
        from atlas_tectonics._private.integration.heat.contact_layer import Refused
        from atlas_shared.machine import resources_monitor

        record = trench()
        i0 = self._strided_interior(vx=0., vy=34., vz=0.)
        p0 = contact_outer.rigid(record, 68., -3e-6)
        budget = WorkBudget(4 << 30, rss_cap_bytes=16 << 30)
        captured_sessions = []
        captured_procs = []

        def fake_build(row, graph, transfer_index, home, faces, cell_map, coldest, wall, **kwargs):
            session = wall['field'].wall_session
            captured_sessions.append(session)
            session.prefetch([(i0, p0)], ['x+'])
            self.assertIn('x+', session._active)
            captured_procs.append(session._active['x+'].process)
            raise Refused('refused after prefetch')

        fake_view = SimpleNamespace(cell_count=1, face_count=1, _arrays={'f.vertex': []})
        fake_mesh = SimpleNamespace(_compact=fake_view)
        fake_stage = SimpleNamespace(duration_s=1.0)
        fake_material = SimpleNamespace(conductivity_w_m_k=3.0, density_kg_m3=3000.0, heat_capacity_j_kg_k=1000.0)
        fake_origins = SimpleNamespace(
            birth_temperature_k={}, stock_outlet_k={}, end_volume_m3={}, retained_origins=(),
            history=lambda inherited: None,
        )
        layers = {
            'active': {
                'g0': {
                    'age': 0,
                    'layers': {
                        'l0': {'plates': ('L', 'R'), 'layer': {'age': 0, 'opening': True, 'kind': 'trench'}},
                    },
                },
            },
        }
        walls_arg = {'g0': {'donor_contrast_k': Q(100), 'cell_contrast_k': Q(100)}}
        env = {'ATLAS_RESOURCES': '', 'RUNQ_TICKET_CORES': '4'}
        with (mock.patch.dict(os.environ, env, clear=False),
              mock.patch.object(resources_monitor, 'launch_load', return_value=0.0),
              mock.patch.object(resources_monitor, 'reading', return_value=self._fake_machine(cores=4, available_gib=16)),
              mock.patch.object(resources_monitor, 'process_rss', return_value=(200 << 20, 200 << 20)),
              mock.patch.object(walls, 'WALL_WORKER_BYTES', 64 << 20),
              mock.patch.object(walls, 'WALL_POST_SOLVE_DELTA_BYTES', 64 << 20),
              mock.patch.object(contact_build, 'read', return_value=({}, {}, {})),
              mock.patch.object(contact_build, '_coldest', return_value=Q(100)),
              mock.patch.object(contact_origins, 'plate_birth_map', return_value={'L': Q(1500), 'R': Q(1500)}),
              mock.patch.object(contact_origins, 'step_origins', return_value=fake_origins),
              mock.patch.object(contact_tiles, 'from_stage', side_effect=lambda *a, **k: SimpleNamespace()),
              mock.patch.object(contact_build, 'build', side_effect=fake_build)):
            with _ResizableLease(budget, category='s8-produce-test') as lease:
                proved, refused, history = contact_build.produce(
                    layers, {}, mesh=fake_mesh, cell_map={},
                    transfer_index=(set(), {}, {}, {}, {}, set()),
                    triggers_by_pair=None, lease=lease, source_flow_stage=fake_stage,
                    material=fake_material, cancel=None, state={},
                    walls=walls_arg, partition=SimpleNamespace(supports=()),
                )
        self.assertEqual(proved, {})
        self.assertEqual(refused, {'g0': ['refused after prefetch']})
        self.assertIsNone(history)
        self.assertEqual(len(captured_sessions), 1)
        self.assertEqual(captured_sessions[0]._active, {})
        self.assertTrue(captured_sessions[0]._closed)
        self.assertFalse(captured_procs[0].is_alive())
        self.assertEqual(budget.reserved_bytes, 0)


if __name__ == '__main__':
    unittest.main()
