"""Heat left out at cells, sinks and crossings round a trench's opening (#138).

Let A be the temperature of the whole shell with all its contacts, if there were no blocks and no collar: every plate turns and starts
at its own temperature. `contact_shares` compares a plate's cell with A, and `contact_reach` the collar with what the trench alone
adds to it. What is left, e, starts at 0 and has sources only on the five walls of the blocks below the opening and in the collar.
It is bounded at every place, so also in a cell of any shape. ``M`` is the range of all rock, and T the intervals since birth.

**Near the opening** A is the trench's own layer and u, which other contacts and the shells make. A path must cover the way to them, so
|u| <= ``most``, by the chance of a random path's range. Its slope is at most 8 ``most``/r: start two paths h apart, with
noise that mirrors, and stop when they meet or one gets r away. With their distance s, 4s/r-2s^2/r^2 and both squared ways over r^2 add
up to something that falls on average, as r <= D/(2 speed), and is at least 1 where one got away. So that has a chance of 4h/r at
most, and there the two values differ by 2 ``most``. Where only one plate is near, 3/r along any axis: u less its mirror
image is under most (3ry-2y^2+x^2+z^2)/r^2.

**A wall** gives e what A would conduct through it, and what comes in through it with another temperature than A's, ``M`` at most.
With l tanh(s/l) in Ito's formula a path is at the wall for no longer than ``reach``/D counts, as in `contact_reach`. Every plate has
its own side of the trench, so rock leaves the blocks only by the strip of the lower wall that the trench has swept, or
where a plate turns away from a wall. A path that has touched a shell or the wall opposite may come back: a chance of ``again``,
so 1/(1-again) in all. Walls that meet this one only push along it.

**The collar** is held against the trench's own layer, so there u itself counts too. It moves by less than twice the greatest speed
against the plates, which counts for u's slope. u would also conduct through its base, and rock that comes in there doesn't bring
u with it. That changes e by no more than the most of u.

**Further off** each of these counts by the chance that a path gets there: straight on, or once more from a shell. Paths only
get further from a convex box by touching its own sides. The shells' curvature adds 2D/r to the speed.
"""
from fractions import Fraction as Q
from itertools import product
import sys

import numpy as np

from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY
from .contact_reach import _BASE, _ROUND, aside
from .contact_score import Term
from .finish_arithmetic import Arithmetic

_LEAST = Q(sys.float_info.min)


class _Up:
    """Exact numbers around the few functions that aren't: roots, tangents and chances, each rounded to its safe side."""

    def __init__(self, spread, slack):
        self.bits, self.slack = Arithmetic(64), slack
        self.wide = self.root(4*spread)

    def rounded(self, value, down=False, function=None):
        with self.bits.down if down else self.bits.up:
            value = self.bits.backend.mpfr(value)
            return Q(*map(int, (function(value) if function else value).as_integer_ratio()))

    def root(self, value, down=False):
        return self.rounded(value, down, self.bits.backend.sqrt)

    def tan(self, value, down=False):
        return self.rounded(value, down, self.bits.backend.tan)

    def chance(self, way):
        """No less than erfc(way/wide), and never 0."""
        way = max(way-self.slack, 0)/self.wide
        return _LEAST if way > 27 else self.rounded(self.rounded(way, True), function=self.bits.backend.erfc)


def _voxel(graph, row, outer, up):
    """The cell's fixed grid box as (low, high), no larger than the globe. The cell never leaves it."""
    lines, origin, basis = (graph[key] for key in ('grid_lines', 'grid_origin_m', 'grid_basis'))
    ends = [[_q(own[int(at)+end]) for end in (0, 1)] for own, at in zip(lines, row['voxel_index'], strict=True)]
    box = []
    for start, axis in zip(origin, basis, strict=True):
        parts = [sorted(_q(v)*end for end in pair) for v, pair in zip(axis, ends, strict=True)]
        box.append([_q(start)+sum(part[end] for part in parts) for end in (0, 1)])
    near = [max(low, -high, 0)**2 for low, high in box]
    most = [up.root(max(outer**2-sum(near)+own, 0)) for own in near]
    return [(max(low, -far), min(high, far)) for (low, high), far in zip(box, most, strict=True)]


def _apart(box, other):
    return sum(max(low-top, bottom-high, 0)**2 for (low, high), (bottom, top) in zip(box, other, strict=True))


def _clear(contacts, name, under, far, dy, up):
    """No more than the way from the box to every other contact at birth: a half plane from the axis. None if one meets it.

    `contact_build.shares_certification` says why 1e-12 holds the rounding of a contact's direction.
    """
    ways = [under]                              # to the axis
    for other, row in contacts.items():
        if other == name:
            continue
        x, y = map(_q, row['birth_ray'][:2])
        if not (x or y) or x > 0 and under*abs(y) <= dy*x:
            return None
        long = up.root(x*x+y*y)
        ways += [abs(a*y-b*x)/long for a, b in product((under, far), (-dy, dy)) if a*x+b*y > 0]
    return min(ways)-(far+dy)*Q(1, 10**12)


def _setup(contacts, name, trial, flows, some, graph, scored, *, cells_only):
    """Common geometry and pointwise sources. Use the exact turns, since differencing saved ends can lose a small turn."""
    row, count = contacts[name], len(flows)
    layer, cells = row['layer'], {one['cell_id']: one for one in graph['cells']}
    rates = [[list(map(_q, one['plate_angular_velocity_rad_s'][plate])) for plate in row['plates']]
             for one in graph['trajectory']['segments'][-count:]]
    if (layer['kind'] != 'trench' or len(rates) < count or any(x or y for pair in rates for x, y, _ in pair)
            or any('end_volume_bounds_m3' not in cells.get(cell, ()) for cell in scored)):
        return {}, {}
    turns = [[z*DURATION for _, _, z in pair] for pair in rates]        # rad in each interval, of the left plate and the right one
    (inner, outer), (under, far, _) = map(_q, layer['ring']), map(_q, layer['opening'])
    (dx, dy, dz), (coldest, hottest) = map(Q, trial.interior.step), trial.limits.rock
    base, spread, contrast = Q(trial.interior.middle[0])-dx, DIFFUSED*count, hottest-coldest
    up = _Up(spread, 64*Q(sys.float_info.epsilon)*far)

    plates = outer*max(abs(turn) for pair in turns for turn in pair)
    lag, speed = 2*count*plates, max(plates, Q(some.collar)*Q(_ROUND))
    drift = 2*spread/inner
    moved = speed*count+drift
    near = min(outer-up.root(far**2+dy**2+dz**2), under-inner)          # from the blocks and the collar to the shells
    other = _clear(contacts, name, under, far, dy, up)
    r = min(up.root(4*DIFFUSED, True), DIFFUSED/(4*plates))
    ball = up.root(3)*r
    if other is None or min(other-ball-lag, near-ball-drift, dy-ball-lag) <= up.slack:
        return {}, {}
    angles = [sum(right for _, right in turns[:n]) for n in range(count+1)]
    # The least y of the trench on the lower wall. As ``lag`` is under dy, it never gets halfway to a side wall. The left plate leaves
    # up to the trench and the right one from there on, but the left one never as fast there as the right one does at dy.
    low = under*up.tan(min(angles), True)

    round_, *back = (2*up.chance(min(near, way)/2-moved) for way in (near, base-under, 2*dy, 2*dz))
    if max(back) >= 1:
        return {}, {}
    along, across, up_ = (1/(1-again) for again in back)
    most = 2*contrast*(up.chance(other-ball-lag)+up.chance(near-ball-drift))
    bend = 8*most/r
    reach = Q(_BASE)*Q(_ROUND)*up.root(spread)+speed*count
    lean = Q(_ROUND*(some.turn*some.steep+(aside(some.contrast, some.top, some.spread)+2*some.steep*some.top)/float(under)))
    beside = 6*contrast*up.chance(dy-ball-lag)/r
    below = max(max(0, left*-dy, right*low, right*dy) for left, right in turns)
    x, y, z = (under, base), (-dy, dy), (-dz, dz)
    walls = [([(under, under), y, z], lean, below, along),
             ([x, (-dy, -dy), z], beside, max(max(0, -left*base) for left, _ in turns), across),
             ([x, (dy, dy), z], beside, max(max(0, right*base) for _, right in turns), across),
             ([x, y, (-dz, -dz)], 0, 0, up_), ([x, y, (dz, dz)], 0, 0, up_)]
    sources = [(box, ((slope+bend)*reach+min(contrast, enters/DIFFUSED*contrast*reach))*more)
               for box, slope, enters, more in walls]
    sources.append(([(base, far), y, z], 2*most+count*2*speed*bend+bend*reach*along))

    corners = {}
    for ring, owners in trial.rock.faces.values():
        for cell, _ in owners:
            if cell in trial.collar:
                corners.setdefault(cell, []).extend(ring)
    found = {}
    for cell in scored:
        if cell in corners:
            own = [(Q(float(min(at))), Q(float(max(at)))) for at in zip(*corners[cell], strict=True)]
        else:
            own = _voxel(graph, cells[cell], outer, up) if 'voxel_index' in cells[cell] else None
        kelvin = sum(size*min(1, up.chance(up.root(_apart(own, box), True)-moved)+round_ if own else 1)
                     for box, size in sources)
        heat = HEAT_CAPACITY*_q(cells[cell]['end_volume_bounds_m3'][1])*kelvin
        heat = up.rounded(max(heat, _LEAST)) if heat else Q(0)
        found[None, 'cell', cell] = {'left out': Term(heat, heat)}
    if cells_only:
        return found, {}
    ceiling = sum(size for _, size in sources)
    travel, entering, seams, strain = zip(*(_stage(up, flow, pair) for flow, pair in zip(flows, turns, strict=True)), strict=True)
    area = 4*dy*dz
    deep = base-under
    sides = (area, 2*dz*deep, 2*dz*deep, 2*dy*deep, 2*dy*deep)
    cuts = sum((DIFFUSED*(slope+bend)+enters*contrast)*side
               for (_, slope, enters, _), side in zip(walls, sides, strict=True))
    lost = _budget(up, len(turns), cuts, area, 2*dx*area, most, bend, speed, ceiling, sum(entering), sum(seams), sum(strain))
    return found, _contacts(contacts, name, up, inner, outer, under, base, far, dy, dz, turns, travel, contrast,
                            other, ball, lag, near, drift, r, lost, ceiling)


def cell_terms(contacts, name, trial, flows, some, graph, scored):
    """Cell-only callers need no velocity grids."""
    return _setup(contacts, name, trial, flows, some, graph, scored, cells_only=True)[0]


def _budget(up, count, cuts, area, volume, most, bend, speed, ceiling, entering, seams, strain):
    """Total absolute error in K m³, including any removed by the trench, up to any time since birth.

    The weak balance charges cut inflows and conduction, basal entry and conduction, motion against the residual slope,
    and normal velocity jumps times the uncapped pointwise bound. Smooth strain amplifies their sum. Collar heating and
    stock contrast belong to the separate field term.
    """
    source = count*(cuts + DIFFUSED*bend*area + 2*speed*bend*volume) + most*entering + ceiling*seams
    return up.rounded(source*up.rounded(strain, function=up.bits.backend.exp))


def terms(contacts, name, trial, flows, some, graph, scored):
    """For certified shares only. Return cell causes and individual contact terms for the same prefix."""
    return _setup(contacts, name, trial, flows, some, graph, scored, cells_only=False)


def _stage(up, flow, pair):
    """Collar speed, basal inflow, wall jumps times area and strain for one interval.

    Use exact singleton intervals throughout the Q2 transform and differences. Only the
    Euclidean norm needs an outward root. Use the exact plate turns supplied in pair.
    """
    interior = flow[0]
    dx, dy, dz = step = tuple(map(Q, interior.step))
    # Same tensor transform as contact_reach._speeds, before any binary64 products.
    speed = np.frompyfunc(Q, 1, 1)(interior.nodes)*DURATION
    for axis in (-3, -2, -1):
        v = np.moveaxis(speed, axis, 0)
        v[1] = 2*v[1]-(v[0]+v[2])/2
    vx, vy, vz = np.moveaxis(speed, 3, 0)
    collar = up.root(sum(abs(v).max()**2 for v in (vx, vy, vz)))
    entered = dy*dz*sum(max(c, 0) for c in vx[0, :, :, 0].flat)/9

    # Wall controls have order (first half, second half, first node, second node).
    offset = np.array([[-2, -1, 0], [0, 1, 2]], dtype=object)[:, None, :, None]
    x, y = Q(interior.middle[0])+offset*(dx/2), offset*(dy/2)
    jumps = 4*dy*dz*max(abs(vx[1, :, :, 2]+y*turn).max() for turn in pair)
    for side, turn in enumerate(pair):
        jumps += 4*dx*dz*abs(vy[:, side, :, :, 2*side]-x*turn).max()
        jumps += 4*dx*dy*abs(vz[:, :, side, :, :, 2*side]).max()
    strain = sum(2*abs(np.diff((vx, vy, vz)[n], axis=n-3)).max()/length
                 for n, length in enumerate(step))
    return collar, entered, jumps, strain



def _contacts(contacts, name, up, inner, outer, under, base, far, dy, dz, turns, travel, contrast,
              other, ball, lag, near, drift, r, lost, ceiling):
    """Bound what nobody booked across a contact or into the trench. All lengths are in m.

    At each time the absolute heat left over plus what has gone into sinks and cuts is at most lost (K m3).
    The signed weight of either crossing is at most 1/2, so the two end masses, sources and losses cost at
    most 2 lost. The rest is transport along the weight and conduction at the shells and walls. On the
    trench remove the opening with the six-edged sheet of contact_build._opening_crossing. Here each
    elementary function rounds out, the sheet turns with the right plate, and only the rock sees the relative turn.
    """
    count = len(turns)
    G = up.bits.backend
    with up.bits.down:
        pi = Q(*map(int, G.const_pi().as_integer_ratio()))

    def heat(value):
        return up.rounded(value)*HEAT_CAPACITY

    found = {}
    deep = base-under
    moved = sum(travel)
    for key, row in contacts.items():
        if key == name or row['layer'].get('opening'):
            continue
        if row['layer']['kind'] == 'ridge':
            # Both Y walls and both X walls. The angular weight has no slope through either Z wall.
            area = 4*dz*deep+8*dy*dz
            spun = sum(max(abs(left), abs(right)) for left, right in turns)
            value = heat(2*lost+((spun+moved/under)*lost+DIFFUSED*count*ceiling*area/under)/(2*pi))
            found[key, 'crossing', None] = Term(value, value)
        else:
            value = heat(lost)
            found[key, 'sink', None] = Term(value, value)

    angle = tilt = Q(0)
    relative, frame = [], []
    for left, right in turns:
        angle += right
        tilt = max(tilt, abs(angle))
        frame.append(abs(right))
        relative.append(max(abs(right), abs(left-right)))
    tilt = up.rounded(tilt)
    if tilt >= pi/2 or not under < base < far or lag >= dy:
        return found
    tan = up.tan(tilt)
    sec = up.root(1+tan*tan)
    # The physical X cut excludes [under*sec, far*sec] in the plane. The booked cut excludes [under, far].
    # lag < dy puts the turned strip between the Y walls, even if some sheet denominator fails.
    clear = other-under*(sec-1)-ball-lag
    if clear <= up.slack:
        return found
    strip = 2*dz*(under+far)*(sec-1)
    turned = sum(relative)
    sunk = heat(lost+strip*contrast*far*sec*turned)
    found[name, 'sink', None] = Term(sunk, sunk)

    slant, shift = deep/2, far*tan
    low, high = under+slant, up.root((far*sec)**2+dz**2)
    if not (0 < slant < dz and shift < dy and high < outer and low > inner):
        return found
    # Exact rational differences below use these same outward endpoints, including at a close clearance.
    height, wide = far-base, dy+shift
    area = (2*dz*height+slant*(2*dz-slant))*sec
    rim = 4*dz-2*slant+2*height*sec+2*slant*up.root(sec*sec+1)
    shells = 2*area*(outer/(outer**2-high**2)+inner**2/(low*(low**2-inner**2)))
    side_y, side_z = 2*dz*deep, 2*dy*deep
    sine = up.rounded(tilt, function=G.sin)
    walls = (2*dz*(1/pi+sine)*sec*up.rounded((far-under)/slant, function=G.log)
             + side_y*area/(pi*(dy-shift)**3)
             + dz/pi*sum(up.rounded((wide/gap)**2, function=G.log1p) for gap in (slant, height))
             + (sec+tan)*up.root(wide**2+4*dz**2)
             + ((sec+tan)/2+sec)*up.root(deep**2+wide**2)
             + side_z/pi*(1/(2*dz-slant)+1/(2*dz))
             + (side_y+4*dy*dz)/(pi*under))

    edge = Q(0)
    if lost and ceiling:
        # Any positive trial radius works. Fix the same representable value in both terms and both windows.
        trial = up.root(6*lost/(2*pi*ceiling*rim))
        rho = Q(float(min(max(trial, _LEAST), Q(sys.float_info.max))))
        edge = ceiling*(rim*rho+6*rho*rho)+6*lost/(2*pi*rho)
    # A is the trench layer plus the smooth remainder on both bands. At the qualified speeds and ages
    # the multiplier in contact_reach.steepest is below 2, also when a faster first interval preceded this one.
    gradient = 16*contrast*(up.chance(clear)+up.chance(near-ball-drift))/r
    conduction = DIFFUSED*(ceiling*(shells+walls)+gradient*strip)

    def crossing(span, distance, rotation, sheet):
        along = (2+(rotation+distance/low)/(2*pi))*lost
        past = (distance+outer*rotation+far*sec**2*tan*sheet)*edge
        bands = 2*strip*contrast*(up.root(DIFFUSED*span/pi)+far*sec*rotation)
        return heat(along+past+span*conduction+bands)

    now = crossing(1, travel[-1], relative[-1], frame[-1])
    total = now if count == 1 else crossing(count, moved, turned, sum(frame))
    found[name, 'crossing', None] = Term(now, total)
    return found
