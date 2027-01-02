"""How the collar's walls change the temperature on both sides, corners and all (#138).

Inside the collar the rock carries its own contact along. Outside, the trench moves with the right plate. Each side is
solved as if it were alone, so the two disagree at the walls. This solves u, the change that makes temperature and heat
flow agree there, in all three directions at once: one field for the outer wall 'x+', the two across the axis 'z-' and
'z+', and the collar's base. No heat is conducted through the base or into the block of rock under it, which is left out
of the mesh. Places are in the world's x outwards from the axis, y towards the right plate and z along the axis.

The mesh runs along x, z and s = y-x tan(angle), so that the contact outside stays at s = 0. u is a polynomial in each
element, and jumps by a known amount across the walls: the unknowns are what stands outside, and that jump is added on
the inside's nodes. Three implicit stages (Radau's) make a step. Conduction in the whole mesh as if it were one block
splits into the three directions, which gives a quick guess. The guess is put right until it no longer changes. What it
leaves out is how the rock moves, how the contact leans and that the block under the collar isn't there.

Left out here: the plates outside end 60 km above the collar, at the block's underside and 60 km beyond it along the
axis. No heat passes the base, so u's slope there takes away whatever slope `inner` has.
"""
from functools import lru_cache
import math
from typing import Any, NamedTuple

import numpy as np
from numpy.polynomial import legendre
from threadpoolctl import threadpool_limits

from atlas_tectonics.integration.heat.mimetic_heat import _q
from atlas_tectonics.regional.execution3d import _cancel
from . import contact_outer
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused
from .elements import Axis, FIT, RATE, STAGES

_D = float(DIFFUSED)
_AWAY = np.array([2.5, 10., 40., 120., 400., 1000., 2500., 6000., 14000., 30000., 60000.])  # from a wall or the contact outside
_JOIN = np.array([-10000., -1500., -250., 0., 250., 1500., 10000.])  # around the x midpoint
_BLOCK = 37500.                                     # m of missing rock under the collar
_FIRST = 2.**-8                                     # of an interval: the first step
_SETTLED, _PASSES = 1e-6, 40                        # of the contrast, and the most
WORKSPACE = 1 << 30                                 # bytes, at the degree below only. A higher one is for comparison
DEGREE = 4
STRIP = 70000.                                     # half-width in s, m

_LAG, _MIX = np.linalg.eig(RATE)
_UNSET = object()
_UNMIX = np.linalg.inv(_MIX)


class Solved(NamedTuple):
    patches: dict                                   # key -> heat in J
    profile: dict                                   # for the next interval


def profile_bytes(profile):
    """Exact retained memory in bytes for one Solved.profile dict."""
    if not profile:
        return 0
    total = int(profile['change'].nbytes)
    total += sum(int(arr.nbytes) for arr in profile['need'].values())
    outer = profile.get('outer')
    total += int(outer.nbytes) if isinstance(outer, np.ndarray) else 64
    return total + 1024


def _collar_dims(record, degree=DEGREE):
    base, far, length = (float(_q(v)) for v in record['opening'])
    side = length / 2
    x, s, z = _axes(base, far, side, degree)
    low, high = x.at(base), x.at(far)
    near, nxt = z.at(-side), z.at(side)
    return x, s, z, low, high, near, nxt


def _profile_upper_bytes(x, s, z, low, high, near, nxt):
    nx_in, ns, nz_in = high - low + 1, len(s.x), nxt - near + 1
    return (len(x.x) * ns * len(z.x) + ns * nz_in + 2 * nx_in * ns + 12 * 145) * 8 + 1024


def profile_upper_bytes(record, degree=DEGREE):
    """Deterministic upper bound (bytes) for one Solved.profile dict at ``degree``."""
    return _profile_upper_bytes(*_collar_dims(record, degree))


def collar_scratch_bytes(record, *, max_tile_points=0, degree=DEGREE, has_prior=False,
                         has_carried_rock=False):
    """Deterministic upper bound (bytes) above WORKSPACE for one moving collar solve.

    Covers retained profiles (prior + returned), Interior.rock interior batch,
    BirthSheet / contact_paths.backtrace batches (15 float64 + 1 int8 per
    point plus shifted stencil and _ROCK_BATCH active-row gather), FixedTiles
    step.at polynomial gather, optional CarriedRock watch scratch with what
    rock carries in (has_carried_rock), and Beyond/Streams scratch.
    """
    from .contact_interior import _ROCK_BATCH

    dims = _collar_dims(record, degree)
    x, s, z, low, high, near, nxt = dims
    nx_in, ns, nz_in = high - low + 1, len(s.x), nxt - near + 1
    one_profile = _profile_upper_bytes(*dims)
    profile_b = (2 if has_prior else 1) * one_profile
    n_interior = nx_in * ns * nz_in
    rock_b = 3 * n_interior * 8 + min(n_interior, _ROCK_BATCH) * 1024
    tile_b = 0
    if max_tile_points > 0:
        tile_sheet = max_tile_points * 256 + min(max_tile_points, _ROCK_BATCH) * 2048
        tile_at = 5 * max_tile_points * ((degree + 1) ** 3) * 8
        tile_b = max(tile_sheet, tile_at) + max_tile_points * 128
    carried_b = 0
    if has_carried_rock:
        nx_half = (high - low + 2 * degree - 1) // (2 * degree) + 2
        nz_half = (nxt - near + 2 * degree - 1) // (2 * degree) + 2
        ny_half = s.count
        rock_pts = 16 * max(nx_half * nz_half, nx_half * ny_half, nz_half * ny_half)
        carried_b = rock_pts * 6144 + 5 * rock_pts * ((degree + 1) ** 3) * 8
    return profile_b + max(rock_b, tile_b, carried_b) + 65536


@lru_cache(1)
def _axes(base, far, side, degree):
    if far - base <= 2 * (_AWAY[-1] + _JOIN[-1]) or side <= _AWAY[-1]:
        raise Refused('the collar is too small for this mesh')
    mid = (base + far) / 2
    out = [side+v for v in (*-_AWAY[::-1], 0., *_AWAY)]
    return (Axis([base-_BLOCK, *(base-_AWAY[-3::-1]), base, *(base+_AWAY), *(mid+_JOIN),
                  *(far-_AWAY[::-1]), far, *(far+_AWAY)], degree),
            Axis([-STRIP, *-_AWAY[-2::-1], 0., *_AWAY[:-1], STRIP], degree),
            Axis([*(-v for v in out[::-1]), *out], degree))


def _spans(since):
    """The steps' starts and ends."""
    start = 0.
    while start < 1:
        # Keep the birth grid. Resolve the new transient from the interval boundary.
        end = min(1., start+max(_FIRST, start/2 if since == 0 else start))
        yield start, end
        start = end


class _Case:
    """One interval: the mesh, what the two sides give alone, and how the rock moves. ``run`` maps over the loops' parts."""

    run = map

    def __init__(self, record, since, top_m, course, turned, inner, rock, degree):
        self.record, self.since, self.top, self.course, self.turned, self.inner, self.rock = record, since, float(top_m), course, turned, inner, rock
        self.x, self.s, self.z, self.low, self.high, self.near, self.next = _collar_dims(record, degree)
        self.axes = self.x, self.s, self.z
        self.shape = tuple(len(a.x) for a in self.axes)
        self.depth, self.along = self.x.x[self.low:self.high+1], self.z.x[self.near:self.next+1]
        self.inside = slice(self.low//degree, self.high//degree), slice(self.near//degree, self.next//degree)   # elements
        self.base, self.far = float(self.x.edges[self.inside[0].start]), float(self.x.edges[self.inside[0].stop])
        self.side = float(self.z.edges[self.inside[1].stop])
        self.right = turned(1.)-turned(0.)
        self.left = self.right+self.top/float(_q(record['ring'][1]))
        self.lag = self.x.spectrum[0][:, None, None]+self.s.spectrum[0][:, None]+self.z.spectrum[0]
        # The guess knows no hole. Loads mirrored into it from the nearest side of it keep heat from flowing in.
        i, k = np.meshgrid(np.arange(self.low), np.arange(self.near+1, self.next), indexing='ij')
        beside, under = np.minimum(k-self.near, self.next-k), self.low-i
        across = self.side-np.abs(self.z.x[k]) < self.base-self.x.x[i]
        mirror = np.where(k-self.near < self.next-k, 2*self.near-k, 2*self.next-k)
        close = np.where(across, beside, under) <= 6*degree
        self.hole = i[close], k[close]
        self.mirror = np.where(across, i, 2*self.low-i)[close], np.where(across, mirror, k)[close]

    def outside(self, x, y, f):
        """K by the trench alone."""
        return contact_outer.temperature(self.record, x, y, self.top, self.since+f, self.turned(f), self.course)

    def through(self, y, f):
        """The heat that the trench alone conducts straight out where the outer wall is."""
        return -_D*(self.outside(self.far+100, y, f)-self.outside(self.far-100, y, f))/200

    def asks(self, f):
        """What `data` asks of the inner side: the walls 'x+', 'z-' and 'z+', then the base."""
        tan, s, x, z = math.tan(self.turned(f)), self.s.x, self.depth, self.along
        beside = [(x[:, None], s+x[:, None]*tan, sign*self.side, f, 2) for sign in (-1, 1)]
        return (self.far, (s+self.far*tan)[:, None], z, f, 0), *beside, (self.base, (s+self.base*tan)[:, None], z, f, 0)

    def data(self, f):
        """By wall: T outside less T inside, and how much more heat leaves the inside than enters the outside, on each
        side alone. And the rock's speed inside as the contact outside sees it, m an interval."""
        tan, s, x, z = math.tan(self.turned(f)), self.s.x, self.depth, self.along
        need, load = {}, {}
        y = s+self.far*tan
        found = (self.inner(*ask) for ask in self.asks(f))
        kelvin, slope = next(found)
        need['x+'] = self.outside(self.far, y, f)[:, None]-kelvin
        load['x+'] = -_D*slope[..., 0]-self.through(y, f)[:, None]
        cold = self.outside(x[:, None], s+x[:, None]*tan, f)
        for wall, sign in (('z-', -1), ('z+', 1)):
            kelvin, slope = next(found)
            need[wall], load[wall] = cold-kelvin, -_D*sign*slope[..., 2]
        load['base'] = _D*next(found)[1][..., 0]
        speed = np.moveaxis(self.rock(x[:, None, None], (s+x[:, None]*tan)[..., None], z, f)*float(DURATION), -1, 0).copy()
        speed[1] -= speed[0]*tan+x[:, None, None]*(1+tan**2)*self.right
        return dict(need=need, load=load, speed=speed, tan=tan)

    def lift(self, u, need, i, s, k):
        """Add the jump to values on the inside, at these nodes of the collar."""
        for wall, on in (('x+', i == self.high-self.low), ('z-', (k == 0) & (i < self.high-self.low)),
                         ('z+', (k == self.next-self.near) & (i < self.high-self.low))):
            if on.any():
                i_, s_, k_ = (np.broadcast_to(v, u.shape)[np.broadcast_to(on, u.shape)] for v in (i, s, k))
                u[np.broadcast_to(on, u.shape)] += need[wall][(s_, k_) if wall == 'x+' else (i_, s_)]
        return u


class Step:
    """A piece of the interval, from ``start`` to ``end`` as parts of it. ``cuts`` are the elements' edges: x and z in m,
    and y-x tan(turned) in m between them."""

    def __init__(self, case, start, end, before):
        self.case, self.start, self.end, self.size = case, start, end, end-start
        self.cuts = tuple(axis.edges for axis in case.axes)
        self.data = [before[1], *(case.data(start+c*self.size) for c in STAGES)]
        self.w = np.repeat(before[0][None], 4, 0)

    def _parts(self, part):
        return np.vander([part], 4, increasing=True)[0]@FIT

    def common(self, f):
        """The unknowns at one part of the interval: u outside, and on the walls."""
        return np.tensordot(self._parts((f-self.start)/self.size), self.w, 1)

    def at(self, x, y, z, f):
        """The change in K and its gradient in K/m, x, y and z last, at these places, which may be arrays, at one part
        of the interval. Smooth within the step and between ``cuts``; cut there to add it up.

        The walls 'x+', 'z-' and 'z+' count as outside: add this to the temperature outside there, never to the inner
        one. For the inner side, ask a little further in. The collar's base counts as inside."""
        case, share = self.case, self._parts((f-self.start)/self.size)
        tan = math.tan(case.turned(f))
        x, y, z = np.broadcast_arrays(*(np.asarray(v, float) for v in (x, y, z)))
        shape, (x, y, z) = x.shape, (v.ravel() for v in (x, y, z))
        s, within = y-x*tan, np.abs(z) < case.side
        inside = within & (x >= case.base) & (x < case.far)
        if (within & (x < case.base)).any() or any((v < a.edges[0]).any() or (v > a.edges[-1]).any() for a, v in zip(case.axes, (x, s, z), strict=True)):
            raise Refused('a place outside the rock that is solved')
        (i, a), (j, b), (k, c) = (axis.rows(v, below) for axis, v, below in zip(case.axes, (x, s, z), (False, False, z == -case.side), strict=True))
        i, j, k = (axis.index[n] for axis, n in zip(case.axes, (i, j, k), strict=True))
        i, j, k = i[:, :, None, None], j[:, None, :, None], k[:, None, None, :]
        u = np.tensordot(share, self.w[:, i, j, k], 1)
        if inside.any():
            need = {wall: sum(p*d['need'][wall] for p, d in zip(share, self.data, strict=True)) for wall in ('x+', 'z-', 'z+')}
            u[inside] = case.lift(u[inside], need, i[inside]-case.low, j[inside], k[inside]-case.near)
        found = [np.einsum('pijk,pi,pj,pk->p', u, a[l], b[m], c[n]) for l, m, n in ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1))]
        found[1] -= tan*found[2]
        return found[0].reshape(shape), np.stack(found[1:], -1).reshape(*shape, 3)

    def solve(self, cancel):
        contrast, last = 0., math.inf
        for _ in range(_PASSES):
            _cancel(cancel)
            change = self._guess(self._left())
            self.w[1:] += change
            last, contrast = np.abs(change).max(), np.abs(self.w[1:]).max()
            if last <= _SETTLED*max(contrast, 1.):
                self.data = [dict(need=d['need']) for d in self.data]           # the rest isn't needed again
                return
        raise Refused('the change at the walls did not settle')

    def _left(self):
        """What w leaves of the balance of heat, at every node and stage. One layer of elements along x at a time."""
        case, (x, s, z), left = self.case, self.case.axes, np.zeros((3, *self.case.shape))
        n, sides, rows = len(x.climb), s.index.ravel(), z.index.ravel()
        shape = n, len(sides), len(rows)
        inner, (first, stop) = slice(case.inside[1].start*n, case.inside[1].stop*n), (case.inside[0].start, case.inside[0].stop)
        places, ws, wz = s.own.ravel(), s.weight.ravel(), z.weight.ravel()
        turning = np.where(np.arange(len(places)) < len(places)//2, case.left, case.right)
        along, across = np.repeat(s.scale, n)[:, None], np.repeat(z.scale, n)
        by_x = lambda q, u: (q@u.reshape(n, -1)).reshape(shape)
        by_s = lambda q, u: np.matmul(q, u.reshape(n, s.count, n, -1)).reshape(shape)
        by_z = lambda q, u: (u.reshape(-1, n)@q.T).reshape(shape)

        def layer(e):
            parts = []
            index, own = x.index[e], x.index[e]-case.low
            inside, weight = first <= e < stop, x.weight[e][:, None, None]*ws[:, None]*wz
            if e < first:
                weight[:, :, inner] = 0.
            values = self.w[:, index][:, :, sides][..., rows]
            if inside:
                for u, d in zip(values, self.data, strict=True):
                    for wall, k in (('z-', inner.start), ('z+', inner.stop-1)):
                        u[:n-(e == stop-1), :, k] += d['need'][wall][own[:n-(e == stop-1)]][:, sides]
                    if e == stop-1:
                        u[-1][:, inner] += d['need']['x+'][sides][:, rows[inner]-case.near]
            grown = np.tensordot(RATE, values[1:]-values[0], 1)/self.size
            for i, (u, d) in enumerate(zip(values[1:], self.data[1:], strict=True)):
                tan, deep = d['tan'], x.own[e][:, None]
                dx, ds, dz = by_x(x.slope*x.scale[e], u), by_s(s.slope, u)*along, by_z(z.slope, u)*across
                out = -(places+deep*tan)*turning
                move = out[..., None]*dx+(deep*turning-out*tan-deep*(1+tan**2)*case.right)[..., None]*ds
                if inside:
                    at = np.ix_(own, sides, rows[inner]-case.near)
                    move[:, :, inner] = sum(v[at]*g[:, :, inner] for v, g in zip(d['speed'], (dx, ds, dz), strict=True))
                flow = _D*weight*(dx-tan*ds)
                r = -weight*(move+grown[i])-by_x(x.slope.T*x.scale[e], flow)
                r -= by_s(s.slope.T, (_D*weight*ds-tan*flow)*along)+by_z(z.slope.T, _D*weight*dz*across)
                if inside:
                    edge = x.weight[e][:, None]*ws
                    for wall, k in (('z-', inner.start), ('z+', inner.stop-1)):
                        r[:, :, k] += edge*d['load'][wall][own][:, sides]
                    for wall, k in (('base', 0), ('x+', -1)):
                        if e == (first if k == 0 else stop-1):
                            r[k][:, inner] += ws[:, None]*wz[inner]*d['load'][wall][sides][:, rows[inner]-case.near]
                part = np.zeros((n, shape[1], case.shape[2]))
                for k in range(z.count):
                    part[:, :, z.index[k]] += r[:, :, k*n:(k+1)*n]
                parts.append(part)
            return parts

        for index, parts in zip(x.index, case.run(layer, range(x.count)), strict=True):
            for i, part in enumerate(parts):
                for j in range(s.count):
                    left[i][index[0]:index[-1]+1, s.index[j]] += part[:, j*n:(j+1)*n]
        return left

    def _guess(self, left):
        """What would make this good if all of the mesh were still rock and the contact upright."""
        case, modes = self.case, [axis.spectrum[1] for axis in self.case.axes]
        low, near, stop = case.low, case.near, case.next
        left[:, case.hole[0], :, case.hole[1]] = left[:, case.mirror[0], :, case.mirror[1]]
        left[:, :low, :, [near, stop]] *= 2
        left[:, low, :, near+1:stop] *= 2
        left[:, low, :, [near, stop]] *= 4/3

        def turn(a, *q):
            return np.matmul(q[1], (q[0]@a.reshape(len(a), -1)).reshape(a.shape))@q[2].T
        g = np.tensordot(_UNMIX, np.array(list(case.run(lambda v: turn(v, *(m.T for m in modes)), left))), 1)
        for part, lag in zip(g, _LAG, strict=True):
            part /= lag/self.size+case.lag
        out = np.array(list(case.run(lambda v: turn(v, *modes), np.tensordot(_MIX, g, 1).real)))
        out[:, :low, :, near+1:stop] = 0.
        return out


def _wall_span(ends, shift):
    """Wall cut in s. A trench edge follows y = x tan(angle), hence s = 0."""
    a, b = ends
    return (0. if a is None else float(a)-shift, 0. if b is None else float(b)-shift)


def _section_moment(section, x, z, trace, cancel, *, slope=None, tan=0.):
    """Integrate X u for a sink or (1+tan**2) u_s - tan u_X for contact on s=0, in projected X,Z."""
    from .contact_rock import _nodes
    from .contact_tiles import shell_span

    ring, inner, outer, cosine = section
    if not ring:
        return 0.
    vertices = np.asarray(ring, float)
    levels = set(vertices[:, 1])
    low_z, high_z = min(levels), max(levels)
    levels.update(z.edges[(low_z < z.edges) & (z.edges < high_z)])
    # In (X/cosine, Z) both shell rims are circles. Split at every
    # crossing with a mesh line or polygon edge before sampling in Z.
    radii2 = float(inner), float(outer)
    xs = vertices[:, 0]
    knots2 = (x.edges[(xs.min() < x.edges) & (x.edges < xs.max())]/cosine)**2
    for radius2 in radii2:
        roots = np.sqrt(radius2-knots2[knots2 < radius2])
        levels.update(v for v in np.r_[-roots, roots] if low_z < v < high_z)
    edges = []
    for (a, b), (c, d) in zip(vertices, np.roll(vertices, -1, axis=0), strict=True):
        if b == d:
            continue
        edges.append((a, b, c, d))
        # Between these crossings each X integral ends in the same element.
        knots = x.edges[(min(a, c) < x.edges) & (x.edges < max(a, c))]
        if knots.size:
            levels.update(np.clip(b+(knots-a)/(c-a)*(d-b), min(b, d), max(b, d)))

        # Same segment quadratic as circular_moments._disk_moments_scalar.
        u, dx, dz = a/cosine, (c-a)/cosine, d-b
        square, dot = dx*dx+dz*dz, u*dx+b*dz
        for radius2 in radii2:
            offset = math.fsum((u*u, b*b, -radius2))
            disc = dot*dot-square*offset
            if disc > 0:
                q = -dot-math.copysign(math.sqrt(disc), dot)
                for t in (q/square, offset/q):
                    if 0 < t < 1:
                        levels.add(min(max(b, d), max(min(b, d), b+t*dz)))

    # Degree at most 2p+2 in Z for straight cuts. Integrating to a
    # curved rim with the same rule gives an estimate only.
    order = len(z.climb)+1
    cuts = np.array(sorted(levels))
    at, by_z = (v.reshape(-1, order) for v in _nodes(cuts, order))
    total = 0.
    for low, high, places, weights in zip(cuts[:-1], cuts[1:], at, by_z, strict=True):
        _cancel(cancel)
        left, right = np.sort([a+(places-b)/(d-b)*(c-a) for a, b, c, d in edges
                               if min(b, d) <= low and high <= max(b, d)], axis=0)
        inside, outside = shell_span(section, places)
        left, right = np.maximum(left, inside), np.minimum(right, outside)
        active = left < right
        if not active.any():
            continue
        left, right = left[active], right[active]
        places, weights = places[active], weights[active]
        first = x.edges.searchsorted(left.min(), side='right')-1
        last = x.edges.searchsorted(right.max())
        spans = np.clip(x.edges[first:last+1], left[:, None], right[:, None])
        deep, by_x = _nodes(spans, len(x.climb))
        by_node = z.dense(places)
        values = by_node@(trace if slope is None else slope).T
        element, (basis, _) = x.rows(deep.ravel())
        nodes = x.index[element].reshape(*deep.shape, len(x.climb))
        samples = values[np.arange(len(places))[:, None, None], nodes]
        if slope is None:
            total += np.einsum('z,zx,zx,zxi,zxi->', weights, by_x, deep, basis.reshape(nodes.shape), samples)
        else:
            total += (1+tan**2)*np.einsum('z,zx,zxi,zxi->', weights, by_x, basis.reshape(nodes.shape), samples)
            if tan:
                # The trace is continuous across X elements, so only the two ends remain.
                total -= tan*np.einsum('z,zi,zi->', weights, x.dense(right)-x.dense(left), by_node@trace.T)
    return total


def _pass(window, patches, step, found, cancel=None):
    """Add what passes these patches in this step, K m3. All have this window."""
    case, (x, s, z) = step.case, step.case.axes
    start, end = max(window[0], step.start), min(window[1], step.end)
    if end <= start:
        return
    # In the root of the time, which is how the first step starts.
    q, w = legendre.leggauss(6)
    low, high = math.sqrt(start), math.sqrt(end)
    zero = s.at(0.)
    stencil = None
    for root, weight in zip((low+high)/2+(high-low)/2*q, w*(high-low)/2, strict=True):
        f, w3 = root*root, step.common(root*root)
        tan, weight = math.tan(case.turned(f)), 2*root*weight
        section_slope = None
        for patch in patches:
            if patch['kind'] == 'wall':
                ends = patch['y_m']
                if patch['wall'] == 'x+':
                    shift = case.far*tan
                    bounds = _wall_span(ends, shift)
                    at, share = s.points(*bounds)
                    face = z.points(*patch['span_m'])
                    u, dx = (np.tensordot(x.dense(case.far, k)[0], w3, 1)@(face[1]@z.dense(face[0])) for k in (0, 1))
                    found[patch['key']] += weight*(face[1].sum()*(share@case.through(at+shift, f))-_D*(share@s.dense(at)@dx)
                                                              + _D*tan*np.subtract(*(s.dense(bounds[::-1])@u)))
                    continue
                sign = 1 if patch['wall'] == 'z+' else -1
                # The slope just outside: the elements on that side of the wall.
                k = case.inside[1].stop if sign > 0 else case.inside[1].start-1
                dz = w3[:, :, z.index[k]]@(z.slope[0 if sign > 0 else -1]*z.scale[k])
                for place, share in zip(*x.points(*patch['span_m']), strict=True):
                    at, on = s.points(*_wall_span(ends, place*tan))
                    found[patch['key']] -= weight*share*_D*sign*(x.dense(place)[0]@dz@(on@s.dense(at)))
                continue
            if 'section' in patch:
                section = patch['section'](f)
                trace = w3[:, zero, :]
                if patch['kind'] == 'sink':
                    moment = _section_moment(section, x, z, trace, cancel)
                    found[patch['key']] += weight*(case.left-case.right)*(1+tan**2)*moment
                else:
                    if section_slope is None:
                        if stencil is None:
                            k, (_, ds) = s.rows(np.array([0.]))
                            stencil = s.index[k[0]], ds[0]
                        nodes, derivative = stencil
                        section_slope = np.einsum('xsz,s->xz', w3[:, nodes, :], derivative)
                    moment = _section_moment(section, x, z, trace, cancel, slope=section_slope, tan=tan)
                    found[patch['key']] -= weight*_D*moment
                continue
            (deep, by_x), (at, by_z) = x.points(*patch['x_m']), z.points(*patch['z_m'])
            u = w3@(by_z@z.dense(at))
            value, slope = (u@s.dense(0., k)[0] for k in (0, 1))
            if patch['kind'] == 'sink':
                found[patch['key']] += weight*(case.left-case.right)*(1+tan**2)*((by_x*deep)@x.dense(deep)@value)
            else:
                found[patch['key']] -= weight*_D*((1+tan**2)*(by_x@x.dense(deep)@slope)-tan*np.subtract(*(x.dense(patch['x_m'][::-1])@value)))


def _covered(case, patch):
    """Whether the mesh holds all of this patch, on the side where it belongs."""
    x, s, z = (axis.edges for axis in case.axes)
    if patch['kind'] == 'wall':
        ends = (-case.side, case.side) if patch['wall'] == 'x+' else (case.base, case.far)
        if not ends[0] <= patch['span_m'][0] < patch['span_m'][1] <= ends[1]:
            return False
        # On one constant-rate window the extreme shifts are at its corners.
        places = (case.far,) if patch['wall'] == 'x+' else patch['span_m']
        for f in patch['window']:
            tan = math.tan(case.turned(f))
            for place in places:
                low, high = _wall_span(patch['y_m'], place*tan)
                if not s[0] <= low <= high <= s[-1]:
                    return False
        return True
    (a, b), (c, d) = patch['x_m'], patch['z_m']
    clear = a >= case.far or c >= case.side or d <= -case.side
    return x[0] <= a and b <= x[-1] and z[0] <= c and d <= z[-1] and clear


def solve(record, *, prior, since, top_m, turned, inner, rock, patches, watch, lease, cancel, degree=DEGREE,
          course=_UNSET, ahead=None, asks=None, run=map):
    """The change in one interval that starts ``since`` intervals after birth, and what it passes on.

    ``record`` is the trench's layer, whose opening is the collar. ``prior`` is the profile this returned for the interval
    before, None at birth. ``top_m`` is how far the left plate moves towards the right one at the outer radius now, and
    ``turned(f)`` how far the right plate has turned since birth, rad from x towards y, at part f of the interval.
    ``inner(x, y, z, f, only)`` gives the isolated temperature in K and its gradient in K/m. Only the component
    indexed by ``only`` is needed (0 for the X walls, 2 for the Z walls). Other entries may be NaN.
    ``rock(x, y, z, f)`` gives the rock's velocity anywhere inside, m/s. The ``lease`` is for this alone;
    their own arrays and both profiles come on top. ``watch(step)`` is called with each `Step` as it is solved, or None.
    Steps aren't kept.
    ``ahead`` takes every call of ``inner`` in the order they will come and gives the answers in that order, to work them
    out early. ``asks(case, start, end)`` lists those that ``watch`` will make in one step. ``run`` is a `map` whose calls
    may overlap. None of it changes a bit.

    Each patch has a ``key``, a ``window`` of parts of the interval and a ``kind``. 'wall' is all heat conducted outwards
    through ``wall`` 'x+', 'z-' or 'z+', also what flowed there on its own, from ``y_m`` to ``y_m`` and over ``span_m`` in
    the third direction. Either y_m endpoint may be None to follow the trench. Supply increasing limits throughout
    the window, splitting at passage or reversal. 'contact' and 'sink' are how much more heat crosses the trench from left to right by
    conduction, and how much more it swallows, over ``x_m`` and ``z_m`` beside the collar.
    A contact or sink section(f) gives a convex (X,Z) ring in metres or (), squared inner and outer radii,
    and the positive cosine of the turn. The section is on the positive X branch.
    Its x_m and z_m then bound the whole window for coverage only. Split at changes of support.
    """
    if (prior is None) != (since == 0):
        raise Refused('the change at the walls starts at birth')
    lease.resize(WORKSPACE)
    if course is _UNSET:
        course = contact_outer.changed(prior['outer'], since, top_m, cancel) if prior else None
    # Native reductions must use the same order with and without collar helpers.
    with threadpool_limits(1):
        case = _Case(record, since, top_m, course, turned, inner, rock, degree)
        case.run = run
        if not all(_covered(case, patch) for patch in patches):
            raise Refused('a patch beyond the reach of the field')
        if prior:
            if prior['change'].shape != case.shape:
                raise Refused('the saved wall profile is for a different mesh')
            now = prior['change'], dict(need=prior['need'])
        else:
            x, s, z = len(case.depth), case.shape[1], len(case.along)
            now = np.zeros(case.shape), dict(need={'x+': np.zeros((s, z)), 'z-': np.zeros((x, s)), 'z+': np.zeros((x, s))})
        found, together = {patch['key']: 0. for patch in patches}, {}
        for patch in patches:
            together.setdefault(tuple(patch['window']), []).append(patch)
        # Speed and heating can jump at a restart even when the saved field is smooth.
        if ahead:
            def calls():
                for start, end in _spans(since):
                    for c in STAGES:
                        yield from case.asks(start+c*(end-start))
                    if asks:
                        yield from asks(case, start, end)
            answers = ahead(calls())
            case.inner = lambda *ask: next(answers)
        for start, end in _spans(since):
            step = Step(case, start, end, now)
            step.solve(cancel)
            for window, some in together.items():
                _pass(window, some, step, found, cancel)
            if watch:
                watch(step)
            now = step.w[-1].copy(), step.data[-1]
        return Solved({key: float(HEAT_CAPACITY)*heat for key, heat in found.items()},
                      dict(change=now[0], need=now[1]['need'], outer=course.end if course else top_m, degree=degree))
