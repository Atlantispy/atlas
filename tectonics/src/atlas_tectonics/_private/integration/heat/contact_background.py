"""Background contribution to net conductive errors on opening walls and fixed tiles.

For the first two intervals only. A nonzero history needs common rock, identical jumps and
velocity throughout the comparison prism above the base, no unbooked forcing, and the
incoming stock charged separately. Offsets must bound pointwise changes from birth, not
just differences of cell averages. The maximum principle must bound both traces by the
accumulated jumps. Missing terms leave the corresponding scores unresolved.

The flat half-space comparison uses a mirrored kernel. On the common prism the difference
has no interior forcing. Split its boundary traces by interval and bound the gradient
inside a ball clear of all six sides. For fixed tiles touching the base, match the
inlet flux and reflect across the open base. Shrink the ball near either Z edge.

Lower walls require a pointwise bound on the change, continuous collar velocity, an
integrable conductive trace agreeing on the two sides up to orientation, and
regularity for Green's identity on the moving strip. Each wall bounds its own
signed net error. The weighted strip bounds no part of a wall by itself. Numerical padding assumes
binary64 library accuracy for erf, exp, erfc, erfcx, log1p and elementary functions.
"""
from fractions import Fraction as Q
import math
import sys

import numpy as np
from scipy.special import erfcx

from atlas_tectonics.integration.heat.mimetic_heat import _q
from atlas_tectonics.mechanics.pressure_midpoint_values import _sqrt
from .contact_cells import _areas, _triangles
from .contact_layer import DIFFUSED, HEAT_CAPACITY, Refused
from .contact_reach import _D, _speeds
from .contact_score import Term
from .contact_shares import _FAR
from .contact_tile_bound import _BALL, _SOURCE
from .finish_arithmetic import Arithmetic

_PAD = 1. + 1e-12
_G0, _G1, _DEPTH = 1500, 2500, 400
MARGIN_M = 5000.                # `contact_build.background_gate` bounds the change this far round the collar
# On an opening's row while its last interval's background had a bound, for the next interval's gate:
KEPT = ('collar_bg_certified', 'collar_bg_speed_m', 'collar_bg_ret_max_k', 'collar_bg_ret_r_top',
        'collar_bg_ret_k_m3', 'collar_bg_taker_box')


def _up(x):
    return math.nextafter(float(x), math.inf)


def _down(x):
    return math.nextafter(float(x), 0.)


def _log(value):
    """No less than the logarithm of an exact positive number."""
    up = math.log(math.nextafter(float(value), math.inf))
    return math.nextafter(math.nextafter(up, math.inf), math.inf)


def _margin(base, step, inner, outer):
    """Grow the collar on five sides. The far corner limits the growth."""
    dx, dy, dz = map(Q, step)
    far = base + 2*dx
    c = far*far + dy*dy + dz*dz - outer*outer
    if base < inner or c >= 0:
        return 0.
    cap = max(dx, dy, dz)
    s = far + dy + dz
    if (3*cap + 2*s)*cap + c > 0:
        cap = -c/(s + _sqrt(s*s - 3*c)[1])
    return _down(cap)


def collar_speed(interior):
    """The Bernstein values of the collar's velocity, m an interval, and the most of each component."""
    nodes = np.moveaxis(_speeds(interior), 3, 0).reshape(3, -1)
    return nodes, tuple(float(v)*_PAD for v in np.abs(nodes).max(1))


def _motion(flow, outer):
    interior, top, turn = flow
    nodes, collar = collar_speed(interior)
    # The two angular rates times the clamp radius. The left already includes top.
    right = Q(turn)*outer
    plate = float(max(abs(right), abs(right + Q(top))))
    # The derivative uses twice a Bernstein difference. Bound both operands
    # separately so nearby rounded coefficients cannot erase the difference.
    divergence = sum(4*Q(v)/Q(h) for v, h in zip(collar, interior.step, strict=True))
    speed = plate*_PAD
    fast = max(collar[0], speed), max(collar[1], speed), collar[2]
    return fast, max(speed, float(nodes[0].max())*_PAD), divergence


def _wall(points, dy, slopes):
    """Swept area, transverse width (None on X walls), and lowest X."""
    spans = np.ptp(points, axis=0)
    fixed = np.flatnonzero(spans == 0.)
    if len(fixed) != 1:
        return None
    axis = fixed[0]
    x, y, _ = points.T
    moving = x[(y != -dy) & (y != 0.) & (y != dy)] if axis != 1 else ()
    if len(moving):
        lo, hi = slopes
        spans[1] = max(y.max(), (moving*hi).max()) - min(y.min(), (moving*lo).min())
        area = spans[1]*spans[2-axis]
    else:
        area = math.fsum(np.linalg.norm(_areas(_triangles([points])), axis=1))
    if area <= 0.:
        return None
    width = None if axis == 0 else float(spans[3-axis])*_PAD
    return float(area)*_PAD, width, float(x.min())


def _faces(trial, dy, turns):
    slopes = math.tan(min(turns))-1e-9, math.tan(max(turns))+1e-9
    for face, (_, a, b, c, d) in trial.tiles.tiles.items():
        yield 'tile', face, (float((b-a)*(d-c))*_PAD, float(d-c)*_PAD, float(a))
    for face in trial.booked['W']:
        wall = _wall(trial.rock.faces[face][0], dy, slopes)
        if wall is not None:
            yield 'wall', face, wall


def _slice(area, width, lag):
    """Integrated upper envelope of the mirrored trace on the base, m²."""
    if width is None:
        return area
    ratio = math.pi*_D*lag*(width/area)**2
    if ratio <= 1.:
        return 2*width*math.sqrt(_D*lag/math.pi)*_PAD
    return area/math.pi*(2. + math.log(ratio))*_PAD


def _neumann_u0(vx, elapsed):
    """Upper bound on the base response to unit inlet flux since birth."""
    root = _up(math.sqrt(_up(elapsed / _down(math.pi*_D)))*_PAD)
    if not vx:
        return Q(_up(2*root))
    high = _up(vx*_up(math.sqrt(_up(elapsed / _down(4*_D)))))
    low = _down(vx*_down(math.sqrt(_down(elapsed / _up(4*_D)))))
    erf = min(1., _up(math.erf(high)*_PAD))
    decay = min(1., _up(math.exp(-_down(low*low))*_PAD))
    drift = Q(_up(_up(vx*elapsed) / _down(2*_D)))*Q(_up(1. + erf))
    # erf(z)/vx is bounded by root even if vx rounds down to zero.
    lower = _down(vx)
    ratio = min(_up(erf/lower), root) if lower else root
    return drift + Q(ratio) + Q(_up(root*decay))


def _remainder(fast, lag, margin, dy):
    """Elevated corrections per area (m), reflected tile and two wall ends (m³)."""
    speed = math.hypot(*fast)
    cap = _down(_D/_up(2*_up(_SOURCE)*_up(speed))) if speed else math.inf
    sigma = _up(math.sqrt(4*_D*lag))
    factor = _up(4*_up(_BALL)*_D)

    def coefficient(distance, velocity, radius, faces):
        room = max(0., _down(distance-radius) - _up(velocity*lag))
        z = _down(_down(room)/sigma)
        tail = max(math.erfc(z)*_PAD, sys.float_info.min)
        return Q(_up(factor/radius))*faces*Q(tail)

    # The same radius applies to the base and five free sides. Reuse the latter
    # whenever the gap does not further restrict that radius.
    largest = min(_down(margin/2), cap)
    fastest = max(fast)
    common = coefficient(margin, fastest, largest, 10)

    def prism(radius):
        return common if radius == largest else coefficient(margin, fastest, radius, 10)

    def at(gap):
        radius = min(_down(gap/2), largest)
        return coefficient(gap, fast[0], radius, 2), prism(radius)

    # Each end of the lower wall complement integrates to at most u/2,
    # including when the two tapers overlap. Use radius min(u/2, R).
    radius = min(largest, _down(math.sqrt(_D)))
    outer = prism(radius)
    r, spread = Q(radius), Q(sigma)
    first, second = spread/Q(_down(math.sqrt(math.pi))), spread**2/4
    c = r + Q(fast[0])*lag
    r0 = 2*r
    square = r0*r0
    base_end = 2*Q(factor)*(r0 + (max(0, c*c-square) + 2*(c*first+second))/(4*r))
    # The prism coefficient includes 1/R. Both squared differences are exact.
    prism_end = outer*(r*r0 + max(Q(0), _G0**2-square)/4)
    ends = 2*(base_end + prism_end)

    # Across the open base the normal derivative vanishes. A reflected
    # tile ball also has to clear the two Y sides.
    tile_radius = min(radius, _down(dy/2))
    if tile_radius < radius:
        r, outer = Q(tile_radius), prism(tile_radius)
    sides = outer + coefficient(dy, fast[1], tile_radius, 2)
    pi = Q(_up(math.pi))
    c = r + Q(fastest)*lag
    annulus = max(Q(0), c*c/2 - r*r)
    corner = Q(factor)*pi*(2*r + (annulus+c*first+second)/r)
    diameter, disc = 2*r, 2*pi*r*r

    def tile(area, poles):
        near, tails = 0, sides
        for distance in poles:
            if distance <= diameter:
                near += 1
            else:
                tails += coefficient(_down(distance), fast[2], tile_radius, 1)
        # In a near quarter-disc use half the nearest pole distance.
        # coefficient already includes 1/R, so scale the disc cost by R.
        return near*corner + (area + near*disc)*tails

    return at, tile, ends


def _lower_wall_extra(base, turns, turn, velocity, divergence, amplitude):
    """Current-interval Green identity on the collar side, before capacity."""
    g, depth, d = (_G0+_G1)//2, _DEPTH, Q(_D)
    log = Q(_up((_G1*_up(math.log1p(_up(depth/_G1))*_PAD)
                 + depth*_up(math.log1p(_up(_G1/depth))*_PAD))*_PAD))
    vx, vy, vz = map(Q, velocity)
    main = (1+divergence/2)*g*depth + vx*depth + 2*d*g/depth + d*depth/(_G1-_G0)
    fixed = d*(12*log + 3*g + Q(3*depth, 2)) + vx*_G1*depth
    # One trench end on Z walls. A stationary tilted end still has slope costs.
    angle = max(map(abs, turns))
    slope = Q(_up(math.tan(angle)*_PAD)) if angle else Q(0)
    rate = (base+_G1)*(1+slope*slope)*abs(Q(turn))
    tilt = d*((8*slope+3*slope*slope)*log + 3*slope*depth/2) + (rate+slope*vx)*_G1*depth

    # The two orientations each have a cost per metre and a fixed end cost.
    return {
        1: (amplitude*(main + 2*vy*g), amplitude*(fixed + (2*vz + vy)*_G1*depth)),
        2: (amplitude*(main + 2*vz*g), amplitude*(fixed + (2*vy + vz)*_G1*depth + tilt)),
    }


def background_terms(name, layer, trial, flows, offsets, *, margin_m=math.inf):
    """Score one opening. Supply aligned (interior, top_m, turn) and (left_K, right_K)
    histories from birth. The physical hypotheses above apply over the full computed margin,
    but no further than ``margin_m`` from the collar.
    """
    if trial is None or trial.opening != name:
        return {}
    interior = flows[-1][0]
    dx, dy, dz = interior.step
    base = Q(interior.middle[0])-Q(dx)
    start = math.fsum(float(f[2]) for f in flows[:-1])
    turns = (start, start + float(flows[-1][2]), *trial.outside.turns[-2:])
    faces = _faces(trial, dy, turns)
    previous = amplitude = Q(0)
    jumps = []
    for flow, pair in zip(flows, offsets, strict=True):
        current = max(_q(v) if isinstance(v, list) else Q(v) for v in pair)
        jump = previous + current
        amplitude += jump
        jumps.append((flow, jump, amplitude))
        previous = current
    if not amplitude:
        return {(name, kind, face): {'background': Term(Q(0))} for kind, face, _ in faces}

    inner, outer = map(_q, layer['ring'])
    margin = min(_margin(base, interior.step, inner, outer), margin_m)
    if not margin:
        return {}
    history = []
    vx, flux = 0., Q(0)
    for elapsed, (flow, jump, amp) in enumerate(jumps, 1):
        velocity, inlet, divergence = _motion(flow, outer)
        vx = max(vx, velocity[0])
        if amp:
            raw = Q(inlet)
            flux = max(flux, raw*amp)
            modulus = 2*amp + flux*_neumann_u0(vx, elapsed)
            history.append((velocity, raw, jump, amp, modulus))

    strip = _lower_wall_extra(base, turns, flows[-1][2], velocity, divergence, amplitude)
    bulk, weights, fast = Q(0), [], (0., 0., 0.)
    ramp = raised = ends = Q(0)
    for lag, (velocity, raw, jump, amp, modulus) in enumerate(reversed(history), 1):
        fast = tuple(map(max, fast, velocity))
        # For lags 1 and 2 every resolvent increment has weight one.
        e = float(erfcx(-math.fsum(fast)*math.sqrt(lag/_D)*_PAD))*_PAD if any(fast) else 1.
        if not math.isfinite(e):
            raise Refused('background advection bound overflows')
        y = 1/(math.sqrt(lag)+math.sqrt(lag-1)) + (e-1)
        bulk += jump*Q(2*math.sqrt(_D/math.pi)*y*_PAD)
        elevated, tile, triangles = _remainder(fast, lag, margin, dy)
        ramp += amp*sum(elevated(_G0))
        raised += amp*sum(elevated(_G1))
        ends += amp*triangles
        weights.append((amp, raw*Q(e), modulus, elevated, tile))

    dz = Q(dz)
    terms = {}
    for kind, face, (area, width, x_min) in faces:
        gap = Q(x_min)-base
        if gap < 0:
            continue
        size = Q(area)
        total = size*bulk
        if gap:
            clearance = _down(gap)
        elif kind == 'tile':
            *_, c, d = trial.tiles.tiles[face]
            poles = dz+Q(c), dz-Q(d)
        else:
            points = trial.rock.faces[face][0]
            axis = 1 if (points[:, 1] == points[0, 1]).all() else 2
            side = interior.step[axis]
            height = Q(points[:, 0].max())-base
            if abs(points[0, axis]) != side or height < _G1 or 2*side < _DEPTH:
                continue
            per_metre, tapers = strip[axis]
            total += tapers + ends + Q(width)*(per_metre + (_G1-_G0)*ramp + (height-_G1)*raised)
        for lag, (amp, inlet, modulus, elevated, tile) in enumerate(weights, 1):
            if inlet:
                total += amp*inlet*Q(_slice(area, width, lag))
            if gap:
                lower, prism = elevated(clearance)
                total += amp*size*(lower+prism)
            elif kind == 'tile':
                total += modulus*tile(size, poles)
        terms[name, kind, face] = {'background': Term(HEAT_CAPACITY*total)}
    return terms


def certified_terms(name, layer, trial, flows, ln_k):
    """The terms of a change that `contact_build.background_gate` bounds by exp(``ln_k``) K, or none.

    They are linear in the change, which is far too small for binary64. So each is less than the least normal number of J
    as long as the greatest is.
    """
    if ln_k is None:
        return {}
    kelvin = Q(0) if ln_k == -math.inf else Q(1)
    try:
        unit = background_terms(name, layer, trial, flows, [(kelvin, kelvin)]*len(flows), margin_m=MARGIN_M)
    except Refused:
        return {}
    if not unit or not kelvin:
        return unit
    least = sys.float_info.min
    if Q(_log(max(row['background'].interval_j for row in unit.values())))+Q(ln_k) >= -Q(_log(1/Q(least))):
        return {}
    return {key: {'background': Term(Q(least))} for key in unit}


def axis_terms(contacts, opening, ln_k, returned):
    """How far the rest of the world puts a whole contact's crossing and sink off, J, where the plates' shares have a bound.

    ``contacts`` are then a ridge and a trench, J' and J apart in K, a right angle or more from each other at birth and
    at most ``turned`` less now. ``returned`` is the unsigned heat, K m3, that came out of the reservoir since birth.
    ``opening`` is the contact with the collar and exp(``ln_k``) the most K that `contact_build.background_gate` leaves near it.

    The booked reference is a flat layer on y > 0 that knows neither the other contact nor the shell. Weigh each piece of heat by p, the
    chance of ending on the right less that of having come over from there: 1 apart across the contact, no conduction
    through the shells, and 0 for rock that sinks. The crossing is then what p leaves of all that differs:
    - p less a function of the angle alone has no jump, so |p| <= 1+``turned``/(2 pi). At ``way`` from the axis only paths
      that cover ``slope`` way-``start`` count: erfc of that over ``wide``, as in `contact_shares.beyond`. ``area`` is its integral over
      the other contact, ``wedge`` that over the rock behind it, which has the wrong temperature from the start on.
    - Another ridge's new rock comes in all over ``area``. A trench takes heat away and brings none.
    - Behind the axis the rock passes this contact's plane by ``turned`` times its distance, where the reference stands still.
    - The layer ends at the shells and leans with them, and speeds there go with the distance from the axis. That gives four sources, together under
      .9 of ``ends`` up to `contact_layer.MOST_SPEED` and two intervals, even with the opening's strip left out of p, which
      makes it 3 at most. For a layer with the share b of the speed v, the change F of its slope with b obeys
      F(t) <= the integral of (J v+v F(s))/sqrt(pi D (t-s)): under 3 times the first term. That holds for every ridge, since
      the new rock's source v V_b(0) is at most v F/2. Past five widths the tails of all slopes and moments add under .001.
    Rock can't sink with more than the heat that is there: ``area`` for the other contact, ``ends`` for the reference.
    Rock out of the reservoir counts twice, as it came and as it left, and 4 holds what the cut round the collar adds.
    The collar itself and what it does to the others is under the least normal number of J at this gate.
    """
    if returned is None or ln_k >= -800.:
        return {}
    layers = [row['layer'] for row in contacts.values()]
    age, (inner, outer) = layers[0]['age'], map(_q, layers[0]['ring'])
    bits = Arithmetic(53)
    number, sqrt = bits.backend.mpfr, bits.backend.sqrt
    with bits.down:
        half_low = bits.backend.const_pi()/2
    with bits.up:
        half = bits.backend.const_pi()/2
        wide = sqrt(number(4*DIFFUSED*age))
        turned = number(sum(_q(layer['fastest_m']) for layer in layers)*age/outer)
        bend = 7*wide/number(outer)
        start = 5*bend*wide
    with bits.down:
        slope = (1-bend)*bits.backend.sin(half_low-turned)
        root = sqrt(2*half_low)
        steep = slope*slope
    with bits.up:
        split = (start+6*wide)/slope                    # within this the shell is nearly flat, and past it little is left
        square = split*split
    with bits.down:
        floor = sqrt(number(inner**2)-square)
    with bits.up:
        height, highest = 2*(number(outer)-floor), 2*sqrt(number(outer**2-inner**2))
        mean, tail, far = wide/root, bits.backend.erfc(number(6)), 2*number(_FAR)
        area = height*(start+mean)/slope+highest*(number(outer)-split)*tail+half*number(outer**2-inner**2)*far
        sector = half+turned
        wedge = (sector*height*(start*start/2+start*mean+wide*wide/4)/steep
                 + sector*number(Q(2, 3)*(outer**3-inner**3))*(tail+far))
        ends = 16*half*number(DIFFUSED*age)*(mean+turned*number(outer))
        own = area*turned*mean+ends
    area, wedge, ends, own = (Q(float(value)) for value in (area, wedge, ends, own))
    found, least = {}, Q(sys.float_info.min)
    for name, other in zip(contacts, reversed(contacts), strict=True):
        (here, fed, kind), (there, given, giver) = (
            (_q(row['layer']['T_high'])-_q(row['layer']['T_low']), sum(map(_q, row['top_history'])), row['layer']['kind'])
            for row in (contacts[name], contacts[other]))
        rest = 4*HEAT_CAPACITY*returned+(2 if name == opening else 3)*least
        crossing = there*(wedge+(given*area if giver == 'ridge' else 0))+here*own
        found[name, 'crossing', None] = Term(*[HEAT_CAPACITY*crossing+rest]*2)
        if kind != 'ridge':
            found[name, 'sink', None] = Term(*[HEAT_CAPACITY*(there*fed*area+here*ends)+rest]*2)
    return found
