"""Volume of a spherical shell inside a convex polyhedron, summed over its edges.

SPDX-License-Identifier: AGPL-3.0-only

The field x*f(|x|)/3, f = 1 inside a ball of radius r and r^3/|x|^3 outside, has divergence 1 inside the ball, 0
outside and a continuous normal component. A flat face at signed distance d from the centre carries d/3 times the
integral of f. The divergence theorem in the plane of the face turns that into its edges. With z the signed distance
of an edge from the foot of the centre on the face and s the position along the edge, an edge carries

    inside the ball      d*z*s/6
    outside, |d| >= r    sign(d)*r^3/3*(A-B)
    outside, |d| < r     d*(3*r^2-d^2)/6*A - sign(d)*r^3/3*B

    A = atan(s/z),  B = atan(s*|d|/(z*sqrt(d^2+z^2+s^2)))

between its ends and the points where it crosses the sphere. A shell is the outer ball minus the inner ball. Planes
and edges with d*z = 0 carry nothing, so faces through the centre drop out. The order of the ends and crossings, the
branch, the sign of every angle and the square of its tangent are exact rationals. Only square roots and arctangents
are enclosed, and their coefficients are combined before they are used.
"""
from fractions import Fraction as Q
from itertools import pairwise

from atlas_shared.exact.accounting import work_bytes
from atlas_shared.exact.exact_arithmetic import reduced_fraction

from . import volume as V
from . import volume_bounds as B
from . import volume_overlap as O
from .shell_angles import angle, sqrt_bounds


def _sign(value):
    return (value > 0)-(value < 0)


def _scaled(low, high, factor_low, factor_high):
    if factor_low == factor_high:
        return ((low*factor_low, high*factor_low) if factor_low >= 0 else
                (high*factor_low, low*factor_low))
    products = (low*factor_low, low*factor_high, high*factor_low, high*factor_high)
    return min(products), max(products)


def _edge(normal, square, offset, distance2, distance, a, b, inner, outer, bits, arena):
    """Flux carried by one directed edge of the face ``normal.x = offset``.

    ``square`` is ``normal.normal``; ``distance2`` and the bounds ``distance`` give the face's distance from the centre.
    """
    along = O._minus(b, a)
    turn = O._dot(normal, O._cross(a, b))
    if not turn:
        return Q(0), Q(0)
    length2 = O._dot(along, along)
    edge2 = turn*turn/(square*length2)
    side, face = _sign(turn), _sign(offset)
    # A position u = s*length is held as u*|u|, which orders ends and crossings without a root.
    ends = {u*abs(u): u for u in (O._dot(a, along), O._dot(b, along))}
    first, last = min(ends), max(ends)
    crossings = {r: length2*(r*r-distance2-edge2) for r in (inner, outer)}
    stops = sorted({first, last, *(v for x in crossings.values() for v in (-x, x) if x > 0 and first < v < last)})
    linear = offset*turn/(6*square*length2)
    rates = [(Q(0),)*4]
    for start, end in pairwise(stops):
        # Rates of A, of A times |d|, of B and of u between two stops.
        rate = [Q(0)]*4
        for r, weight in ((outer, 1), (inner, -1)):
            if -crossings[r] <= start and end <= crossings[r]:
                rate[3] += weight*linear
                continue
            cube = weight*face*r**3/3
            rate[2] -= cube
            if distance2 >= r*r:
                rate[0] += cube
            else:
                rate[1] += weight*face*(3*r*r-distance2)/6
        rates.append(tuple(rate))
    rates.append(rates[0])
    low = high = Q(0)
    for stop, (before, after) in zip(stops, pairwise(rates), strict=True):
        plain, rooted, second, position = (x-y for x, y in zip(before, after, strict=True))
        s2, sign = abs(stop)/length2, side*_sign(stop)
        terms = []
        if plain or rooted:
            factor = (plain, plain)
            if rooted:
                factor = tuple(sorted(plain+rooted*root for root in distance))
            terms.append(_scaled(*angle(sign, s2/edge2, bits, arena), *factor))
        if second:
            terms.append(_scaled(*angle(sign, s2*distance2/(edge2*(distance2+edge2+s2)), bits, arena), second, second))
        if position:
            u = (ends[stop],)*2 if stop in ends else tuple(
                sorted(_sign(stop)*root for root in sqrt_bounds(abs(stop), bits, arena)))
            terms.append(_scaled(*u, position, position))
        low += sum(term[0] for term in terms)
        high += sum(term[1] for term in terms)
    return low, high


def _face_normal(points):
    # The first non-collinear triangle has the winding of this convex face.
    for p, q in pairwise(points[1:]):
        normal = O._cross(O._minus(p, points[0]), O._minus(q, points[0]))
        if any(normal):
            return normal
    return None


def nearest_to_origin(rings, nearest_vertex, arena):
    """Minimum squared radius and point on a solid convex polyhedron.

    Caller holds the vertex arithmetic lease and has already tested vertices.
    An exterior origin sees at least one face incident to the minimiser.
    """
    best, point = nearest_vertex
    outside = False
    for ring in rings:
        arena.work(16+16*len(ring))
        normal = _face_normal(ring)
        if normal is None:
            continue
        offset = O._dot(normal, ring[0])
        if offset >= 0:
            continue
        outside = True
        inside = True
        for i, b in enumerate(ring):
            a = ring[i-1]
            arena.work(64)
            # The plane foot is parallel to the normal. Its signed edge
            # test reduces to n·(a×b). Only violated edges can be nearer.
            if O._dot(normal, O._cross(a, b)) >= 0:
                continue
            inside = False
            delta = O._minus(b, a)
            projection = -O._dot(a, delta)
            length2 = O._dot(delta, delta)
            if 0 < projection < length2:
                t = projection/length2
                foot = tuple(x+t*d for x, d in zip(a, delta, strict=True))
                square = O._dot(foot, foot)
                if square < best:
                    best, point = square, foot
        if inside:
            # This feasible foot attains the plane's lower bound globally.
            scale = offset/O._dot(normal, normal)
            return offset*scale, tuple(scale*x for x in normal)
    return (best, point) if outside else (Q(0), (Q(0),)*3)


def _face(ring, native, inner_radius, outer_radius, bits, face, low, high):
    """Add a convex face while the caller owns its conversion workspace."""
    points = tuple(tuple(map(reduced_fraction, point)) for point in ring) if native else ring
    normal = _face_normal(points)
    if normal is None:
        return
    offset = O._dot(normal, points[0])
    if not offset:
        return
    square = O._dot(normal, normal)
    distance2 = offset*offset/square
    distance = sqrt_bounds(distance2, bits, face) if distance2 < outer_radius**2 else None
    for a, b in zip(points, points[1:]+points[:1], strict=True):
        face.work(64)
        with V._work((*normal, *a, *b, inner_radius, outer_radius), face.resource,
                     convert_values=False), B._ChildArena(face) as edge:
            lo, hi = _edge(normal, square, offset, distance2, distance, a, b,
                           inner_radius, outer_radius, bits, edge)
            low.add(lo)
            high.add(hi)
            del lo, hi


def shell_volume(rings, inner_radius, outer_radius, bits, arena):
    """Certified ``(low, high)`` volume of ``inner_radius <= |x| <= outer_radius`` inside a convex polyhedron.

    ``rings`` are its outward faces from either exact kernel. ``bits`` is the angle and root precision. The two
    fractions stay charged to ``arena``; everything else is released.
    """
    with V._ScalarSum(B, arena) as low, V._ScalarSum(B, arena) as high:
        for ring in rings:
            arena.work(16+16*len(ring))
            # Admit conversion of the resident kernel's native coordinates.
            size = sum(v.numerator.bit_length()+v.denominator.bit_length() for point in ring for v in point)
            with arena.resource.reserve(work_bytes(size, 3*len(ring)), category='shell-face-scratch'), \
                    B._ChildArena(arena) as face:
                _face(ring, hasattr(rings, 'points'), inner_radius, outer_radius, bits, face, low, high)
        bounds = max(Q(0), low.value), high.value
        arena.keep(bounds, 2)
        return bounds
