"""The most that a turning collar can change what crosses and sinks at the trench beside it, and what stays in the
cells of the collar and beside it, whatever solves it (#138).

**Any age.** ``flows`` holds one (interior, top, turn) for each interval since birth. Let t run from 0 at birth to 1 now,
after N intervals. The heat equation is then that of one interval in which D, all speeds, turns and the heating are N times
as large, each interval with its own. The speeds may jump between intervals: temperature doesn't, and all that is used below
is added up over time (the paths, Ito's formula, the sums of heat), where a jump at one moment counts for nothing. Of the
speeds only the most at any time is used, never that they stay the same. So a bound for one interval, with N times the most
of all intervals for each speed, holds. The last interval starts at 1-1/N.

**What the collar makes.** A is the temperature that the trench alone would give, everywhere. The true one is T = A+e. Outside
the collar nothing makes e. Inside, the rock moves W past the trench's plates, and warms by P K: e_t+v.grad e = D lap e+f,
|f| <= W |A_y|+c/sqrt(t). Temperature and conduction have no jumps, and no heat passes the base.
- A_y is J times the chance density of a random path that starts on the contact and has gone y along y. Paths that go on
  from there with the rock add up to one path from the contact, for all of the time. Its speed along y past the contact always
  lies between ``low`` and ``high``. Among all such paths none is likelier to be at y than one that heads there as fast
  as it can (`_dense`). That one's density, V(y, t), obeys V_t = D V_yy+b |V_y|, so along any such path V of the way
  and the time left can only fall. Hence the first part of e is at most W J t V.
- The rest, c: what is split off along x. W (``apart``) is v_y-spin x and goes with A_y. v_x+spin y goes with A_x, which
  holds the turn of the contact, the arc and that the plates are faster further out. In all |A_x| <= ``lean`` =
  turn steepest+(aside+2 steepest top)/x. Rock moving along x adds lean |v_x| to f. And A would conduct D lean through the
  base, so e must make up for it there. A path starts that by touching the base. With l tanh((x-base)/l) in Ito's formula,
  D times its time there is at most 2l+.77 D t/l+|v_x| t, which is 2.49 sqrt(D t)+|v_x| t at the best l. With the heating
  this adds at most 2 c sqrt(t) to e.
- Rock that enters at the base may be up to K+P off, with K the ``stock_k`` of `first`, or J without it. By the same time at the
  base that adds at most ``entered``, only as far up as paths from the base go.
- Outside, what is at n from the collar comes from inside only along paths that cover n: at most erfc(n/sqrt(4Dt)). Seen
  from the right plate, whose turn leaves random paths random, the collar's walls and the left plate's rock move by at
  most ``drift`` along x. Noise along x or z tells nothing about that along y, so this chance may be multiplied by the
  first part's density. The rest dies away along y too, past ``reach``.
- Paths that noise takes further than ``_WIDTHS`` are charged in full. The others stay where the rock's speed is known: that far and
  all that rock and plates move. Along y all of it must lie within the collar, and `first` refuses if it doesn't.

**What crosses the trench outside, and sinks.** Take a weight g that jumps by 1 across the trench and nowhere else, and vanishes a few
km into the collar. Multiply the equation of e by it and add up over the rock: the heat that crosses is what is in there with
its weight, less what f made, what moved or spread over the slope of g, and what sank at the contact with g = 1/2.
g is the angle about the trench's edge over 2 pi, from 0 inwards to 1/2 on the trench. n is the way to the edge within the plane
of the trench and past the base's corner around it, so that no heat of g passes the wall below. It's cut off between
``cut`` and twice that by a cubic of the way, which must lie within the collar. The angle's own Laplacian is 0 but where n turns a corner: 1/n outside,
a kink of sqrt(2) inside. The integrals of n/(n^2+y^2), y/(n^2+y^2)/2pi and the angle are elementary, and each piece of y
is charged with the most of the density in it. t V(y,t) only grows, at every y, so each part of e is at most its last.
V itself doesn't, but its sum beyond any y does: with b away from the contact that sum changes by b V-D V_y > 0. The angle summed over n
grows with y, and so does 1. So V times either, added up over y, was never more than now. Hence the first part held at most
``begun`` = s of its last at the time s, and what f makes in the interval is at most ``part`` of it. The rest held sqrt(s) of its last, and
1-sqrt(s) <= ``part``. The weight ends at 2 ``cut``, so there it doesn't grow with y. For the proof it goes on as it is there: what V holds
``beyond`` now is charged with that. Beyond
``cut`` outside the same holds for an edge further out, with under 1e-9 of e. Nothing is divided by a small distance, and no slope of e is needed.

**What stays in a collar cell** is compared with the layer R of `contact_tile_bound`, which moves along y with the rock and spreads
by conduction. Of the heat that R leaves out, r, a cell can hold no more than was made in it or came into it: the sum of |T-R|
grows by at most |r|, by what enters at the base with a temperature of its own, by what R would conduct through the base and the
wall below it, and by exp(``stretch``) where rock spreads. Outside r is half the plates' closing speed. Heating is made
evenly in each cell. It is wrong only where paths came from another cell: ``fast``+noise beside each face.

The error of a solve is then at most this and all that it booked. That needs nothing from the solve, not its elements,
steps, box, profile or `BirthSheet`.
"""
from fractions import Fraction as Q
import math
from types import SimpleNamespace
from typing import NamedTuple

import numpy as np
from scipy.special import erfc

from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused
from .contact_score import Term

_D = float(DIFFUSED)
_BASE = 2*math.sqrt(2*4/math.sqrt(27))
_WIDTHS, _FAR = 8, 9            # in sqrt(4D): noise and all motion near the contact stay within these
_FAR_OFF = np.linspace(0, 8, 801)                         # in sqrt(4D), and the share that comes further
_COMES = erfc(_FAR_OFF)
_ROUND = 1+1e-9                 # for binary64: a thin cell's corners are known to 1e-10 of its thickness, all else better
_POINTS, _WEIGHTS = np.polynomial.legendre.leggauss(12)
_PAID = {'sink payment': Term(Q(0), Q(0))}                 # `_held` has all payments since birth in it


class Most(NamedTuple):
    crossing_j: float                               # both in the last interval
    sink_j: float


def steepest(contrast, top, spread=_D):
    """K/m times the root of the time: the trench's own greatest slope since birth.

    The series is that of by^n gamma(1/2)/gamma((n+1)/2), all of it.
    """
    by = top/2/math.sqrt(spread)
    return contrast/math.sqrt(4*math.pi*spread)*(1+math.sqrt(math.pi)*by*math.exp(by**2)*math.erfc(-by))


def aside(contrast, top, spread=_D):
    """K: the most of the distance to the trench times its own slope there. As ``steepest``, with that distance."""
    half, steep = top/2, steepest(contrast, top, spread)
    back = 1-2*half/math.sqrt(math.pi*spread)
    if back <= 0:
        raise Refused('the trench is too fast for this bound')
    return (contrast/math.sqrt(2*math.pi*math.e)+2*half*steep)/back+half*steep


def _area(depth, length, near, spread=_D):
    """m2 of the trench beside the collar, each by its share erfc((n-near)/sqrt(4D)). n is the larger of both ways."""
    wide = math.sqrt(4*spread)
    return (2*depth+length)*(near+wide/math.sqrt(math.pi))+4*(near**2+2*near*wide/math.sqrt(math.pi)+wide**2/2)


def _speeds(interior):
    """m an interval, by cell, component and place: a quadratic lies between its Bernstein values, so rock between its
    nodes is no faster than these."""
    speed = np.array(interior.nodes)*float(DURATION)
    for axis in (-3, -2, -1):
        v = np.moveaxis(speed, axis, 0)
        v[1] = 2*v[1]-(v[0]+v[2])/2
    return speed


def base_inflow_profile(
    speeds_list, dy, *,
    y_cuts=(0.0, 1/32, 1/16, 1/8, 1/4, 3/8, 1/2, 5/8, 3/4, 7/8, 1.0),
    n_z=8,
):
    """Exact Q2 Bernstein sub-patch upper bound on base inflow vx(x_base, y, z) > 0 (m/interval)."""
    from .contact_later_far_walls import q2_subdivide_1d
    n_int = len(speeds_list)
    z_edges = np.linspace(0.0, 1.0, n_z + 1)
    strips = []
    max_stage = [0.0] * n_int
    for a, b in zip(y_cuts[:-1], y_cuts[1:], strict=True):
        per_stage = []
        for k, sp in enumerate(speeds_list):
            v_band = 0.0
            for yh in (0, 1):
                u0, u1 = (1.0 - b, 1.0 - a) if yh == 0 else (a, b)
                for zh in (0, 1):
                    base_face = sp[0, yh, zh, 0, 0]
                    sub_y = q2_subdivide_1d(base_face, u0, u1, axis=0)
                    for z0, z1 in zip(z_edges[:-1], z_edges[1:], strict=True):
                        sub_yz = q2_subdivide_1d(sub_y, float(z0), float(z1), axis=1)
                        v_band = max(v_band, float(sub_yz.max()))
            per_stage.append(v_band)
            max_stage[k] = max(max_stage[k], v_band)
        strips.append((a * dy, b * dy, per_stage))
    return max_stage, strips


def near_inflow_bound(strips, y_cut_m, vy_max_total, spread_total):
    """Outward layer-cake sum taking per-strip stage-max BEFORE layer-cake attenuation.
    Returns scalar effective inflow (m/interval). Callers scale by N in normalised time.
    """
    wide = math.sqrt(4.0 * spread_total)
    v_bar_prev = 0.0
    total = 0.0
    for d_lo, _d_hi, per_stage in strips:
        v_strip = max(per_stage)
        v_bar = max(v_bar_prev, v_strip)
        inc = v_bar - v_bar_prev
        if inc > 0.0:
            if d_lo <= y_cut_m + vy_max_total:
                p_j = 1.0
            else:
                p_j = min(1.0, 2.0 * float(erfc((d_lo - y_cut_m - vy_max_total) / wide)))
            total += inc * p_j
        v_bar_prev = v_bar
    return total



def _once(layer, interior, top, turn, count, speed, wide):
    """The most of everything in one interval, in m and K for ``count`` intervals like it."""
    speed, top, turn = speed*count, abs(top)*count, turn*count
    dx, dy, dz = interior.step
    x = interior.middle[0]+dx*np.array([[-1, -.5, 0], [0, .5, 1]])
    ring = float(_q(layer['ring'][1]))
    left = turn+top/ring
    spin, mean = max(abs(turn), abs(left)), (turn+left)/2
    seam = np.stack((speed[:, 0, ..., 2, :], speed[:, 1, ..., 0, :]))               # side, X, Z, axis, x, z
    slope = np.array([[2/size*np.abs(np.diff(speed[..., k, :, :, :], axis=axis)).max()
                       for axis, size in zip((-3, -2, -1), interior.step, strict=True)] for k in range(3)])
    apart = 0.
    for half, own in enumerate((left, turn)):
        past = np.abs(speed[:, half, :, 1]-own*x[:, None, :, None, None]).max()
        apart = max(apart, past, np.abs(seam[..., 1, :, :]-own*x[:, None, :, None]).max()+slope[1, 1]*wide)
    # Across the arc, not along y: both differ by at most the square of y/x.
    apart += (np.abs(speed[..., 1, :, :, :]).max()+spin*ring)*(dy/x[0, 0])**2
    rock = np.moveaxis(speed, 3, 0)
    most = np.abs(rock).reshape(3, -1).max(1)
    here, slack = seam[..., 1, :, :]-turn*x[:, None, :, None], slope[1, 1]*wide+most[0]*abs(turn)
    v = speed[:, 0, :, 1, :, 2, :]                                                  # at y = 0, by X half, Z half, x and z
    gap = (np.abs(v[1, :, 2]-mean*x[1, 2]).max()
           + max(np.abs(v[:, side, :, 2*side]-mean*x).max() for side in (0, 1)))
    plates = np.array([spin*dy, abs(mean)*ring+top/2, 0.])
    return dict(
        apart=apart, high=max(top, here.max()+slack), low=max(0., -here.min()+slack), top=top, turn=abs(turn), spin=spin,
        fast=np.maximum(most, plates), sideways=most[0],
        # Along the way to the trench's edge, near it: x at the outer wall, z at the two others.
        across=max(np.abs(seam[:, 1, :, 0, 2]).max()+slope[0].sum()*wide,
                   max(np.abs(seam[:, :, side, 2, :, 2*side]).max() for side in (0, 1))+slope[2].sum()*wide),
        power=float(np.abs(interior.power).max())*float(DURATION/HEAT_CAPACITY)*count,
        entering=np.maximum(speed[0, :, :, 0, 0], 0).mean((-2, -1)).sum()*dy*dz,    # m3 up through the base
        collar=math.hypot(*most)/count,                                           # m in one interval
        most=np.abs(v).max()+abs(mean)*ring, gap=gap, tilt=math.hypot(slope[1, 0], slope[1, 2])+2*abs(mean),
        shear=slope[1, 1], stretch=slope[0, 0]+slope[1, 1]+slope[2, 2])


def _endpoint(layer, flows, speeds, ring):
    count = len(flows)
    spin = max(max(abs(turn), abs(turn+abs(top)/ring)) for _, top, turn in flows)
    wide = _WIDTHS*math.sqrt(4*_D*count)+count*(max(np.abs(sp).max() for sp in speeds)
                                               + spin*ring + max(abs(top) for _, top, _ in flows))
    each = [_once(layer, *flow, count, speed, wide) for flow, speed in zip(flows, speeds, strict=True)]
    some = SimpleNamespace(**{key: np.max([one[key] for one in each], 0) for key in each[0]})
    interior = flows[-1][0]
    some.apart = sum(one['apart'] for one in each)/count
    some.spread, some.start = _D*count, 1-1/count
    some.contrast = float(abs(_q(layer['T_R'])-_q(layer['T_L'])))
    some.reach, some.lag = some.spin*ring, some.turn*ring
    some.drift = (some.turn+some.top/ring)*(interior.step[1]+some.reach)
    some.middle, some.quick = abs(some.high-some.low)/2, (some.high+some.low)/2             # the paths' middle speed, and past it
    some.apart_last = each[-1]['apart']/count
    some.entering = sum(one['entering'] for one in each)/count
    return some


def first(layer, flows, *, stock_k=None):
    """What all the bounds need, to work it out once and pass it to them as ``some``.

    ``stock_k``: the most, K, that a stock's rock at the base was off any of the plates' rock, in any interval, but for this
    collar's heating. Without it that is the contrast, so then all stocks must be within the plates' range.
    """
    count = len(flows)
    if count != layer['age']+1:
        raise Refused('this bound needs the rock of every interval since birth')
    ring = float(_q(layer['ring'][1]))
    speeds = tuple(_speeds(st) for st, _, _ in flows)
    some = _endpoint(layer, flows, speeds, ring)
    some.relative_y = float(some.fast[1] + some.top + some.lag)
    if _FAR*math.sqrt(4*some.spread)+some.relative_y > flows[-1][0].step[1]:
        raise Refused('the rock moves or spreads too far for this bound')
    some.prev = _endpoint(layer, flows[:-1], speeds[:-1], ring) if count > 1 else None
    interior = flows[-1][0]
    some.dy, some.count, some.speeds = interior.step[1], count, speeds
    # The time integral of the accumulated displacement divided by elapsed time
    # on the final interval differs from its final value when velocities change.
    some.apart_int = some.apart if count == 1 else count*(
        some.apart_last+(some.apart-count*some.apart_last)*math.log1p(1/(count-1)))
    some.max_inflow_per_stage, some.inflow_strips = base_inflow_profile(speeds, some.dy)
    some.brought = count*max(some.max_inflow_per_stage)
    base = interior.middle[0]-interior.step[0]
    some.steep = steepest(some.contrast, some.top, some.spread)
    some.lean = some.turn*some.steep+(aside(some.contrast, some.top, some.spread)+2*some.steep*some.top)/base
    sideways = some.sideways+some.spin*(interior.step[1]+some.reach)
    some.rest = some.lean*(sideways+(_BASE*math.sqrt(some.spread)+sideways)/2)+some.power   # what doesn't die away along y
    # K near the base, from rock that enters there with a temperature of its own.
    some.stock = (some.contrast if stock_k is None else float(stock_k))+some.power
    some.entered = some.stock*some.brought/some.spread*(_BASE*math.sqrt(some.spread)+sideways)
    some.warm = some.apart*some.contrast                                                    # K m: the first part of e over y
    return some


def _dense(some, y):
    """1/m: the most chance density at y m from the contact, now, and its sum from the contact to there. y >= 0."""
    d, b = some.spread, some.quick
    wide, y = math.sqrt(4*d), np.asarray(y, float)
    at = lambda v: np.exp(-((v-b)/wide)**2)/(wide*math.sqrt(math.pi))+b/(4*d)*erfc((v-b)/wide)
    total = lambda v: -erfc((v-b)/wide)/2+b/(4*d)*((v-b)*erfc((v-b)/wide)-wide/math.sqrt(math.pi)*np.exp(-((v-b)/wide)**2))
    past = np.maximum(y-some.middle, 0)
    return at(past), at(0.)*np.minimum(y, some.middle)+total(past)-total(0.)


def _crossed(some, dx, dz):
    """K m3 over D: what crosses the trench outside in the last interval, see above, and what e holds on it times 1 m."""
    d, wide = some.spread, math.sqrt(4.0 * some.spread)
    dy = some.dy
    cut = 3.2 * wide
    if 2.0 * cut >= min(dx, dz, dy) or cut <= math.sqrt(2.0) * some.drift:
        raise Refused('crossing test-function cut violates collar interior or drift guard')
    strip, part = some.drift + wide / math.sqrt(math.pi), 1.0 - some.start
    moves = math.hypot(max(some.high, some.low, some.top), some.across + some.drift)
    rare = math.erfc((cut / math.sqrt(2.0) - some.drift) / wide)
    y = np.concatenate(([0.0], np.geomspace(1.0, 2.0 * cut, 2000)))
    low, high = y[:-1], y[1:]
    flat = high - low
    root = lambda v: v * np.arcsinh(2.0 * cut / np.maximum(v, 1e-300)) + 2.0 * cut * np.arcsinh(v / 2.0 / cut)
    angle = (2.0 * cut * np.arctan(high / 2.0 / cut) + high / 2.0 * np.log1p((2.0 * cut / high) ** 2)) / (2.0 * math.pi)
    edge, ends, even = 4 * dx + 2 * dz + 2 * some.sideways, 2 * (2 * some.sideways + strip), np.ones_like(low)

    # Charge the two endpoints separately, even when the last stage is still.
    around = edge + 4.0 * math.pi * cut
    v_low = _dense(some, low)[0]
    v_bey = np.diff(_dense(some, [2.0 * cut, 1e12])[1])[0]
    s_unit = 2.0 * some.contrast * v_low
    all_u = s_unit @ flat + 2.0 * some.contrast * v_bey
    ins_u = s_unit @ (flat * angle) + 2.0 * some.contrast * v_bey * angle[-1]
    far_u = s_unit @ (flat * high) / cut + rare * all_u
    w_mid = some.apart_int

    held_N = (ins_u * edge + strip / 2.0 * all_u * around) * some.apart
    if some.prev is not None:
        sp = some.prev
        strip1 = sp.drift + math.sqrt(4.0 * sp.spread / math.pi)
        edge1 = 4 * dx + 2 * dz + 2 * sp.sideways
        around1 = edge1 + 4.0 * math.pi * cut
        v1_low = _dense(sp, low)[0]
        v1_bey = np.diff(_dense(sp, [2.0 * cut, 1e12])[1])[0]
        s1_unit = 2.0 * sp.contrast * v1_low
        all_1 = s1_unit @ flat + 2.0 * sp.contrast * v1_bey
        ins_1 = s1_unit @ (flat * angle) + 2.0 * sp.contrast * v1_bey * angle[-1]
        held_prev = (ins_1 * edge1 + strip1 / 2.0 * all_1 * around1) * sp.apart
    else:
        held_prev = 0.0
    held_str = (ins_u * edge + strip / 2.0 * all_u * around) * (part * some.stretch * w_mid)
    slopes = root(high) - root(low)
    slid1 = moves / math.pi * (s_unit @ slopes) * around * w_mid
    bent1 = d * ((math.pi / 2.0 + 1.0) * all_u + 17.0 * far_u) * w_mid
    ended1 = (2.0 * cut + strip) * around * (d * 0.48 / cut**2 * all_u + (7.5 * d / cut**2 + 1.5 * moves / cut) * far_u) * w_mid
    src1 = ins_u * edge * some.apart_last
    sink1 = some.top / 2.0 * (s_unit[0] / 2.0) * strip * around * w_mid
    crossed = held_N + held_prev + held_str + src1 + part * (slid1 + bent1 + ended1 + sink1)

    # Layer-cake near-contact base inflow for |y| <= 2*cut using whole-block Q2 y-speed + N*max across stages
    eff_near = some.count * near_inflow_bound(some.inflow_strips, 2.0 * cut, some.relative_y, some.spread)
    sideways = some.sideways + some.spin * (dy + some.reach)
    entered_near = some.stock * eff_near / some.spread * (_BASE * math.sqrt(some.spread) + sideways)

    for size, begun, ed in ((2.0 * some.rest * even, math.sqrt(some.start), edge), (entered_near * even, 1.0, ends)):
        ar = ed + 4.0 * math.pi * cut
        sz = 2.0 * size
        al, ins = sz @ flat, sz @ (flat * angle)
        fr = sz @ (flat * high) / cut + rare * al
        h = (ins * ed + strip / 2.0 * al * ar) * (1.0 + begun + part * some.stretch)
        sl = moves / math.pi * (sz @ slopes) * ar
        be = d * ((math.pi / 2.0 + 1.0) * al + 17.0 * fr)
        en = (2.0 * cut + strip) * ar * (d * 0.48 / cut**2 * al + (7.5 * d / cut**2 + 1.5 * moves / cut) * fr)
        crossed += h + part * (ins * ed + sl + be + en + some.top / 2.0 * sz[0] / 2.0 * strip * ar)
    crossed += part * d * 2.0 * some.lean * (2.0 * cut) * (4.0 * cut)
    kelvin = (some.contrast * w_mid * _dense(some, 0.0)[0] + 2.0 * some.rest) * part
    return crossed, kelvin


def most(layer, flows, some=None):
    some = some or first(layer, flows)
    dx, _, dz = flows[-1][0].step
    if _FAR*math.sqrt(4*some.spread) > min(dx, dz):
        raise Refused('the weight of this bound needs a wider block')
    crossed, kelvin = _crossed(some, dx, dz)
    over = float(HEAT_CAPACITY)*_ROUND
    near_base = some.entered*(1-some.start)*_area(some.sideways+math.sqrt(4*some.spread/math.pi), 0., some.drift, some.spread)
    return Most(over*crossed, over*some.top*(kelvin*_area(2*dx, 2*dz, some.drift, some.spread)+near_base))


def field_terms(name, layer, flows, booked, *, some=None):
    """`contact_score.finish_outputs` takes this as ``terms``, for the last of ``flows``. A flow is (interior, top, turn): ``top`` as
    `contact_layer.move` takes it, and how far the right plate turned in that interval, rad."""
    found = most(layer, flows, some)
    return {(name, kind, None): dict(field=Term(Q(limit)+sum(map(abs, booked[key].values()), Q(0))))
            for kind, limit, key in (('crossing', found.crossing_j, 'dX'), ('sink', found.sink_j, 'dS'))}


def _at(fields, key, cell):
    return _q(fields[key][cell]) if cell in fields[key] else Q(0)


def _held(fields, cell):
    """J: what the walls gave this cell since birth and it still has, less all that it paid to the sink."""
    return _at(fields, 'Rpre', cell)-_at(fields, 'DP', cell)


def cell_terms(layer, flows, fields, collar_index, *, some=None):
    """`contact_score.cells` takes this as ``terms``: how wrong the heat of each collar cell can be now, J.

    ``fields`` is what `contact_build.build` made of the interval. A cell's heat is not added up from its faces: the
    layer moved by the rock, with all ways it can be wrong, is held against the share and the walls' heat it has.
    """
    some = some or first(layer, flows)
    interior = flows[-1][0]
    dx, dy, dz = interior.step
    d, wide = some.spread, math.sqrt(4*some.spread)
    noise = wide/math.sqrt(math.pi)
    beside = some.fast+noise                        # m: from this far it may have come, by axis
    # The sum over y of what R leaves out, m of J, with its slope at most tilt t+gap sqrt(t/pi D) along x and z.
    jump = some.gap/math.sqrt(math.pi*d)
    left_out = ((some.fast[0]+some.fast[2])*(some.tilt/2+jump*2/3)+some.shear*(some.most/2+noise*2/3)
                + noise*(.4*some.tilt**2+2/3*jump**2))
    lost = d*(some.tilt/2+jump*2/3)                 # m2: through each m of the base and of the walls below it
    wrong = some.contrast*(left_out*(dx+2*beside[0])*(dz+2*beside[2])+some.top/2*_area(2*dx, 2*dz, some.drift, d)
                           + lost*(dz+4*beside.sum()))
    wrong += some.stock*some.entering
    wrong += some.power*2*dx*dy*dz*sum((some.fast/2+noise*2/3)/np.array(interior.step))
    wrong *= math.exp(some.stretch)
    # Where the layer went, m along y, by X half, Z half, x and z. Conduction moves it by the slope of that at most.
    gauss = (1+_POINTS)/2
    shape = np.stack(((1-gauss)**2, 2*gauss*(1-gauss), gauss**2))
    way = np.einsum('xzij,ip,jq->xzpq', sum(_speeds(flow[0])[:, 0, :, 1, :, 2, :] for flow in flows), shape, shape)
    wrong += some.contrast*dx*dz*(2/3*some.tilt*math.sqrt(math.pi*d)+some.gap)*math.erfc(-some.most/wide)/2
    found, jump_k = {}, _q(layer['T_R'])-_q(layer['T_L'])
    for cell, index in collar_index.items():
        right = index//4                            # the layer's heat beyond y = 0, m of J: what this side has lost
        a = way[index % 2, index//2 % 2]*(-1 if right else 1)
        lost_m = (wide/2/math.sqrt(math.pi)*np.exp(-(a/wide)**2)-a/2*erfc(a/wide))@(_WEIGHTS/2)@(_WEIGHTS/2)
        size = _q(fields['capacity_j_k'][cell])
        layer_j = (-1 if right else 1)*HEAT_CAPACITY*jump_k*Q(lost_m*dx*dz)
        booked = size*(_q(fields['birth_temperature_k'][cell])-_q(layer['T_R' if right else 'T_L']))+_at(fields, 'Hfinal', cell)
        off = abs(booked+_held(fields, cell)-layer_j)+Q(float(HEAT_CAPACITY)*(_ROUND*wrong+1e-9*some.contrast*noise*dx*dz))
        # `off` starts from the share as booked, so how it was shared out adds nothing.
        found[None, 'cell', cell] = dict(_PAID, field=Term(off, off), shares=Term(Q(0), Q(0)))
    return found


def _share(box, low, high, near, spread):
    """The size of a box beside the collar, each part by the share erfc((n-near)/sqrt(4D)) of what can reach n, the way in
    its longest direction. Along x and z, or all three. Never too small."""
    away = near+math.sqrt(4*spread)*_FAR_OFF
    held = np.prod([np.maximum(np.minimum(box[1, a], high[a]+away)-np.maximum(box[0, a], low[a]-away), 0) for a in range(box.shape[1])], 0)
    return held[0]+_COMES[:-1]@np.diff(held)+_COMES[-1]*np.prod(box[1]-box[0])


def plate_terms(layer, flows, fields, faces, collar_index, *, some=None, boxes=None):
    """`contact_score.cells` takes this as ``terms``: how wrong the collar can leave the heat of each plate cell now, J.

    Not what crosses the cell's faces counts but what stays in it: e, and all that the walls' heat left there since birth.
    Include the curved shell beyond the flat corners and charge displaced volume at the peak temperature error.
    """
    some = some or first(layer, flows)
    interior = flows[-1][0]
    low, high = (np.array(interior.middle)+sign*np.array(interior.step) for sign in (-1, 1))
    corners = {}
    for ring, cells in faces.values():
        for cell, _ in cells:
            if cell not in collar_index and cell in fields['capacity_j_k']:
                corners.setdefault(cell, []).extend(ring)
    found = {}
    ceiling = some.warm*_dense(some, 0.)[0]+2*some.rest+some.entered
    for cell, ring in corners.items():
        box = np.array([np.min(ring, 0), np.max(ring, 0)], float)
        moved = 0.
        if boxes and cell in boxes:
            lo, hi, moved = boxes[cell]
            box[0] = np.minimum(box[0], lo)
            box[1] = np.maximum(box[1], hi)
            boxes[cell] = box[0], box[1], moved  # reuse the union for reservoir reach
        # The contact is within ``lag`` of y = 0. The density falls away from it, so this is the most there can be along y.
        start, long = max(box[0, 1], -box[1, 1], 0.)-some.lag, box[1, 1]-box[0, 1]
        along = np.diff(_dense(some, [start, start+long])[1])[0] if start > 0 else 2*_dense(some, long/2)[1]
        kelvin = (some.warm*along*_share(box[:, ::2], low[::2], high[::2], some.drift, some.spread)             # K m3
                  + 2*some.rest*_share(box, low, high, some.reach, some.spread)
                  + some.entered*_share(box, low, [low[0]+some.sideways, *high[1:]], some.reach, some.spread)
                  + 6*math.erfc(_WIDTHS)*ceiling*np.prod(box[1]-box[0])+ceiling*moved)
        off = abs(_held(fields, cell))+Q(float(HEAT_CAPACITY)*_ROUND*kelvin)
        found[None, 'cell', cell] = dict(_PAID, field=Term(off, off))
    return found
