"""Thin heat layers at plate contacts (#138).

A new contact between plates of different temperature has a heat front of a few hundred metres, far thinner than a
mesh cell. Each pair of facing rows therefore carries its own layer: the temperature is each plate's uniform birth
temperature plus an anomaly on a graded grid fixed to the contact. The mesh heat step solves the background with the
contact closed, and books the layers' heat with it (forward_kernel.Layers).

A pair's record is plain JSON with exact numbers as hexadecimal pairs. Inside the layer heat is in K m, for one square
metre of contact and unit heat capacity; ``step`` returns joules. An element is [heat, three samples of the anomaly,
scale of its curve]; one that ``join`` has just mixed also has its exact slope and curvature, until it conducts.

Where rock moves straight away from the contact (a ridge) or into it (a trench), one record holds the whole contact
instead. Speed varies over it, so it carries a layer for each of twelve speeds from zero to the greatest (NODES), and a
polynomial in the speed joins them. An average over any part of the contact is then ``weights`` of that part's moments.

Only the qualified case is admitted: one rock on both sides, one interval length, uniform birth temperatures. A moving
contact is also held to the ages and speeds that were tested.
"""
from fractions import Fraction as Q
from functools import cache, lru_cache
import math

import numpy as np
from scipy.linalg import lu_factor, lu_solve
from threadpoolctl import threadpool_limits

from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from atlas_tectonics.mechanics.pressure_midpoint_values import _add, _mul, _scale, _sqrt
from .contact_history import Unresolved

CONDUCTIVITY, HEAT_CAPACITY, DURATION = Q(33, 10), Q(3960000), Q(94672800000)      # W/(m K), J/(m3 K), s
DIFFUSED = CONDUCTIVITY/HEAT_CAPACITY*DURATION                                     # m2 in one interval
COUNT, STEPS = 40, 32                               # elements on each side, time steps of the interval
NOISE = Q(1, 10**12)                                # of the hottest temperature: averages this small are only rounding
_EDGES = [sum((100*Q(11, 10)**i for i in range(n)), Q(0)) for n in range(COUNT+1)]
REACH = _EDGES[-1]                                  # depth of the layer into each plate, m
_EDGES = [-y for y in _EDGES[:0:-1]]+_EDGES         # left plate first
WIDTHS = [b-a for a, b in zip(_EDGES, _EDGES[1:], strict=False)]
_MASS = np.array([[4., 2, -1], [2, 16, 2], [-1, 2, 4]])
_CARRY = np.array([[-3., 4, -1], [-4, 0, 4], [1, -4, 3]])
NODES = [Q(round(2**30*(1-math.cos(math.pi*k/11))/2), 2**30) for k in range(12)]    # shares of the greatest speed
MOST_SPEED, MOST_AGE = Q(545, 4), 333               # m in one interval, and intervals: as far as motion was tested
ESTIMATE = Q(1, 10000)                              # of an interval's crossing, seen against a finer solve


class Refused(ValueError):
    pass


# Bounds of C sqrt(D/pi), J: what one kelvin sends through one square metre of a new contact in its first interval.
_PI = Q('3.14159265358979323846'), Q('3.14159265358979323847')
_UNIT = HEAT_CAPACITY*_sqrt(DIFFUSED/_PI[1])[0], HEAT_CAPACITY*_sqrt(DIFFUSED/_PI[0])[1]
UNIT_TRANSFER = _UNIT[1]


def _reference(record, age):
    """Bounds of the exact solution's transfer in this interval, J: two uniform half-spaces of one rock."""
    (now, now_up), (last, last_up) = _sqrt(age), _sqrt(age-1)
    drive = _q(record['area_m2'])*(_q(record['T_L'])-_q(record['T_R']))
    return tuple(sorted((drive*_UNIT[0]*(now-last_up), drive*_UNIT[1]*(now_up-last))))


def birth(area_m2, left_k, right_k, *, low, high):
    """The fields of a new contact's record that the layer itself owns."""
    return dict(area_m2=_enc(Q(area_m2)), T_L=_enc(Q(left_k)), T_R=_enc(Q(right_k)), T_low=_enc(Q(low)),
                T_high=_enc(Q(high)), elements=_blank())


def _blank():
    return [[_enc(Q(0)), [0., 0., 0.], _enc(Q(1))] for _ in WIDTHS]


def birth_moving(kind, left_k, right_k, *, low, high, inner_m, outer_m, opening=None, new_k=None):
    """A whole ridge or trench: a half ring about the axis the plates turn on, between two radii.

    At a trench the left plate sinks. At a ridge both plates leave at half the speed and new rock comes in at ``new_k``.
    How fast they do is for each interval to say (`move`). ``opening`` is a strip along the axis that
    belongs to someone else: its two radii and its length.
    """
    return dict(kind=kind, T_L=_enc(Q(left_k)), T_R=_enc(Q(right_k)), T_low=_enc(Q(low)), T_high=_enc(Q(high)),
                T_new=_enc(Q(new_k)) if kind == 'ridge' else None, travel_m=_enc(Q(0)), slowest_m=None, fastest_m=None,
                ring=[_enc(Q(inner_m)), _enc(Q(outer_m))], opening=opening and [_enc(Q(v)) for v in opening],
                age=0, profiles=[_blank() for _ in NODES])


def moments(record):
    """n -> bounds of the integral over the contact, m2, of (speed/greatest speed)^n. Speed goes with distance from the
    axis, so each is a fraction plus a fraction times pi."""
    inner, outer = map(_q, record['ring'])
    sines = [(Q(0), Q(1)), (Q(2), Q(0))]            # integral of sin^n over half a turn, the same way

    @cache
    def moment(n):
        while len(sines) <= n:
            k = len(sines)
            sines.append(tuple(Q(k-1, k)*v for v in sines[-2]))
        plain, pi = (outer**2*(1-(inner/outer)**(n+2))/(n+2)*v for v in sines[n])
        if record['opening']:
            near, far, length = map(_q, record['opening'])
            plain -= length*outer*((far/outer)**(n+1)-(near/outer)**(n+1))/(n+1)
        return _add((plain, plain), _scale(_PI, pi))
    return moment


@cache
def _lagrange():
    """Coefficients, lowest power first, of the polynomial that is one at each node and zero at the others."""
    rows = []
    for i, node in enumerate(NODES):
        row = [Q(1)]
        for j, other in enumerate(NODES):
            if j != i:
                row = [(a-other*b)/(node-other) for a, b in zip([Q(0), *row], [*row, Q(0)], strict=True)]
        rows.append(row)
    return rows


def weights(moment):
    """What the layer of each speed counts for, m2, over the part of the contact with these moments."""
    means = [sum(moment(n))/2 for n in range(len(NODES))]
    return [sum(a*b for a, b in zip(row, means, strict=True)) for row in _lagrange()]


def _series(z, start, half, moment, power):
    """Bounds of the sum over k >= start of binom(1/2, k) z^(k-start)/g(k) moment(power(k)), where g(k) is k!, or
    Gamma(k+3/2)/sqrt(pi) if ``half``. Terms alternate in sign; once they must fall, the next one bounds the rest."""
    factor, k, total, power_z = Q(2) if half else Q(1), 0, (Q(0), Q(0)), Q(1)
    small = moment(0)[0]/10**25
    while True:
        up = k+Q(3, 2) if half else Q(k+1)
        if k >= start:
            term = _scale(moment(power(k)), factor*power_z)
            size = max(map(abs, term))
            if k >= 2 and z*(k-Q(1, 2)) < (k+1)*up and size <= small:
                return _add(total, (-size, size))
            total, power_z = _add(total, term), power_z*z
        factor *= (Q(1, 2)-k)/((k+1)*up)
        k += 1


def since_birth(kind, top_m, age, moment):
    """Bounds of the exact solution since birth, K m3 for one kelvin and unit heat capacity: two uniform half-spaces.

    ``ridge`` and ``trench``: heat that crosses from left to right for one kelvin of left over right. ``sink``: heat
    the sinking left plate takes away above its own temperature, for one kelvin of right over left.
    """
    travel, z = top_m*age, top_m**2*age/(4*DIFFUSED)
    front = tuple(v/HEAT_CAPACITY*root for v, root in zip(_UNIT, _sqrt(Q(age)), strict=True))
    if kind == 'ridge':                             # each plate leaves at half the speed
        return _add(_scale(moment(1), -travel/8),
                    _scale(_mul(front, _series(z/4, 0, True, moment, lambda k: 2*k)), Q(1, 2)))
    if kind == 'trench':
        return _add(_scale(_series(z, 1, False, moment, lambda k: 2*k-1), travel/4), _mul(front, moment(0)))
    return _add(_scale(moment(1), travel/2), _scale(_mul(front, _series(z, 1, True, moment, lambda k: 2*k)), -z))


def shape(element):
    """Exact slope and curvature of the element's curve, over its own unit length."""
    if len(element) == 4:
        return tuple(map(_q, element[3]))
    p, q, r = map(Q, element[1])
    scale = _q(element[2])
    return scale*(-3*p+4*q-r), scale*(2*p-4*q+2*r)


def _curve(mean, bend):
    """a + b z + c z^2 for z in [0, 1], about its exact mean."""
    b, c = bend
    return mean-b/2-c/3, b, c


def join(receiver, giver, area_m2, *, right):
    """The receiver's record once this much of one of the giver's sides has joined the same side of it.

    Heat and curve mix by exact area. The caller changes the receiver's area and marks a pair of two histories mixed.
    """
    own, given = _q(receiver['area_m2']), Q(area_m2)
    mix = lambda a, b: (own*a+given*b)/(own+given)
    elements = list(receiver['elements'])
    for n in range(COUNT, 2*COUNT) if right else range(COUNT):
        mine, other = receiver['elements'][n], giver['elements'][n]
        elements[n] = [_enc(mix(_q(mine[0]), _q(other[0]))), mine[1], mine[2],
                       [_enc(mix(a, b)) for a, b in zip(shape(mine), shape(other), strict=True)]]
    return dict(receiver, elements=elements)


def split(record):
    """Exact layer heat in each cell behind the contact, J, from the delivered curves."""
    scale = HEAT_CAPACITY*_q(record['area_m2'])
    found = {}
    for right, cells in enumerate((record['cells_L'], record['cells_R'])):
        near = Q(0)
        for cell, far, _, _ in cells:
            far, heat = _q(far), Q(0)
            low, high = (near, far) if right else (-far, -near)
            for n in range(COUNT, 2*COUNT) if right else range(COUNT):
                start, width = _EDGES[n], WIDTHS[n]
                z0, z1 = ((min(max(y, start), start+width)-start)/width for y in (low, high))
                if z0 == z1:
                    continue
                total = _q(record['elements'][n][0])
                if z0 == 0 and z1 == 1:
                    heat += total
                    continue
                a, b, c = _curve(total/width, shape(record['elements'][n]))
                heat += width*(a*(z1-z0)+b*(z1**2-z0**2)/2+c*(z1**3-z0**3)/3)
            found[cell] = found.get(cell, Q(0))+scale*heat
            near = far
        if near < REACH:
            raise Refused(f'cells reach {float(near)} m of the {float(REACH)} m a layer needs')
    return found


@lru_cache(2*len(NODES)+1)                          # a ridge, a trench and the layers that do not move
def _matrices(left=0., right=0., new=0.):
    """``left`` and ``right``: speed of each plate towards the right. ``new``: speed at which new rock comes in."""
    n = 4*COUNT+1
    mass, stiffness = np.zeros((n, n)), np.zeros((n, n))
    for i, width in enumerate(WIDTHS):
        h, j = float(width), slice(2*i, 2*i+3)
        mass[j, j] += h/30*_MASS
        stiffness[j, j] += float(DIFFUSED)/(3*h)*np.array([[7., -8, 1], [-8, 16, -8], [1, -8, 7]])
        stiffness[j, j] += (right if i >= COUNT else left)/6*_CARRY
    stiffness[2*COUNT, 2*COUNT] += new
    return mass, stiffness, lu_factor(mass+stiffness/STEPS/2)


def _conduct(record, start, speed=Q(0)):
    """One interval from these elements. Returns the new ones, the heat that crosses to the right, the heat new rock
    brings each plate and the heat that leaves with the sinking plate, all in K m above each plate's temperature."""
    plates = _q(record['T_L']), _q(record['T_R'])
    low, high = _q(record['T_low']), _q(record['T_high'])
    base = plates[0] if plates[0] == plates[1] else low         # solved from here, so that rest leaves no rounding
    ridge = speed and record['kind'] == 'ridge'
    leaving = (-speed/2, speed/2) if ridge else (speed, Q(0))
    mass, stiffness, factor = _matrices(*map(float, leaving), float(speed) if ridge else 0.)
    source = np.zeros(len(mass))
    if ridge:
        source[2*COUNT] = float(speed)*float(_q(record['T_new'])-base)
    old = [_q(e[0]) for e in start]
    load = np.zeros(len(mass))
    for i, (element, width) in enumerate(zip(start, WIDTHS, strict=True)):
        a, b, c = _curve(old[i]/width+plates[i >= COUNT], shape(element))
        a -= base
        load[2*i:2*i+3] += float(width)/30*_MASS@np.array([float(a), float(a+b/2+c/4), float(a+b+c)])
    dt = 1./STEPS
    mean = np.zeros(len(mass))                      # over the interval, as the steps below weigh it
    for _ in range(4):                              # backward Euler in half steps, to damp the new contact's jump
        u = lu_solve(factor, load+source*(dt/2))
        load = mass@u
        mean += u*(dt/2)
    for _ in range(STEPS-2):                        # then Crank-Nicolson
        mean += u*(dt/2)
        u = lu_solve(factor, load-stiffness@u*(dt/2)+source*dt)
        load = mass@u
        mean += u*(dt/2)
    samples, heat, gain = [], [], [Q(0), Q(0)]
    for i, width in enumerate(WIDTHS):
        right = i >= COUNT
        samples.append([float(u[2*i+k])-float(plates[right]-base) for k in range(3)])
        p, q, r = map(Q, samples[-1])
        heat.append(width*(p+4*q+r)/6)
        gain[right] += heat[i]-old[i]
    above = [Q(float(mean[n]))+base-plates[side] for side, n in ((0, 0), (0, 2*COUNT), (1, -1))]
    for side, i, lost in ((0, 0, -leaving[0]*above[0]), (1, -1, leaving[1]*above[2])):
        heat[i] += lost                             # the rock at the far end keeps what it would carry past it
        gain[side] += lost
    supply = [speed/2*(_q(record['T_new'])-plate) for plate in plates] if ridge else [Q(0), Q(0)]
    sink = Q(0) if ridge else speed*above[1]
    gain = [gain[0]-supply[0]+sink, gain[1]-supply[1]]
    gap = gain[0]+gain[1]                           # rounding only: one transfer must serve both plates
    heat[COUNT-1] -= gap/2
    heat[COUNT] -= gap/2

    def excess(i):
        mean = heat[i]/WIDTHS[i]+plates[i >= COUNT]
        return (mean-min(max(mean, low), high))*WIDTHS[i]

    for order, towards in ((range(COUNT-1), 1), (range(2*COUNT-1, COUNT, -1), -1)):
        for i in order:                             # beyond the front there is only rounding, which comes and goes
            if abs(heat[i]) > NOISE*high*WIDTHS[i]:
                break
            heat[order[-1]+towards] += heat[i]      # to the contact, where it is lost in the layer's own heat
            heat[i], samples[i] = Q(0), [0., 0., 0.]
        for i in order:                             # an average past the range hands the excess on; no heat is lost
            extra = excess(i)
            heat[i] -= extra
            heat[i+towards] += extra
    if excess(COUNT-1) or excess(COUNT):
        raise Refused('the elements at the contact leave the allowed temperatures')
    elements = []
    for i, (values, total) in enumerate(zip(samples, heat, strict=True)):
        mean = total/WIDTHS[i]+plates[i >= COUNT]
        a, b, c = _curve(mean, shape([None, values, _enc(Q(1))]))
        ends = [a, a+b+c]+([a-b*b/(4*c)] if c and 0 < -b/(2*c) < 1 else [])
        scale = Q(1)                                # the greatest that keeps the whole curve in range
        if max(ends) > high:
            scale = min(scale, (high-mean)/(max(ends)-mean))
        if min(ends) < low:
            scale = min(scale, (mean-low)/(mean-min(ends)))
        elements.append([_enc(total), values, _enc(Q(math.floor(scale*2**53), 2**53))])
    return elements, (gain[1]-gain[0])/2, supply, sink


def _qualified(duration_s, conductivity, heat_capacity):
    if (Q(duration_s), Q(str(conductivity)), Q(heat_capacity)) != (DURATION, CONDUCTIVITY, HEAT_CAPACITY):
        raise Refused('contact layers are qualified for one rock and one interval length only')


def move(record, top_m, *, duration_s, conductivity, heat_capacity):
    """One interval of a whole ridge or trench. Returns its new record and its heat in joules.

    ``top_m`` is the plates' relative motion in this interval at the outer radius. The record keeps its sum, and the
    least and the most so far, which differ for good once it has changed.

    ``transfer_j`` crosses from left to right. ``sink_j`` leaves with the sinking plate and ``supply_j`` comes with new
    rock to the left and right plate, both above that plate's own temperature. At a trench, ``swallowed_m3`` bounds
    the volume swept into the sink outside the opening. While the speed has always been the same,
    the transfer and the sink also have bounds of the exact solution, and the greatest distance from them. After that
    there is only ``transfer_estimate_j``, which bounds nothing. ``crossing`` is the transfer at each speed, K m.
    """
    _qualified(duration_s, conductivity, heat_capacity)
    top, age = Q(top_m), record['age']+1
    slowest, fastest = (pick(top, _q(record[key] or _enc(top))) for pick, key in ((min, 'slowest_m'), (max, 'fastest_m')))
    if top > MOST_SPEED or age > MOST_AGE:
        raise Refused(f'{float(top)} m in interval {age} is outside the tested speeds and ages')
    with threadpool_limits(1):                      # more threads change the last bits
        layers = [_conduct(record, start, top*node) for node, start in zip(NODES, record['profiles'], strict=True)]
    moment = moments(record)
    parts = weights(moment)
    profiles, *found = zip(*layers, strict=True)
    total = lambda values: HEAT_CAPACITY*sum(w*v for w, v in zip(parts, values, strict=True))
    heat = dict(crossing=found[0], transfer_j=total(found[0]), sink_j=total(found[2]), supply_j=tuple(map(total, zip(*found[1], strict=True))))
    if record['kind'] == 'trench':
        heat['swallowed_m3'] = _scale(moment(1), top)
    contrast = _q(record['T_L'])-_q(record['T_R'])
    kinds = [('transfer', record['kind'], contrast)]+([('sink', 'sink', -contrast)] if record['kind'] == 'trench' else [])
    if slowest != fastest:
        heat['transfer_estimate_j'], kinds = ESTIMATE*abs(heat['transfer_j']), ()
    for name, kind, kelvin in kinds:
        now, last = (since_birth(kind, top, n, moment) for n in (age, age-1))
        bounds = _scale(_add(now, _scale(last, Q(-1))), HEAT_CAPACITY*kelvin)
        heat[name+'_reference_j'] = bounds
        heat[name+'_error_j'] = max(abs(heat[name+'_j']-bound) for bound in bounds)
    return dict(record, profiles=list(profiles), age=age, travel_m=_enc(_q(record['travel_m'])+top),
                slowest_m=_enc(slowest), fastest_m=_enc(fastest)), heat


def step(active, *, duration_s, conductivity, heat_capacity):
    """Conduct every pair for one interval, before the mesh heat step.

    Each record also needs ``contact`` [face, sign], with +1 where that face's first cell is on the left plate, and
    ``cells_L`` and ``cells_R``: the cells behind the contact, nearest first, as [cell, far edge in m, face to the next
    cell, sign], with +1 where that face's first cell is this one. ``age`` counts the pair's intervals.

    Returns the closed contact faces, the exact joules through each face outward from its first cell (both for
    forward_kernel.Layers), the new records, and for each pair its transfer from left to right. A pair that has kept its
    partner also has bounds of the exact solution's transfer, and the greatest distance from them.
    """
    _qualified(duration_s, conductivity, heat_capacity)
    closed, moves, after, heat, refused = set(), {}, {}, {}, {}

    def send(face, sign, amount):
        moves[face] = moves.get(face, Q(0))+sign*amount

    with threadpool_limits(1):                      # more threads change the last bits
        for pair, record in active.items():
            try:
                before = split(record)
                elements, crossed, *_ = _conduct(record, record['elements'])
                new = {key: value for key, value in record.items() if key != 'elements'}
                new.update(elements=elements, age=record['age']+1)
                now = split(new)
            except Refused as error:
                refused[pair] = [str(error)]
                continue
            new['h_by_cell'] = {cell: _enc(value) for cell, value in now.items()}
            area = HEAT_CAPACITY*_q(record['area_m2'])
            transfer = area*crossed
            face, sign = record['contact']
            closed.add(face)
            send(face, sign, transfer)
            for cells in (record['cells_L'], record['cells_R']):
                beyond = Q(0)
                for (_, _, face, sign), (cell, *_) in zip(cells[-2::-1], cells[:0:-1], strict=True):
                    beyond += now[cell]-before[cell]
                    send(face, sign, beyond)
            reference = error = None
            if not record['mixed']:
                reference = _reference(record, new['age'])
                error = max(abs(transfer-bound) for bound in reference)
            after[pair], heat[pair] = new, dict(transfer_j=transfer, reference_j=reference, error_j=error)
    if refused:
        raise Unresolved(refused)
    return frozenset(closed), moves, after, heat
