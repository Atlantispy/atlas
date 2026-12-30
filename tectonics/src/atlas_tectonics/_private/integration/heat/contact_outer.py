"""What a trench does to the rock beside it, at any place and moment, as if nothing else were there (#138).

`contact_layer` solves the same case interval by interval and that is what is booked. The collar's solve needs it in
between, on walls that the trench moves along: two uniform plates of one rock, of which the left one sinks at constant
speed while the right one stays with the contact. Its Laplace transform is short, and a sum over a contour that wraps
the negative axis (Weideman, SIAM J. Numer. Anal. 44, 2006) turns it back to about 1e-12 of the contrast.

That holds until the speed changes. From then on `changed` steps on in time, interval by interval, for the twelve speeds
that the layer has too.
"""
from functools import lru_cache, partial
import math
from typing import NamedTuple

import numpy as np
from scipy.special import erfc, erfcx
from threadpoolctl import threadpool_limits

from atlas_tectonics.integration.heat.mimetic_heat import _q
from atlas_tectonics.regional.execution3d import _cancel
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, MOST_AGE, NODES, Refused
from .contact_reach import _speeds
from .elements import Axis, FIT, RATE

_POINTS = 28                    # fewer leave more of the sum out, more lose digits to rounding
_ANGLES = (2*np.arange(_POINTS)+1)*math.pi/_POINTS-math.pi
_TURN = .6407*_ANGLES
_PLACES = _POINTS*(-.6122+.5017*_ANGLES/np.tan(_TURN)+.2645j*_ANGLES)               # s t
_STEPS = np.exp(_PLACES)/1j*(.5017/np.tan(_TURN)-.5017*_TURN/np.sin(_TURN)**2+.2645j)     # weight of each

_NODES = np.array([float(node) for node in NODES])      # shares of the greatest speed
_END, _SURE = 150e3, 1e-6                               # m: where the collar ends in y, and more than places are out by
_AWAY = np.array([60., 150., 400., 1000., 2500., 6000., 14000., 30000., 80000.])    # m. Further off nothing warms


def _back(transform, since, speed, beside=0.):
    """The function of time whose Laplace transform is ``transform(s, p, q)``. A plate's disturbance dies away from the
    contact as exp(-p depth) in the sinking plate and exp(-q depth) in the other, which goes away at ``beside``."""
    since, speed, beside = (np.asarray(v, float)[..., None] for v in (since, speed, beside))
    if np.any((since < 0) | (since > MOST_AGE)):
        raise Refused(f'a trench is answered for up to {MOST_AGE} intervals')
    there = since > 0
    s = _PLACES/np.where(there, since, 1)
    d = float(DIFFUSED)
    p, q = (speed+np.sqrt(speed**2+4*d*s))/(2*d), np.sqrt((beside/(2*d))**2+s/d)-beside/(2*d)
    return (transform(s, p, q)*_STEPS*np.where(there, 1/np.where(there, since, 1), 0)).sum(-1).real


class Course(NamedTuple):
    """One interval of a trench that has changed speed, for a left plate at 0 and a right one at 1."""
    since: float                                    # when it starts, in intervals after birth
    starts: np.ndarray                              # of its steps, as parts of it, and its end
    fits: np.ndarray                                # step, power of the time within it, speed, place
    end: np.ndarray                                 # speed, place


@lru_cache(1)
def _line():
    """Elements across the contact, and what the left plate's motion brings."""
    line = Axis([*-_AWAY[::-1], 0., *_AWAY], 8)
    carries = np.zeros_like(line.stiff)
    for k in range(line.count//2):
        carries[np.ix_(line.index[k], line.index[k])] += line.weight[k][:, None]*line.slope*line.scale[k]
    return line, carries


def changed(past, since, top_m, cancel=None):
    """What `temperature` needs for the interval that starts ``since`` intervals after birth, at the new ``top_m``.
    None while the speed has always been the same.

    ``past`` is the only speed there was before, or else the ``end`` of the interval before.
    """
    first = not isinstance(past, np.ndarray)
    if first and past == top_m:
        return None
    line, carries = _line()
    if first:
        past = (line.x >= 0)+_warmed(line.x, since, _NODES[:, None]*float(past))
    starts, fits, mass = [0.], [], np.diag(line.mass)
    while starts[-1] < 1:                           # a new speed starts with a kink at the contact
        _cancel(cancel)
        step = min(1-starts[-1], max(2.**-8, starts[-1]/4))
        grows, stages = np.kron(RATE/step, mass), np.repeat(past[:, None], 4, 1)
        with threadpool_limits(1):                  # more threads change the last bits
            for node, held in zip(_NODES, stages, strict=True):
                rate = float(DIFFUSED)*line.stiff+float(top_m)*node*carries
                held[1:] += np.linalg.solve(grows+np.kron(np.eye(3), rate), np.tile(-rate@held[0], 3)).reshape(3, -1)
        fits.append(np.einsum('pc,ncj->pnj', FIT, stages))
        past = stages[:, -1].copy()                 # the rest of the stages can go
        starts.append(starts[-1]+step)
    return Course(since, np.array(starts), np.array(fits), past)


def temperature(record, x, y, top_m, since, turned, course=None):
    """Temperature in K at these places, ``since`` intervals after the trench's birth. All but the record may be arrays.

    ``x`` and ``y`` are in m from the axis: at birth the contact lay along ``x``, and the right plate at positive ``y``.
    By now the contact and the right plate have turned by ``turned`` rad from x towards y. ``top_m`` is how far the left
    plate moves towards the right one in an interval, at the outer radius, and has done since birth. If it hasn't,
    ``course`` is what `changed` gave for this interval, and ``since`` lies within it. That is about 1e-4 K out for 100 K
    between the plates.
    """
    left, right = (float(_q(record[name])) for name in ('T_L', 'T_R'))
    radius, depth = _place(x, y, turned)
    if course:
        return left+(right-left)*_along(course, depth, radius/float(_q(record['ring'][1])), since)
    return np.where(depth < 0, left, right)+(right-left)*_warmed(depth, since, _speed(record, radius, top_m))


def _warmed(depth, since, speed, beside=0.):
    """How much a trench of one speed has warmed the rock, for a left plate at 0 and a right one at 1."""
    depth = np.asarray(depth)[..., None]
    return _back(lambda s, p, q: _disturbance(s, p, q, depth), since, speed, beside)


def _disturbance(s, p, q, depth):
    return np.where(depth < 0, q*np.exp(p*np.minimum(depth, 0)), -p*np.exp(-q*np.maximum(depth, 0)))/(s*(p+q))


def _along(course, depth, share, since):
    """The same from a course, with the plates' own temperatures, where the speed is this share of the greatest."""
    depth, share, part = np.broadcast_arrays(depth, share, np.asarray(since, float)-course.since)
    shape, (depth, share, part) = depth.shape, (v.ravel() for v in (depth, share, part))
    step = np.clip(np.searchsorted(course.starts, part, side='right')-1, 0, len(course.fits)-1)
    into = (part-course.starts[step])/np.diff(course.starts)[step]
    line = _line()[0]
    element, (value, _) = line.rows(np.clip(depth, -_AWAY[-1], _AWAY[-1]))
    of = np.array([np.prod([(share-other)/(node-other) for other in _NODES if other != node], 0) for node in _NODES])
    fits = np.moveaxis(course.fits, -1, 1)[step[:, None], line.index[element]]          # moment, place, power, speed
    return np.einsum('mjpn,mj,mp,nm->m', fits, value, np.vander(into, 4, increasing=True), of, optimize=True).reshape(shape)


def disturbed(record, x, y, since, turned):
    """The most, K, by which `temperature` can differ here from the birth temperature of the plate that is here now,
    whatever the speeds have been.

    ``turned`` must hold all that the right plate has turned, along with the left one or not. Only that counts: rock
    of the right plate keeps its distance from the contact, and the left plate has only come nearer. So this rock was
    never closer to the contact than now, and the contact never further from its birth temperature than the plates are
    apart. Rock beside a wall kept that far off is out by erfc(z) of it, at most exp(-z z). Rounded up.

    This is for one moment. Between two moments the contact may have passed the place, and then nothing less than the
    whole contrast holds for both.
    """
    return _off(record, np.abs(_place(x, y, turned)[1]), since)


def _off(record, away, since):
    contrast = float(abs(_q(record['T_R'])-_q(record['T_L'])))
    away = np.maximum(away-_SURE, 0)
    spread = 4*float(DIFFUSED)*np.maximum(since, 1e-200)                # and at birth only the contact is off
    return contrast*(np.exp(-away**2/spread)*(1+1e-12)+1e-300)


def depths(x, y, turns):
    """Distance straight to the contact's plane, m, below zero in the left plate: at these corners, once for each angle.

    It is less than the way along the arc. At one moment it is linear in x and y, and at one place it only grows or only
    shrinks between two angles, so it is least at a corner.
    """
    return np.array([y*math.cos(turn)-x*math.sin(turn) for turn in turns])


def inlet(record, *, side, x_m, since, window, turned):
    """Rock at one end of the collar, y = -150 km for ``side`` -1 or 150 km for 1: the birth temperature of the plate
    that is there, K, exact, and the most by which this trench alone can have changed it, K, rounded up.

    Both hold for every place from ``x_m[0]`` to ``x_m[1]`` and every moment of the ``window``, two parts of the interval
    that starts ``since`` intervals after birth. ``turned(f)`` is as `contact_field.solve` takes it: the right plate turns
    evenly within an interval. If the contact reaches any of this, neither plate is right for all of it and the answer
    is refused. What else has changed the plate's temperature isn't in here and has to be bounded on its own.
    """
    depth = depths(np.asarray(x_m), side*_END, map(turned, window))
    away = np.abs(depth).min()
    if away <= _SURE or depth.min() < 0 < depth.max():
        raise Refused('the contact reaches the rock at this end of the collar')
    return _q(record['T_R' if depth.min() > 0 else 'T_L']), float(_off(record, away, since+max(window)))


def _duhamel_coeff(since, k):
    """Half-space flux weight over [since, since+1] for unit power active on [k, k+1]."""
    if k == since:
        return 2/3
    m = since-k
    return (2/3)*((m+1)**1.5-2*m**1.5+((m-1)**1.5 if m > 1 else 0.))


_CORNER = 1/(12*math.sqrt(3)), 2/(45*math.sqrt(math.pi))  # what the block's edge adds, by D and sqrt(D) times the normal speed
_DEEP = 2000.                                     # m: more than what counts beside a wall reaches
_POINTS_T, _WEIGHTS_T = np.polynomial.legendre.leggauss(24)
_ANGLES_T = math.pi/4*(_POINTS_T+1)                 # t = sin^2: every sum below is smooth in it
_T, _DT = np.sin(_ANGLES_T)**2, math.pi/4*_WEIGHTS_T*np.sin(2*_ANGLES_T)


def _rigid_velocity(spins, right, x, y, z):
    return (-spins[right]*y, spins[right]*x, 0*x)


def rigid(record, top_m, turn):
    """The plates' velocity, m an interval, for `Beyond`: by side (0 left, 1 right) and place."""
    ring = float(_q(record['ring'][1]))
    spins = float(turn)+float(top_m)/ring, float(turn)
    return partial(_rigid_velocity, spins)


def _gets(speed):
    """How far past any plane a path gets, m, and half the mean of its square, by the time left `_T`: 2 sqrt(D t/pi) from
    heat's spread and ``speed`` t from motion."""
    spread, moved = 2*math.sqrt(float(DIFFUSED)/math.pi)*np.sqrt(_T), speed*_T
    return spread+moved, float(DIFFUSED)*_T+moved*spread+moved**2/2


def _comes(away, speed):
    """The most of what is at a plane, or yet to pass it, that gets ``away`` further, also if the plane is a mirror."""
    return min(1., 2*math.erfc(max(away-speed, 0.)/math.sqrt(4*float(DIFFUSED))))


def _count(through, side, along, block=True):
    """The most that a unit of heat conducts through any part of a wall that ends at y-independent edges, over the chance to
    get to that part: at the wall, at any time and place. Speeds, in sqrt(D) an interval, are the most ``through`` the wall, out
    of the ``block``'s side below it and ``along``, where nothing is in the way. They need not be alike anywhere.

    At rest the walk across the trench doesn't know of the others. Its part of the wall counts by the chance g to be beside it, so
    the count is the sum of g dP, P the chance to be past the wall. From the wall P is 1/2 and only rises, by M's real part
    (`_leaves`), to 2/3 at the block's edge. So p is at most 2/3 inside and p - 1 at most 1/2 outside: 1/2 on both without a block.

    Speeds add the chain of `_leaves` to that, conducted heat only. The slope of the kernel adds up to c/sqrt(pi D s). Along the
    trench c = 1. Beside the block it is 1.076 where it was summed, and nowhere above 1.112: at any other place no more than what
    half the time does to the kernel on the way there, which is known in closed form. 1.12 is used.

    Before the walk gets to the part, it counts only by e^(v l), l its time at the wall's plane and the block's side and v half the
    jump or the speed there. l grows where the noise falls and the distance where it rises, so they help each other never
    (Harris), and the mean of e^(v l) multiplies. At y = 0 the plates meet, which only takes from it."""
    chain = 2/3*float(erfcx(-1.12*(through+side)-along)) if block else float(erfcx(-through-side-along))/2
    return chain*math.prod(float(erfcx(-v))*math.exp(v*v) for v in (through, side))


def _beside(pace, jumps, off, along, turn):
    """The most, by D times K a metre, that the edge of the block does other than `_CORNER` has it. All are the most along
    it, in sqrt(D) an interval: ``pace`` is what crosses the wall there, positive if any leaves the collar, ``jumps`` its change,
    ``off`` how far any speed across the wall is from ``pace``, ``along`` the most up or down, ``turn`` what the plate
    changes below the base.

    Mirror the rock at the base and nothing knows of the edge. What the truth has instead is no heat through the block's
    side. So the edge's part is the sum over t of q(t) p(w, 1-t). q <= sqrt(t/pi) is the mirror's heat through that side, and
    p is what goes back through the wall from a depth w. p is the mean of G (1 if the path ends inside, + v l): v is
    the speed at the wall, l the time spent there. G = e^(speed times time) is for rock that comes in through the base or the
    side, and for the jump. Nothing gets back that doesn't climb w: erfc(w/2 sqrt s), or in all 2 sqrt(s/pi) + ``along`` s.

    The noise of |n| is that of n with its sign, so it's independent of the vertical one, wherever the path is reflected (Levy).
    By Tanaka 2 l and the time at the side are together at most its largest fall, |x| + v s, x normal with the square 2 s.
    The time at the base is at most the largest fall of the vertical noise after the climb, + v s: at most twice as
    likely as |x| to pass any height. So chances multiply. The means of l's square and fourth power give 1/sqrt 2 and .9307.

    Even motion weighs paths at rest by e^(U y - U^2 s/4), side included, y at most half a way in three dimensions
    (Pitman). The first two terms in U are `_CORNER`, with 1% more for the sums behind the second. All others are at
    most U^2 (.325+.03 |U|) sqrt(mean of e^(2 |U| y)). For other speeds the weight is off by |v| sqrt(s/2) in the mean
    square, and the sum of sqrt(erfc) is .9220. G and l change by those speeds. The mirror's T is off by v times R's
    slope, which adds up to t. At rest q's part of that has one sign, so at most 1/2 counts; `erfcx` has all orders."""
    enters, pace = max(pace, 0.)+off, abs(pace)
    fast, both = pace+off, math.hypot(off, along)
    reach, stay, time = 2/math.sqrt(math.pi)+along, 1+fast*(.9307+fast/2), 1/math.sqrt(2)+fast/2
    way = max(enters, jumps/2)
    grow = float(erfcx(-4*way))**.25*math.exp(way*fast+along**2)*math.sqrt(2*float(erfcx(-2*along))-1)
    more = 4/15*reach*(float(erfcx(-fast-along))*off/2+float(erfcx(-both))*(2*turn+1.5*along*off))
    more += .15046*(1.3039*both*math.exp(both**2/4)+reach*(along*(2+along)+off*3*time+jumps*time))
    mean = 2*pace/math.sqrt(math.pi)+(1+2*pace**2)*float(erfcx(-pace))
    return grow*stay*more+pace**2*(.325+.03*pace)*math.sqrt(mean)+.01*_CORNER[1]*pace


def _strays(moves, sides):
    """m3 of rock whose heat can leave the 2 km beside the wall and still count. It has to get that far and all the way
    back, at most twice as likely as a way of both together in one direction, or come from further: 3 sums of
    erfc((z-2v)/2 sqrt D) over z past 2 km, all in closed form and at the end of the interval, when they are largest.
    ``moves`` hold inside."""
    wide, left = math.sqrt(4*float(DIFFUSED)), _DEEP-2*max(moves)
    z = max(left, 0.)/wide
    return 3*(wide*(math.exp(-z*z)/math.sqrt(math.pi)-z*math.erfc(z))+max(-left, 0.))*math.prod(v+8*_DEEP for v in sides)


def _corner_factor(powers):
    """Mixed difference plus each edge's heating jump (K/interval) at a 3D wall corner."""
    if (powers[0] == powers[1]).all() or (powers[:, 0] == powers[:, 1]).all():
        return 0.
    p00, p01, p10, p11 = map(float, powers.flat)
    return abs(p11-p10-p01+p00)+abs(p10-p00)+abs(p01-p00)


def _meet(powers, moves):
    """The most, K m3, that two edges of a wall do together where they meet. ``powers`` are what the rock on both sides of
    both warms by, and ``moves`` how fast anything goes across the wall and across each edge. Nothing if the rock is the
    same past one of them."""
    factor = _corner_factor(powers)
    if not factor:
        return 0.
    return float(_DT@np.prod([_gets(v)[0] for v in moves], axis=0))*factor


def _leaves(interior, speeds, plates, axis, up, spans, entry_k):
    """Heat made in the collar that leaves through this part of a wall in the first interval, and the most by which
    that can be wrong, both in K m3.

    T is the truth. R is what we know: rock that warms by P on the inner side of an endless wall and crosses it at U,
    the mean of rock and plate at each place, less the same beyond every edge of the patch where P changes. Beside the
    block, where rock outside goes on below the base, it is `_CORNER` more. R solves all of this but for r: the
    speeds' differences from those (their jump at the wall, their slope away from it) and how U changes along the wall.

    T-R sends C times the sum of p r through the patch. p is what a unit of heat, put there with 1-t left, sends
    through. At rest it is at most 1/2, since all of it has one sign, and over the plane of the wall it adds up to at most
    half the patch. Motion v adds K p, with -v.grad of the kernel, whose size adds up to 1/sqrt(pi D s) in each direction
    after a time s. So the most of p obeys f(t) <= a(t) + k integral f(t-s)/sqrt(s) ds, k = sum |v|/sqrt(pi D). While a
    never falls, repeating that gives a(t) sum (k sqrt(pi t))^m/gamma(m/2+1) = a(t) erfcx(-k sqrt(pi t)): that is
    `grown`, with all orders in it. It needs no independence and no sign of v. With the drift U0 alone p is at most
    erfcx(-|U0|/sqrt D)/2, whichever way the rock moves: `lively`. A jump j at the wall sends j P/16 (1-U^2/12D), which is booked. An edge sends D/4pi a
    metre, and less by what the rock carries over it. Beside y = 0 both plates count.

    Where two edges meet, R is right for all heat but what gets as far as both of them and the wall. To touch a plane at
    the distance d, a path has to spread by d less V t. Until then the three directions don't know of each other, also
    at the block. So what does it adds up to the product of three (2 sqrt(D t/pi) + V t), over the time left. Charge
    the mixed difference of the four powers and each edge's drift discrepancy once on those paths.

    At the base all of that is said of rock that is its own mirror below it. What the truth does otherwise there is the
    block's edge, `_CORNER` and `_beside`. In three quadrants of rock with no heat through the block, a unit of heat at the
    distance r and the angle f from the base (the wall is at pi/2) ends inside with the chance (Sommerfeld, Carslaw)
    of open rock, for f < pi, less the sum over v of M erfc(r cosh v/2 sqrt(D t))/4 pi, M = 1/sqrt 3/(1/2 + cos(2(f - iv)/3)).
    That gives D/8pi sum M/cosh^2 v over v and f < pi/2, and by residues 1/(12 sqrt 3). To first order in U the same
    kernel gives 4 g/(15 sqrt pi), g three smooth sums: 1/6 to 3e-9. Sums of rectangles on both sides hold it within .0007 of that; the 1% charged is .0017.

    A unit of heat that gets to the patch conducts no more than `most` through it, also if it goes round an end and comes again:
    `_count`. That goes for all that is counted by who gets there.

    Rock that comes up through the base, or out of the block's sides, is no warmer or colder than its plate at birth by
    more than ``entry_k`` and P. It can't send more through the patch than the part of it that gets there: to the wall, up
    to the patch and, from past an end, along to it. Those three don't know of each other, so their chances multiply. A
    speed there is at most the one beside the patch and what the slopes add on the way, whichever half that is in.

    A cut inside a cell is no edge, but an edge can be near. What an edge does past a cut, there or at the other end, has
    to reach the wall, the edge and the cut. All of that is charged, and nothing booked for it.

    Speeds hold for 2 km beside the wall and past each edge. `_strays` charges all paths that leave that and come back.

    Sums over the time are in the angle whose sine is sqrt(t), of powers of sines and cosines and erfcx(-k cos), k < 2. Within the
    ellipse of 4 these are below 1e14. By Gauss's remainder 24 points are out by less than 5 times that over 4^48, 1e-14.
    """
    from .contact_later_far_walls import _oct_range, _quad_to_bernstein, q2_box_hull

    d = float(DIFFUSED)
    root, unit = math.sqrt(math.pi*d), math.sqrt(d/math.pi)
    step, middle, out = np.array(interior.step), np.array(interior.middle), 1. if up else -1.
    along = [a for a in range(3) if a != axis]
    half = [int(up) if a == axis else int(spans[a][0] >= middle[a]) for a in range(3)]
    kelvin = np.asarray(interior.power, float)*float(DURATION/HEAT_CAPACITY)
    made = float(kelvin[tuple(half)])

    # Speeds by octant of this wall: [component, half and half along it, places along it], inside and outside.
    def spot(p, q):
        """x, y and z of places on the wall."""
        at = [None]*3
        p, q = np.broadcast_arrays(np.asarray(p, float), np.asarray(q, float))
        at[axis], at[along[0]], at[along[1]] = np.full(p.shape, middle[axis]+out*step[axis]), p, q
        return at

    def plate(right, at):
        return np.stack(np.broadcast_arrays(*plates(right, *at), at[0])[:3]).astype(float)

    def both(p, q):
        """Inside and outside velocity at places on the wall."""
        at = spot(p, q)
        rock = interior.sample(*at, lower=tuple(not h for h in half))[0]
        return np.moveaxis(rock, -1, 0)*float(DURATION), plate(half[1], at)

    shape = [octant for octant in np.ndindex(2, 2, 2) if octant[axis] == half[axis]]
    speed = np.stack([speeds[octant] for octant in shape])
    slopes = np.array([2/size*np.abs(np.diff(speed, axis=a-3)).max((0, 2, 3, 4)) for a, size in enumerate(step)]).T
    inner = np.take(speed, 2*half[axis], axis=axis-3)
    outer = np.array([plate(octant[1], spot(*np.meshgrid(
        *(middle[a]+step[a]*(octant[a]-1+np.array([0, .5, 1])) for a in along), indexing='ij'))) for octant in shape])
    # What 2 km of depth can add to the plate and normal speeds.
    steep = max(2/step[a]*np.abs(np.diff(outer, axis=2+n)).max() for n, a in enumerate(along))
    turn = float(steep*_DEEP)
    deep = float((slopes[axis, axis]+steep)*_DEEP)
    gauss, weights = (1+math.sqrt(.6)*np.array([-1, 0, 1]))/2, np.array([5, 8, 5])/18

    # Along the normal: U, j, what changes them, and how far any speed is from the one that p moves at.
    mean = out*(inner[:, axis]+outer[:, axis])/2
    p, q = (spans[a][0]+np.ptp(spans[a])*gauss for a in along)
    rock, beyond = both(*np.meshgrid(p, q, indexing='ij'))
    average = lambda v: float(weights@v@weights)            # exact for the square of any speed
    u, j = out*(rock[axis]+beyond[axis])/2, out*(rock[axis]-beyond[axis])
    centre = average(u)
    sides = [float(np.ptp(spans[a])) for a in along]
    lean = math.hypot(*(2/step[a]*np.abs(np.diff(mean, axis=1+n)).max() for n, a in enumerate(along)))
    bend = sum(2/step[a]**2*np.abs(np.diff(mean, 2, axis=1+n)).max() for n, a in enumerate(along))
    depth = min(1., _DEEP/step[axis])
    normal = (1.-depth, 1.) if up else (0., depth)
    dn_phys = (normal[1]-normal[0])*step[axis]

    def halo(edge_axis=None, edge=None, *, base=False, seam=False):
        """Bernstein hulls on the wall slab or an edge strip, including both sides of each seam."""
        for o in shape:
            if edge_axis is not None and not seam and o[edge_axis] != half[edge_axis]:
                continue
            bounds = [None]*3
            bounds[axis] = normal
            points = []
            for a in along:
                lo, hi = (edge, edge) if a == edge_axis else spans[a]
                if base and a == 0:
                    bounds[a] = (0., min(1., _DEEP/step[0]))
                    continue
                u, v = _oct_range(lo-_DEEP, hi+_DEEP, middle[a], step[a], o[a])
                if v <= u:
                    break
                bounds[a] = (u, v)
                points.append(np.linspace(middle[a]+(o[a]-1+u)*step[a], middle[a]+(o[a]-1+v)*step[a], 3))
            else:
                inside = q2_box_hull(speeds[o], tuple(bounds))
                if base:
                    outside = _quad_to_bernstein(plate(o[1], spot(edge, points[0])))
                else:
                    values = plate(o[1], spot(*np.meshgrid(*points, indexing='ij')))
                    outside = _quad_to_bernstein(_quad_to_bernstein(values, axis=1), axis=2)
                yield inside, outside

    fast = jumps = apart = spread = 0.
    slip = [0., 0.]
    for inside, outside in halo():
        spread = max(spread, 2/dn_phys*float(np.abs(np.diff(inside[axis], axis=axis-3)).max()))
        wall = np.take(inside[axis], 2*half[axis], axis=axis-3)
        jumps = max(jumps, float(np.abs(wall-outside[axis]).max()))
        fast = max(fast, float(np.abs(.5*(wall+outside[axis])).max()))
        apart = max(apart, float(np.abs(out*inside[axis]-centre).max()),
                    float(np.abs(out*outside[axis]-centre).max())+turn)
        for n, a in enumerate(along):
            slip[n] = max(slip[n], float(np.abs(inside[a]).max()), float(np.abs(outside[a]).max()))
    jumps += turn
    slip = [v+turn for v in slip]
    moves = [fast+jumps/2+deep, *slip]
    ways = [_gets(v) for v in moves]
    warm = float(np.abs([kelvin[octant] for octant in shape]).max())

    # The endless wall.
    area = sides[0]*sides[1]
    leaves = made*area*(unit/2*(4/3-average(u**2)/(15*d))+average(j)/16)

    lively = float(erfcx(-max(fast, abs(centre))/math.sqrt(d)))
    most = _count(*(v/math.sqrt(d) for v in ((moves[0], *slip) if axis else (moves[0], 0., sum(slip)))), bool(axis))
    chain = (apart+sum(slip))/root
    changes = sum(slopes[a, a] for a in along)+6*sum(v/side for v, side in zip(slip, sides, strict=True))
    left = 1-_T

    def grown(first, k):
        return first*erfcx(-k*np.sqrt(math.pi*left))

    # Summed over the wall, what K does to a jump is at most the product of both means of squares. Just past the patch
    # the largest count.
    rim = min(2*sum(sides)*_DEEP/area, 1.)
    usual = math.sqrt(average(j**2)+rim*jumps**2)
    usual *= math.sqrt(max(average((out*v[axis]-centre)**2) for v in (rock, beyond))+rim*apart**2)+deep
    q = lively*np.sqrt(left)/root
    within = float(_DT@(q*_T))*usual/2
    q = lively*grown(apart*np.sqrt(left)/root+changes*left/2, chain)-q*apart
    within += spread*(unit/30+.0417*abs(centre)*lively)+(jumps*(fast**2+centre**2)/(24*d))/8
    within += lively*(slip[0]*lean+slip[1]*lean+d*bend)/12+lively*d*lean**2*.0572/root
    within += unit/2*(fast**2/(4*d))**2*.0572
    within += float(_DT@(q*jumps/2*_T+(q+lively*apart*np.sqrt(left)/root)*(
        spread*unit*2/3*_T**1.5+(sum(slip)*lean+d*bend)*_T**2/2)))
    rim_edge = unit*(jumps/8+fast**2/(4*d)*unit)
    wrong = abs(made)*area*within

    # Its edges, where the rock beside the patch warms by something else.
    gaps = {}
    for n, a in enumerate(along):
        other = along[1-n]
        length = sides[1-n]
        for end in (0, 1):
            seam = (half[a] == 0) == (end == 1)
            found = float(kelvin[tuple(1-h if b == a else h for b, h in enumerate(half))]) if seam else 0.
            change = found-made
            base = a == 0 and half[a] == 0 and end == 0
            edge = middle[a]+(half[a]+end-1)*step[a]
            gap = gaps[n, end] = abs(spans[a][end]-edge)
            cut = gap > 1e-10*step[a]                   # 15 um, whose heat is within the last 1e-6 below
            wrong += most*(2*abs(made) if base else abs(change))*_comes(gap if cut else sides[n], slip[n])*float(
                _DT@(ways[0][0]*ways[1+n][0]*(length+2*ways[2-n][0])))
            if cut:
                wrong += abs(made)*length*rim_edge
                continue
            if not base:
                if not change or not (seam and a == 1):
                    wrong += abs(made)*length*(rim_edge if seam and a == 1 else
                                               float(slopes[axis, a]+steep)*(1+2*fast/math.sqrt(d))*d/6)
                if not change:
                    continue
            line = spans[other][0]+length*gauss
            here = both(*((edge, line) if n == 0 else (line, edge)))
            if base:
                pace = out*(here[0][axis]+here[1][axis])/2
                leaves += made*length*(d*_CORNER[0]+math.sqrt(d)*_CORNER[1]*weights@pace)
                places = np.linspace(*spans[other], 3)
                hull = _quad_to_bernstein(both(edge, places))
                paces = out*(hull[0, axis]+hull[1, axis])/2
                jump = float(np.abs(hull[0, axis]-hull[1, axis]).max())
                along_b = float(np.abs(hull[:, a]).max())+turn
                variation = 0.
                for inside, outside in halo(a, edge, base=True):
                    along_b = max(along_b, float(np.abs(inside[0]).max())+2*turn,
                                  float(np.abs(outside[0]).max())+2*turn)
                    base_line = np.take(inside[axis, 0], 2*half[axis], axis=axis-1)
                    dx = float(np.abs(inside[axis]-np.expand_dims(base_line, axis=axis-1)).max())
                    variation = max(variation, dx)
                    jump = max(jump, float(np.abs(base_line-outside[axis]).max())+dx+turn)
                sizes = (float(np.abs(paces).max())*(1 if paces.max() > 0 else -1),
                         jump, jump/2+variation+2*turn+float(slopes[axis, other])*_DEEP, along_b, turn)
                wrong += abs(made)*length*d*_beside(*(v/math.sqrt(d) for v in sizes))
                continue
            wrong += (max(abs(made), abs(change)) if seam and a == 1 else abs(change))*length*rim_edge
            sign = 1. if end else -1.
            pace = sign*weights@(here[0][a]+here[1][a])/2
            off = 0.
            for inside, outside in halo(a, edge, seam=seam):
                off = max(off, float(np.abs(sign*inside[a]-pace).max()),
                          float(np.abs(sign*outside[a]-pace).max())+turn)
            leaves += change*(d/(4*math.pi)*length-unit/15*pace*length)
            # A speed along the wall carries what the edge does to R past it: P t for each place, summed over the way past
            # the edge. A speed across the wall carries a sum over the way through it: P 4/3 unit t^1.5. p adds up to
            # 2 unit sqrt(1-t) through the wall, but at rest only half counts, as R's two sides make up P t together.
            more = lively*(erfcx(-(apart+off+slip[1-n])*np.sqrt(left/d))-1)
            wrong += abs(change)*length*(
                (apart+off)*lively*unit*4/15+(pace**2+fast**2)/(24*math.pi)
                + float(_DT@(more*unit*(2*off*_T*np.sqrt(left)+apart*2/3*_T**1.5))))
    for ends in np.ndindex(2, 2):
        powers = np.zeros((2, 2))
        for past in np.ndindex(2, 2):
            place = list(half)
            for a, end, on in zip(along, ends, past, strict=True):
                place[a] += (2*end-1)*on
            if set(place) <= {0, 1}:
                powers[past] = kelvin[tuple(place)]
        wrong += most*_meet(powers, moves)*math.prod(_comes(gaps[n, end], v) for n, (end, v) in enumerate(zip(ends, slip, strict=True)))

    lost = most*_strays(moves, sides)
    # Rock that enters: through the base at some depth behind the wall, and out of the block's side at some way below it.
    if axis and half[0] == 0:
        other, length, own, past = along[1], sides[1], half[along[1]], 1-half[along[1]]
        rows = {octant[other]: k for k, octant in enumerate(shape) if octant[0] == 0}
        rises, emerges = inner[:, 0, 0], out*outer[:, axis, 0]
        climb = 2/step[0]*np.abs(np.diff(outer, axis=2)).max((0, 2, 3))
        heat = lambda v, one, more, two, also: max(v, 0.)*one[0]*two[0]+more*one[1]*two[0]+also*one[0]*two[1]
        full = (length, 0.)
        arrives = heat(rises[rows[own]].max(), ways[0], slopes[0, axis], full, 0.)
        arrives = arrives+heat(emerges[rows[own]].max(), ways[1], climb[axis], full, 0.)
        fastest = max(speed[list(rows.values()), 0, 0].max(), emerges.max(), 0.)
        for end in 0, 1:
            if end != own or gaps[1, end] > 1e-10*step[other]:       # more base, and more of the block's side
                arrives = arrives+heat(max(rises[rows[own]].max(), rises[rows[past], -own]), ways[0], slopes[0, axis], ways[2], slopes[0, other])
                arrives = arrives+heat(emerges[list(rows.values())].max(), ways[1], climb[axis], ways[2], steep)
            if end == own:                                          # round the corner, out of the block's other side
                round_it = (2*end-1)*outer[rows[own], other, 0, -end]
                fastest = max(fastest, round_it)
                arrives = arrives+_comes(gaps[1, end], slip[1])*heat(round_it, ways[0], steep, ways[1], climb[other])
        wrong += most*_comes(gaps[0, 0], slip[0])*float(_DT@(arrives*(entry_k+warm*left)))+entry_k*3*fastest/(8*_DEEP)*lost
    # The last part is for the sums, which are smooth, and rounding.
    return leaves, wrong+warm*lost+1e-6*abs(leaves)


class Beyond:
    """All heat that leaves the collar through a part of its walls that the trench doesn't reach.
    BirthTrial keeps the estimates in ``outside.error_j`` by face, in J.

    Both sides start at their plate's birth temperature and the plates outside aren't heated. Inside, each of the eight
    cells of `Interior` heats continuously. For age >= 1 pass ``prior_stages`` (length ``record['age']``, each an
    `Interior`) and ``turns`` (length ``record['age'] + 2``, contact angles at ``t = 0, 1, ..., age + 1``).
    Allow for cumulative drift, face slopes, edges and the distant trench over ``since + 1`` intervals.
    Face slopes alone cannot bound deformation beneath the wall.
    The timing difference from heating the donor before transport is separate.

    With the ``plates``' velocity, as `rigid` gives it, the first interval also books what the walls' edges, the block
    and motion do to that estimate. Then ``error_j`` holds bounds. ``entry_k`` is the most by which rock that enters at the
    base can differ from its plate at birth. Without it nobody knows the error of a face that touches the base: None.
    ``guessed`` names the faces whose error is only an estimate.
    """

    def __init__(self, record, interior, prior_stages=(), *, turns=None, plates=None, entry_k=None):
        since = int(record['age'])
        prior_stages = tuple(prior_stages)
        if len(prior_stages) != since:
            raise Refused('the walls away from the trench are for the first interval'
                          if not prior_stages else 'stage history length must equal record age')
        if turns is None:
            if since:
                raise Refused('turns history required for age >= 1')
            self.turns = self.turn_span = (0., 0.)
        else:
            turns = tuple(float(t) for t in turns)
            if len(turns) != since+2:
                raise Refused('turns history length must equal record age + 2')
            self.turns, self.turn_span = turns, (min(turns), max(turns))
        self.record, self.interior, self.since, self.error_j = record, interior, since, {}
        self.booked = {}                            # `warmed` as each patch was booked, with the patch, so that its id stays its own
        self.prior_stages = prior_stages
        self.plates, self.entry_k, self.guessed = None if since else plates, entry_k, set()
        self.speeds = None if self.plates is None else _speeds(interior)
        self.stages = (*prior_stages, interior)
        # No quadratic exceeds its values at both ends and the middle by more than a quarter, in each direction.
        self.moves = 1.25**3*float(np.abs(interior.nodes).max())*float(DURATION)
        self.prior_moves = sum(1.25**3*float(np.abs(st.nodes).max())*float(DURATION) for st in prior_stages)
        self.total_moves = self.prior_moves+self.moves
        self.spreads = tuple(float(np.ptp(np.append(st.power, 0))) for st in self.stages)

    def _place(self, patch):
        axis, up = 'xyz'.index(patch['wall'][0]), patch['wall'][1] == '+'
        spans = [patch.get('x_m'), patch.get('y_m'), patch.get('z_m')]
        if axis != 1:
            spans[2-axis] = patch['span_m']
        spans[axis] = (self.interior.middle[axis]+(1 if up else -1)*self.interior.step[axis],)*2
        return axis, up, spans

    def warmed(self, patch):
        """The heating's own part of what leaves through any patch of a wall, also beside the trench, and its bound, J.

        The bound is None in the lower half if nobody gave ``entry_k``."""
        axis, up, spans = self._place(patch)
        low = axis != 0 and spans[0][0] < self.interior.middle[0]
        heat, error = _leaves(self.interior, self.speeds, self.plates, axis, up, spans, self.entry_k or 0.)
        return float(HEAT_CAPACITY)*heat, None if low and self.entry_k is None else float(HEAT_CAPACITY)*error

    def __call__(self, patch):
        axis, up, spans = self._place(patch)
        middle, step = self.interior.middle, self.interior.step
        xs, ys = np.meshgrid(spans[0], spans[1], indexing='ij')
        depth = depths(xs, ys, self.turn_span)
        if depth.min() <= 0 <= depth.max():
            raise Refused('this part of the wall is crossed by the trench history')
        away = float(np.abs(depth).min())-self.total_moves
        age_end = float(self.since+1)
        if away <= 0 or (self.since == 0 and away < 100*math.sqrt(DIFFUSED)):
            raise Refused('this part of the wall is too near the trench')
        if self.plates is None:
            self.guessed.add(patch['target'])
        if self.plates is not None:
            heat, error = self.warmed(patch)
            self.booked[id(patch), self.entry_k] = patch, (heat, error)
            # The trench's own slope there, and what the collar makes of it, are far below 1/m of what is left of it.
            sides = [high-low for a, (low, high) in enumerate(spans) if a != axis]
            known = self.error_j.get(patch['target'], 0.)
            self.error_j[patch['target']] = None if None in (known, error) else (
                known+error+float(HEAT_CAPACITY)*sides[0]*sides[1]*float(DIFFUSED)*_off(self.record, away/2, 1.))
            return heat
        above = [span[0] >= middle[a] for a, span in enumerate(spans)]
        corner = [middle[a]+(high-1)*step[a] for a, high in enumerate(above)]
        places = tuple(spans[a][:1] if a == axis else corner[a]+step[a]*np.array([0, .5, 1]) for a in range(3))
        x, y, z = np.meshgrid(*places, indexing='ij')
        lower = tuple(not high for high in above)

        sides = [high-low for a, (low, high) in enumerate(spans) if a != axis]
        area, d, root = sides[0]*sides[1], float(DIFFUSED), math.sqrt(float(DIFFUSED)/math.pi)
        heat = abs_heat_cur = abs_heat_old = normal_cum = slopes_cum = 0.
        alongs, coeffs = [], []
        for k, st in enumerate(self.stages):
            speed, slopes, power = st.sample(x, y, z, lower=lower)
            speed, slopes = (1.25**2*float(DURATION)*np.abs(v) for v in (speed, slopes))
            normal_cum += float(speed[..., axis].max())
            alongs.append(float(np.delete(speed, axis, -1).max()))
            slopes_cum += float(slopes.sum(-1).max())
            coeff = _duhamel_coeff(self.since, k)
            coeffs.append(coeff)
            heat_k = float(power.flat[0])*float(DURATION)*area*coeff*root
            heat += heat_k
            if k == self.since:
                abs_heat_cur += abs(heat_k)
            else:
                abs_heat_old += abs(heat_k)
        # Heat born in stage k drifts transversely through stages k..since.
        along_suffix = np.cumsum(alongs[::-1])[::-1]
        spread_term = sum(
            spread_k*float(DURATION)*2*sum(sides)*(
                (d/(4*math.pi))*(1. if k == self.since else 2.)+float(along_suffix[k])*coeffs[k]*root
            )
            for k, spread_k in enumerate(self.spreads)
        )
        left_out = ((abs_heat_cur+3*abs_heat_old)*normal_cum**2/(20*d)
                    + 2*(abs_heat_cur+abs_heat_old)*slopes_cum
                    + spread_term
                    + float(HEAT_CAPACITY)*area*math.sqrt(d*age_end)*_off(self.record, away/2, age_end))
        self.error_j[patch['target']] = self.error_j.get(patch['target'], 0.)+float(left_out)
        return heat


def passed(record, radius, top_m, since):
    """Heat since birth in K m, at this distance from the axis: what crossed from left to right, and what the left
    plate took down with it above its own temperature. Where the speed has changed, the slowest and the fastest so far
    bound the first, since birth only, and say nothing of the second."""
    contrast, speed = float(_q(record['T_R']))-float(_q(record['T_L'])), _speed(record, radius, top_m)
    crossed = _back(lambda s, p, q: -float(DIFFUSED)*p*q/(s**2*(p+q)), since, speed)
    sunk = _back(lambda s, p, q: q/(s**2*(p+q)), since, speed)*speed
    return contrast*crossed, contrast*sunk


def _place(x, y, turned):
    """Distance from the axis and depth in the right plate, m; below zero in the left one."""
    radius, angle = np.hypot(x, y), np.arctan2(y, x)-turned
    if np.any(np.abs(angle) > math.pi/2):
        raise Refused('a place on the other side of the axis')
    return radius, radius*angle


def _speed(record, radius, top_m):
    if record['kind'] != 'trench':
        raise Refused('only a trench has this solution')
    return np.asarray(top_m, float)*np.asarray(radius, float)/float(_q(record['ring'][1]))
