"""Rock at a collar's outer wall between the contact and y = 0 (#138)."""
from fractions import Fraction as Q
import math
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
from scipy.integrate import dblquad, quad
from scipy.special import beta, erf, erfc, gamma

from atlas_tectonics._private.integration.heat import contact_corner as K, contact_outer
from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet, CarriedSheet
from atlas_tectonics._private.integration.heat.contact_layer import DIFFUSED, HEAT_CAPACITY
from atlas_tectonics._private.integration.heat.contact_rock import CarriedRock
from atlas_tectonics._private.integration.heat.contact_streams import Streams
from tests.integration.test_contact_motion import KEY, OUT
from tests.integration.test_contact_paths import field
from tests.integration.test_contact_rock import ALONG, FAR, LAYER, SIDE, port, rock

C, D = float(HEAT_CAPACITY), float(DIFFUSED)
LINE = np.linspace(-1, 1, 5)
TOP, TURN = 70., -3e-6                              # the plates near each other by this, and the right one turns by that


def truth(left, right, inner, h=.2):
    """What the mean speeds leave out at the wall x = 0 in the last interval, by part of it, at the contact and 20 m to the
    right. All of it is solved on a grid, once with the speeds and once with their means. Lengths in sqrt(D), in the frame
    of the contact."""
    r, speeds = math.sqrt(D), np.array(np.broadcast_arrays(*map(np.atleast_1d, (left, right, inner))), float).T
    x = np.arange(-7+h/2, 7, h)
    beyond, sinks, steps, i, found = x[:, None] > 0, x < 0, int(5/h**2), len(x)//2, []
    both = np.stack([np.tile(np.where(sinks, 0., 1.), (len(x), 1))]*2)
    for left, right, inner in speeds:
        found, outer = [], np.where(sinks, left, right)
        flow = np.stack([np.where(beyond, outer, inner), np.broadcast_to(outer/2+inner/2, both[0].shape)])-right
        for k in range(steps):
            p = np.pad(both, ((0, 0), (1, 1), (1, 1)), mode='edge')
            both = both+((p[:, 2:, 1:-1]+p[:, :-2, 1:-1]+p[:, 1:-1, 2:]+p[:, 1:-1, :-2]-4*both)/h**2
                         - flow/r*(p[:, 1:-1, 2:]-p[:, 1:-1, :-2])/(2*h))/steps
            w = both[0]-both[1]
            found.append(((k+1)/steps, *np.interp([0, 20/r], x, (w[i-1]+w[i])/2)))
    return np.array(found)


def trench(flows, ports, faces, turns, tops=None):
    """Rock whose last flow is this interval's. The plates close by ``tops`` and the right one turns by ``turns``."""
    layer, angles, tops = dict(LAYER, age=len(flows)-1), np.r_[0., np.cumsum(turns)], tops or (TOP,)*len(flows)
    given = dict(incoming=lambda wall, point, part, clock: np.full(len(wall), 1550.))
    inner = CarriedSheet(flows[-1], flows[:-1], layer, None, **given) if flows[1:] else BirthSheet(flows[0], layer, None, **given)
    streams = Streams({}, {key: HEAT_CAPACITY*100*p.volume_m3 for key, p in ports.items()}, ports, ())
    return CarriedRock(inner, contact_outer.Beyond(layer, flows[-1], flows[:-1], turns=angles), streams, faces, {'left': 0, 'right': 1},
                       tops[-1], lambda f: angles[-2]+turns[-1]*f, None, prior_travel=sum(tops[:-1]))


class Corner(unittest.TestCase):
    def test_even_rock_keeps_its_label(self):
        for f in (.01, .3, 1.):
            y = np.array([-900., -20., 0., 15., 400.])
            # In the frame of the contact, which itself goes along with the right plate at 60 m.
            np.testing.assert_allclose(K.share(y, f, 60., 60., 60.), erfc(-y/math.sqrt(4*D*f))/2, atol=1e-10)

    def test_the_trench_alone_when_the_inside_moves_like_the_plates(self):
        """Then nothing changes at the wall. The mean of both sides is taken on each side of the contact."""
        y = np.array([-500., -10., 0., 10., 500.])
        want = contact_outer.temperature(LAYER, FAR, y, TOP/2, .7, 0.)
        np.testing.assert_allclose(1500+100*K.share(y, .7, TOP, 0., 0.), want, atol=1e-7)

    def test_each_side_goes_at_its_own_mean_speed(self):
        """The heat equation on both sides of the contact, whose place is y = 0, and nothing jumps there."""
        speeds, f, t, d = (150., -40., 60.), .6, 1e-3, 1.
        at = lambda y, f=f: K.share(y, f, *speeds)
        for y, mean in ((-200., 145.), (-30., 145.), (30., 50.), (200., 50.)):
            change = (at(y, f+t)-at(y, f-t))/(2*t)
            slope, bend = (at(y+d)-at(y-d))/(2*d), (at(y+d)-2*at(y)+at(y-d))/d**2
            self.assertAlmostEqual(float((change+mean*slope)/(D*bend)), 1, 3)
        self.assertAlmostEqual(float(at(1e-9)), float(at(-1e-9)), 9)
        self.assertAlmostEqual(float((at(d)-at(0.))/(at(0.)-at(-d))), 1, 2)

    def test_speeds_that_change_near_the_wall_cost_more(self):
        def error(change):
            flow = BirthSheet(field(15.+change*(LINE-1), 3e-6*SIDE*LINE[:, None, None]*-1), LAYER, None)
            flow.incoming = lambda wall, point, part, clock: np.full(len(wall), 1550.)
            found = rock(flow, {KEY: port(3e-6*SIDE**2/2*ALONG, ('collar', 1), *OUT, 1)}, turned=lambda f: TURN*f)
            face, _ = found.through[found.streams.ports[KEY].native['face_id']]
            return K.carried(found, face, 0)[1]/(C*100)
        # The speed at the wall itself is kept. A path is this far from it, over the time that it is in the collar.
        slope = 45/150000
        more = slope/2*math.sqrt(4*D/math.pi)*math.pi/2/math.sqrt(4*math.pi*D)*.8
        self.assertGreater(error(45.)-error(0.), more)

    def test_two_like_intervals_are_one_that_goes_on(self):
        """On both sides of the contact, whichever plate is faster and also right after the start."""
        y = np.array([-900., -40., -3., 0., 3., 40., 900.])
        for speeds in ((50., -18., 15.), (-30., 40., 90.), (900., 0., 300.)):
            for f in (1e-5, .01, .4, 1.):
                want = K.share(y, 1+f, *speeds)
                np.testing.assert_allclose(K.share(y, f, *((v, v) for v in speeds)), want, atol=2e-9)

    def test_what_an_interval_starts_from_is_kept(self):
        """The heat equation on both sides of the contact, after speeds that were others, and both ends of the interval."""
        speeds, f, t, d = ((200., 50.), (-40., -18.), (60., 15.)), .6, 1e-3, 1.
        first, at = [v[0] for v in speeds], lambda y, f=f: K.share(y, f, *speeds)
        np.testing.assert_allclose(at(np.array([-300., 0., 20.]), 1e-9), K.share(np.array([-300., 0., 20.]), 1., *first), atol=1e-6)
        for y, mean in ((-200., 50.5), (-30., 50.5), (30., 16.5), (200., 16.5)):
            change = (at(y, f+t)-at(y, f-t))/(2*t)
            slope, bend = (at(y+d)-at(y-d))/(2*d), (at(y+d)-2*at(y)+at(y-d))/d**2
            self.assertAlmostEqual(float((change+mean*slope)/(D*bend)), 1, 3)
        self.assertAlmostEqual(float(at(1e-9)), float(at(-1e-9)), 9)
        self.assertAlmostEqual(float((at(d)-at(0.))/(at(0.)-at(-d))), 1, 2)

    def test_how_much_the_share_bends_over_the_face(self):
        """Along the parts of the way from the contact and of the root of the time, by which `carried` adds it up."""
        h, x, near = .01, np.arange(.02, .99, .03), []
        for speeds in ((68., 0., 33.), (-30., 20., 60.), ((68., 50.), (0., 0.), (33., 15.)), ((150., 60.), (0., 20.), (20., 70.)), ((68.,)*2, (0., 0.), (33.,)*2)):
            for start, turn in ((0., -19.), (0., 300.)) if len(np.atleast_1d(speeds[0])) == 1 else ((-19., -19.), (200., 300.), (300., -200.)):
                share = lambda part, root: K.share(-(start+turn*root**2)*part, root**2, *speeds)
                bends = K._bends(start, turn, *speeds)
                for at in (.01, .3, .99):
                    found = [abs(share(*a)-2*share(*b)+share(*c)).max()/h**2 for a, b, c in (
                        ((x+h, at), (x, at), (x-h, at)), ((at, x+h), (at, x), (at, x-h)))]
                    self.assertTrue(np.all(np.array(found) <= bends), (speeds, start, turn, found, bends))
                    near.append(np.array(found)/bends)
        self.assertTrue(np.all(np.max(near, 0) > .1), np.max(near, 0))

    def test_the_bound_of_the_second_slopes(self):
        """As in the README, for speeds that changed, lengths in sqrt(D). The first with one interval alone."""
        r, series = math.sqrt(D), lambda term: sum(term(n) for n in range(60))
        for left, inner, start, turn in (((70.,), (20.,), 0., -30.), ((70., 90.), (20., 50.), -30., -40.)):
            speeds = [((l+i)/2/r, i/2/r) for l, i in zip(left, inner, strict=True)]
            h, w, wide = max(abs(v) for row in speeds for v in row), abs(turn)/r, abs(start+turn)/r
            slope = lambda t=1.: series(lambda n: (h*math.sqrt(t))**n/gamma((n+1)/2))
            if len(left) == 1:
                bend = (w/2+h)*slope()/2+series(lambda n: n*h**n/gamma(n/2+1))/4
                root = w*w*bend+series(lambda n: w*n*h**n/gamma((n+1)/2)+n*(n-1)*h**n/gamma(n/2+1)/2)
            else:
                quick = series(lambda n: (math.sqrt(2/math.pi/math.e)+n*(1/2+2/math.e))*h**n/gamma(n/2+1))
                first = quick/2+max(abs(a-b) for a, b in zip(*speeds, strict=True))*slope(2.)/2
                bend = first+h*slope(2.)/2
                root = 2*(first+w*slope(2.)/2)+4*(quick*first+2*w*slope()*first+w*w*bend)
            got = np.array(K._bends(start, turn, left, (0.,)*len(left), inner))/(wide*wide*bend, root)
            self.assertTrue(np.all((got >= 1-1e-12) & (got < 1.001)), got)

    def test_places_are_charged_by_how_much_the_share_bends(self):
        """An eighth of the second slope, by the part between two of them squared."""
        flows, errors = [field(15., -4e-6*SIDE*LINE[:, None, None])], []
        for bends in ((0., 0.), (1., 0.), (0., 1000.)):
            with mock.patch.object(K, '_bends', lambda *a, bends=bends: bends):
                errors.append(self.carried(flows, (TURN,), before=None)[1])
        for error, most in ((errors[1], 1/K.PARTS**2), (errors[2], 1000/K.ROOTS**2)):
            self.assertAlmostEqual((error-errors[0])/(most/8), 1, 6)

    def test_the_numbers_in_the_bound(self):
        """Two walks at p and q of the time since are on the same side of the wall more often than not, by rho."""
        def rho(u, v):                              # its mean for p/q = X of Beta(u, v), with X = sin(t)^2
            return quad(lambda t: 4/math.pi*t/beta(u, v)*math.sin(t)**(2*u-1)*math.cos(t)**(2*v-1), 0, math.pi/2)[0]

        def words(n, first):                        # n changes of speed, 1/sqrt(pi D s) for each slope, half of that at an end
            pairs = [(i, j) for j in range(n) for i in range(j)]
            return .5/gamma(first+n/2)*sum(rho(first+i/2, (j-i)/2) for i, j in pairs)
        for got, want in ((K.WORDS[0], words(3, 1)), (K.WORDS[1], words(4, 1)), (K.LAST[0], words(2, .5)), (K.LAST[1], words(3, .5))):
            self.assertAlmostEqual(got/want, 1, 5)
            self.assertGreater(got, want*(1-1e-9))
        closed = (1+2/math.pi+2/math.pi**2)*2/(3*math.sqrt(math.pi)), .5+1/(2*math.pi**2)+13/(12*math.pi), .5/math.sqrt(math.pi), .75
        np.testing.assert_allclose((words(3, 1), words(4, 1), words(2, .5), words(3, .5)), closed, rtol=1e-12)
        # Beside the contact, from the README: the most slope of A1, and C at the contact.
        slope, there, g = (math.pi/4-1/math.pi)*2/(3*math.pi), 8/(3*math.pi**2)-1/6, .5/math.sqrt(math.pi)
        for got, want in ((K.OFF, g*(slope+math.sqrt(2/math.e)/2*math.sqrt(slope/2*(1/4-there)))), (K.WAY, g*there/2)):
            self.assertAlmostEqual(got/want, 1, 4)
            self.assertGreater(got, want)
        half = dblquad(lambda t, u: 2/math.pi*math.asin(math.sqrt(t))*math.sqrt((u*u*t+1-u*u)/(u*u*(1-t)))/(2*math.pi)*2*u**3, 0, 1, 0, 1)[0]
        self.assertAlmostEqual(K.SECOND/half, 1, 4)

    def test_the_second_order_beside_the_contact(self):
        """Change of speed of 1 left and -1 right of the contact, in rock that passes it by ``way``, D and the time 1. By the
        double integral itself. It is nil at the contact without a way."""
        at, by = np.polynomial.legendre.leggauss(40)
        u, v = np.meshgrid((at+1)/2, (at+1)/2, indexing='ij')
        q, p = np.sin(u*math.pi/2)**2, np.sin(u*math.pi/2)**2*np.sin(v*math.pi/2)**2
        weight = np.outer(by, by)/4*math.pi/2*np.sin(u*math.pi)*q*np.sin(v*math.pi)*math.pi/2*v
        s, back, lately, first = (w[..., None] for w in (1-q, q-p, p, 1-p))
        points, parts = np.polynomial.legendre.leggauss(120)

        def second(y, way):
            total, middle, wide = 0., y-way*lately, 8*np.sqrt(2*lately)
            for low, high, side in ((np.minimum(middle-wide, 0), np.minimum(middle+wide, 0), 1),
                                    (np.maximum(middle-wide, 0), np.maximum(middle+wide, 0), -1)):
                x = low+(high-low)*(points+1)/2
                k, z = np.sqrt(s/(4*back*first)), x-way*first
                slope = np.exp(-z*z/(4*first))/np.sqrt(4*math.pi*first)*(
                    z/(2*first)*erf(k*x)-2/math.sqrt(math.pi)*k*np.exp(-(k*x)**2))
                total = total+((high-low)/2*parts*np.exp(-(x-middle)**2/(4*lately))/np.sqrt(4*math.pi*lately)*side*slope).sum(-1)
            return (weight*total).sum()
        self.assertLess(abs(second(0., 0.)), 1e-12)
        for y in (.02, .3, 2., 6., 12.):
            for way in (-20., -2., -.3, 0., .02, .3, 2., 6., 12., 40.):
                self.assertLess(abs(second(y, way)), K.OFF*y+K.WAY*abs(way))
        self.assertGreater(second(0., .01), .999*K.WAY*.01)

    def test_holds_what_the_wall_does(self):
        for speeds in ((50., -18., 15.), (50., -18., 48.), (50., -18., -20.), (150., 0., 20.), (400., 0., 100.),
                       ((50., 50.), (-18., -18.), (15., 15.)), ((60., 45.), (-10., -20.), (15., 10.)), ((300., 100.), (0., 0.), (20., 50.))):
            found, near = truth(*speeds), 0.
            for f, *wrong in found[::10]:
                bound = K.wrong(f, 20, *speeds)
                self.assertLess(np.abs(wrong).max(), bound)
                near = max(near, np.abs(wrong).max()/bound)
            self.assertGreater(near, .002)

    def test_the_rock_between_the_contact_and_the_middle_goes_to_the_other_plate(self):
        """The left half of the face loses rock to the right plate, or the right half to the left one."""
        for turn, cell, taker, along in ((TURN, 1, 1, 15.), (-TURN, 5, 0, 55.)):
            front, rate = FAR*math.tan(turn), 4e-6
            flow = BirthSheet(field(along, -rate*SIDE*LINE[:, None, None]*(1 if cell == 1 else -1)), LAYER, None)
            flow.incoming = lambda wall, point, part, clock: np.full(len(wall), 1550.)
            net = rate*SIDE**2/2*ALONG
            small = rate*front**2/6*ALONG
            ring = np.array([[FAR, y, z] for y, z in ((front, 0.), (0., 0.), (0., -ALONG), (front, -ALONG))])
            outer = ('z1', cell, None)
            ports = {'main': port(net-small, ('collar', cell), *outer, 1, net),
                     'small': port(small, ('collar', cell), *outer, 1, net)._replace(patches=(('cut', 1),))}
            found = rock(flow, ports, {'cut': (ring, ())}, lambda f, turn=turn: turn*f)
            book = found.book()
            face, _ = found.through['z11None' if cell == 1 else 'z15None']
            self.assertEqual(book.m['main']+book.m['small'], HEAT_CAPACITY*Q(face.heat[0]))
            full = C*100*small
            part = abs(float(book.m['small']))/full
            self.assertTrue(.4 < part < .6, part)
            self.assertEqual(book.m['small'] > 0, taker == 1)
            self.assertEqual(book.error_j['main'], HEAT_CAPACITY*Q(face.error[0])+book.error_j['small'])
            self.assertTrue(book.bound['small'])
            self.assertTrue(0 < book.error_j['small'] < full*1e-3, float(book.error_j['small'])/full)
            # Nothing is known of rock that the main route's own plate gets by a second way.
            ring[:, 1] = -SIDE if taker else SIDE
            other = rock(flow, ports, {'cut': (ring, ())}, lambda f, turn=turn: turn*f).book()
            self.assertEqual((other.m['small'], other.error_j['small']), (0, HEAT_CAPACITY*100*Q(small)))


    def carried(self, flows, turns, tops=None, before=0., m3=None):
        """The heat of each m3 and the most it is out by, of the contrast, on the outer wall left of y = 0."""
        found = trench(flows, {KEY: port(m3 or 4e-6*SIDE**2/2*ALONG, ('collar', 1), *OUT, 1)}, {}, turns, tops)
        face, _ = found.through[found.streams.ports[KEY].native['face_id']]
        return [v/(C*100) for v in K.carried(found, face, 0, before)]

    def test_the_second_interval_by_the_means_over_the_face(self):
        """Rock goes out evenly faster away from y = 0. The heat is what `share` has at each place, weighted by that."""
        flows = [field(v, -4e-6*SIDE*LINE[:, None, None]) for v in (15., 12.)]
        for turns, tops in (((TURN, TURN), (70., 70.)), ((1.2*TURN, TURN), (75., 70.))):
            right, scale = [FAR*math.tan(turn) for turn in turns], FAR/6191000.
            speeds = [right[k]+tops[k]*scale for k in (0, 1)], right, [15., 12.]
            total = net = 0.
            for f in (np.arange(40)+.5)/40:
                wide = -(right[0]+right[1]*f)
                y = wide*(np.arange(40)+.5)/40              # left of y = 0
                total += (y*wide*K.share(wide-y, f, *speeds)).sum()
                net += (y*wide).sum()
            warm, unsure = self.carried(flows, turns, tops)
            self.assertAlmostEqual(warm, total/net, 5)
            self.assertLess(unsure, 1e-2)

    def test_the_whole_bound_for_even_speeds(self):
        """The table in the README, lengths in sqrt(D), times in intervals. Left plate at l, contact at 0, rock inside at i."""
        r = math.sqrt(D)
        for left, inner, f, y in ((70., 15., .7, 20.), ((60., 90.), (10., 40.), .4, -30.), ((-300., 200.), (100., 100.), 1., 200.)):
            l, i = (np.atleast_1d(v)/r for v in (left, inner))
            t, y_, b, c, way = len(l)-1+f, abs(y)/r, l/4, l/4-i/2, l/4+i/2
            (b0, db), (w0, dw) = (((v.max()+v.min())/2, (v.max()-v.min())/2) for v in (b, way))
            b, c, w = (abs(v).max() for v in (b, c, way))
            a = b+c
            steep = sum((b*math.sqrt(t))**n*math.sqrt(math.pi)/gamma((n+1)/2) for n in range(60))
            if db <= abs(b0):                           # b never turns round
                want = b*b*(.03827*y_+.014602*abs(w0)*t+.691796*dw*t)*math.sqrt(t)
            else:
                want = (b0*b0*(.03827*y_+.014602*abs(w0)*t)+(2*abs(b0)*db+db*db)*(.282095*y_+.691796*w*t)+b*b*.691796*dw*t)*math.sqrt(t)
            want += .1250001*(a*a-b*b)*t+(a*a-b*b)*b*.691796*t**1.5+b**3*(.750001*y_*t+2*.895497*w*t*t)
            want += .895497*(a*b*steep*t)**2+(a*steep)**4*t*t/4
            shift = (12., 12.)[:len(l)]                 # all may go along with the right plate
            self.assertAlmostEqual(float(K.wrong(f, y, *(np.atleast_1d(v)+np.array(shift) for v in (left, 0., inner))))/want, 1, 9)

    def test_what_isnt_known_of_the_speeds_counts_for_the_time_since_birth(self):
        """A metre anywhere, and a slope along the wall, for the rest see `speeds_that_change_near_the_wall`."""
        flow = lambda change=0.: field(15.+change*(LINE-1), -4e-6*SIDE*LINE[:, None, None])
        for n in (1, 2):
            none, metre = (self.carried([flow()]*n, (TURN,)*n, before=v)[1] for v in (0., 1.))
            if n == 2:                                  # over one to two intervals, in heat up to 1.5 times as steep
                self.assertTrue(1 < (metre-none)*math.sqrt(4*math.pi*D)/2 < 1.5*math.sqrt(2))
            slope = 45/150000
            self.assertGreater(self.carried([flow(45.)]*n, (TURN,)*n)[1]-none, 2*n*slope/(3*math.pi))     # twice what it does

    def test_nothing_is_known_once_the_contact_is_back(self):
        """Then the strip is on both sides of y = 0, though rock goes out all over it."""
        even, area = field(15., 1.), SIDE*ALONG
        self.assertIsNotNone(self.carried([even]*2, (TURN, -.5*TURN), m3=area))
        with self.assertRaises(TypeError):
            self.carried([even]*2, (TURN, -1.5*TURN), m3=area)

    def test_a_contact_that_comes_part_of_the_way_back(self):
        """The face is widest at the start. What goes one way is weighted where it goes, between y = 0 and where the contact is."""
        wide, slow = -FAR*math.tan(TURN), 1e-4
        ways = SIDE/wide                                # and out again far away, so that the face as a whole gives rock
        flows = [field(15., slow*(.9+ways*LINE+2/ways*(ways*LINE)**2)[:, None, None])]*2
        found = trench(flows, {KEY: port(slow*SIDE*ALONG*(.9+ways/6), ('collar', 1), *OUT, 1)}, {}, (TURN, -.75*TURN))
        face, _ = found.through[found.streams.ports[KEY].native['face_id']]
        right, scale = [-wide, .75*wide], FAR/6191000.
        speeds = [v+TOP*scale for v in right], right, [15., 15.]
        for way in (0, 1):
            warm, _ = K.carried(found, face, way, 0., way=way)
            total = net = 0.
            for f in (np.arange(60)+.5)/60:
                here = wide*(1-.75*f)
                y = -here*(np.arange(400)+.5)/400
                flow = np.maximum((1-2*way)*face.speed(np.full(400, FAR), y, np.full(400, -SIDE/2)), 0.)*here
                total += (flow*K.share(y+here, f, *speeds)).sum()
                net += flow.sum()
            self.assertAlmostEqual(warm/(C*100)+way, total/net, 4)

    def test_speeds_that_change_beside_the_wall(self):
        """A slope of the inside speed adds 1/3pi of itself at the wall if it is across it, and next to nothing along it. Both
        are held, and the second isn't charged as if it were the first."""
        flow = lambda across=0., along=0.: field(15.+across*(LINE-1)+along*LINE[:, None, None], -4e-6*SIDE*LINE[:, None, None])
        for n in (1, 2):
            none, across, along = (self.carried([flow(*v)]*n, (TURN,)*n)[1] for v in ((), (1500.,), (0., -1500.)))
            real = n*1500/SIDE/(3*math.pi)
            self.assertTrue(real < across-none < 2.5*real, (across-none)/real)
            self.assertTrue(.08*real < along-none < 1.7*real, (along-none)/real)

    def test_the_rock_that_comes_in_beside_the_contact(self):
        """The strip gets rock from the right plate, and the other half of the block too as far as it comes in."""
        y = LINE[:, None, None]
        flows = [field(15., -4e-6*SIDE*y), field(15., 4e-6*(SIDE*y*(1+2*y)-60.))]
        for cell, net in ((1, SIDE/6-60.), (5, SIDE*7/6-60.)):         # more goes out further away
            signed = 4e-6*net*SIDE*ALONG
            found = trench(flows, {'in': port(1e6, ('plate', 'right'), 'z1', cell, None, -1, signed)}, {}, (TURN, TURN))
            face, _ = found.through[found.streams.ports['in'].native['face_id']]
            self.assertIsNotNone(K.carried(found, face, 1, 0., way=1, beside=cell == 5))
            book = found.book(0.)
            self.assertTrue(book.bound['in'])
            self.assertTrue(-.56 < float(book.m['in'])/(C*100*1e6) < -.48)
            self.assertLess(book.error_j['in'], HEAT_CAPACITY*100*10**6/100)

    def test_rock_beside_the_contact_is_taken_off_the_rest(self):
        """The left plate's rock comes in through the same face as the strip's: both together have the heat of the face."""
        for n in (1, 2):
            net, strip = 4e-6*SIDE**2/2*ALONG, 4e-6*ALONG*(FAR*math.tan(TURN))**2*(1/6 if n == 1 else 7/6)
            ports = {'main': port(net-strip, ('plate', 'left'), 'z1', 1, None, -1, -net),
                     'strip': port(strip, ('plate', 'right'), 'z1', 1, None, -1, -net)}
            found = trench([field(15., 4e-6*SIDE*LINE[:, None, None])]*n, ports, {}, (TURN,)*n)
            face, _ = found.through[found.streams.ports['main'].native['face_id']]
            book = found.book(0. if n > 1 else None)
            self.assertTrue(book.bound['strip'])
            above = HEAT_CAPACITY*100*ports['strip'].volume_m3      # the right plate's rock, from the left one's temperature
            self.assertAlmostEqual(float(book.m['main']+book.m['strip']+above)/float(HEAT_CAPACITY*Q(face.heat[1])), 1, 12)
            self.assertLess(book.error_j['strip'], above/20)

    def test_a_fast_way_through_the_wall_costs_more(self):
        """A grid solution of this flow is .00412 off. Rock that comes 520 m an interval has been where the slope is worse."""
        turns = (-3.12e-6, -1.02e-6)
        flows = [field(FAR*math.tan(turn)-1180.*(LINE-1), -4e-6*SIDE*LINE[:, None, None]+520.) for turn in turns]
        self.assertGreater(self.carried(flows, turns, tops=(0., 0.), m3=(4e-6*SIDE/2+520.)*SIDE*ALONG)[1], .00412)

    def test_slopes_count_where_the_rock_goes(self):
        """More rock goes at the lower end along z. A slope costs more there than at the other end, also if it is only along y
        and turns round at y = 0. And with few places the means are charged for more than they miss."""
        y, z, x = LINE[:, None, None], LINE[None, :, None], LINE[None, None, :]
        out = -4e-6*SIDE*y*(.1-.9*z)
        error = lambda along: self.carried([field(along, out)]*2, (TURN,)*2, m3=4e-6*SIDE**2/2*.55*ALONG)
        even = error(15.)
        for slope in (900.*(x-1), 900.*y*y):
            low, high = (error(15.+slope*part)[1]-even[1] for part in (z*z, (1-abs(z))**2))
            self.assertGreater(low, 1.8*high)
        over = K._collar(field(900.*(x-1)*z), 1)[4]                  # paths reach the part next to theirs
        self.assertAlmostEqual(over[-2]/over[-1], 1, 12)
        self.assertGreater(over[-2], 1.01*over[-3])
        with mock.patch.object(K, 'PLACES', 32):
            few = error(15.)
        self.assertLess(abs(few[0]-even[0]), few[1]-even[1])

    def test_a_flow_that_only_its_hull_lets_out(self):
        """A coarse part's hull may be over nil where the rock never goes that way. Then no rock ends anywhere."""
        tile = SIDE
        half = .5/(4*int(tile/math.sqrt(D)))
        face = SimpleNamespace(span=((FAR,)*2, (0., tile), (-ALONG, 0.)), speed=lambda x, y, z: -(y/tile-half)**2-half**2/2)
        self.assertEqual(K._end(face, 0, FAR, tile), 0.)

    def test_slopes_count_while_the_contact_is_past(self):
        """Rock goes out near one end along z, and further from y = 0 at the other. The contact gets there late, so what goes
        there counts less, and the slope at the first end more. By all of the flow it was .019."""
        s, wide = np.array([0., .5, 1., 1., 1.])[None, :, None], abs(FAR*math.tan(TURN))
        out = 1e-3*(s-.12)*(s-1)/.12*(1+1.25*SIDE/wide*LINE[:, None, None])
        net = 1e-3*(1/3-.56+.12)/.12*(1-.625*SIDE/wide)*SIDE*ALONG
        self.assertGreater(self.carried([field(FAR*math.tan(TURN)+15e3*(LINE-1)*(1-s/.6)**2, out)], (TURN,), (0.,), None, net)[1], .025)

    def test_what_the_second_interval_costs(self):
        """More than the first, and more again for each thing that its past or its flow can have done worse."""
        y, z, x = LINE[:, None, None], LINE[None, :, None], LINE[None, None, :]
        flow = lambda along=15., aside=0.: field(along, -4e-6*SIDE*y, aside)
        even = self.carried([flow()]*2, (TURN,)*2)[1]
        self.assertGreater(even, 2*self.carried([flow()], (TURN,), None, None)[1])
        for flows, turns, more in (([flow(25.), flow()], (TURN, TURN), {}), ([flow()]*2, (2*TURN, TURN), {}), ([flow()]*2, (TURN, TURN), dict(tops=(90., 70.))),
                                   ([flow()]*2, (TURN, TURN), dict(before=1.)), ([flow(15.+10*z), flow()], (TURN, TURN), {}),
                                   ([flow(15.+10*(x-1)), flow()], (TURN, TURN), {}), ([flow(aside=40.), flow()], (TURN, TURN), {}),
                                   ([field(15., -4e-6*SIDE*y+3.), flow()], (TURN, TURN), {})):
            self.assertGreater(self.carried(flows, turns, **more)[1], 1.05*even)

    def test_rock_that_comes_back_in_is_apart(self):
        """What goes one way isn't charged for what goes the other way, but more goes at one end then."""
        y, z = LINE[:, None, None], LINE[None, :, None]
        error = {}
        for change in (0., .99, 1.05):
            flow = BirthSheet(field(15., -4e-6*SIDE*y*(1+change*z)), LAYER, None)
            flow.incoming = lambda wall, point, part, clock: np.full(len(wall), 1550.)
            found = rock(flow, {KEY: port(4e-6*SIDE**2/2*ALONG*(1-change/2), ('collar', 1), *OUT, 1)}, turned=lambda f: TURN*f)
            face, _ = found.through[found.streams.ports[KEY].native['face_id']]
            error[change] = K.carried(found, face, 0)[1]/(C*100)
        self.assertTrue(error[0.] < error[.99] < error[1.05] < error[0.]+2e-4)

    def test_no_split_where_it_is_not_certain(self):
        """A trench too fast for the bound, a contact that turns back past y = 0, and a second
        interval if nobody says what the projection did in the first. From the third on nothing is known."""
        def book(along, rate, part=1., turns=(TURN,), before=None):   # ``part`` of the even flow is left in all
            front, net = FAR*math.tan(TURN), part*4e-6*SIDE**2/2*ALONG
            small = part*4e-6*front**2/6*ALONG
            ring = np.array([[FAR, y, z] for y, z in ((front, 0.), (0., 0.), (0., -ALONG), (front, -ALONG))])
            ports = {'main': port(net-small, ('collar', 1), 'z1', 1, None, 1, net),
                     'small': port(small, ('collar', 1), 'z1', 1, None, 1, net)._replace(patches=(('cut', 1),))}
            return trench([field(along, rate)]*len(turns), ports, {'cut': (ring, ())}, turns).book(before), HEAT_CAPACITY*100*Q(small)
        out = -4e-6*SIDE*LINE[:, None, None]
        for case in ((15., out), (15., out, 1., (TURN, TURN), 0.)):
            self.assertNotEqual(book(*case)[0].m['small'], 0)
        for case in ((900., out), (15., out, 1., (TURN, TURN)), (15., out, 1., (TURN,)*3, 0.),
                     (15., out, 1., (TURN, -2*TURN), 0.)):
            found, full = book(*case)
            self.assertEqual((found.m['small'], found.error_j['small']), (0, full))


if __name__ == '__main__':
    unittest.main()
