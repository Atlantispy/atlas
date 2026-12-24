"""Exact sufficient endpoint cone/voxel zero-volume certificate.

Never a material debit, wall/flux certificate, approximate sign decision or
universal zero-volume solver. Unsupported or inconclusive queries decline.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import ExitStack
from fractions import Fraction as Q
from itertools import combinations

from . import differential_geometry as G
from atlas_tectonics.mechanics._mimetic_enclosure import dot_exact as _dot

MAX_LITERALS = 32
MAX_TRIPLES = 128
ORDERS = (2, 4, 8, 16)


def _cross(a, b):
    return tuple(a[(i+1) % 3]*b[(i+2) % 3]-a[(i+2) % 3]*b[(i+1) % 3]
                 for i in range(3))


def _series(s, order, shift, arena, carry=None):
    """Consecutive alternating partial sums for cos (0) or sinc (1).

    Each term charges 32 work units, all in one call before the first. A carry
    from a lower order of the same operands resumes after its last term; the
    skipped terms are charged too, but their (already admitted) reservations
    are not taken again.
    """
    start, previous, total, term = 0, None, Q(1), Q(1)
    if carry is not None and carry.get(shift, (order+2,))[0] <= order+1:
        start, previous, total, term = carry[shift]
    arena.work(32*(order+1))
    for k in range(start+1, order+2):
        with G.V._work((s, total, term), arena.resource, convert_values=False):
            term = -term*s/((2*k-1+shift)*(2*k+shift))
            previous, total = total, total+term
    if carry is not None:
        carry[shift] = (order+1, previous, total, term)
    return min(previous, total), max(previous, total)


def projection_bounds(u, theta, g, arena, *, order=8, carry=None):
    """Enclose u.R(theta).g exactly; None declines |theta| > 1.

    Rodrigues gives A+B*cos(sqrt(s))+D*sinc(sqrt(s)), s=theta.theta.
    For 0<=s<=1 the alternating terms decrease, so consecutive sums bound
    each scalar function. Coefficient signs are handled before addition.
    A carry (one dict per (u, theta, g), orders ascending) keeps s, A, B, D
    and both series between orders; every work charge is still made.
    """
    # One exact arithmetic route for this whole enclosure: the same rationals,
    # work units and admissions on either (a carry skips the same repeated
    # admissions on both); only the two bounds leave it.
    kernel = G.B._resident()
    if (kernel is not G.B and _series is _reference[0] and _dot is _reference[1]
            and _cross is _reference[2]):
        return kernel._projection_bounds(u, theta, g, arena, order, carry)
    with G.V._work((*u, *theta, *g), arena.resource, convert_values=False):
        arena.work(96)
        if carry is not None and 'sABD' in carry:
            s, A, B, D = carry['sABD']
        else:
            s, value = _dot(theta, theta), _dot(u, g)
            if not s:
                return value, value
            if s > 1:
                return None
            A = _dot(u, theta)*_dot(theta, g)/s
            B, D = value-A, _dot(u, _cross(theta, g))
            if carry is not None:
                carry['sABD'] = s, A, B, D
    with G.V._work((s, A, B, D), arena.resource, convert_values=False):
        if B == D == 0:
            return A, A
        cosine = _series(s, order, 0, arena, carry)
        sinc = _series(s, order, 1, arena, carry)
        with G.V._work((A, B, D, *cosine, *sinc), arena.resource, convert_values=False):
            arena.work(32)
            bc = sorted(B*x for x in cosine)
            ds = sorted(D*x for x in sinc)
            return A+bc[0]+ds[0], A+bc[1]+ds[1]


_MIN_NEAR = 2.**-450
_MAX_NEAR = 2.**450


def _near(v):
    """v in floats, or None outside the range where _sign can neither overflow nor lose its slack to underflow."""
    a, b, c = v
    try:
        x, y, z = a.numerator/a.denominator, b.numerator/b.denominator, c.numerator/c.denominator
    except OverflowError:
        return None
    m = max(abs(x), abs(y), abs(z))
    return (x, y, z) if _MIN_NEAR <= m <= _MAX_NEAR else None


def _rotation_frame(theta):
    """Float rotation vector and Horner coefficients for |theta| <= 1, computed once per theta group."""
    tx, ty, tz = float(theta[0]), float(theta[1]), float(theta[2])
    s = tx*tx+ty*ty+tz*tz
    cosine = sinc = versine = 1.
    for k in range(20, 0, -2):    # cos, sin(x)/x and 2(1-cos)/x**2; the first term left out is below 2**-69
        cosine = 1.-s*cosine/((k-1)*k)
        sinc = 1.-s*sinc/(k*(k+1))
        versine = 1.-s*versine/((k+1)*(k+2))
    return tx, ty, tz, cosine, sinc, versine


def _rotated(theta, g, *, _frame=None):
    """R(theta).g in floats for |theta| <= 1, then sum(|g|); None if g is out of range."""
    g = _near(g)
    if g is None:
        return None
    tx, ty, tz, cosine, sinc, versine = _rotation_frame(theta) if _frame is None else _frame
    gx, gy, gz = g
    along = versine*(tx*gx+ty*gy+tz*gz)/2.
    return (cosine*gx+sinc*(ty*gz-tz*gy)+along*tx,
            cosine*gy+sinc*(tz*gx-tx*gz)+along*ty,
            cosine*gz+sinc*(tx*gy-ty*gx)+along*tz,
            abs(gx)+abs(gy)+abs(gz))


def _sign(u, rotated):
    """The certain sign of u.R(theta).g, or 0 when only the exact enclosure can tell.

    The error of value is below 64*2**-53*sum(|u|)*sum(|g|). The slack is 128 times that.
    """
    if u is None or rotated is None:
        return 0
    value = u[0]*rotated[0]+u[1]*rotated[1]+u[2]*rotated[2]
    slack = 2.**-40*(abs(u[0])+abs(u[1])+abs(u[2]))*rotated[3]
    return (value > slack)-(value < -slack)


class _RootConeHandoff:
    """One endpoint root, from the cone attempt through the last plane proof."""
    __slots__ = ('owner', 'vertices', 'planes')

    def __init__(self, owner):
        self.owner = owner
        self.vertices = self.planes = None

    def keep(self, values, objects):
        return self.owner.stack.enter_context(self.owner.resource.try_reserve(
            G.V._keep_bytes(values, objects), category='differential-cone-root-handoff'))


class BoundsMemo:
    """projection_bounds pairs of one caller pass, by exact (u, theta, g, order).

    The enclosure is a pure exact function of that key, so a held pair is the
    pair a new call would return. Each kept pair is booked on ``owner`` (an
    arena that outlives the pass) with its key, or not kept if that is refused;
    a hit charges no work. No carry is held: a higher order after a hit runs
    the whole series again. certificate also takes from it the parts that
    depend on the voxel alone or on the chart alone.
    """
    __slots__ = ('pairs', 'owner', 'cells', 'chart', 'chart_lease')

    def __init__(self, owner):
        self.pairs, self.owner = {}, owner
        # certificate's voxel-only axes, by voxel object; and the chart-only groups and triples of the
        # chart in progress, known by the very literals and constraints objects its caller passes for
        # every voxel. Both hold their key objects, so an identity match is the same input.
        self.cells, self.chart, self.chart_lease = {}, None, ExitStack()
        owner.stack.enter_context(self.chart_lease)

    def _keep(self, stack, values, objects):
        """Optional booking of retained values on ``stack``; False keeps nothing and counts no refusal."""
        with ExitStack() as admission:
            if admission.enter_context(self.owner.resource.try_reserve(
                    G.V._keep_bytes(values, objects), category='differential-cone-bounds-memo')):
                stack.enter_context(admission.pop_all())
                return True
        return False

    def _cell_entry(self, cell):
        held = self.cells.get(id(cell))
        return held if held is not None and held[0] is cell else None

    def axes(self, cell):
        held = self._cell_entry(cell)
        return None if held is None else held[1]

    def vertices(self, cell):
        held = self._cell_entry(cell)
        return None if held is None else held[2]

    def keep_axes(self, cell, axes, vertices):
        values = (*(x for u, maximum in axes for x in (*u, maximum)), *(x for v in vertices for x in v))
        if self._keep(self.owner.stack, values, 3+2*len(axes)+len(vertices)):
            self.cells[id(cell)] = cell, axes, vertices

    def groups(self, literals, constraints, time):
        """The held chart's groups and triples; any other chart first drops the held one and its bookings."""
        held = self.chart
        if held is not None:
            if held[0] is literals and held[1] is constraints and held[2] == time:
                return held[3], held[4]
            self.chart = None
            self.chart_lease.close()
        return None, None

    def keep_groups(self, literals, constraints, time, groups, planes):
        values = (time, *(x for theta, entries in groups.items() for x in (*theta, *(q for row in entries for q in row[2]))),
                  *(q for _, _, _, endpoint in planes for q in endpoint))
        triples = {}
        if self._keep(self.chart_lease, values, 5+len(planes)*2+len(groups)+2*sum(map(len, groups.values()))):
            self.chart = literals, constraints, time, groups, triples, planes
            return triples
        return None

    def keep_triple(self, triples, attempt, entry):
        _, delta, generators, rotated, _ = entry
        values = (delta, *(x for row in generators or () for x in row))
        if self._keep(self.chart_lease, values, 9 if rotated is None else 25):
            triples[attempt] = entry

    def bounds(self, u, theta, g, arena, order, carry):
        key = u, theta, g, order
        try:
            return self.pairs[key]
        except KeyError:
            pair = projection_bounds(u, theta, g, arena, order=order, carry=carry)
        if self._keep(self.owner.stack, (*u, *theta, *g, *(pair or ())), 6):
            self.pairs[key] = pair
        return pair


# The reference series and products as loaded; a wrapped or replaced one keeps
# every enclosure on this route (integration_volume_bounds._resident).
_reference = (_series, _dot, _cross)


def _key_scalars(key):
    """Collect decoded input scalars from a _constraint_key tuple without re-decoding."""
    tag = key[0]
    if tag == 0:
        yield from key[1]
        yield key[2]
    elif tag == 1:
        yield from key[1]
        yield from key[2]
    elif tag == 2:
        yield key[1]
        yield from key[2]
        yield from _key_scalars(key[3])
    elif tag == 3:
        for direction, omega, history in key[1]:
            yield from direction
            yield from omega
            for w, dt in history:
                yield from w
                yield dt


def _prepare_literals(literals, constraints, shared=None):
    """Decode each distinct literal constraint once for sorting, admission, and path decoding."""
    decoded = {}
    for name, _ in literals:
        if name not in decoded:
            decoded[name] = None if shared is None else shared.planes.get(name)
            if decoded[name] is None:
                key = G._constraint_key(constraints[name])    # A-46: free of the caller's order
                decoded[name] = key, tuple(_key_scalars(key))
    return sorted(literals, key=lambda literal: (decoded[literal[0]][0], literal[1])), decoded


def plane_certificate(cell, literals, constraints, time, arena, *, detail=None, bounds_memo=None, root_handoff=None,
                      shared=None):
    """Prove true rigid halfspace/voxel contact has zero endpoint volume.

    The signed nonzero normal n requires n.x >= 0. If all exact world-space
    vertices obey n.v <= 0, convexity confines the intersection to n.x = 0.
    Rotation preserves the normal's nonzero length, so that plane has zero
    3-D volume. Other literals and the shell can only restrict the set.
    Outward projections prove signs; small or unresolved values never fire.
    """
    if not 1 <= len(literals) <= MAX_LITERALS:
        return None
    if any(type(sign) is not int or sign not in (-1, 1) for _, sign in literals):
        return None
    vertices = None if bounds_memo is None else bounds_memo.vertices(cell)
    if bounds_memo is None and root_handoff is not None:
        vertices = root_handoff.vertices
    if vertices is None:
        values = (*cell.origin_m, *cell.lower_m, *cell.upper_m,
                  *(q for row in cell.basis for q in row))
        with G.V._work(values, arena.resource, convert_values=False):
            arena.work(128)
            vertices = cell._vertices()
    chart = None if bounds_memo is None else bounds_memo.chart
    if chart is not None and chart[0] is literals and chart[1] is constraints and chart[2] == time:
        planes = chart[5]
    elif bounds_memo is None and root_handoff is not None and root_handoff.planes is not None:
        planes = root_handoff.planes
    else:
        planes = _plane_candidates(literals, constraints, time, arena, shared)
    near = tuple(map(_near, vertices))
    for name, sign, signed, endpoint in planes:
        if not any(signed):
            continue
        rotated = _rotated(endpoint, signed)
        if any(_sign(vertex, rotated) > 0 for vertex in near):
            continue    # that vertex is outside, so its upper bound is positive at every order
        bounds, orders = [], []
        for vertex in vertices:
            pair, carry = None, {}
            for order in ORDERS:
                pair = (projection_bounds(vertex, endpoint, signed, arena, order=order, carry=carry)
                        if bounds_memo is None else bounds_memo.bounds(vertex, endpoint, signed, arena, order, carry))
                if pair is None or pair[1] <= 0 or pair[0] > 0:
                    break
            if pair is None or pair[1] > 0:
                break
            bounds.append(pair)
            orders.append(order)
        if len(bounds) != len(vertices):
            continue
        with G.V._work((*signed, *endpoint, *(q for pair in bounds for q in pair)), arena.resource, convert_values=False):
            arena.work(64)
            result = dict(kind='exact-rigid-plane-voxel-endpoint-zero-volume',
                literal=[name, sign], time_s=G._qtext(Q(time)),
                endpoint_rotation=G._store_vec(endpoint), signed_normal=G._store_vec(signed),
                vertex_projection_bounds=[list(map(G._qtext, pair)) for pair in bounds],
                series_orders=orders,
                scope='endpoint volume only; no interval flux or material debit')
        if detail is not None:
            detail['plane_voxel_zero_volume'] = result
        return result
    return None


def _plane_candidates(literals, constraints, time, arena, shared=None):
    literals, decoded = _prepare_literals(literals, constraints, shared)
    for name, sign in literals:
        key, scalars, *path = decoded[name]
        with G.V._work((*scalars, time), arena.resource, convert_values=False):
            arena.work(64)
            if path:
                path, = path
            else:
                path = G._rigid_plane_path(constraints[name], decoded_key=key)
                if shared is not None:
                    shared.keep_plane(name, (key, scalars, path))
            if path is None:
                continue
            normal, theta, omega = path
            endpoint = tuple(a+time*b for a, b in zip(theta, omega))
            if _dot(endpoint, endpoint) > 1:
                continue
            signed = tuple(sign*x for x in normal)
        yield name, sign, signed, endpoint


def certificate(cell, literals, constraints, time, arena, *, detail=None, bounds_memo=None, root_handoff=None,
                shared=None):
    """Prove endpoint cone intersect voxel has zero volume, or return None.

    For independent signed normal rows m_i, signed adjugate columns g_j obey
    m_i.g_j=abs(det(m))*delta_ij. Their nonnegative cone is the three positive
    halfspaces. Projections >=0 plus max_voxel(u.x)<=0 restrict it to a plane.
    Extra literals and radial constraints can only restrict this intersection.
    """
    # first, so another chart's held set-up is released before any return or reservation here
    groups, triples = (None, None) if bounds_memo is None else bounds_memo.groups(literals, constraints, time)
    if not 3 <= len(literals) <= MAX_LITERALS:
        return None
    axes = None if bounds_memo is None else bounds_memo.axes(cell)
    if axes is None:
        values = (*cell.origin_m, *cell.lower_m, *cell.upper_m,
                  *(q for row in cell.basis for q in row))
        with G.V._work(values, arena.resource, convert_values=False):
            arena.work(128)
            vertices = cell._vertices()
            axes = []
            for j in range(3):
                for sign in (1, -1):
                    u = tuple(sign*cell.basis[i][j] for i in range(3))
                    maximum = max(_dot(u, p) for p in vertices)
                    if any(u) and maximum <= 0:
                        axes.append((u, maximum))
        if bounds_memo is not None:
            bounds_memo.keep_axes(cell, axes, vertices)
        elif root_handoff is not None and root_handoff.keep(
                tuple(x for v in vertices for x in v), 1+len(vertices)):
            root_handoff.vertices = vertices
    if not axes:
        return None
    if any(type(sign) is not int or sign not in (-1, 1) for _, sign in literals):
        return None
    if groups is None:
        groups = {}
        planes = []
        for name, sign, signed, endpoint in _plane_candidates(literals, constraints, time, arena, shared):
            groups.setdefault(endpoint, []).append((name, sign, signed))
            if (bounds_memo is not None or root_handoff is not None) and any(signed):
                planes.append((name, sign, signed, endpoint))
        if bounds_memo is not None:
            triples = bounds_memo.keep_groups(literals, constraints, time, groups, planes)
        elif root_handoff is not None and root_handoff.keep(
                tuple(x for _, _, normal, endpoint in planes for x in (*normal, *endpoint)), 1+3*len(planes)):
            root_handoff.planes = tuple(planes)
    attempts = 0
    axes = [(u, maximum, _near(u)) for u, maximum in axes]
    kernel = G.B._resident()
    for theta, entries in groups.items():
        frame = None
        for triple in combinations(entries, 3):
            attempts += 1
            if attempts > MAX_TRIPLES:
                return None
            entry = None if triples is None else triples.get(attempts)
            if entry is None:
                normals = tuple(row[2] for row in triple)
                generators = rotated = None
                with G.V._work((*theta, *(x for row in normals for x in row)), arena.resource, convert_values=False):
                    arena.work(128)
                    if kernel is not G.B and _dot is _reference[1] and _cross is _reference[2]:
                        delta, generators = kernel._triple_generators(normals)
                    else:
                        first = _cross(normals[1], normals[2])  # the determinant's cross product is also the first generator
                        delta = _dot(normals[0], first)
                        if delta:
                            sign = 1 if delta > 0 else -1
                            generators = tuple(tuple(sign*x for x in (_cross(normals[(i+1) % 3], normals[(i+2) % 3]) if i else first))
                                               for i in range(3))
                        first = None
                    if delta:
                        if frame is None:
                            frame = _rotation_frame(theta)
                        rotated = (_rotated(theta, generators[0], _frame=frame),
                                   _rotated(theta, generators[1], _frame=frame),
                                   _rotated(theta, generators[2], _frame=frame))
                entry = normals, delta, generators, rotated, set()
                if triples is not None:
                    bounds_memo.keep_triple(triples, attempts, entry)
            normals, delta, generators, rotated, declined_axes = entry
            if not delta:
                continue
            for u, maximum, near in axes:
                # A negative projection leaves no order at which all three can be proved non-negative.
                if any(_sign(near, r) < 0 for r in rotated) or u in declined_axes:
                    continue
                carries = tuple({} for _ in generators)   # one per (u, g): sABD depends on both
                for order in ORDERS:
                    bounds = []
                    for g, c in zip(generators, carries, strict=True):
                        pair = (projection_bounds(u, theta, g, arena, order=order, carry=c)
                                if bounds_memo is None else bounds_memo.bounds(u, theta, g, arena, order, c))
                        if pair is None or pair[1] < 0:
                            break
                        bounds.append(pair)
                    if len(bounds) < 3:      # one projection is unsupported or negative: no order can separate here
                        break
                    if all(low >= 0 for low, high in bounds):
                        with G.V._work((delta, maximum, *u, *theta,
                                        *(x for pair in bounds for x in pair)), arena.resource, convert_values=False):
                            arena.work(64)
                            result = dict(kind='exact-rigid-normal-cone-voxel-endpoint-zero-volume',
                                literals=[[name, sign] for name, sign, _ in triple],
                                time_s=G._qtext(Q(time)), endpoint_rotation=G._store_vec(theta),
                                signed_normals=[G._store_vec(v) for v in normals],
                                determinant=G._qtext(delta), generators=[G._store_vec(v) for v in generators],
                                adjugate_identity=[[G._qtext(abs(delta) if i == j else Q(0)) for j in range(3)]
                                                   for i in range(3)],
                                separator=G._store_vec(u), voxel_projection_maximum=G._qtext(maximum),
                                projection_bounds=[list(map(G._qtext, pair)) for pair in bounds],
                                series_order=order, triples_considered=attempts,
                                scope='endpoint volume only; no interval flux or material debit')
                        if detail is not None:
                            detail['cone_voxel_zero_volume'] = result
                        return result
                # The projection depends on the axis and chart triple, independently of the voxel maximum.
                if (bounds_memo is not None and triples is not None and attempts in triples and len(declined_axes) < 6
                        and bounds_memo._keep(bounds_memo.chart_lease, u, 3)):
                    declined_axes.add(u)
    return None
