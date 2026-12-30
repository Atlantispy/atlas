"""The most that late heating and traced rock can put a new collar's booked heat out by, for contact_score (#138).

``timing`` gives terms for `contact_score.finish_outputs` and `cells`. ``stream`` gives them for each route: what ``path``,
``field`` and ``contents`` find.

Those three hold for any interval, by one rule. Nothing in their proofs needs the time to be one interval, so n of them
since birth count as one that is n times as long: conduction, ways, turns and slopes are n times as large. Of an error
that grows with a power of the time, `_late` is the last interval's part.
"""
from fractions import Fraction as Q
from itertools import pairwise
import math
from types import SimpleNamespace

import numpy as np

from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_corner import _HULL, _SLOPE, _boxes
from .contact_interior import BirthSheet
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused
from .contact_paths import backtrace_stages
from .contact_reach import _speeds, base_inflow_profile
from .contact_rock import _LAYER
from .contact_score import Term

_D = float(DIFFUSED)
STEPS = BirthSheet.isolated_above.__kwdefaults__['steps']                   # that rock is traced with
_PARTS = 64                                         # of a face, each with its own range of speeds


def timing(name, built, trial, rocks):
    """Transport gives each donor the interval's whole heating before it moves. True rock has had part of it.

    The collar's solve heats evenly along each path, and so do the walls away from the trench. What crosses, sinks or
    goes through a tile or wall is booked from those, so this cannot put it out. A cell gets it with the rock: any
    piece has had between the least and the most heating there is, true or booked. So each m3 that comes or goes is out
    by no more than the range. Neither can the cell's own mean be, but heat through the collar's walls is booked as it
    comes evenly, and in a cell that got some only the rock counts.
    """
    zero = dict(timing=Term(Q(0)))
    terms = {(name, kind, place): zero for kind, places in (
        ('crossing', [None]), ('sink', [None]), ('tile', trial.booked['I']), ('wall', trial.booked['W'])) for place in places}
    power, fields, through = trial.interior.power, built['group_fields'], {}
    spread = (Q(max(power.max(), 0.))-Q(min(power.min(), 0.)))*DURATION         # nothing outside is heated
    for (_, giver, taker), m3 in rocks.items():
        for cell in (giver, taker):
            through[cell] = through.get(cell, Q(0))+m3
    for cell, held in fields['capacity_j_k'].items():
        m3 = through.get(cell, Q(0))
        if cell not in fields['DP']:
            m3 = min(m3, _q(held)/HEAT_CAPACITY)
        terms[None, 'cell', cell] = dict(timing=Term(spread*m3))
    return terms


def _slopes(values, step):
    """Along each axis, last, from values by three places in x, y and z and then by component."""
    return np.stack([np.moveaxis(np.tensordot(_SLOPE*2/size, values, (1, axis)), 0, axis)
                     for axis, size in zip((-4, -3, -2), step, strict=True)], -1)


def _hulls(values):
    return np.einsum('ai,bj,ck,...ijkp->...abcp', _HULL, _HULL, _HULL, values, optimize=True)


def _flow(stages, gap, steps, speeds=None):
    """How far traced and true paths can part, for rock that is out by up to ``gap`` m along each axis everywhere.

    All is for the time since birth as a whole, f being the part of it that has gone. Returns ``rate``: the root of either
    clock is within rate*f of the root of f. ``shift``: labels in y part by up to shift*f*f. Then the greatest change of
    speed, the greatest speed, and the hulls of the speeds, m, and of their slopes, by interval. Last the controls of the second derivatives
    of velocity along y and the per-interval nodal displacements.
    """
    step = stages[-1].step
    per_stage = np.stack([np.moveaxis(stage.nodes, 3, -1) for stage in stages])*float(DURATION)
    moves = per_stage*len(stages)
    steep = _slopes(moves, step)
    hull = _hulls(moves) if speeds is None else np.moveaxis(np.stack(speeds), 4, -1)*len(stages)
    slope = np.stack([_hulls(steep[..., axis]) for axis in range(3)], -1)
    second = _slopes(steep[..., 1, :], step)
    curve = np.stack([_hulls(second[..., axis]) for axis in range(3)], -1)
    # A gap that is even on every face changes at most this much from one face to the next.
    more = 2*gap/step.min()
    g, own = (np.sqrt((v**2).sum(axis)).max()+math.sqrt(3)*more for v, axis in ((slope, (-2, -1)), (slope[..., 1, :], -1)))
    top = np.sqrt((hull**2).sum(-1)).max()+math.sqrt(3)*gap
    # A step's parabola leaves the flow by up to 2 g top r at its part r. Later steps stretch that by exp(g).
    rate = own*(math.expm1(g)/g if g else 1.)
    return rate, own*top*math.exp(2*g)/steps, g, top, hull, slope, curve, per_stage


def _local(face, interior, controls, pad, gap):
    """Bound paths from sixteen parts of a face in every stage and touched octant.

    Pad by the global travel before restricting the speed and its derivatives.
    Keep the stage paired in the interval products v.grad(v), including the
    projection on both factors. A wider box covers diffusion for field().
    """
    from .contact_later_far_walls import _oct_range, q2_box_hull

    step, mid = interior.step, interior.middle
    more = 2*gap/step.min()
    edges = [np.linspace(lo, hi, 2 if a == face.axis else 5) for a, (lo, hi) in enumerate(face.span)]
    top = g = own = curve = normal = vertical = 0.
    for index in np.ndindex(*(len(v)-1 for v in edges)):
        for octant in np.ndindex(2, 2, 2):
            bounds = []
            for a, (v, i) in enumerate(zip(edges, index, strict=True)):
                lo, hi = _oct_range(v[i]-pad, v[i+1]+pad, mid[a], step[a], octant[a])
                if hi <= lo:
                    break
                bounds.append((lo, hi))
            else:
                box = q2_box_hull(controls[(slice(None), *octant)], bounds)
                low, high = box.min((-3, -2, -1)), box.max((-3, -2, -1))
                peak = np.maximum(-low, high)
                top = max(top, np.linalg.norm(peak[:, :3], axis=1).max()+math.sqrt(3)*gap)
                g = max(g, np.linalg.norm(peak[:, 3:12], axis=1).max()+math.sqrt(3)*more)
                own = max(own, np.linalg.norm(peak[:, 6:9], axis=1).max()+math.sqrt(3)*more)
                curve = max(curve, np.linalg.norm(peak[:, 12:], axis=1).max())
                slopes = slice(3, 12)
                products = np.stack([v[:, None, :]*s[:, slopes].reshape(-1, 3, 3)
                                     for v in (low[:, :3]-gap, high[:, :3]+gap)
                                     for s in (low-more, high+more)])
                dot = np.maximum(-products.min(0).sum(-1), products.max(0).sum(-1)).max(0)
                normal, vertical = max(normal, dot[face.axis]), max(vertical, dot[1])
    return SimpleNamespace(g=g, top=top, rate=own*(math.expm1(g)/g if g else 1.),
                           bend=own*top*math.exp(2*g)/STEPS, curve=curve, normal=normal, vertical=vertical)


def _late(count, power):
    """The last interval's integral of f**power, in parts of that over all ``count`` intervals, by interval of time."""
    return count*(1-(1-1/count)**(power+1))


def _half(rock, rate, d):
    """No rock further from y = 0 than this has met any of the other plate."""
    far = rock.sheet.interior.middle[0]+rock.sheet.interior.step[0]
    turned = max(map(abs, (*rock.outside.turn_span, rock.turned(1.))))
    return 12*math.sqrt(d)*(1+rate)+rock.outside.total_moves+rock.prior_travel+abs(rock.top)+abs(far*math.tan(turned))


def _quad_pos_int_1d(left, middle, right):
    """Integral of the positive part of a quadratic on [0, 1]."""
    a, b, c = 2*(left-2*middle+right), 4*middle-3*left-right, left
    root = -(b+math.copysign(math.sqrt(max(b*b-4*a*c, 0.)), b))/2
    cuts = sorted({0., 1., *(p/q for p, q in ((root, a), (c, root)) if q and 0 < p/q < 1)})
    return sum((high-low)*max(0., np.polyval((a, b, c), np.array([low, (low+high)/2, high]))@[1, 4, 1])/6
                 for low, high in pairwise(cuts))


def _taken(out):
    """The mean over a face of the speed out, where it is out, rounded up. ``out`` is that speed at the ends and the middle,
    by two directions. The first may give too much, unless the speed is even along it. The other is added up exactly."""
    return sum(_quad_pos_int_1d(*row) for row in _HULL@(out+1e-12*abs(out).max()))/3


def gap(trial):
    """The most that the projection put on any face of this trial, m an interval. Later intervals need it as ``before``."""
    return max((abs(shift) for _, shift in trial.rock.shifts.values()), default=0.)


def _plates(rock, count):
    """The turns of the left and the right plate, by interval since birth, each as if it had gone on all that time.

    For the third interval and later the left plate must never have gone away from the right one.
    """
    ring, now = float(_q(rock.outside.record['ring'][1])), rock.turned(1.)-rock.turned(0.)
    rights = [*np.diff(rock.outside.turns)[:count-1], now]
    # Only the sum of what the left plate has come nearer by is kept. More than two intervals ago it may have been any part.
    found = {(right+top/ring, right) for right in rights[:-1] for top in {rock.prior_travel, 0. if count > 2 else rock.prior_travel}}
    return count*np.array([*found, (now+rock.top/ring, now)])


def _turn_share(both):
    """Mean share of the true integral and the isolated sheet's eight-point rule."""
    fraction = both.mean()
    if not both[1:-1].any():
        return fraction
    # Chebyshev-Markov-Stieltjes bounds each run by its length plus
    # one weight at either end, even across cuts. Twice max weight < .363.
    runs = int(both[0])+np.count_nonzero(both[1:] & ~both[:-1])
    return (fraction+min(1., fraction+.363*runs))/2


def _issued(trial, before=None):
    """The figures of the issued flow, how far rock comes in by each wall, and all ways through the faces.

    ``before`` is the greatest `gap` of the intervals before this one. A new trench has none.
    """
    rock, interior, stages = trial.rock, trial.rock.sheet.interior, trial.rock.sheet.stages
    count, d, faces, now = len(stages), _D*len(stages), rock.shifts, gap(trial)
    if before is None and count > 1:
        raise Refused('what the projection put on the faces in the intervals before is needed')
    whole = max(now, before or 0.)*count
    # `_add` asks this little beside the face. Three times, since it doesn't grow with the time like the gap does.
    slip = 3*interior.step.max()*2**-39
    speeds = getattr(rock.outside, '_speeds_list', None)
    if count > 1 and speeds is None:
        speeds = tuple(map(_speeds, stages))
    rate, bend, g, top, hull, slope, curve, moves = _flow(stages, whole, STEPS, speeds)
    if count > 1:
        profile, _ = base_inflow_profile(speeds, interior.step[1])
        come_base = count*max(profile)+whole
        shape = (*hull.shape[:-1], 9)
        controls = np.moveaxis(np.concatenate((hull, slope.reshape(shape), curve.reshape(shape)), -1), -1, 4)
    else:
        curve = np.linalg.norm(curve, axis=(-2, -1)).max()
    # How far rock can come in by each wall across x and z since birth, on the true path and on the traced one. A
    # path starts away from a wall that it leaves, but over a step's length the flow at the wall can turn round.
    into = {}
    for a in (0, 2):
        for up in (0, 1):
            wall = [v[(slice(None),)*(a+1)+(up,)].take(2*up, axis=3+a)[..., a, :] for v in (hull[..., None], slope)]
            turns = np.sqrt((np.delete(wall[1], a, -1)**2).sum(-1)).max()*top/STEPS
            come = max(0., ((-1)**up*wall[0]).max())+whole
            if a == up == 0 and count == 1:
                come_base = come
            true = come_base if a == up == 0 else come
            into[a, up] = [math.exp(2*g)*(true+turns), math.exp(2*g)*((count*STEPS+1)*come+turns)]
    ways, half = [], _half(rock, rate, d)
    plates = _plates(rock, count)
    # What a stock's rock warms, see `path`. Beside the collar nothing goes up or down faster than a plate that turns.
    risen = max(into[0, 0][0], math.exp(2*g)*abs(plates).max()*(max(map(abs, interior.middle[1]+interior.step[1]*np.array([-1, 1])))+half+top))
    warm, parts = 2/math.sqrt(math.pi*d)+risen/d, _boxes(0., 1., _PARTS)
    # By part of the base, in y and z over all tiles. The contact gets nothing from rock that came in further away than ``reach``.
    base = np.einsum('pai,qbj,syzij->sypzqab', parts, parts, moves[:, 0, :, :, 0, :, :, 0]).reshape(count, 2*_PARTS, 2*_PARTS, -1)
    reach = [math.ceil(_PARTS*(half+top)/size) for size in interior.step[1:]]
    nearby = max(0., base[:, max(0, _PARTS-reach[0]):_PARTS+reach[0]].max())
    less = max(0., come_base-whole-count*nearby) if count > 1 else come_base-whole-count*nearby
    beside, into[0, 0][0] = (come*(1+(risen-come)*warm) for come in (into[0, 0][0]-math.exp(2*g)*less, into[0, 0][0]))
    near = min(1., half/interior.step[1])
    contact, bends = hull[:, :, 0, :, :, 2, :, 1], [slope[:, :, up, :, :, 2-2*up, :, 1, 1] for up in (0, 1)]

    def ranges(values, other):
        return np.einsum('pai,qbj,ij->pqab', parts, other, values).reshape(_PARTS, -1)

    global_path = SimpleNamespace(rate=rate, bend=bend, g=g, top=top, vertical=rate*top,
                                  normal=g*top, curve=curve if count == 1 else None)
    for name, (_, signs) in rock.through.items():
        face, shift = faces[name]
        up = [int(low >= m) for (low, _), m in zip(face.span, interior.middle, strict=True)]
        at, across = 2*(face.span[face.axis][0] > interior.middle[face.axis]), face.axis != 1
        # The speed out, by x or z and then y, only where the layer is. On the contact itself by x and z.
        outs = moves[(slice(None), *up)].take(at, axis=face.axis+1)[..., face.axis]
        outs = outs.swapaxes(1, 2) if face.axis == 0 else outs
        out = outs[-1]                              # of this interval, and ``outs`` has all of them
        other = _boxes(*((1-near, 1.), (0., near))[up[1]], 1) if across else parts
        # The face flux includes the projection. The traced layer still follows the unshifted rock.
        shifted = out+shift
        pad = 1e-12*(float(abs(out).max())+abs(shift))
        along_s = ranges(shifted, other)
        low, high = along_s.min(1), along_s.max(1)
        del along_s
        both = (low < pad) & (high > -pad)
        turn = ranges(out@_SLOPE.T*2/interior.step[1], other)
        turning = abs(turn[both]).max(initial=0.)*(_turn_share(both) if count > 1 else
                                                 (1. if both[1:-1].any() else both.mean()))
        projected = _HULL@shifted@_HULL.T
        here = contact[:, up[0], up[2]]
        y = abs(here if count > 1 else ranges(out, other)).max()+whole+g*top
        # Where the flow only turns in the part beside an end of the face, no point of `_add` but those of a cut there can lie.
        size = [high-low for low, high in face.span]
        area = math.prod(v for a, v in enumerate(size) if a != face.axis)
        local = wide = global_path
        if count > 1:
            local = _local(face, interior, controls, top+slip, whole)
            wide = _local(face, interior, controls, top+12*math.sqrt(d), whole)
            if across:
                strip = _boxes(*((1-near, 1.), (0., near))[up[1]], _PARTS)@shifted.T
        for sign in signs:                          # each way by itself, or a trickle back gets the main flow's
            taken = _taken(sign*shifted)
            speed = max(0., float(high.max() if sign > 0 else -low.min())+pad)
            mean = speed
            most = max(0., (sign*projected).max())
            if count > 1:
                # Convexity of positive part bounds each y slice by the largest
                # integral of its three Bernstein control polynomials.
                mean = min(speed, max(_quad_pos_int_1d(*(sign*row+pad)) for row in strip.reshape(-1, 3))
                           if across else taken)
                if face.axis == 2 and up[0] == 0:
                    # Cover the full x extent so the tail also contributes.
                    most = min(most, np.maximum(0., ranges(sign*shifted+pad, parts)
                               .reshape(_PARTS, _PARTS, -1).max((0, 2))).mean())
            ways.append(SimpleNamespace(
                key=(name, sign), face=face, size=size, up=up,
                taken=taken*area, speed=speed, mean=mean, most=most, y=y, local=local, wide=wide,
                here=(here.min()-whole-g*top, here.max()+whole+g*top),
                kink=abs(bends[1]-bends[0])[:, up[0], up[2]].max()/2+2*whole/interior.step.min(),
                both=both.any(), turn=turning,
                outs=sign*outs if None in face.owners else None,
                edges={a: into[a, up[a]] for a in (0, 2) if a != face.axis}))
    normal = {(a, up): abs(hull[(slice(None),)*(a+1)+(up,)].take(2*up, axis=3+a)[..., a]).max()+whole for a in (0, 2) for up in (0, 1)}
    # The most that went the other way through each wall since birth, m.
    back = {(a, up, sign): np.maximum(-sign*hull[(slice(None),)*(a+1)+(up,)].take(2*up, axis=3+a)[..., a].reshape(count, -1), 0.).max(1).mean()+whole
            for a in (0, 2) for up in (0, 1) for sign in (1, -1)}
    if count > 1:
        back[0, 0, -1] = sum(profile)+whole
    return SimpleNamespace(back=back, rate=rate, bend=bend, g=g, top=top, drift=(whole+slip)*math.exp(g), into=into, ways=ways, half=half, gap=whole,
                           contact=contact, normal=normal, plates=plates, d=d, count=count, warm=warm, base=base, reach=reach, beside=beside)


def _returned(flow, way, sign):
    """m3 that may leave by this outer wall and came in by it before.

    Of rock that came in, none but the base's differs from its own plate far from the contact. A stock gives one temperature
    to all of its tile. On the way back the speed out differs from that where it leaves by a = g top at most, and by a/2 on
    the mean. Rock that is back has gone out as far as in, so in some interval the speed out where it now leaves was a/2 or
    less. Then it leaves by as much faster as that has grown since. In all it can't be more than what came in.
    """
    face, count, (a, across) = way.face, flow.count, (way.size[a] for a in (*way.edges, 1))
    at, up = face.axis, way.up[face.axis]
    base = at == up == 0
    width = 1. if base else min(1., (flow.half+flow.top)/across)
    boxes = _boxes(*((1-width, 1.), (0., width))[way.up[1]], _PARTS)
    speeds = np.einsum('pai,qbj,sij->spqab', _boxes(0., 1., _PARTS), boxes, way.outs).reshape(count, _PARTS, _PARTS, -1)
    past, now, off, slow = speeds[:-1], speeds[-1], flow.gap/count, way.local.normal/2/count
    came = math.exp(2*way.local.g)*flow.back[at, up, sign]
    grown = ((now-past).max(-1)+2*off).max(0, initial=0.)
    leaves = np.where(now.min(-1)-off <= slow+grown, np.clip(now.max(-1)+off, 0., slow+grown), 0.)
    return min(leaves.mean()*width*across*a, came*(across+2*flow.top)*(a+2*flow.top))


def _sampled(rock, flow, way, contrast, stock):
    """K m3 at the points of `CarriedRock` whose path came in by a wall: as booked, by how far such rock can be off the layer.

    A point stands for all of its weight, however thin the rock that came in is there. Only points as near a wall as `_issued`
    says that a traced path can come in are traced.
    """
    sign, middle, step = way.key[1], rock.sheet.interior.middle, rock.sheet.interior.step
    if way.face.owners[(1-sign)//2] is None:        # what comes in has the trench's heat at all points
        return 0.

    def off(face, way, x, y, z, f):
        near = np.any([abs((x, y, z)[a]-middle[a]-(2*up-1)*step[a]) <= come[1] for (a, up), come in flow.into.items()], 0)
        x, y, z, kelvin = x[near], y[near], z[near], np.zeros(len(near))
        if near.any():
            wall = backtrace_stages(rock.sheet.stages, x, y, z, f, steps=STEPS, cancel=rock.cancel, stop_at_wall=True).wall
            kelvin[near] = np.where(wall == -1, stock, contrast*(wall != 0))
        return kelvin
    return rock._add(way.face, {sign}, (0., 1.), None, off, 8)[(1-sign)//2]


def _warmed(flow, way):
    """m3 that this tile lets out by the base, times how warm rock that never came in by it can be there, for 1 K that a stock is off.

    Only what is near enough to rock that comes in, or did, in any tile. ``slip`` is what the projection may add, everywhere.
    """
    slip = flow.gap/flow.count
    comes = np.pad((flow.base.max(-1) > slip).any(0), [(n, n) for n in flow.reach])
    near = np.lib.stride_tricks.sliding_window_view(comes, [2*n+1 for n in flow.reach]).any((-2, -1))
    tile = tuple(slice(up*_PARTS, (up+1)*_PARTS) for up in way.up[1:])
    out = np.maximum(slip-flow.base[-1].min(-1), 0.)[tile]*way.size[1]*way.size[2]/_PARTS**2
    return flow.warm*(flow.into[0, 0][0]*out[near[tile]].sum()+2*math.exp(2*flow.g)*flow.gap*out.sum())


def path(trial, flow=None, *, before=None, stock_k=None):
    """Route -> what tracing the rock back can put its heat m out by, against exact paths and clocks in the issued flow.

    The heat follows from where the rock was at birth and how long the layer had to spread. This bounds both, from the
    speeds and slopes of the flow. Where one of the two paths may have come through a wall, the rock may have any
    temperature between the plates'. What the walls change, and what the layer's formula leaves out, isn't in here.

    Rock from the base has a stock's temperature. ``stock_k`` is the most, K, that any stock's rock is off any of the plates',
    now or in an interval before. Without it that is the contrast, so then all stocks must be within the plates' range.
    Take the heat as if such rock came in like the layer there. What is left spreads by conduction, but on a line up from
    the base it is no more in all than what came in. That is the true part. What is booked at points is in `_sampled`.
    """
    flow = flow or _issued(trial, before)
    top, drift, known, stocks = flow.top, flow.drift, {}, {}
    d, late, contrast = flow.d, lambda power: _late(flow.count, power), abs(trial.rock.sheet.jump)
    stock_k = contrast if (given := stock_k) is None else float(stock_k)
    if any(way.local.rate >= 1 for way in flow.ways):
        return dict.fromkeys(trial.streams.ports, Term(None))
    for way in flow.ways:
        rate, bend = way.local.rate, way.local.bend
        face, size, speed, edges = way.face, way.size, way.speed, {a: come[0]/2*late(1) for a, come in way.edges.items()}
        stock = 0.
        if way.up[0] == 0 in edges:
            stock, edges[0] = way.most*size[3-face.axis]*(flow.beside if face.axis == 1 else flow.into[0, 0][0])/2*late(1), 0.
        if face.axis == 1:
            wrong = size[0]*size[2]*((.4*late(1.5)*bend+2/3*late(.5)*drift)/(1-rate)/math.sqrt(4*math.pi*d)
                                     + .4*late(1.5)*way.y*rate/(1-rate**2)/math.sqrt(math.pi*d))
            rocks = way.mean*wrong+speed*(edges[0]*size[2]+edges[2]*size[0])
        else:
            (a, edge), = edges.items()
            rocks = way.mean*size[a]*(2*(late(2)*bend/3+late(1)*drift/2)+1.6*late(1.5)*rate*math.sqrt(d/math.pi))/(1-rate)+2*speed*flow.half*edge
            if None in face.owners:
                back = _returned(flow, way, way.key[1])
                if face.axis == way.up[0] == 0:
                    stock = back+_warmed(flow, way)
                else:
                    rocks += back
        known[way.key], stocks[way.key] = contrast*rocks+_sampled(trial.rock, flow, way, contrast, stock_k), stock_k*stock
    terms, edge = {}, stock_k*flow.into[0, 0][0]/2*late(1)
    for key, port in trial.streams.ports.items():
        way = port.native and (port.native['face_id'], port.sign)
        # A route with a certain charge has all of its heat in that.
        traced = way in known and port.donor[0] == 'collar' and not trial.carried.bound.get(key, True)
        # But it is for the plates' range alone. A stock's own rock is left to others.
        beyond = given is not None and port.donor[0] != 'reservoir'
        rocks, stock = known[way] if traced else 0., stocks.get(way, 0.) if traced or beyond else 0.
        # Far from the contact, but heat from the base may be in it, also in a plate's rock. Nothing else is booked there.
        if way and port.native['side'] in ('x0', 'x1'):
            cell = port.native['upper' if port.native['lower'] is None else 'lower']
            stock = 0. if cell % 2 else top/flow.count*edge*trial.rock.sheet.interior.step[2]
        elif not port.native and port.donor[0] == 'plate':
            low, high = (pick(trial.rock.faces[port.patches[0][0]][0], axis=0) for pick in (np.min, np.max))
            # Beside the block that line goes on below the base. A plate only turns, so its speed there is as x.
            stock = float(port.volume_m3)/float(high[0]-low[0])*float(high[0]/low[0])*edge if low[1] == high[1] else 0.
        # The last part is for rounding, for the layer's tail, and for heat from further away than any of this.
        terms[key] = Term(HEAT_CAPACITY*(Q((rocks+stock)*(1+1e-9))+Q(contrast*traced+stock_k*(stock > 0))*port.volume_m3/10**12))
    return terms


def _main(trial, known):
    """Route -> the bound of its face and way, K m3 of the contrast, for the one route that `CarriedRock.book` gives the
    heat. The others there keep their full charge, which holds whatever happens. What isn't known in detail has no term."""
    rock, booked, terms, main = trial.rock, trial.carried, {}, {}
    for key, port in trial.streams.ports.items():
        way = port.native and (port.native['face_id'], port.sign)
        if booked.bound.get(key, True):
            terms[key] = Term(Q(0))
        elif way in known and rock._side(port) == rock.through[way[0]][0].sides[(1-port.sign)//2]:
            main[way] = key
    for way, key in main.items():
        tail = trial.streams.ports[key].volume_m3/10**12                            # of the layer, and rounding
        terms[key] = Term(None if known[way] is None else HEAT_CAPACITY*Q(abs(rock.sheet.jump))*(Q(known[way]*(1+1e-9))+tail))
    return terms, main


def _reach(g, d=_D):
    """How far, in m, a random path gets to a wall: half the mean at the end of the time, and it grows with the root
    of the time. Noise along the wall counts too: speeds with a slope of g turn g exp(g) times its integral to the wall.
    That integral depends on where the path ends in the layer. With the chance of ending there it is the greatest .41
    widths beside the middle, where it comes to .5684, and .6 is charged. Noise to the wall doesn't depend on it."""
    return math.exp(g)*(math.sqrt(d/math.pi)+.6*g*math.exp(g)*math.sqrt(2*d))


def _tile(flow, way):
    """What the layer's formula leaves out on the contact, m3 of the contrast.

    Take a layer that goes along at the speed on the traced path. The truth differs from it by the change of speed on
    random paths times the layer's slope. On that layer's own random paths this is the first order, and it is small: a path is
    as likely on either side of the contact, so beyond a wall only the mean of both plates counts, and slopes only by how
    they jump at the contact. The rest is a second change of speed on a path times the slope of the first. All of that
    is taken by its size.
    """
    g, own, d, late, size = way.wide.g, way.wide.rate*math.exp(way.wide.g), flow.d, lambda power: _late(flow.count, power), way.size
    wide, noise, y = math.sqrt(4*math.pi*d), math.sqrt(2*d), way.y
    # The plates at both ends of the tile along x, against the least and the most speed of its rock.
    left, right = np.moveaxis(flow.plates[..., None]*np.array(way.face.span[0]), 1, 0)
    ends = np.array(way.here)[:, None, None]
    mean, far = (abs(v-ends).max() for v in ((left+right)/2, np.stack([left, right])[:, None]))
    front, half, spin = abs(right).max(), abs(left-right).max()/2, abs(flow.plates).max()
    steep, any_ = own+spin, g+spin                  # a metre, of the speed along y and of all three, wherever a path goes
    jump, grow = 2*flow.top+max(abs(left).max(), front), any_*math.exp(any_)
    # Cubic means at the end of the time: of the way off the traced path, before and after an edge, and of that to an edge.
    free, near = noise*1.8551*(1+2/3*grow), math.exp(any_)*noise*(1.1686+2/3*1.8551*grow)
    off = free+jump*math.exp(any_)
    twice = lambda way, axes: math.pi/2*1.5958*way/noise+math.pi/4*axes     # the slope of the first, added up over both times
    # First order: over the whole tile, and then for each m along an edge.
    metres = late(1)*way.kink/16+.4*late(1.5)*(y*(own/2+way.wide.rate/(1-way.wide.rate))+way.wide.curve*(6*d+3.5*y*y))/wide
    metres += late(2)/3*any_*steep*free*twice(free, 3)/wide
    uniform = metres*size[0]*size[2]
    edge = .4*late(1.5)*math.exp(g)*steep*math.sqrt(d*(6*d+y*y))
    edge += late(2)/3*near*steep*(any_*off*twice(off, 3)+math.pi/4*(jump+any_*off))
    metres = 2*edge*(size[0]+size[2])/wide
    walls = [a for a in way.edges if a == 2 or way.up[0]]                   # the base has the same rock behind it, mirrored
    for a in walls:
        wall = late(1)/2*math.exp(g)*mean/(3*math.pi)+.4*late(1.5)*math.exp(g)*2/math.pi*half*(2*y+front)/wide
        # Past the wall twice, by the speed along y, by that through the wall, and by how the contact outside is turned.
        first = far+steep*off
        second = first+flow.normal[a, way.up[a]]+spin*(y+jump+any_*off)+2*any_*off
        wall += .4*late(1.5)*2/3/math.sqrt(d)*math.sqrt(math.pi)*(far*far*2*_reach(any_, d)+near*(first*second-far*far))/wide
        wall += late(2)/3*near*second*steep*math.pi/4*math.sqrt(3)/wide
        # Past it only the second time.
        wall += late(2)/3*any_*far*free*twice(near, math.sqrt(3))*math.exp(g)/wide
        metres += wall*size[2-a]
    if len(walls) == 2:                             # past one and then the other
        metres += 2*late(2)/3*far*(jump+any_*off)*math.exp(g)*near*twice(near, math.sqrt(3))/wide
    return way.mean*uniform+way.speed*metres


def field(trial, flow=None, *, before=None):
    """Route -> what the layer's formula leaves out along an exact path, against heat that spreads in all directions.

    Heat goes along random paths, and the part of them that began beyond the contact is the temperature. The formula's
    are the same but for how the speed changes on the way from the traced path. On the contact see `_tile`. Across the layer
    a slope of ``own`` moves a label by at most own times the way's integral. Past a wall the paths are in other rock, but no
    more than ``apart`` from the middle speed. What the solve added to m is charged whole, whatever it is worth.
    """
    flow, rock = flow or _issued(trial, before), trial.rock
    d, late = flow.d, lambda power: _late(flow.count, power)
    ring = float(_q(rock.outside.record['ring'][1]))
    spin = abs(flow.plates).max()
    speeds = [0., *(ring*flow.plates).flat, flow.contact.min()-flow.gap, flow.contact.max()+flow.gap]
    low, high = min(speeds), max(speeds)
    known = {}
    for way in flow.ways:
        g = way.wide.g
        own = way.wide.rate*math.exp(g)
        bend = own+spin
        if 2*bend >= 1:
            return dict.fromkeys(trial.streams.ports, Term(None))
        if way.face.axis == 1:
            known[way.key] = _tile(flow, way)
            continue
        apart = ((high-low)/2+bend*(abs(high+low)/2+math.sqrt(2*d)))/(1-2*bend)
        a, = way.edges
        uniform = 1.6*late(1.5)*own*math.exp(g)*math.sqrt(24*d)*way.size[a]
        if None in way.face.owners and (way.face.axis == 2 or way.up[0]):
            uniform += late(1)*apart*way.size[a]
        # A wall at a transverse end sees the peak, even on a slow strip.
        wall = 0.
        if a == 2 or way.up[0]:
            wall = 2*apart*(.8*late(1.5)*_reach(g, d)+late(2)*way.edges[a][0]/3)
        known[way.key] = way.mean*uniform+way.speed*wall
    terms, main = _main(trial, known)
    for (name, sign), key in main.items():
        terms[key] = Term(terms[key].interval_j+HEAT_CAPACITY*Q(abs(rock.through[name][0].walls[(1-sign)//2])))
    return terms


def _later_points(v):
    """What 8 points can miss in the root of an interval's part r, once the layer grows with 1 + r*r or more and no longer
    with r: a part of the contrast on the contact, and of the layer's width across it. The function has no pole nearer than r
    = i, so 4 is a safe ellipse for it: 1.7e-9 of its most there, where the label's part v of the width is at most 2.5 v."""
    return 1e-8*(1+v)*math.exp(6.25*v*v)


def _points(top, moves, d=_D, count=1):
    """What 8 points can miss across a layer that moves evenly along y, in m, of rock at 1 m an interval, if known.

    The speed out is a quadratic, at most 1 over the 12 sqrt(D) or more beside the contact. Along the face and in the root
    of time the heat across the layer is a series in v that is exact to v^6, and the seventh derivative bounds the rest.
    In y it is the 16th derivative, for the pieces of `_LAYER`, by exp(-t^2/2) at the nearer end of each.
    """
    width = 2*math.sqrt(d)
    v, wider = top/width, 1+moves/width
    if v > 8:
        return None
    ends = [(end, max(0., min(end, end*wider-v))) for end in _LAYER[len(_LAYER)//2:]]
    missed = sum(1.5e-14*((high-low)*wider)**17*math.exp(-t*t/2) for (low, t), (high, _) in pairwise(ends))
    return width*(.0045*_late(count, 4)*v**7+missed+math.exp(-ends[-1][1]**2)+(_later_points(v) if count > 1 else 0.))


def contents(trial, flow=None, *, before=None):
    """Main route -> what adding up at points can put its heat out by, and what others through the face may have of it.

    All other routes keep the charge in ``streams.charge_j``, so they have no term here that could take its place.

    The points are out by at most twice what the traced layer differs from one that moves as evenly as the rock at y = 0
    does, and by what `_points` gives for that one. Where rock came in by a wall the difference from that layer is in ``path``.
    """
    flow, outside = flow or _issued(trial, before), trial.rock.outside
    count, d, late = flow.count, flow.d, lambda power: _late(flow.count, power)
    wide = math.sqrt(4*math.pi*d)
    # The pieces of the layer are widened by the way since birth, which is most in proportion when an interval starts.
    known, spread = {}, math.sqrt(d/math.pi)
    points = _points(flow.top, outside.total_moves*math.sqrt(count/max(1, count-1)), d, count)
    for way in flow.ways:
        face, size = way.face, way.size
        rate, top = way.local.rate, way.local.top
        label = way.local.bend+way.local.vertical/2
        if rate >= 1:
            known[way.key] = None
        elif face.axis == 1:
            known[way.key] = None if way.both else way.mean*.8*late(1.5)*(label+way.y*rate)/wide/(1-rate)*size[0]*size[2]
            if not way.both:                        # erf to its third term is of degree 12 along the tile
                v = way.y/(2*math.sqrt(d))
                known[way.key] += way.mean*(.006*late(3.5)*v**7+(_later_points(v) if count > 1 else 0.))*size[0]*size[2]
        elif points is None or size[1] < flow.half:
            known[way.key] = None
        else:
            a, = way.edges
            metres = (late(2)*label/3+rate*(1.6*late(1.5)*spread+late(2)*top/3))/(1-rate)
            known[way.key] = size[a]*(2.1*(way.mean*metres+late(1)*way.turn*(2*math.sqrt(d)+top)**2/16)+way.mean*points)
    terms, main = _main(trial, known)
    terms, ports = {key: terms[key] for key in main.values()}, trial.streams.ports
    for way, key in main.items():
        if terms[key].bound and terms[key].interval_j is not None:
            others = sum(trial.carried.error_j.get(k, trial.streams.charge_j[k]) for k, port in ports.items() if k != key
                         and port.native and (port.native['face_id'], port.sign) == way)
            terms[key] = Term(terms[key].interval_j+others)
    return terms


def stream(trial, *, before=None, stock_k=None):
    """Route -> its terms for `contact_score.finish_outputs`. A route without ``contents`` keeps the full charge that is there.

    A volume is issued to within a width, so it can be more than the flow takes that way at all. Then its heat is no more
    than that rock can have, and nothing else about it matters. This and the full charge hold for rock that is no colder
    and no hotter than the plates were at birth. What a stock's rock is off by more than that is in ``path``, by ``stock_k``.

    After the first interval ``before`` is the greatest `gap` so far. The terms are for the interval by itself, and
    `contact_score.judge` adds them up.
    """
    flow = _issued(trial, before)
    contrast = abs(trial.rock.sheet.jump)
    found = dict(path=path(trial, flow, stock_k=stock_k), field=field(trial, flow), contents=contents(trial, flow))
    # In the tiles at the base any of it may be a stock's.
    taken = {way.key: way.taken*(contrast if way.up[0] or stock_k is None else max(contrast, stock_k)) for way in flow.ways}
    known = {}
    for key, port in trial.streams.ports.items():
        known[key] = {cause: terms[key] for cause, terms in found.items() if key in terms}
        way = port.native and (port.native['face_id'], port.sign)
        if way in taken and key in trial.carried.m:              # a stock may have any temperature
            most = HEAT_CAPACITY*Q(taken[way])+abs(trial.carried.m[key])
            now = [term.interval_j for term in (dict(contents=Term(trial.streams.charge_j[key])) | known[key]).values()]
            if None in now or most < sum(now):
                known[key] = dict(path=Term(Q(0)), field=Term(Q(0)), contents=Term(most))
    return known
