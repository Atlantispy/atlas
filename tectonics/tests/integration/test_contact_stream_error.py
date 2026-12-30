"""How far the booked heat of traced rock can be from the true one (#138)."""
from fractions import Fraction as Q
import math
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from scipy import sparse
from scipy.linalg import solve_banded
from scipy.sparse.linalg import splu
from scipy.special import beta, erfc, gamma

from atlas_tectonics._private.integration.heat import contact_motion as M, contact_outer, contact_rock
from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet, CarriedSheet
from atlas_tectonics._private.integration.heat.contact_layer import DIFFUSED, HEAT_CAPACITY, Refused
from atlas_tectonics._private.integration.heat.contact_score import CAUSES
from atlas_tectonics._private.integration.heat.contact_streams import Streams
from atlas_tectonics._private.integration.heat.contact_paths import backtrace_stages
from tests.integration.test_contact_motion import KEY, LINE, OUT, TILE, UP, trial
from tests.integration.test_contact_paths import field
from tests.integration.test_contact_rock import ALONG, FAR, LAYER, SIDE, cut, port, rock, sheet

C, D = float(HEAT_CAPACITY), float(DIFFUSED)
TOP = 70.                                           # the left plate comes this much nearer in `rock`, the right one rests


def most(terms):
    assert terms[KEY].bound
    return float(terms[KEY].interval_j)/(C*100)     # K m3 of the whole contrast


def later(flows, where, m3, *, tops=None, turns=None, giver=0, sign=1, signed=None, incoming=None):
    """A trial whose last flow is this interval's. The plates close by ``tops`` and the right one turns by ``turns``."""
    n, age = len(flows), len(flows)-1
    tops, turns, layer = tops or (TOP,)*n, turns or (0.,)*n, dict(LAYER, age=age)
    inner = CarriedSheet(flows[-1], flows[:-1], layer, None, incoming=incoming) if age else BirthSheet(flows[0], layer, None, incoming=incoming)
    ports, angles = {KEY: port(m3, ('collar', giver), *where, sign, signed)}, np.r_[0., np.cumsum(turns)]
    streams = Streams({}, {KEY: HEAT_CAPACITY*100*Q(m3)}, ports, ())
    found = contact_rock.CarriedRock(
        inner, contact_outer.Beyond(layer, flows[-1], flows[:-1], turns=angles), streams, {}, {'left': 0, 'right': 1}, tops[-1],
        lambda f: angles[-2]+turns[-1]*f, None, prior_travel=sum(tops[:-1]))
    return SimpleNamespace(rock=found, streams=streams, carried=found.book())


def across(speeds, tops, h=.1, size=6.):
    """What a wall does to an even flow's heat through the contact, |K| m of the contrast by interval, each at 1 m an
    interval, from finite differences in depth past the wall and y. Lengths in sqrt(D). The right plate rests."""
    n, y = np.arange(-size, size+h/2, h)-h/2, np.arange(-size, size+h/2, h)
    kelvin, wrong, steps, gone = np.tile((y > 0)+.5*(abs(y) < h/2), (len(n), 1)), [], round(5/h**2), 0.
    for speed, top in zip(speeds, tops, strict=True):
        flow, total = np.where(n[:, None] < 0, speed, np.where(y > 0, 0., top))[:, 1:-1]/math.sqrt(D), 0.
        for k in range(1, steps+1):
            p = np.pad(kelvin, 1, mode='edge')
            kelvin = kelvin+(1/steps)*((p[2:, 1:-1]+p[:-2, 1:-1]+p[1:-1, 2:]+p[1:-1, :-2]-4*kelvin)/h**2
                                       - np.pad(flow, ((0, 0), (1, 1)), mode='edge')*(p[1:-1, 2:]-p[1:-1, :-2])/(2*h))
            t, label = len(wrong)+k/steps, (gone+speed*k/steps)/math.sqrt(D)
            total += abs(kelvin[n < 0, len(y)//2]-.5*erfc(label/(2*math.sqrt(t)))).sum()*h/steps
        wrong, gone = [*wrong, total*math.sqrt(D)], gone+speed
    return wrong


class Field(unittest.TestCase):
    def test_slow_rock_beside_a_wall_has_only_the_first_order(self):
        """At so little a speed its square counts for nothing. What the plates' mean differs by from the rock is left: at rest,
        with one plate at 1 m, .5 m t/(3 pi) of the contrast for each m along the wall. The base has no such part."""
        still, wall = sheet(0., 0., 0.).interior, .5/(3*math.pi)
        for n, part in ((1, .5), (2, 1.5)):
            low, high = (most(M.field(later([still]*n, where, 1., tops=(1.,)*n, giver=where[1]), before=0.)) for where in (TILE, (None, 1, 5)))
            speed = 1/(150000*ALONG)
            self.assertAlmostEqual(low/speed/(wall*part*150000), 1, delta=.12*math.sqrt(n))
            self.assertAlmostEqual(high/low, 1+ALONG/150000, delta=.05)        # and the plates are faster further out

    def test_holds_a_wall_between_two_flows(self):
        """Rock inside, z < 0, against a plate that comes nearer and one that rests, over two intervals."""
        area = 150000*ALONG
        for speeds, tops in (((60., 60.), (70., 70.)), ((35., 35.), (70., 70.)), ((5., 5.), (140., 140.)), ((10., 60.), (140., 70.))):
            flows = [sheet(0., speed, 0.).interior for speed in speeds]
            for n, wrong in enumerate(across(speeds, tops), 1):
                bound = most(M.field(later(flows[:n], TILE, speeds[n-1]*area, tops=tops[:n]), before=0.))/speeds[n-1]
                self.assertLess(wrong*150000, bound)
                self.assertGreater(wrong*150000, bound/60)

    def test_a_kink_at_the_contact_counts_by_its_first_order(self):
        """The same speeds and slopes with and without a kink. On a grid a kink of k changes the contact by k t/8."""
        slope, h = 40/SIDE, .1
        y = np.arange(-6, 6+h/2, h)
        steps = round(5/h**2)
        for n in (1, 2):
            flows = [field(20+40*shape[:, None, None]) for shape in (LINE, abs(LINE))]
            even, bent = (most(M.field(later([flow]*n, TILE, 60*150000*ALONG, signed=20*150000*ALONG), before=0.)) for flow in flows)
            truth = []
            for shape in (y, abs(y)):
                kelvin, total = (y > 0)+.5*(abs(y) < h/2), 0.
                for k in range(n*steps):
                    inner = kelvin[1:-1]
                    kelvin = np.r_[kelvin[0], inner+((kelvin[2:]-2*inner+kelvin[:-2])/h**2
                                                     - (20/math.sqrt(D)+slope*shape[1:-1])*(kelvin[2:]-kelvin[:-2])/(2*h))/steps, kelvin[-1]]
                    total += kelvin[len(y)//2]/steps*(k >= (n-1)*steps)
                truth.append(total)
            speed = M._issued(later([flows[0]]*n, TILE, 60*150000*ALONG, signed=20*150000*ALONG), 0.).ways[0].speed
            self.assertAlmostEqual((bent-even)/(speed*150000*ALONG)/abs(truth[1]-truth[0]), 1, delta=.02)

    def test_each_part_on_the_contact(self):
        """From the moments of a random path's noise and the integrals over both times, for sizes that no part is lost in."""
        g, own, rate, curve, y, spin, top, normal = .02, .013*math.exp(.02), .013, 1e-6, 300., .004, 700., 40.
        for n, base in ((1, True), (1, False), (2, False)):
            x, z, d = (5891000., 6041000.) if base else (6041000., 6191000.), (0., 125000.), n*D
            left, right, here = spin, -.001, (-40., 60.)
            flow = SimpleNamespace(count=n, d=d, g=g, rate=rate, top=top, curve=curve, plates=np.array([[left, right]]),
                                   normal={(a, up): normal for a in (0, 2) for up in (0, 1)})
            way = SimpleNamespace(size=[150000., 0., 125000.], y=y, here=here, kink=.004, up=[int(not base), 0, 1], edges={0: 0, 2: 0},
                                  face=SimpleNamespace(span=[x, (0., 0.), z]), wide=flow, mean=1., speed=1.)
            noise, slope, change = math.sqrt(2*d), own+spin, g+spin
            def cube(k):                            # the third mean of the size of k even normal numbers, to the power 1/3
                return (2**1.5*gamma((k+3)/2)/gamma(k/2))**(1/3)

            def mean(k):
                return 2**.5*gamma((k+1)/2)/gamma(k/2)

            def twice(p, s):                        # over the later time r and the earlier q, for q^p (r-q)^-s and the layer's slope
                return beta(p+1, 1-s)*beta(p+2-s, .5)/math.sqrt(4*math.pi*d)

            def last(k):
                return (n**(k+1)-(n-1)**(k+1))/n**k/(k+1)
            swirl = change*math.exp(change)
            free = cube(3)*noise*(1+swirl*2/3)
            jump = 2*top+6191000*max(left, 0) if not base else 2*top+6041000*left
            off, near = free+jump*math.exp(change), math.exp(change)*noise*(cube(1)+swirl*2/3*cube(3))
            to = math.exp(change)*noise*(mean(1)+1.2*swirl)
            speeds = [turn*place for turn in (left, right) for place in x]
            far = max(abs(v-u) for v in speeds for u in here)
            both = max(abs((left+right)/2*place-u) for place in x for u in here)
            front, half = max(map(abs, speeds[2:])), max(abs(left-right)*place for place in x)/2
            wide = math.sqrt(4*math.pi*d)
            tile = last(1)*.004/8+last(1.5)*(own*y/2+rate/(1-rate)*y)/wide+last(1.5)*curve*(6*d+3.5*y*y)/wide
            tile += last(2)*change*slope*(free**2*mean(3)/noise*twice(1, .5)+3*free*twice(.5, 0))
            edge = last(1.5)*math.exp(g)*slope*math.sqrt(d*(6*d+y*y))/wide
            edge += last(2)*near*(change*slope*(off**2*mean(3)/noise*twice(1, .5)+3*off*twice(.5, 0))+(jump+change*off)*slope*twice(.5, 0))
            wall = last(1)*math.exp(g)*both/(3*math.pi)+last(1.5)*math.exp(g)*half*2*(2*y+front)/math.pi/wide
            one, two = far+slope*off, far+slope*off+normal+spin*(y+jump+change*off)+2*change*off
            wall += last(1.5)*mean(1)/noise*twice(.5, .5)*(far**2*to+near*(one*two-far**2))
            wall += last(2)*near*two*slope*math.sqrt(3)*twice(.5, 0)
            wall += last(2)*change*far*free*math.exp(g)*(near*mean(3)/noise*twice(1, .5)+math.sqrt(3)*twice(.5, 0))
            want = tile*150000*125000+2*edge*275000+wall*(150000 if base else 275000)
            if not base:
                want += 2*last(2)*far*(jump+change*off)*math.exp(g)*near*(near*mean(3)/noise*twice(1, .5)+math.sqrt(3)*twice(.5, 0))
            self.assertAlmostEqual(M._tile(flow, way)/want, 1, places=4)

    def test_paths_that_a_shear_along_a_wall_takes_there_count(self):
        """u_x or u_z may grow with the other places while u_y is even. The noise along the wall then moves rock to it."""
        slope = 40/ALONG
        bent = field(35., dz=40*LINE[:, None, None]*SIDE/ALONG)                        # u_z = slope y, and as much in as below
        still = field(35., dz=40*SIDE/ALONG)
        now, even = (most(M.field(trial(BirthSheet(flow, LAYER, None), TILE, 35*150000*ALONG))) for flow in (bent, still))
        extra = 35*150000*.4/3*35**2/D*2*slope*.6*math.sqrt(2*D)                     # the square of the plates' own difference
        self.assertGreater((now-even)/extra, .95)

    def test_holds_noise_along_a_wall_together_with_the_place_in_the_layer(self):
        """How far rock gets to a wall x in u_x = g (y+z)/sqrt(2), by the last y of its noise, for a big g."""
        chance, steps, count, g = np.random.default_rng(5), 200, 20000, .5
        w = np.cumsum(chance.normal(size=(3, count, steps), scale=math.sqrt(2*D/steps)), 2)
        part, last = np.arange(1, steps+1)/steps, w[1, :, -1:]
        bridge = w[1]-part*last
        for y in 0., .7, 1.4, 2.:                   # of the noise's own width, and the chance of such a y
            along = bridge+part*y*math.sqrt(2*D)
            gone = w[0]+g*np.cumsum(along+w[2], 1)/steps/math.sqrt(2)
            most_ = np.maximum(gone.max(1), 0).mean()*math.exp(-y*y/2)
            self.assertLess(most_, 2*M._reach(g))
            # What the proof asks for: the noise towards the wall, and g exp(g) times the integral of all of it.
            whole = np.sqrt(w[0]**2+along**2+w[2]**2).mean(1).mean()*math.exp(-y*y/2)
            self.assertLess(math.exp(g)*(np.maximum(w[0].max(1), 0).mean()+g*math.exp(g)*whole), 2*M._reach(g))
        self.assertGreater(np.maximum(w[0].max(1), 0).mean(), .9*2*M._reach(0.))

    def test_the_speed_put_on_the_contact_counts_against_the_plates(self):
        """Nothing moves but the 100 m that the projection put on the tile, and it may be as much the other way."""
        now = trial(sheet(0., 0., 0.), (None, 1, 5), 100*150000*ALONG, giver=1)
        far, spread = 170., 2*M._reach(0.)                  # m an interval, from the plate that comes nearer
        walls = (35+100)/(6*math.pi)+.4/3*far**2*spread/D
        self.assertGreater(most(M.field(now))/100, walls*(150000+ALONG))

    def test_plates_turn_at_their_own_speeds(self):
        """The speed of a plate at a place is its angle by the distance from the axis, whichever way it turns."""
        for turn in -.0002, .0002:
            for prior in (), (turn,):
                turns = *prior, turn/2 if prior else turn
                flows, found = [sheet(0., 0., 0.).interior]*len(turns), []
                for top in 0., 70.:
                    now = later(flows, (None, 1, 5), 1., tops=(top,)*len(turns), turns=turns, giver=1)
                    found.append(most(M.field(now, before=0.))*150000*ALONG)
                # The first order with the mean of both plates, and the square of the faster one by the most of a path.
                late = [1.5, 2*(1-.5**2.5)*2**1.5] if prior else [.5, 1.]
                for value, top in zip(found, (0., 70.), strict=True):
                    left, right = (6191000*turn+top, 6191000*turn)
                    want = abs(left+right)/2*late[0]/(3*math.pi)+.4/3*max(abs(left), abs(right))**2*late[1]*2*M._reach(0.)/D
                    self.assertGreater(value, want*(150000+ALONG))
                    self.assertLess(value, 2.2*want*(150000+ALONG))

    def test_holds_the_clock_that_a_shear_adds(self):
        """In u_y = 60+40z the exact layer is wider by the shear alone, more so in the second interval."""
        flow, turn = sheet(0., lambda z: 60+40*z, 0.).interior, 40/ALONG
        for n in 1, 2:
            wrong = 0.
            for f in n-1+(np.arange(200)+.5)/200:
                own = 80*f/(2*math.sqrt(D*f))
                wrong = wrong+abs(erfc(own)-erfc(own/math.sqrt(1+turn**2*f**2/3)))/2/200
            self.assertLess(60*150000*ALONG*wrong, most(M.field(later([flow]*n, TILE, 40*150000*ALONG), before=0.)))

    def test_rock_leaving_by_the_outer_wall(self):
        """There the whole layer may have gone along with either flow: 2R t of it at the most."""
        now = trial(sheet(3., 0., 0.), OUT, 3*SIDE*ALONG, giver=1)
        self.assertAlmostEqual(most(M.field(now))/(3*ALONG*TOP/2), 1, delta=.01)

    def test_slopes_that_only_differ_far_from_the_contact_cost_little(self):
        """They cancel at first order, and the square of so little is nothing. It was 3e-4 of all heat when slopes were added up."""
        now, even = (trial(sheet(0., v, 0.), TILE, 30*150000*ALONG, signed=30*150000*ALONG) for v in (lambda z: 40+20*z, 35.))
        self.assertLess(most(M.field(now))-most(M.field(even)), 3e-5*30*150000*ALONG)

    def test_rock_through_an_edge_counts(self):
        """Behind the base it goes the other way, and plates only turn. A slope feels the first, and the plates' own difference
        the second."""
        def found(speed, slope, where):
            flow = field(35+slope*LINE[None, :, None], dx=speed)
            return most(M.field(trial(BirthSheet(flow, LAYER, None), where, 1., giver=where[1], signed=35*150000*ALONG)))
        (bent, even), (_, beyond) = ([found(900., slope, where)-found(100., slope, where) for slope in (40., 0.)]
                                     for where in (TILE, (None, 1, 5)))
        base = 35*2*(150000+ALONG)/3*2*M._reach(0.)*math.pi/4*2*800*40/ALONG/math.sqrt(4*math.pi*D)
        wall = 35*ALONG*.4/3/D*1.1686*math.sqrt(2*D)*35*800
        for value, want in ((bent-even, base), (beyond, wall)):
            self.assertGreater(value, want)
            self.assertLess(value, 20*want)

    def test_the_speed_put_on_a_face_counts(self):
        way, = M._issued(trial(sheet(0., 30., 0.), TILE, 60*150000*ALONG)).ways
        self.assertAlmostEqual(way.speed, 60, 9)
        self.assertAlmostEqual(way.most, 60, 9)

    def test_rock_along_the_contact_strains_the_whole_layer(self):
        """The label of a path off by d in both speeds' difference shifts the layer by d, and no wall is near."""
        flow = sheet(30., lambda z: 40*z, 0.)
        bound = most(M.field(trial(flow, (None, 0, 1), 30*SIDE*ALONG)))
        apart = 2*70/2                              # twice the plates' half range, at least
        self.assertGreater(bound/30, apart*.8*math.sqrt(D/math.pi)+1.6*40/ALONG*math.sqrt(24*D)*ALONG)
        self.assertLess(bound/30/SIDE/ALONG, 3e-5)

    def test_the_figures_of_a_past_that_differs(self):
        """How the slope of u_y changes, how thick the layer can be, and all that the plates may have done."""
        bent, still = field(20+30*LINE[None, None, :]**2), sheet(0., 0., 0.).interior
        now = M._issued(later([bent, still, still], TILE, 1., tops=(50., 20., 70.), turns=(1e-5, 0., 0.)), 0.)
        self.assertAlmostEqual(now.ways[0].wide.curve/(3*60/150000**2), 1, 6)
        self.assertGreater(now.half, 12*math.sqrt(3*D)+50+140+6191000*1e-5)
        want = {(place+top/6191000, place) for place in (1e-5, 0.) for top in (0., 70.)} | {(70/6191000, 0.)}
        self.assertEqual({(round(a*1e12), round(b*1e12)) for a, b in now.plates/3}, {(round(a*1e12), round(b*1e12)) for a, b in want})

    def test_rescaling_intervals_with_the_same_history_information(self):
        """Compare local estimates with local ones. Only two intervals have known left plate history."""
        def flow(k):
            return field(k*(35+20*LINE[:, None]+3*LINE[None, None, :]**2), k*3., k*2.*LINE[None, :, None])
        for where, giver, size, speed in ((TILE, 0, 150000*ALONG, 35), (UP, 0, SIDE*ALONG, 3), (OUT, 1, SIDE*ALONG, 3)):
            def bound(n, k, cause):
                t = later([flow(k)]*n, where, 30*size, giver=giver, signed=k*speed*size,
                          turns=(k*1e-6,)*n, tops=(k*70.,)*n)
                return most(cause(t, before=0. if n > 1 else None))

            with mock.patch.object(M, '_late', lambda count, power: count):
                four = {cause: bound(4, 1, cause) for cause in (M.path, M.contents)}
                two = bound(2, 1, M.field)
                with mock.patch.object(M, '_D', 2*D):
                    for cause, value in four.items():
                        self.assertAlmostEqual(value/bound(2, 2, cause), 1, 2)
                    self.assertLessEqual(two/bound(1, 2, M.field), 1+1e-12)

    def test_each_error_grows_by_its_own_power(self):
        """Compare adjacent intervals with matching estimators where one part dominates."""
        area = 150000*ALONG
        tilt, squeeze = field(60+40*LINE[None, :, None]), field(30*LINE[:, None, None], dx=30.)
        for cause, flow, where, m3, signed, power in (
                (M.path, field(60.), TILE, 60*area, 66*area, .5), (M.path, field(60., dz=50.), TILE, 60*area, None, 1),
                (M.path, field(0., dx=30.), UP, 30*SIDE*ALONG, 36*SIDE*ALONG, 1), (M.path, tilt, TILE, 40*area, None, 1.5),
                (M.path, squeeze, UP, 30*SIDE*ALONG, None, 1.5), (M.field, squeeze, UP, 30*SIDE*ALONG, None, 1.5),
                (M.contents, tilt, TILE, 40*area, None, 1.5), (M.contents, squeeze, UP, 30*SIDE*ALONG, None, 1.5)):
            start = 1 if cause is M.field else 2
            a, b = (most(cause(later([flow]*n, where, m3, signed=signed), before=6. if signed else 0.))
                    for n in (start, start+1))
            p = power+1
            self.assertAlmostEqual(b/a*(start**p-(start-1)**p)/((start+1)**p-start**p), 1, delta=.06)

    def test_a_faster_past_counts(self):
        """Of the rock and of the plates. What was before isn't known from this interval's flow."""
        slow, fast, area = sheet(0., 35., 0.).interior, sheet(0., 90., 0.).interior, 150000*ALONG
        even = most(M.field(later([slow, slow], TILE, 35*area), before=0.))
        self.assertGreater(most(M.field(later([fast, slow], TILE, 35*area), before=0.)), 1.5*even)
        self.assertGreater(most(M.field(later([slow, slow], TILE, 35*area, tops=(200., TOP)), before=0.)), 1.5*even)
        self.assertGreater(most(M.field(later([slow, slow], TILE, 35*area, turns=(3e-5, 0.)), before=0.)), 1.5*even)
        self.assertGreater(most(M.field(later([slow, slow], TILE, 35*area), before=50.)), 1.2*even)

    def test_the_speed_put_on_faces_before_has_to_be_given(self):
        now = later([sheet(0., 60., 0.).interior]*2, TILE, 60*150000*ALONG)
        for cause in M.path, M.field, M.contents, M.stream:
            with self.assertRaisesRegex(Refused, 'intervals before'):
                cause(now)
        self.assertAlmostEqual(M.gap(trial(sheet(0., 60., 0.), TILE, 66*150000*ALONG)), 6, 6)

    def test_what_the_solve_adds_is_charged_whole(self):
        """It may be wrong altogether, so all of it counts, by its size and only on the way that it is on."""
        ports = {'up': port(60*150000*ALONG, ('collar', 0), *TILE, 1), 'out': port(3*SIDE*ALONG, ('collar', 1), *OUT, 1)}
        now = []
        for kelvin in (0., -.002, .003):
            found = rock(sheet(3., 60., 3.), ports)
            for start, end, share in ((0., .25, 1.), (.25, 1., 2.)):
                found(SimpleNamespace(start=start, end=end, cuts=([], [-SIDE, 0.], []), at=lambda x, y, z, f: (share*kelvin+0*x, None)))
            now.append((M.field(SimpleNamespace(rock=found, streams=found.streams, carried=found.book())), found.book().m))
        (none, bare), *others = now
        for terms, m in others:
            for key in ports:
                self.assertNotEqual(m[key], bare[key])
                self.assertAlmostEqual(float((terms[key].interval_j-none[key].interval_j)/abs(m[key]-bare[key])), 1, 6)

    def test_only_the_main_route_answers_for_the_face(self):
        flow, area = sheet(0., 60., 0.), 150000*ALONG
        ports = {'big': port(50*area, ('collar', 0), *TILE, 1, 60*area), 'small': port(10*area, ('collar', 0), *TILE, 1, 60*area)}
        found = rock(flow, ports)
        now = SimpleNamespace(rock=found, streams=found.streams, carried=found.book())
        apart, contents = M.field(now), M.contents(now)
        # The small one's whole charge stays where `finish_outputs` finds it, in the streams. No term may take its place.
        self.assertEqual(float(now.carried.error_j['small'])/(C*100*10*area), 1)
        self.assertNotIn('small', contents)
        self.assertEqual([terms['small'].interval_j for terms in (apart, M.path(now))], [0, 0])
        self.assertGreater(apart['big'].interval_j, 0)
        self.assertAlmostEqual(float(contents['big'].interval_j)/(C*100*10*area), 1, 6)


def column(speed, slope, drift=None, n=1, wide=3000., cells=600, steps=400):
    """Rock at 1 K comes in by the base at ``speed`` m an interval, and goes on at that plus ``slope`` a metre. ``drift`` is for
    rock that goes up faster without more of it from the base. K m of the line up from the base and K at the base, by step."""
    h, dt = wide/cells, 1/steps
    up, on = (np.append(v+slope*h*np.arange(cells), 0.) for v in (speed if drift is None else drift, 0.))
    face = up+0*on
    low, mid, high = np.zeros(cells), np.zeros(cells), np.zeros(cells)
    # d/dt K = D K'' - v K', with (K[k+1]-K[k-1])/2 of v at the cell, and D K' = speed (K-1) at the base.
    v = (face[:-1]+face[1:])/2
    v[-1] = face[-2]
    low[1:], high[:-1], mid[:] = -(D/h+v[1:]/2)/h*dt, -(D/h-v[:-1]/2)/h*dt, 1+2*D/h/h*dt
    mid[0], mid[-1] = 1+((D/h-v[0]/2)+speed)/h*dt, 1+(D/h+v[-1]/2)/h*dt
    band, kelvin, found = np.array([np.r_[0., high[:-1]], mid, np.r_[low[1:], 0.]]), np.zeros(cells), []
    for _ in range(n*steps):
        right = kelvin.copy()
        right[0] += speed*dt/h
        kelvin = solve_banded((1, 1), band, right)
        found.append((kelvin.sum()*h, kelvin[0]))
    return np.array(found)


class Stocks(unittest.TestCase):
    """Rock from the base with a stock's temperature, and what conduction makes of it. In K m3 for 1 K that the stock is off."""
    def off(self, now, key=KEY):
        """What the bound grows by for each K more."""
        low, high = (float(M.path(now, before=0., stock_k=k)[key].interval_j)/C for k in (100, 350))
        self.assertAlmostEqual(low, float(M.path(now, before=0.)[key].interval_j)/C, delta=1e-9*low+1e-12)     # the plates' contrast
        return (high-low)/250

    def test_the_sum_on_a_line_up_from_the_base(self):
        """Conduction and convergent rock together, against the exact sum and a grid."""
        for n in (1, 2):
            # Up at 60 m and .002 a metre more, together along z at as much.
            now = later([field(0., dx=60+300*(LINE+1), dz=-250*LINE[:, None])]*n, UP, 360*SIDE*ALONG, tops=(1e-9,)*n)
            flow, found = M._issued(now, 0.), column(60., .002, n=n)
            exact = 60*math.expm1(.002*n)/.002
            self.assertAlmostEqual(found[-1, 0]/exact, 1, 3)
            self.assertGreaterEqual(flow.into[0, 0][0], exact)
            self.assertLess(flow.into[0, 0][0], 1.05*exact)
            self.assertGreater(flow.into[0, 0][0]*flow.warm, found[-1, 1])
            self.assertLess(flow.into[0, 0][0]*flow.warm, 1.6*found[-1, 1])
            # Beside the collar a plate that turns goes up faster than rock comes in by the base.
            for turn, up, loose in ((5e-4, 50., 1.4), (5e-3, 500., 5.)):
                now = later([field(0., dx=1.)]*n, UP, SIDE*ALONG, tops=(1e-9,)*n, turns=(turn,)*n)
                flow, found = M._issued(now, 0.), column(1., 0., up, n=n, wide=6000.)
                self.assertGreater(found[-1, 0], 1.05*n)
                self.assertGreater(flow.into[0, 0][0], found[-1, 0])
                self.assertLess(flow.into[0, 0][0], loose*found[-1, 0])
                self.assertGreater(flow.warm*n, found[-1, 1])

    def test_counts_the_true_part_once_where_no_point_lies_in_it(self):
        """All of the rock that came in, along the whole face. The first point is 3 km from the base."""
        for n in (1, 2):
            for where, flow, area, sign in ((TILE, field(20., dx=60.), ALONG, 1), ((None, 0, 2), field(0., dx=60., dz=20.), SIDE, 1),
                                            (('y0', None, 0), field(0., dx=60., dz=-20.), SIDE, -1)):
                now = later([flow]*n, where, 20*area*150000, sign=sign, tops=(1e-9,)*n)
                with self.subTest(n=n, where=where):
                    self.assertGreaterEqual(self.off(now), 20*area*60*(n-.5)*(1-1e-6))
                    self.assertLess(self.off(now), 1.05*20*area*60*(n-.5))

    def test_another_route_on_the_face_keeps_its_charge_and_gets_the_stocks_part(self):
        """The full charge is only for the plates' range."""
        ports = {k: port(m3*150000*ALONG, giver, *TILE, 1, 20*150000*ALONG) for k, m3, giver in (
            ('big', 14, ('collar', 0)), ('small', 5, ('collar', 0)), ('plate', 1, ('plate', 'left')), ('stock', 1, ('reservoir', 's')))}
        found = rock(sheet(60., 20., 0.), ports)
        now = SimpleNamespace(rock=found, streams=found.streams, carried=found.book())
        for key in ports:
            plain, more = (float(M.path(now, stock_k=k)[key].interval_j)/C for k in (None, 300))
            self.assertEqual(plain > 0, key == 'big')
            if key == 'stock':                      # that is for its owner
                self.assertEqual(more, 0)
            else:
                self.assertGreater(more-plain, (200 if plain else 300)*20*ALONG*30*(1-1e-6))

    def test_on_the_contact_only_what_comes_in_near_it_counts(self):
        """It comes in at up to 60 m far away, and none at the contact. By conduction along the base the sum there is known."""
        slope = 60/SIDE
        for n in (1, 2):
            now = later([field(20., dx=60*np.array([1., .5, 0., 0., 0.])[:, None, None])]*n, TILE, 20*ALONG*150000, tops=(1e-9,)*n)
            mean = slope*2/3*math.sqrt(D/math.pi)*(n**2.5-(n-1)**2.5)/2.5
            self.assertGreater(self.off(now), 20*ALONG*mean)
            self.assertLess(self.off(now), .2*20*ALONG*60*(n-.5))
            # On z = 0 it does come in, half as much on the mean.
            now = later([field(0., dx=60*np.array([1., .5, 0., 0., 0.])[:, None, None], dz=20.)]*n, (None, 0, 2), 20*SIDE*150000, tops=(1e-9,)*n)
            self.assertGreater(self.off(now), 20*SIDE*30*(n-.5))
            # Where none comes in, a stock's temperature changes nothing.
            now = later([field(20+10*LINE[:, None])]*n, TILE, 15*ALONG*150000, tops=(1e-9,)*n)
            self.assertGreater(most(M.path(now, before=0.)), 1e-6*15*ALONG*150000)
            self.assertLess(self.off(now), 1e-9*15*ALONG*150000)

    def test_counts_points_with_all_their_weight(self):
        """The speed out turns round at 1 km from a wall, so 8 points lie in that piece and the first stands for 51 m of it. In
        interval 2 it hits the wall over the last 2/3 of the time, though rock came in for 22.5 m on the mean. What is true there
        may be off as much the other way. By the base from a stock, and by the outer wall beside the contact. The points only go
        some km out from the contact, but the true part of a stock's rock is all along the face."""
        out = .2*(1-150*(LINE+1))                   # m along z, by x: only the first km of the tile goes out by z = 0
        for where, dx, dz, wide in (((None, 0, 2), 15., out, SIDE), ((None, 1, 3), -15., out[::-1], None)):
            booked = []
            for kelvin in 1500., 1600.:
                now = later([field(0., dx=dx, dz=dz)]*2, where, 1., signed=.2*(1-75)*SIDE*150000, tops=(1e-9,)*2,
                            incoming=lambda wall, point, part, clock, kelvin=kelvin: np.where(point[:, 1] > -5000, kelvin, 1500.) if wide is None else
                            np.full(len(wall), kelvin))
                booked.append(float(now.carried.m[KEY])/(C*100))
            points, true = booked[1]-booked[0], .2*(wide or 5000)*22.5*.95
            with self.subTest(where=where):
                # In what is true the strip that the points are in counts for 5 km.
                self.assertGreater(points, 1.2*.2*5000*22.5*.95)
                self.assertGreaterEqual(most(M.path(now, before=0.)), points+true)
                if wide:                            # by the stock's own difference
                    self.assertGreaterEqual(self.off(now), points+true)
                    self.assertLess(self.off(now), 1.1*(points+true))


    def test_a_plates_rock_by_the_far_end_takes_it_along(self):
        for n in (1, 2):
            for where, dy, donor, sign in ((('x1', 4, None), -20., 'right', -1), (('x0', None, 2), 20., 'left', 1), (('x1', 5, None), -20., 'right', -1)):
                now = later([field(dy, dx=60.)]*n, where, 20*ALONG*150000, sign=sign, tops=(1e-9,)*n)
                now.streams.ports[KEY] = now.streams.ports[KEY]._replace(donor=('plate', donor))
                now.carried = now.rock.book()
                rocks = 0 if where[1] == 5 else 20*ALONG*60*(n-.5)
                self.assertGreaterEqual(self.off(now), rocks*(1-1e-6))
                self.assertLessEqual(self.off(now), 5*rocks)
                self.assertGreaterEqual(float(M.stream(now, before=0., stock_k=350)[KEY]['path'].interval_j)/C, 350*rocks*(1-1e-6))

    def test_a_plates_rock_beside_the_block_takes_it_along(self):
        """The line goes on below the base there, and has no more in all. Under the block there is none."""
        low, y, z = 5853500., SIDE, (0., ALONG)
        beside = [(x, y, k) for x, k in ((low, z[0]), (5891000., z[0]), (5891000., z[1]), (low, z[1]))]
        under = [(low, a, k) for a, k in ((0., z[0]), (y, z[0]), (y, z[1]), (0., z[1]))]
        for n in (1, 2):
            for ring, rocks in ((beside, 20*ALONG*60*(n-.5)), (under, 0.)):
                now = later([field(-20., dx=60.)]*n, UP, 60*SIDE*ALONG, tops=(1e-9,)*n)
                now.streams.ports['cut'] = cut(20*ALONG*37500, ('plate', 'right'))
                now.streams.charge_j['cut'], now.rock.faces = Q(0), {'cut': (ring,)}
                now.carried = now.rock.book()
                self.assertGreaterEqual(self.off(now, 'cut'), rocks*(1-1e-6))
                self.assertLessEqual(self.off(now, 'cut'), 1.1*rocks)

    def test_rock_out_by_the_base_beside_rock_that_comes_in(self):
        """All of the tile's rock goes out, but its neighbour's comes in and warms it. On a grid along z and up."""
        slope, h, wide, steps = 60/ALONG, 50., 40, 40
        z = np.arange(-60, 60)*h+h/2
        along, up = (sparse.diags([np.ones(k-1), np.r_[-1., -2*np.ones(k-2), -1.], np.ones(k-1)], [-1, 0, 1]) for k in (len(z), wide))
        # The speed is the same all the way up, so rock only moves along x. Upwind.
        blocks = [slope*v/h*(sparse.diags([np.ones(wide-1), -np.ones(wide)], [-1, 0]) if v > 0 else
                             sparse.diags([-np.r_[0., np.ones(wide-1)], np.ones(wide-1)], [0, 1])) for v in z]
        for k, v in enumerate(z):                   # out by the base rock takes its heat along, which changes no temperature
            blocks[k] = blocks[k] if v > 0 else -slope*v/h*sparse.diags([-np.r_[np.ones(wide-1), 0.], np.ones(wide-1)], [0, 1])
        move = D/h**2*(sparse.kron(along, sparse.eye(wide))+sparse.kron(sparse.eye(len(z)), up))+sparse.block_diag(blocks)
        solve = splu(sparse.csc_matrix(sparse.eye(move.shape[0])-move/steps))
        source, kelvin = np.zeros((len(z), wide)), np.zeros(move.shape[0])
        source[:, 0] = np.maximum(slope*z, 0.)/h
        for n in (1, 2):
            out = 0.
            for _ in range(steps):
                kelvin = solve.solve(kelvin+source.ravel()/steps)
                out += (np.maximum(-slope*z, 0.)*kelvin.reshape(len(z), wide)[:, 0]).sum()*h/steps*SIDE
            now = later([field(0., dx=60*LINE[:, None])]*n, ('z0', None, 0), 30*SIDE*ALONG, sign=-1, tops=(1e-9,)*n)
            self.assertGreater(out, 10)
            flow = M._issued(now, 0.)
            self.assertGreater(M._warmed(flow, flow.ways[0]), out)      # and what may have come in here is apart from it
            self.assertGreaterEqual(self.off(now), (M._warmed(flow, flow.ways[0])+M._returned(flow, flow.ways[0], -1))*(1-1e-9))
            self.assertLess(self.off(now), .02*30*SIDE*ALONG)
        # In the interval before it came in and now hardly any does: the warmth is still there.
        flows = [field(0., dx=60*LINE[:, None]), field(0., dx=-abs(60*LINE[:, None]))]
        flow = M._issued(later(flows, ('z0', None, 0), 30*SIDE*ALONG, sign=-1, tops=(1e-9,)*2), 0.)
        self.assertGreater(M._warmed(flow, flow.ways[0]), out/4)
        # And with none in at all there is nothing.
        now = later([field(0., dx=-60.)], ('z0', None, 0), 60*SIDE*ALONG, sign=-1, tops=(1e-9,))
        self.assertLess(self.off(now), 1e-9*60*SIDE*ALONG)

    def test_plates_of_one_temperature_and_a_stock_that_is_off(self):
        """The contrast is nil, and that must not hide the stock."""
        with mock.patch.dict(LAYER, T_R=LAYER['T_L']):
            for n in (1, 2):
                now = later([field(20., dx=60.)]*n, TILE, 20*ALONG*150000, tops=(1e-9,)*n, incoming=lambda wall, point, part, clock: np.full(len(wall), 1500.))
                now.streams.charge_j[KEY] = Q(0)
                now.carried = now.rock.book()
                self.assertEqual(now.rock.sheet.jump, 0)
                rocks = 50*20*ALONG*60*(n-.5)*(1-1e-6)
                self.assertGreaterEqual(float(M.path(now, before=0., stock_k=50)[KEY].interval_j)/C, rocks)
                self.assertGreaterEqual(sum(float(t.interval_j) for t in M.stream(now, before=0., stock_k=50)[KEY].values())/C, rocks)
                self.assertEqual(M.path(now, before=0.)[KEY].interval_j, 0)

    def test_a_volume_that_is_too_large_for_the_flow_can_be_a_stocks_rock(self):
        """Then no more than the flow takes counts, but with the stock's difference."""
        for where, stock in ((TILE, True), ((None, 1, 5), False)):
            # It turns round within the face, so no figure for points is there and the full charge is.
            now = later([field(1e-6*LINE[:, None], dx=60.)], where, 5e6, signed=5e-7*ALONG*150000, tops=(1e-9,))
            plain, more = (sum(float(t.interval_j) for t in M.stream(now, before=0., stock_k=k)[KEY].values())/C for k in (None, 300))
            taken = M._issued(now, 0.).ways[0].taken
            self.assertGreater(taken, 0)
            self.assertAlmostEqual((more-plain)/taken, 200 if stock else 0, delta=1e-3)


class Contents(unittest.TestCase):
    def test_turning_runs_cover_isolated_sheet_points(self):
        nodes, weights = contact_rock._nodes(np.array([0., .42, 1.]), 8)
        parts = (nodes*M._PARTS).astype(int)
        for indices in ([12], [12, 13], [12, 37], [0, 12, 37], range(M._PARTS)):
            both = np.isin(np.arange(M._PARTS), indices)
            share = M._turn_share(both)
            self.assertGreaterEqual(2*share+1e-14, both.mean()+weights[both[parts]].sum())
            self.assertLessEqual(share, 1.)
        both = np.arange(M._PARTS) == 12
        self.assertLess(M._turn_share(both), .25)

    def test_no_bound_where_the_contact_goes_both_ways(self):
        now = trial(sheet(0., lambda z: 20+40*z, 0.), TILE, 10*150000*ALONG, signed=1)
        self.assertIsNone(M.contents(now)[KEY].interval_j)

    def test_points_in_rock_from_outside_count_by_what_they_hold(self):
        """By z-, past the first point at 2.5 km. `path` has what they were booked with, so `contents` is as without a wall."""
        booked, terms = [], []
        for kelvin in 1500., 1600.:
            fast = sheet(0., 60., 3000.)
            fast.incoming = lambda wall, point, part, clock, kelvin=kelvin: np.full(len(wall), kelvin)
            now = trial(fast, TILE, 60*150000*ALONG)
            booked.append(float(now.carried.m[KEY])/(C*100))
            terms.append(most(M.path(now)))
        true = 60*3000/2*150000
        self.assertGreater(booked[1]-booked[0], .4*true)
        self.assertGreaterEqual(min(terms), booked[1]-booked[0]+true)
        self.assertAlmostEqual(most(M.contents(now))/most(M.contents(trial(sheet(0., 60., 0.), TILE, 60*150000*ALONG))), 1, 6)

    def test_rock_that_turns_away_from_the_contact_costs_more(self):
        """The same speeds at y = 0, with and without a change along y. Beside a wall no point sees that it turns."""
        for turn, low, high in ((.5, 2., 9.), (1., 0., 1.)):
            found = []
            for slope in (0., 5.):
                flow = field(0., 30*(LINE[:, None]+turn)+slope*LINE[:, None, None])
                m3 = (30*(turn-.5)-slope/2)*SIDE*ALONG+1
                found.append(most(M.contents(trial(BirthSheet(flow, LAYER, None), UP, 7.5*SIDE*ALONG, signed=m3))))
            more = (found[1]-found[0])/(5/SIDE*D/4*ALONG)
            self.assertGreaterEqual(more, low)
            self.assertLess(more, high)

    def test_the_points_of_even_rock_are_out_too(self):
        """Nothing bends, but heat in the root of time is no polynomial. Against three times the points, for any speed."""
        real, near = contact_rock.CarriedRock._add, 0.
        for speed in 60., 1500., 4000.:
            for inner, where, m3 in ((sheet(0., speed, 0.), TILE, speed*150000*ALONG),
                                     (sheet(30., speed, 0.), UP, 30*SIDE*ALONG)):
                now = trial(inner, where, m3)
                with mock.patch.object(contact_rock.CarriedRock, '_add', lambda self, *a: real(self, *a[:-1], 3*a[-1])):
                    fine = trial(inner, where, m3)
                bound, tail = M.contents(now)[KEY].interval_j, HEAT_CAPACITY*100*Q(m3)/10**12
                self.assertGreater(float(bound/tail), 2)
                self.assertLess(abs(now.carried.m[KEY]-fine.carried.m[KEY]), bound-tail)
                near = max(near, float(bound/tail)/1e12) if speed == 60. else near
        self.assertLess(near, 1e-5)                 # of all the heat there could be, at a speed that rock has

    def test_holds_what_more_points_change_in_the_second_interval(self):
        real = contact_rock.CarriedRock._add
        bend = [sheet(1., lambda z: 60+40*z, 0.).interior]*2
        for speeds, where, m3, giver in ((bend, TILE, 40*150000*ALONG, 0), ([sheet(1., 40., 0.).interior]*2, TILE, 40*150000*ALONG, 0),
                                         ([sheet(3., lambda z: 60+40*z, 0.).interior]*2, OUT, 3*SIDE*ALONG, 1),
                                         ([sheet(30., 60., 0.).interior]*2, UP, 30*SIDE*ALONG, 0)):
            given = dict(giver=giver, incoming=lambda wall, point, part, clock: np.full(len(wall), 1550.))
            now = later(speeds, where, m3, **given)
            with mock.patch.object(contact_rock.CarriedRock, '_add', lambda self, *a: real(self, *a[:-1], 3*a[-1])):
                fine = later(speeds, where, m3, **given)
            bound = most(M.contents(now, before=0.))
            self.assertLessEqual(abs(float(now.carried.m[KEY]-fine.carried.m[KEY]))/(C*100), bound)
            self.assertLess(bound/m3, 1.5e-3)

    def turned(self, before, after, where, axis, giver=0, sign=-1):
        """Rock that went ``before`` m and now goes ``after`` along x or y, all of it alike. What came in has the heat of the
        other plate. The most that all terms say, the full charge, and how far 8 points are out, K m3 of the contrast."""
        flows, real = [sheet(*(v*(a == axis) for a in range(3))).interior for v in (before, after)], contact_rock.CarriedRock._add
        area = (150000 if axis else SIDE)*ALONG
        args = flows, where, abs(after)*area
        more = dict(giver=giver, sign=sign, signed=after*area, tops=(1e-9, 1e-9), incoming=lambda wall, point, part, clock: np.full(len(wall), 1550.))
        # From here on the rock was here at birth, and points on either side of it see no step.
        cut = min(1., -before/after)
        with mock.patch.object(contact_rock.CarriedRock, '_add', lambda self, face, signs, window, *a: sum(
                real(self, face, signs, part, *a) for part in ((0., cut), (cut, 1.)))):
            fine = later(*args, **more)
        now = later(*args, **more)
        terms = M.stream(now, before=0.)[KEY]
        self.assertTrue(all(term.bound for term in terms.values()))
        return [float(v)/(C*100) for v in (sum(term.interval_j for term in terms.values()), now.streams.charge_j[KEY],
                                           abs(now.carried.m[KEY]-fine.carried.m[KEY]))]

    def test_holds_rock_that_came_in_before_and_goes_out_again(self):
        """By the base, and by the outer wall. Nothing changes in space, but the heat of what leaves has a step in time."""
        for speeds, where, giver, sign in (((5., -10.), ('z0', None, 0), 0, -1), ((3., -10.), ('z0', None, 0), 0, -1),
                                           ((9., -10.), ('z0', None, 0), 0, -1), ((-3., 10.), ('z1', 1, None), 1, 1)):
            found, full, off = self.turned(*speeds, where, 0, giver, sign)
            self.assertGreater(off/full, 1e-5)
            # That part of the volume, at the base anywhere on the tile. A trench has the plate's own heat far from the contact.
            self.assertGreaterEqual(found, -speeds[0]/speeds[1]*full*(1 if where[0] == 'z0' else 12*math.sqrt(2*D)/SIDE))

    def test_holds_rock_that_only_came_in_far_from_the_contact(self):
        """A base tile's supply has one temperature, wherever it comes in. Rock that goes out again there has it too, but no
        point lies so far out. It came in where s, the way to the far end, is over 1/3, and is back for 3s-1 or 6s-2 of the
        interval. The booked heat is only that of the layer."""
        s = np.array([1., .5, 0., 0., 0.])[:, None, None]
        for out, share in ((10, 1/2), (5, 7/12)):
            m3 = out*SIDE*ALONG
            now = later([field(0., dx=-10+30*s), field(0., dx=-out)], ('z0', None, 0), m3, sign=-1, tops=(1e-9, 1e-9),
                        incoming=lambda wall, point, part, clock: np.full(len(wall), 1573.))
            self.assertLess(abs(float(now.carried.m[KEY]))/(C*100), 3e-3*m3)
            total = float(sum(term.interval_j for term in M.stream(now, before=0.)[KEY].values()))/(C*100)
            self.assertGreaterEqual(total, share*m3)
            self.assertLess(total, .8*m3)           # not all of the route
            more = float(sum(term.interval_j for term in M.stream(now, before=0., stock_k=200)[KEY].values()))/(C*200)
            self.assertGreaterEqual(more, share*m3) # for a stock that is off by more than the plates

    def test_holds_rock_from_the_base_on_a_face_beside_it(self):
        """What came in by the base far from the contact and crosses z = 0 has the supply's temperature too, in any interval."""
        ends = []
        for n in (1, 2):
            now = later([field(0., dx=60., dz=20.)]*n, (None, 0, 2), 20*SIDE*150000, tops=(1e-9,)*n,
                        incoming=lambda wall, point, part, clock: np.full(len(wall), 1573.))
            self.assertGreaterEqual(most(M.path(now, before=0.)), 20*SIDE*60*(n-.5)*(1-1e-6))
            # Rock from the outer wall has its own plate's.
            now = later([field(0., dx=-60., dz=20.)]*n, (None, 1, 3), 20*SIDE*150000, tops=(1e-9,)*n)
            self.assertLess(most(M.path(now, before=0.)), 1.1*20*60*(n-.5)*2*M._issued(now, 0.).half)
            # And the face at the far end of the tile, where all else is a plate's own. The tile above the base has no such rock.
            for lower, upper, rocks in ((None, 0, 20*ALONG*60*(n-.5)), (None, 1, 0.)):
                now = later([field(-20., dx=60.)]*n, ('x0', lower, upper), 20*ALONG*150000, giver=upper, sign=-1, tops=(1e-9,)*n)
                self.assertGreaterEqual(most(M.path(now, before=0.)), rocks*(1-1e-6))
                self.assertLessEqual(most(M.path(now, before=0.)), 5*rocks)
                ends.append(most(M.path(now, before=0.)))
        self.assertAlmostEqual(ends[2]/ends[0], 3, delta=.1)

    def test_rock_from_the_base_goes_faster_far_from_the_contact(self):
        """Through z = 0 and the outer face along z. At the part s of the way to the far end it crosses at s*s of 60 m, so
        beside the contact it hardly does. In the interval before it doesn't at all."""
        s = np.array([1., .5, 0., 0., 0.])[:, None, None]
        for n in (1, 2):
            for where, dz in (((None, 0, 2), 60.), (('y0', None, 0), -60.)):
                now = later([field(0., dx=60.)]*(n-1)+[field(0., dx=60., dz=dz*s*s)], where, 20*SIDE*150000, sign=1 if dz > 0 else -1, tops=(1e-9,)*n,
                            incoming=lambda wall, point, part, clock: np.full(len(wall), 1573.))
                rocks, terms = .999999*20*SIDE*60*(n-.5), M.stream(now, before=0.)[KEY].values()
                with self.subTest(n=n, where=where):
                    self.assertGreaterEqual(most(M.path(now, before=0.)), rocks)
                    self.assertGreaterEqual(sum(term.interval_j for term in terms), C*100*rocks)

    def test_a_contact_that_turns_round_has_no_step(self):
        """The rock on both sides was here at birth, so what 8 points miss is as small as if it had gone one way."""
        for before, after in ((-40., 60.), (-60., 60.), (-90., 60.)):
            found, full, off = self.turned(before, after, TILE, 1, sign=1)
            self.assertLessEqual(off, found)
            self.assertLess(off/full, 1e-6)
            self.assertLess(found/full, 1e-3)

    def test_rock_that_hardly_came_in_costs_little(self):
        """As little as the projection puts on a face. Even at the first point such rock has long left."""
        for speeds, where, giver, sign in (((1e-12, -10.), ('z0', None, 0), 0, -1), ((-1e-12, 10.), ('z1', 1, None), 1, 1)):
            with_it, without = (self.turned(v, speeds[1], where, 0, giver, sign) for v in (speeds[0], 0.))
            self.assertLess(with_it[2]/with_it[1], 1e-9)
            self.assertGreater(with_it[0]-without[0], .9e-12*(SIDE if giver == 0 else 12*math.sqrt(2*D))*ALONG)
            self.assertLess((with_it[0]-without[0])/with_it[1], 1e-12)

    def test_holds_all_that_is_seen_to_come_back(self):
        """By where paths from all over the base lead, in flows that change, the last with an interval between."""
        z, y = (np.array([10., -45., -100., -100., -100.])[at] for at in ((None, slice(None), None), (slice(None), None, None)))
        n = 40
        for flows, least in (([field(0., dx=z), field(0., dx=z-20)], .4), ([field(0., dx=y), field(0., dx=y-30)], .4),
                             ([field(0., dx=z+30), field(0., dx=0*z-5), field(0., dx=z-10)], 2.)):
            now = later(flows, ('z0', None, 0), 60*SIDE*ALONG, sign=-1, tops=(1e-9,)*len(flows),
                        incoming=lambda wall, point, part, clock: np.full(len(wall), 1550.))
            known, face = M._issued(now, 0.), now.rock.through['z0None0'][0]
            place = np.meshgrid(*(low+(high-low)*(np.arange(n)+.5)/n for low, high in face.span[1:]), indexing='ij')
            out, seen = -flows[-1].rock(face.span[0][0], *place, 0.)[..., 0]*float(M.DURATION), 0.
            for f in (np.arange(20)+.5)/20:
                back = backtrace_stages(flows, face.span[0][0]+1e-6, *place, f, stop_at_wall=True).wall == -1
                seen += (out*(back & (out > 0))).mean()*SIDE*ALONG/20
            self.assertGreater(seen, least*SIDE*ALONG)
            self.assertLess(seen, M._returned(known, known.ways[0], -1))

    def test_holds_the_points_in_rock_that_came_back(self):
        """What the booked heat has of such rock is what changes if it comes in with other heat. On top of what is true."""
        for before, after, where, giver, sign in ((5., -10., ('z0', None, 0), 0, -1), (-3., 10., ('z1', 1, None), 1, 1)):
            flows, booked = [sheet(v, 0., 0.).interior for v in (before, after)], []
            for kelvin in 1500., 1600.:
                now = later(flows, where, 10*SIDE*ALONG, giver=giver, sign=sign, tops=(1e-9, 1e-9),
                            incoming=lambda wall, point, part, clock, kelvin=kelvin: np.full(len(wall), kelvin))
                booked.append(float(now.carried.m[KEY])/(C*100))
            known = M._issued(now, 0.)
            true = -before*ALONG*(SIDE if giver == 0 else known.half+known.top)
            found = M._returned(known, known.ways[0], sign)+M._sampled(now.rock, known, known.ways[0], 1., 1.)
            self.assertGreater(booked[1]-booked[0], .01*abs(true))
            self.assertGreaterEqual(found, abs(true)+booked[1]-booked[0])
            # What came in may have come from beyond the face, and beside the outer wall only the speed out limits it.
            self.assertLess(found, 1.02*(abs(true)*(1 if giver == 0 else (SIDE+2*known.top)/(known.half+known.top))+booked[1]-booked[0]))

    def test_a_wall_far_from_the_contact_costs_nothing(self):
        """What comes in there is as warm as the plate, so it only counts beside the contact, at either end of a tile."""
        for giver, y, near in ((0, [9., -9., -9., -9., -9.], False), (0, [-9., -9., 9., -9., -9.], True),
                               (1, [-9., -9., -9., -9., 9.], False), (1, [-9., -9., 9., -9., -9.], True)):
            now = later([field(0., dx=-np.array(y)[:, None, None]), field(0., dx=20.)], ('z1', 4*giver+1, None), 20*SIDE*ALONG, giver=giver,
                        tops=(1e-9, 1e-9), incoming=lambda wall, point, part, clock: np.full(len(wall), 1550.))
            known = M._issued(now, 0.)
            found, wide = M._returned(known, known.ways[0], 1), known.half+known.top
            self.assertGreaterEqual(found, 8.*wide*ALONG if near else 0.)
            self.assertLessEqual(found, 40.*wide*ALONG if near else 0.)

    def test_what_can_come_back_in_one_flow(self):
        """Even speeds of 0.5 m out, in rock that changes its speed by g top on the way. It has to slow down to nil first and
        so, on the mean, goes half as fast as that. None can be more than came in, from as far beyond the face as rock goes."""
        size, face = [150000., 1e5, 125000.], SimpleNamespace(axis=0, owners=(0, None))
        for count, g, came, want in ((1, .9, 9., 0.), (1, 1.1, 9., .5), (2, 1.9, 9., 0.), (2, 2.1, 9., .5), (1, 1.1, .2, .2*math.exp(2.2*.01))):
            flow = SimpleNamespace(count=count, g=.01*g, top=100., gap=0., half=2e5, back={(0, 0, 1): came})
            way = SimpleNamespace(face=face, size=size, up=[0, 1, 1], edges={2: 0}, outs=np.full((1, 3, 3), .5).repeat(count, 0),
                                  local=SimpleNamespace(g=flow.g, normal=g))
            if count > 1:
                way.outs[0] = 9.                    # it went out then, so it doesn't count
            extra = (1+200/1e5)*(1+200/125000) if came < .5 else 1
            face.owners = (None, 0)                 # no points of the collar's own rock
            self.assertAlmostEqual(M._returned(flow, way, 1)/1.25e10, want*extra, 9)
        # What went out at 4 m and now goes at 9 m was never outside, but at 0.2 m it may have been.
        flow.count, flow.back, way.outs = 2, {(0, 0, 1): 9.}, np.stack([np.full((3, 3), v) for v in (4., 9.)])
        self.assertEqual(M._returned(flow, way, 1), 0)
        way.outs[0] = .2
        self.assertAlmostEqual(M._returned(flow, way, 1)/1.25e10, 9, 9)
        # An interval ago or two.
        flow.count, way.outs = 3, np.stack([np.full((3, 3), v) for v in (.1, 9., 9.)])
        self.assertAlmostEqual(M._returned(flow, way, 1)/1.25e10, 9, 9)

    def test_the_root_of_the_time_since_birth_costs_little(self):
        """Eight points in the root of this interval's part, for what grows with the time since birth."""
        at, weight = (np.polynomial.legendre.leggauss(8)[0]+1)/2, np.polynomial.legendre.leggauss(8)[1]/2
        fine, by = (np.polynomial.legendre.leggauss(60)[0]+1)/2, np.polynomial.legendre.leggauss(60)[1]/2
        for since in 1, 2, 9:
            for v in .02, .5, 1.5:                          # of the label at the end, by the layer's width then
                def heat(r, along, since=since, v=v):
                    t = (since+r*r)/(since+1)
                    label = v*(along*since+r*r)/(since+1)
                    z = label/np.sqrt(t)
                    return 2*r*np.array([erfc(z), np.sqrt(t)*(np.exp(-z*z)/math.sqrt(math.pi)-z*erfc(z))])
                for along in 0., 1., -1.:
                    off = abs(heat(at, along)@weight-heat(fine, along)@by)
                    self.assertLess(off.max(), M._later_points(v))

    def test_holds_what_more_points_change(self):
        real = contact_rock.CarriedRock._add
        for flow, where, m3, giver in ((sheet(0., lambda z: 60+40*z, 0.), TILE, 40*150000*ALONG, 0),
                                       (sheet(3., lambda z: 60+40*z, 0.), OUT, 3*SIDE*ALONG, 1)):
            flow.incoming = lambda wall, point, part, clock: np.full(len(wall), 1550.)
            now = trial(flow, where, m3, giver=giver)
            with mock.patch.object(contact_rock.CarriedRock, '_add', lambda self, *a: real(self, *a[:-1], 3*a[-1])):
                fine = trial(flow, where, m3, giver=giver)
            bound = most(M.contents(now))
            self.assertLessEqual(abs(float(now.carried.m[KEY]-fine.carried.m[KEY]))/(C*100), bound)
            self.assertLess(bound/m3, 3e-4)
            if where == TILE:                       # half a slope times the way, for the label, on top of the clock's
                self.assertGreater(bound, 1.2*.8*60*40/ALONG*60/math.sqrt(4*math.pi*D)*150000*ALONG)



class Stream(unittest.TestCase):
    def test_the_rock_that_a_flow_takes_each_way(self):
        """Against many points, for flows that turn round anywhere on the face. It is exact where one direction is even."""
        chance, at = np.random.default_rng(3), (np.arange(2000)+.5)/2000
        shape = np.array([2*(at-.5)*(at-1), 4*at*(1-at), 2*at*(at-.5)])
        for even in (True, False)*6:
            nodes = chance.normal(size=(1 if even else 3, 3))*np.ones((3, 1))+chance.normal()/2
            v = shape.T@nodes@shape
            for sign in (1, -1):
                got, want = M._taken(sign*nodes), np.maximum(sign*v, 0).mean()
                self.assertGreaterEqual(got, want*(1-1e-6))
                if even:
                    self.assertAlmostEqual(got, want, places=5)

    def test_volume_that_the_flow_does_not_take_has_no_heat(self):
        """Rock leaves by the outer wall, but for 2e-9 m close to y = 0, half of it put on the face. The volume issued the other way is far more."""
        flow = BirthSheet(field(0., -5*LINE[:, None, None]-1e-9), LAYER, None)
        flow.incoming = lambda wall, point, part, clock: np.full(len(wall), 1550.)
        net, taken = (2.5-2e-9)*SIDE*ALONG, 4e-18/(2*5/SIDE)*ALONG
        ports = {'out': port(net, ('collar', 1), *OUT, 1, net), 'in': port(1e-3, ('plate', 'left'), *OUT, -1, net),
                 'other': port(1e-4, ('plate', 'right'), *OUT, -1, net)}
        found = rock(flow, ports)
        now = SimpleNamespace(rock=found, streams=found.streams, carried=found.book())
        now.carried.m['in'] = Q(-7)                 # what was booked is wrong too
        terms = M.stream(now)
        self.assertTrue(all(row.keys() == set(CAUSES['stream']) for row in terms.values()))
        for key in 'in', 'other':
            total = sum(term.interval_j for term in terms[key].values())
            self.assertTrue(all(term.bound for term in terms[key].values()))
            self.assertAlmostEqual(float(total-abs(now.carried.m[key]))/(C*100*taken), 1, delta=.05)
        self.assertEqual(terms['out'], {cause: getattr(M, cause)(now)['out'] for cause in terms['out']})

    def test_a_stocks_rock_beside_the_collars_own_keeps_its_charge(self):
        """`CarriedRock` books nothing for it, and it may have another temperature than the two plates."""
        ports = {'own': port(50*150000*ALONG, ('collar', 0), *TILE, 1, 60*150000*ALONG),
                 'stock': port(1e6, ('reservoir', 's'), *TILE, 1, 60*150000*ALONG)}
        found = rock(sheet(0., 60., 0.), ports)
        terms = M.stream(SimpleNamespace(rock=found, streams=found.streams, carried=found.book()))
        self.assertEqual({cause: term.interval_j for cause, term in terms['stock'].items()}, dict(path=0, field=0))
        # Its rock is in the heat of the face, all of which went to the other route.
        alone = M.contents(trial(sheet(0., 60., 0.), TILE, 60*150000*ALONG))[KEY].interval_j
        self.assertAlmostEqual(float(terms['own']['contents'].interval_j-alone)/(C*100*1e6), 1, 3)

    def test_the_flow_is_looked_at_once(self):
        now = trial(sheet(0., 60., 0.), TILE, 60*150000*ALONG)
        with mock.patch.object(M, '_issued', wraps=M._issued) as issued:
            M.stream(now)
        self.assertEqual(issued.call_count, 1)

    def test_a_route_that_nothing_is_known_of_keeps_its_charge(self):
        ports = {'big': port(50*150000*ALONG, ('collar', 0), *TILE, 1, 60*150000*ALONG),
                 'small': port(10*150000*ALONG, ('collar', 0), *TILE, 1, 60*150000*ALONG),
                 'stock': port(5, ('reservoir', 's'), 'z0', None, 0, 1)}
        found = rock(sheet(0., 60., 0.), ports)
        terms = M.stream(SimpleNamespace(rock=found, streams=found.streams, carried=found.book()))
        for key in 'small', 'stock':
            self.assertEqual({cause: term.interval_j for cause, term in terms[key].items()}, dict(path=0, field=0))


if __name__ == '__main__':
    unittest.main()
