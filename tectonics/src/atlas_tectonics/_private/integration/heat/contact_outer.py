"""What a trench does to the rock beside it, at any place and moment, as if nothing else were there (#138).

`contact_layer` solves the same case interval by interval and that is what is booked. The collar's solve needs it in
between, on walls that the trench moves along: two uniform plates of one rock, of which the left one sinks at constant
speed while the right one stays with the contact. Its Laplace transform is short, and a sum over a contour that wraps
the negative axis (Weideman, SIAM J. Numer. Anal. 44, 2006) turns it back to about 1e-12 of the contrast.

That holds until the speed changes. From then on `changed` steps on in time, interval by interval, for the twelve speeds
that the layer has too.
"""
from functools import lru_cache
import math
from typing import NamedTuple

import numpy as np
from threadpoolctl import threadpool_limits

from atlas_tectonics.integration.heat.mimetic_heat import _q
from atlas_tectonics.regional.execution3d import _cancel
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, MOST_AGE, NODES, Refused
from .elements import Axis, FIT, RATE

_POINTS = 28                    # fewer leave more of the sum out, more lose digits to rounding
_ANGLES = (2*np.arange(_POINTS)+1)*math.pi/_POINTS-math.pi
_TURN = .6407*_ANGLES
_PLACES = _POINTS*(-.6122+.5017*_ANGLES/np.tan(_TURN)+.2645j*_ANGLES)               # s t
_STEPS = np.exp(_PLACES)/1j*(.5017/np.tan(_TURN)-.5017*_TURN/np.sin(_TURN)**2+.2645j)     # weight of each

_NODES = np.array([float(node) for node in NODES])      # shares of the greatest speed
_END, _SURE = 150e3, 1e-6                               # m: where the collar ends in y, and more than places are out by
_AWAY = np.array([60., 150., 400., 1000., 2500., 6000., 14000., 30000., 80000.])    # m. Further off nothing warms


def _back(transform, since, speed):
    """The function of time whose Laplace transform is ``transform(s, p, q)``. A plate's disturbance dies away from the
    contact as exp(-p depth) in the sinking plate and exp(-q depth) in the other."""
    since, speed = (np.asarray(v, float)[..., None] for v in (since, speed))
    if np.any((since < 0) | (since > MOST_AGE)):
        raise Refused(f'a trench is answered for up to {MOST_AGE} intervals')
    there = since > 0
    s = _PLACES/np.where(there, since, 1)
    d = float(DIFFUSED)
    p, q = (speed+np.sqrt(speed**2+4*d*s))/(2*d), np.sqrt(s/d)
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
        step = min(1-starts[-1], max(2.**-8, starts[-1]/2))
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


def _warmed(depth, since, speed):
    """How much a trench of one speed has warmed the rock, for a left plate at 0 and a right one at 1."""
    depth = np.asarray(depth)[..., None]
    return _back(lambda s, p, q: _disturbance(s, p, q, depth), since, speed)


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


class Beyond:
    """All heat that leaves the collar in the first interval through a part of its walls that the trench doesn't reach.
    BirthTrial keeps the estimates in ``outside.error_j`` by face, in J.

    Both sides start at their plate's birth temperature and the plates outside aren't heated. Inside, each of the eight
    cells of `Interior` heats continuously. The half-space estimate uses a depth of 2/3 sqrt(D/pi) m.
    Allow for drift, face slopes, edges and the distant trench. Face slopes alone cannot bound deformation
    beneath the wall. The timing difference from heating the donor before transport is separate.
    """

    def __init__(self, record, interior):
        if record['age']:
            raise Refused('the walls away from the trench are for the first interval')
        self.record, self.interior, self.error_j = record, interior, {}
        # No quadratic exceeds its values at both ends and the middle by more than a quarter, in each direction.
        self.moves = 1.25**3*float(np.abs(interior.nodes).max())*float(DURATION)
        self.spread = np.ptp(np.append(interior.power, 0))

    def __call__(self, patch):
        axis, up = 'xyz'.index(patch['wall'][0]), patch['wall'][1] == '+'
        spans = [patch.get('x_m'), patch.get('y_m'), patch.get('z_m')]
        if axis != 1:
            spans[2-axis] = patch['span_m']
        middle, step = self.interior.middle, self.interior.step
        spans[axis] = (middle[axis]+(1 if up else -1)*step[axis],)*2
        away = min(map(abs, spans[1]))-self.moves
        if away < 100*math.sqrt(DIFFUSED):
            raise Refused('this part of the wall is too near the trench')
        above = [span[0] >= middle[a] for a, span in enumerate(spans)]
        corner = [middle[a]+(high-1)*step[a] for a, high in enumerate(above)]
        places = (spans[a][:1] if a == axis else corner[a]+step[a]*np.array([0, .5, 1]) for a in range(3))
        x, y, z = np.meshgrid(*places, indexing='ij')
        speed, slopes, power = self.interior.sample(x, y, z, lower=tuple(not high for high in above))
        speed, slopes = (1.25**2*float(DURATION)*np.abs(v) for v in (speed, slopes))
        normal, along = speed[..., axis].max(), np.delete(speed, axis, -1).max()

        sides = [high-low for a, (low, high) in enumerate(spans) if a != axis]
        area, d, power = sides[0]*sides[1], float(DIFFUSED), float(power.flat[0])
        depth = 2/3*math.sqrt(d/math.pi)
        heat = power*float(DURATION)*area*depth
        left_out = (abs(heat)*(normal**2/(20*d)+2*slopes.sum(-1).max())
                    + self.spread*float(DURATION)*2*sum(sides)*(d/(4*math.pi)+along*depth)
                    + float(HEAT_CAPACITY)*area*math.sqrt(d)*_off(self.record, away/2, 1.))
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
