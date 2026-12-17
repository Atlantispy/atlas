"""Owned radial-wall pressure integrals and exact discrete reference partition.

The hydrostatic pressure here is a declared force reference, never solved mean
stress. Curved radial factors are enclosed, not replaced by layer/face means.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import ExitStack
from contextvars import ContextVar
from dataclasses import dataclass
from fractions import Fraction as Q
import heapq
import json
import math
import weakref
import sys

import numpy as np
from atlas_tectonics.regional.caloric import component_sum as _component_sum, component_workspace as _component_workspace

from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.mechanics import pressure_midpoint_values as MV
from atlas_tectonics.integration.geometry import volume_overlap as O
from atlas_tectonics.integration.heat import patch_heat as PH
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
from atlas_tectonics.mechanics.stokes_execution import _factored_scale
from atlas_tectonics.mechanics.pressure_midpoint_values import (_grid_product, _grid_square_product,
    _over as _over, _dyadic_outward, _on_grid, _add, _mul, _minus, _scale as _arithmetic_original_scale, _divide, _sqrt)


class PressureCouplingRefused(TectonicsError):
    pass


_JET_PRECISION = ContextVar('radial_pressure_interval_precision', default=128)
# T/ps P3: exact constants built once. Fractions and tuples are immutable, so
# each use is the value its literal built before, without a construction.
_ZERO, _ONE, _HALF, _THIRD, _QUARTER, _MINUS_QUARTER = Q(0), Q(1), Q(1, 2), Q(1, 3), Q(1, 4), Q(-1, 4)
_ZERO_PAIR = (_ZERO, _ZERO)


def _jet_outward(jet):
    """Bound derivative arithmetic, never physical coefficients or stocks.

    Repeated reciprocal/square-root derivatives otherwise collect unrelated
    large denominators. Outward dyadic rounding at the current request-derived
    precision is part of the enclosure; the unchanged width test must still
    accept the resulting bounds. Context-local state keeps concurrent requests
    independent and is reset even on refusal.
    """
    denominator = 1 << _JET_PRECISION.get()
    return tuple(_dyadic_outward(pair, denominator) for pair in jet)


def _jet_outward_sum(jet):
    """_jet_outward for a sum: a pair of Q endpoints already on the grid is its own rounding."""
    denominator = 1 << _JET_PRECISION.get()
    return tuple(pair if (type(pair[0]) is Q and type(pair[1]) is Q and not denominator % pair[0]._denominator
                          and not denominator % pair[1]._denominator)
                 else _dyadic_outward(pair, denominator) for pair in jet)


def _arithmetic_exact_pair(pair):
    return type(pair) is tuple and len(pair) == 2 and all(type(q) is Q for q in pair)


def _scale(a, q):
    if (type(q) in (int, Q) and q == -1 and _arithmetic_exact_pair(a)
            and a[0] <= a[1]):
        return -a[1], -a[0]
    return _arithmetic_original_scale(a, q)


def _cross2(a, b):
    return a[0]*b[1]-a[1]*b[0]


def _hull(points):
    values = sorted(set(points))
    if len(values) < 3:
        return ()
    def half(seq):
        out = []
        for p in seq:
            while len(out) > 1 and _cross2(_minus(out[-1], out[-2]), _minus(p, out[-1])) <= 0:
                out.pop()
            out.append(p)
        return out
    return tuple(half(values)[:-1]+half(values[::-1])[:-1])


def _clip2(poly, normal, limit):
    if not poly:
        return ()
    result = []
    for a, b in zip(poly, poly[1:]+poly[:1]):
        da, db = O._dot(normal, a)-limit, O._dot(normal, b)-limit
        if da <= 0:
            result.append(a)
        if (da < 0 < db) or (db < 0 < da):
            t = da/(da-db)
            result.append(tuple(x+t*(y-x) for x, y in zip(a, b)))
    return _hull(result)


def wall_polygon(cell, first, second):
    """Exact box intersection with the minor radial wall x=u*a+v*b, u,v>=0.

    Returns uv vertices and the side occupied at a coincident box face. Side0
    is the trace's left (positive a cross b), side1 right; None spans both.
    No corner-only radial or material containment is inferred here.
    """
    a, b = tuple(map(Q, first)), tuple(map(Q, second))
    normal = O._cross(a, b)
    omitted = max(range(3), key=lambda j: abs(normal[j]))
    i, j = (k for k in range(3) if k != omitted)
    determinant = a[i]*b[j]-a[j]*b[i]
    def uv(p):
        return ((p[i]*b[j]-p[j]*b[i])/determinant,
                (a[i]*p[j]-a[j]*p[i])/determinant)
    vertices = cell.vertices_m
    signed = [O._dot(normal, p) for p in vertices]
    if min(signed) > 0 or max(signed) < 0:
        return (), None
    # Every exact box edge joins vertices differing along exactly one local axis.
    local = [tuple(O._dot(tuple(cell.basis[k][axis] for k in range(3)),
                          _minus(p, cell.origin_m)) for axis in range(3)) for p in vertices]
    points = [p for p, d in zip(vertices, signed) if d == 0]
    for k, p in enumerate(vertices):
        for l in range(k):
            if sum(x != y for x, y in zip(local[k], local[l])) != 1 or signed[k]*signed[l] >= 0:
                continue
            t = signed[k]/(signed[k]-signed[l])
            points.append(tuple(x+t*(y-x) for x, y in zip(p, vertices[l])))
    poly = _clip2(_clip2(_hull(tuple(uv(p) for p in points)), (-1, 0), 0), (0, -1), 0)
    side = 0 if min(signed) == 0 else (1 if max(signed) == 0 else None)
    return poly, side


def _triangle(triangle, a, b, bits):
    points = tuple(tuple(u*x+v*y for x, y in zip(a, b)) for u, v in triangle)
    radii = [O._dot(p, p) for p in points]
    minimum = min(radii)
    for x, y in zip(points, points[1:]+points[:1]):
        d = _minus(y, x); denominator = O._dot(d, d)
        t = max(_ZERO, min(_ONE, -O._dot(x, d)/denominator)) if denominator else _ZERO
        # Plan40A G7: one projected point for this edge.
        nearest = tuple(v+t*w for v, w in zip(x, d))
        minimum = min(minimum, O._dot(nearest, nearest))
    turns = [_cross2(_minus(y, x), tuple(-v for v in x))
             for x, y in zip(triangle, triangle[1:]+triangle[:1])]
    if all(v >= 0 for v in turns) or all(v <= 0 for v in turns):
        minimum = _ZERO
    radial = _sqrt(minimum, bits)[0], _sqrt(max(radii), bits)[1]
    normal = O._cross(a, b)
    moment = [O._cross(normal, p) for p in points]
    ranges = tuple((min(p[k] for p in moment), max(p[k] for p in moment)) for k in range(3))
    area = abs(_cross2(_minus(triangle[1], triangle[0]), _minus(triangle[2], triangle[0])))/2
    return points, radial, ranges, area


def _integrate(poly, a, b, evaluator, *, width, max_leaves, budget):
    """Certified signed three-component surface integral; no success on exhaustion."""
    if not poly:
        return (_ZERO_PAIR,)*3, 0
    if len(poly)-2 > max_leaves:
        raise PressureCouplingRefused('pressure integration initial polygon exceeds leaf budget')
    heap, totals, serial = [], [[_ZERO, _ZERO] for _ in range(3)], 0
    precision = max(80, 8+width.denominator.bit_length()-abs(width.numerator).bit_length()+2*max_leaves.bit_length())
    denominator = 1 << precision
    def outward(pair):
        # Certified enclosures, NOT stocks: outward dyadic rounding prevents
        # unrelated reciprocal-radius denominators accumulating in leaf sums.
        lo = (pair[0]*denominator).__floor__()
        hi = (pair[1]*denominator).__ceil__()
        return Q(lo, denominator), Q(hi, denominator)
    with ExitStack() as stack:
        def add(triangle, depth):
            nonlocal serial
            with V._work((*a, *b, *(x for p in triangle for x in p)), budget, convert_values=False):
                points, radial, moment, area = _triangle(triangle, a, b, 72+depth)
                bound = evaluator(points, radial, moment)
                bound = tuple(outward(_scale(v, area)) for v in bound)
            values = (*a, *b, *(x for p in triangle for x in p), *(x for v in bound for x in v))
            size = 4096+16*sum((V._bits(v)+7)//8 for v in values)
            lease = budget.reserve(size, category='owned-pressure-leaf'); lease.__enter__()
            stack.callback(lease.__exit__, None, None, None)
            for total, pair in zip(totals, bound):
                total[0] += pair[0]; total[1] += pair[1]
            score = max(v[1]-v[0] for v in bound)
            heapq.heappush(heap, (-score, serial, triangle, depth, bound)); serial += 1
        for i in range(1, len(poly)-1):
            add((poly[0], poly[i], poly[i+1]), 0)
        while max(v[1]-v[0] for v in totals) > width:
            if len(heap)+1 > max_leaves:
                error = PressureCouplingRefused('owned wall pressure enclosure exceeds declared torque width/leaf budget')
                error.add_note('PRESSURE_ENCLOSURE_FAILURE '+json.dumps(dict(
                    requested_width=V._encoded(width), max_leaves=max_leaves, leaves=len(heap),
                    achieved_bounds=[[V._encoded(q) for q in pair] for pair in totals],
                    wall_rays=[[V._encoded(q) for q in ray] for ray in (a, b)],
                    polygon=[[V._encoded(q) for q in point] for point in poly]),
                    sort_keys=True, separators=(',', ':')))
                raise error
            _, _, triangle, depth, bound = heapq.heappop(heap)
            for total, pair in zip(totals, bound):
                total[0] -= pair[0]; total[1] -= pair[1]
            # Bisect longest physical edge, retaining every positive-area part.
            def length(i):
                d = _minus(triangle[(i+1)%3], triangle[i])
                v = tuple(d[0]*x+d[1]*y for x, y in zip(a, b))
                return O._dot(v, v)
            i = max(range(3), key=length); j, k = (i+1)%3, (i+2)%3
            midpoint = tuple((x+y)/2 for x, y in zip(triangle[i], triangle[j]))
            add((triangle[i], midpoint, triangle[k]), depth+1)
            add((midpoint, triangle[j], triangle[k]), depth+1)
        return tuple(tuple(v) for v in totals), len(heap)


def _density_range(profile, radial):
    selected = [rho for bottom, top, rho, _ in profile if bottom <= radial[1] and top >= radial[0]]
    return min(selected), max(selected)


def _jet_constant(value):
    return (value, value), _ZERO_PAIR, _ZERO_PAIR


_JET_ZERO, _JET_ONE = _jet_constant(_ZERO), _jet_constant(_ONE)


def _jet_is_constant(a):
    x, y = a[0][0], a[0][1]
    if type(x) is Q and type(y) is Q:
        # T/ps P3: Fraction == Fraction compares numerators and denominators.
        same = x._numerator == y._numerator and x._denominator == y._denominator
    else:
        same = x == y
    return same and a[1] == (0, 0) and a[2] == (0, 0)


class _RadialJet(tuple):
    """Interval jet with an exact radial expression, local to one calculation.

    Equal interval endpoints alone never establish expression identity. The
    expression stores the full chart norm polynomial and normalised ray edge.
    It is not carried through arbitrary jet arithmetic.
    """
    def __new__(cls, jet, expression):
        result = super().__new__(cls, jet)
        result.expression = expression
        return result


def _same_radial(a, b):
    if _jet_is_constant(a) and _jet_is_constant(b):
        return a[0][0] == b[0][0]
    return (isinstance(a, _RadialJet) and isinstance(b, _RadialJet)
            and a.expression == b.expression)


def _jet_add(a, b):
    if a == _JET_ZERO:
        return b
    if b == _JET_ZERO:
        return a
    if _jet_is_constant(a) and _jet_is_constant(b):
        return _jet_constant(a[0][0]+b[0][0])
    return _jet_outward_sum(tuple(_add(x, y) for x, y in zip(a, b)))


def _jet_scale(a, q):
    if q == 0:
        return _JET_ZERO
    if q == 1:
        return a
    if _jet_is_constant(a):
        return _jet_constant(a[0][0]*q)
    return _jet_outward(tuple(_scale(x, q) for x in a))


def _arithmetic_original_jet_mul(a, b):
    if _jet_is_constant(a):
        return _jet_scale(b, a[0][0])
    if _jet_is_constant(b):
        return _jet_scale(a, b[0][0])
    return _jet_outward((_mul(a[0], b[0]),
            _add(_mul(a[1], b[0]), _mul(a[0], b[1])),
            _add(_add(_mul(a[2], b[0]), _scale(_mul(a[1], b[1]), 2)), _mul(a[0], b[2]))))


def _jet_mul(a, b):
    if _jet_is_constant(a):
        return _jet_scale(b, a[0][0])
    if _jet_is_constant(b):
        return _jet_scale(a, b[0][0])
    if (a is not b or type(a) not in (tuple, _RadialJet)
            or len(a) != 3 or not all(_arithmetic_exact_pair(pair) for pair in a)):
        return _arithmetic_original_jet_mul(a, b)
    value = _mul(a[0], a[0])
    first = _mul(a[1], a[0])
    d1 = _add(first, first)
    del first
    second = _mul(a[2], a[0])
    d2 = _add(_add(second, _scale(_mul(a[1], a[1]), 2)), second)
    return _jet_outward((value, d1, d2))


def _jet_reciprocal(a):
    """Require zero outside a[0]. Independent wall rays keep _sqrt positive and wedge knots fix the sign for c != 0."""
    if _jet_is_constant(a) and a[0][0] != 0:
        return _jet_constant(1/a[0][0])
    reciprocal = _divide(_ONE, a[0])
    square = _mul(reciprocal, reciprocal)
    cube = _mul(square, reciprocal)
    return _jet_outward((reciprocal, _scale(_mul(a[1], square), -1),
            _add(_scale(_mul(_mul(a[1], a[1]), cube), 2), _scale(_mul(a[2], square), -1))))


def _angular_wedges(poly):
    """Exact active polygon entry/exit edges between successive vertex rays."""
    values = sorted({v/(u+v) for u, v in poly if u+v > 0})
    planes = []
    for p, q in zip(poly, poly[1:]+poly[:1]):
        normal = q[1]-p[1], p[0]-q[0]
        planes.append((O._dot(normal, p), normal[0], normal[1]-normal[0]))
    result = []
    for left, right in zip(values, values[1:]):
        middle = (left+right)/2
        lower, upper, empty = [(_ZERO, None)], [], False
        for c, x, y in planes:
            denominator = x+y*middle
            if denominator > 0:
                upper.append((c/denominator, (c, x, y)))
            elif denominator < 0:
                lower.append((c/denominator, (c, x, y)))
            elif c < 0:
                empty = True
        if empty:
            continue
        low = max(lower, key=lambda pair: pair[0])
        high = min(upper, key=lambda pair: pair[0])
        if high[0] > low[0]:
            result.append((left, right, low[1], high[1]))
    return tuple(result)


def _radial_chart_jets(a, b, normal, left, right, bits, constants=None):
    """Jets of |(1-t)a+tb| and the exact polar moment/Jacobian factor."""
    if constants is None:
        constants = MV._chart_constants(a, b, normal)
    direction, dd, ad, closest_t, expression, centre_moment, derivative_moment = constants
    s = MV._chart_radius_bounds(a, direction, closest_t, left, right, bits)
    qprime = tuple(2*(ad+dd*t) for t in (left, right))
    inv_s = _divide(_ONE, s)
    s_jet = _RadialJet((s, _scale(_mul(qprime, inv_s), _HALF),
             _add(_scale(inv_s, dd),
                  _scale(_mul(_mul(qprime, qprime), _mul(_mul(inv_s, inv_s), inv_s)), _MINUS_QUARTER))),
             expression)
    inverse = _jet_reciprocal(s_jet)
    factor = _jet_mul(_jet_mul(inverse, inverse), inverse)
    result = []
    for x, y in zip(centre_moment, derivative_moment):
        values = x+y*left, x+y*right
        linear = ((min(values), max(values)), (y, y), _ZERO_PAIR)
        result.append(_jet_mul(linear, factor))
    return s_jet, tuple(result)


def _radial_interval_jets(s_jet, left, right, entry, exit_, bottom, top):
    def radial_edge(edge):
        if edge is None:
            return _JET_ZERO
        c, x, y = edge
        if c == 0:
            return _JET_ZERO
        values = x+y*left, x+y*right
        coefficient = ((min(values), max(values)), (y, y), _ZERO_PAIR)
        result = _jet_mul(s_jet, _jet_scale(_jet_reciprocal(coefficient), c))
        if isinstance(s_jet, _RadialJet):
            # c/(x+y*t) == 1/(x/c+(y/c)*t), including negative rescaling.
            result = _RadialJet(result, ('radial-edge', s_jet.expression, x/c, y/c))
        return result
    return _clip_radial(radial_edge(entry), radial_edge(exit_), bottom, top, _jet_constant,
                        _clamped_jet, _same_radial)


def _clamped_jet(pair):
    return pair, _ZERO_PAIR, _ZERO_PAIR


def _clip_radial(lower_edge, upper_edge, bottom, top, constant, clamp, same):
    fixed = True
    if lower_edge[0][1] <= bottom:
        lower = constant(bottom)
    elif lower_edge[0][0] >= bottom:
        lower = lower_edge
    else:
        lower = clamp((bottom, max(bottom, lower_edge[0][1])))
        fixed = False
    if upper_edge[0][0] >= top:
        upper = constant(top)
    elif upper_edge[0][1] <= top:
        upper = upper_edge
    else:
        upper = clamp((min(top, upper_edge[0][0]), top))
        fixed = False
    if same(lower, upper) or upper[0][1] <= lower[0][0]:
        return lower, upper, True, False
    if upper[0][0] < lower[0][1]:
        fixed = False
    return lower, upper, fixed, True


def _radial_slice(a, b, normal, left, right, entry, exit_, bottom, top, rc, bits, constants=None):
    """Analytic radial primitive, with explicit shell max/min branches.

    du dv=lambda d(lambda)dt and normal cross x=lambda*(normal cross d).
    Thus the radial primitive is (normal cross d)/|d|^3*[r^4/4-rc^3*r].
    """
    s_jet, factors = _radial_chart_jets(a, b, normal, left, right, bits, constants)
    lower, upper, fixed, possible = _radial_interval_jets(s_jet, left, right, entry, exit_, bottom, top)
    if not possible:
        return (_JET_ZERO,)*3, True
    def primitive(r):
        square_jet = _jet_mul(r, r)
        return _jet_add(_jet_scale(_jet_mul(square_jet, square_jet), _QUARTER), _jet_scale(r, -rc**3))
    if fixed:
        span = _jet_add(primitive(upper), _jet_scale(primitive(lower), -1))
    else:
        span = _clamped_jet(_shell_span(lower[0], upper[0], rc))
    return tuple(_jet_mul(factor, span) for factor in factors), fixed


def _shell_span(lower, upper, rc):
    # F increases for r >= rc. Exclude any empty part of the interval.
    def f(r):
        return r**4/4-rc**3*r
    return (max(_ZERO, f(max(rc, upper[0]))-f(max(rc, lower[1]))),
            max(_ZERO, f(max(rc, upper[1]))-f(max(rc, lower[0]))))


# A singleton value does not establish that both derivatives vanish.
_CONST, _NONCONST, _UNKNOWN = range(3)


def _scalar_const(q):
    return (q, q), _CONST, None


_SCALAR_ZERO = _scalar_const(_ZERO)


def _scalar_constant(value):
    if value[1] == _UNKNOWN:
        raise MV.UnknownConstant
    return value[1] == _CONST


def _scalar_value(pair, singleton=_UNKNOWN, expression=None):
    return pair, _NONCONST if pair[0] != pair[1] else singleton, expression


def _scalar_scale(a, q, grid):
    if q == 0:
        return _SCALAR_ZERO
    if q == 1:
        return a
    if _scalar_constant(a):
        return _scalar_const(a[0][0]*q)
    return _scalar_value(_dyadic_outward(_scale(a[0], q), grid), _NONCONST)


def _scalar_mul(a, b, grid, singleton=_UNKNOWN):
    if _scalar_constant(a):
        return _scalar_scale(b, a[0][0], grid)
    if _scalar_constant(b):
        return _scalar_scale(a, b[0][0], grid)
    return _scalar_value(_dyadic_outward(_mul(a[0], b[0]), grid), singleton)


def _scalar_add(a, b, grid):
    ca = _scalar_constant(a)
    if ca and a[0][0] == 0:
        return b
    cb = _scalar_constant(b)
    if cb and b[0][0] == 0:
        return a
    if ca and cb:
        return _scalar_const(a[0][0]+b[0][0])
    pair = _add(a[0], b[0])
    return _scalar_value(pair if _on_grid(pair, grid) else _dyadic_outward(pair, grid),
                         _NONCONST if ca or cb else _UNKNOWN)


def _scalar_reciprocal(a, grid):
    if _scalar_constant(a) and a[0][0] != 0:
        return _scalar_const(1/a[0][0])
    return _scalar_value(_dyadic_outward(_divide(_ONE, a[0]), grid), _NONCONST)


def _scalar_same(a, b):
    if _scalar_constant(a) and _scalar_constant(b):
        return a[0][0] == b[0][0]
    return a[2] is not None and a[2] == b[2]


def _scalar_shell(a, constants, middle, edges, bottom, top, rc, bits):
    """Midpoint values only. The full leaf still supplies the curvature bound."""
    direction, dd, _, closest, expression, centre, derivative = constants
    grid = 1 << bits
    radius = MV._chart_radius_bounds(a, direction, closest, middle, middle, bits)
    # At the stationary point the second derivative is dd/radius.
    s = _scalar_value(radius, _NONCONST if dd else _CONST, expression)
    inverse = _scalar_reciprocal(s, grid)
    factor = _scalar_mul(_scalar_mul(inverse, inverse, grid), inverse, grid)

    def edge_value(edge):
        if edge is None or edge[0] == 0:
            return _SCALAR_ZERO
        c, x, y = edge
        v = x+y*middle
        coefficient = _scalar_value((v, v), _NONCONST if y else _CONST)
        result = _scalar_mul(s, _scalar_scale(_scalar_reciprocal(coefficient, grid), c, grid), grid)
        return result[0], result[1], ('radial-edge', expression, x/c, y/c)

    lower, upper, fixed, possible = _clip_radial(
        edge_value(edges[0]), edge_value(edges[1]), bottom, top, _scalar_const,
        _scalar_clamp, _scalar_same)
    if not possible:
        return (_ZERO_PAIR,)*3, True

    def primitive(r):
        square = _scalar_mul(r, r, grid)
        fourth = _scalar_mul(square, square, grid)
        return _scalar_add(_scalar_scale(fourth, _QUARTER, grid), _scalar_scale(r, -rc**3, grid), grid)

    if fixed:
        span = _scalar_add(primitive(upper), _scalar_scale(primitive(lower), -1, grid), grid)
    else:
        span = _scalar_clamp(_shell_span(lower[0], upper[0], rc))
    points = []
    for x, y in zip(centre, derivative, strict=True):
        v = x+y*middle
        linear = _scalar_value((v, v), _NONCONST if y else _CONST)
        # At v=0 the first derivative is y*factor, with no cancelling term.
        tag = _NONCONST if v == 0 and y and factor[0][0] > 0 else _UNKNOWN
        points.append(_scalar_mul(_scalar_mul(linear, factor, grid, tag), span, grid)[0])
    return tuple(points), fixed


def _scalar_clamp(pair):
    return _scalar_value(pair, _CONST)


def _integrate_radial_shell(poly, a, b, bottom, top, rc, *, width, max_leaves, budget):
    """Certified radial-first wall integral, with no curved indicator triangles."""
    if not poly or top <= bottom:
        return (_ZERO_PAIR,)*3, 0
    normal = O._cross(a, b)
    with V._work((*a, *b, bottom, top, rc, *(q for p in poly for q in p)), budget, convert_values=False):
        wedges = _angular_wedges(poly)
    pieces = tuple((left, right, (entry, exit_)) for left, right, entry, exit_ in wedges)
    constants = MV._chart_constants(a, b, normal)
    size = _chart_bytes(constants)

    def evaluate(left, right, edges, bits):
        return _radial_slice(a, b, normal, left, right, *edges, bottom, top, rc, bits, holder[0])
    def coefficients(edges):
        return (*a, *b, bottom, top, rc, *(q for edge in edges if edge is not None for q in edge))
    def midpoint(middle, edges, bits):
        chart = holder[0]
        try:
            if chart is None:
                chart = MV._chart_constants(a, b, normal)
            return True, _scalar_shell(a, chart, middle, edges, bottom, top, rc, bits)
        except MV.UnknownConstant:
            return False, None
        finally:
            chart = None

    with budget.try_reserve(size, category='pressure-chart-constants') as admitted:
        holder = [constants if admitted else None]
        constants = None
        try:
            return _integrate_angular(pieces, evaluate, coefficients, width=width,
                                      max_leaves=max_leaves, budget=budget, midpoint=midpoint)
        finally:
            holder.clear()


def _chart_bytes(constants):
    direction, dd, ad, closest, expression, centre, derivative = constants
    # The final expression coefficient is the same dd. Count the holder,
    # chart, three vectors, polynomial tuple and its label separately.
    values = (*direction, dd, ad, *expression[1:3], *centre, *derivative)
    return V._keep_bytes(values if closest is None else (*values, closest), objects=7)


def _integrate_angular(pieces, evaluate, coefficients, *, width, max_leaves, budget, midpoint=None):
    """Internal bounded 1-D interval quadrature; callbacks are arithmetic only."""
    if len(pieces) > max_leaves:
        raise PressureCouplingRefused('radial pressure initial angular wedges exceed leaf budget')
    precision = max(96, 16+width.denominator.bit_length()-abs(width.numerator).bit_length()+2*max_leaves.bit_length())
    denominator = 1 << precision
    def outward(pair):
        return _dyadic_outward(pair, denominator)
    heap, totals, serial, leases = [], [[_ZERO, _ZERO] for _ in range(3)], 0, {}
    token = _JET_PRECISION.set(precision)
    try:
        def add(left, right, data):
            nonlocal serial
            values = coefficients(data)
            with V._work((left, right, denominator, *values), budget, convert_values=False):
                jets, fixed = evaluate(left, right, data, precision)
                whole = tuple(_scale(jet[0], right-left) for jet in jets)
                if fixed:
                    middle = (left+right)/2
                    # G1 optional pressure midpoint; full interval jets stay live.
                    supported, payload = (False, None) if midpoint is None else midpoint(middle, data, precision)
                    if not supported:
                        # Attempt frame and optional lease have exited before fallback.
                        centre, _ = evaluate(middle, middle, data, precision)
                        tight = []
                        for bound, jet, point in zip(whole, jets, centre):
                            error = max(map(abs, jet[2]))*(right-left)**3/24
                            value = _scale(point[0], right-left)
                            tight.append((max(bound[0], value[0]-error), min(bound[1], value[1]+error)))
                    else:
                        points, _ = payload
                        tight = []
                        for bound, jet, point in zip(whole, jets, points):
                            error = max(map(abs, jet[2]))*(right-left)**3/24
                            value = _scale(point, right-left)
                            tight.append((max(bound[0], value[0]-error), min(bound[1], value[1]+error)))
                        del points
                    del payload
                    whole = tuple(tight)
                bounded = tuple(outward(pair) for pair in whole)
            values = (left, right, *values, *(q for pair in bounded for q in pair))
            lease = budget.reserve(4096+16*sum((V._bits(v)+7)//8 for v in values), category='owned-pressure-leaf')
            lease.__enter__(); leases[serial] = lease
            for total, pair in zip(totals, bounded):
                total[0] += pair[0]; total[1] += pair[1]
            heapq.heappush(heap, (-max(hi-lo for lo, hi in bounded), serial, left, right, data, bounded))
            serial += 1
        for piece in pieces:
            add(*piece)
        while max((hi-lo for lo, hi in totals), default=_ZERO) > width:
            if len(heap)+1 > max_leaves:
                error = PressureCouplingRefused('radial-first pressure enclosure exceeds declared torque width/leaf budget')
                error.add_note('PRESSURE_ANGULAR_FAILURE '+json.dumps(dict(
                    requested_width=V._encoded(width), max_leaves=max_leaves, leaves=len(heap),
                    bounds=[[V._encoded(q) for q in pair] for pair in totals]),
                    sort_keys=True, separators=(',', ':')))
                raise error
            _, key, left, right, data, bounded = heapq.heappop(heap)
            for total, pair in zip(totals, bounded):
                total[0] -= pair[0]; total[1] -= pair[1]
            leases.pop(key).__exit__(None, None, None)
            middle = (left+right)/2
            add(left, middle, data); add(middle, right, data)
        return tuple(map(tuple, totals)), len(heap)
    finally:
        for lease in leases.values():
            lease.__exit__(None, None, None)
        _JET_PRECISION.reset(token)


def _jet_power(a, exponent):
    if _jet_is_constant(a):
        return _jet_constant(a[0][0]**exponent)
    result = _JET_ONE
    for _ in range(exponent):
        result = _jet_mul(result, a)
    return result


def _jet_extreme(a, b, *, maximum):
    if _same_radial(a, b):
        return a, True
    if (a[0][0] >= b[0][1]) if maximum else (a[0][1] <= b[0][0]):
        return a, True
    if (b[0][0] >= a[0][1]) if maximum else (b[0][1] <= a[0][0]):
        return b, True
    op = max if maximum else min
    return ((op(a[0][0], b[0][0]), op(a[0][1], b[0][1])), _ZERO_PAIR, _ZERO_PAIR), False


def _positive_interval_primitive(lower, upper, primitive):
    """Integrate only an ordered radial interval; uncertain order includes0."""
    if _same_radial(lower, upper) or upper[0][1] <= lower[0][0]:
        return _JET_ZERO, True
    result = _jet_add(primitive(upper), _jet_scale(primitive(lower), -1))
    fixed = upper[0][0] >= lower[0][1]
    if not fixed:
        result = (_mul(result[0], (_ZERO, _ONE)), _ZERO_PAIR, _ZERO_PAIR)
    return result, fixed


def _donor_radial_pressure(receiver_low, receiver_high, donor_low, donor_high):
    """J=integral r^2*max(0,b-max(a,r)) dr, using true donor endpoints a,b."""
    below_high, first_fixed = _jet_extreme(receiver_high, donor_low, maximum=False)
    below, order_fixed = _positive_interval_primitive(receiver_low, below_high,
        lambda r: _jet_scale(_jet_power(r, 3), _THIRD))
    below = _jet_mul(below, _jet_add(donor_high, _jet_scale(donor_low, -1)))
    middle_low, low_fixed = _jet_extreme(receiver_low, donor_low, maximum=True)
    middle_high, high_fixed = _jet_extreme(receiver_high, donor_high, maximum=False)
    # Plan40A G3: bind cube at its original site; reuse only at the fourth-power site.
    middle, mid_order_fixed = _positive_interval_primitive(middle_low, middle_high,
        lambda r: _jet_add(_jet_scale(_jet_mul(donor_high, (_shared_cube := _jet_power(r, 3))), _THIRD),
                           _jet_scale(_jet_power(r, 4) if _jet_is_constant(r) else _jet_mul(_shared_cube, r),
                                      _MINUS_QUARTER)))
    return _jet_add(below, middle), all((first_fixed, order_fixed, low_fixed, high_fixed, mid_order_fixed))


# O41: _donor_radial_pressure on whole numbers. A non-constant jet whose six endpoints are on the grid
# 1/2**bits is carried as (k0, ..., k5, origin), endpoint k/2**bits, origin the jet it was read from (returned
# as that very object if no operation changes it); a constant stays the jet itself. Each step is today's
# exact value rounded outward to the same grid, so the numbers are today's.
class _OffGrid(Exception):
    pass


def _grid_in(jet, denominator):
    if _jet_is_constant(jet):
        if type(jet[0][0]) is Q and type(jet[0][1]) is Q:
            return jet
        raise _OffGrid
    ks = []
    for pair in jet:
        if not _on_grid(pair, denominator):
            raise _OffGrid
        lo, hi = pair
        ks += lo._numerator*(denominator//lo._denominator), hi._numerator*(denominator//hi._denominator)
    ks.append(jet)
    return tuple(ks)


def _grid_made(k0, k1, k2, k3, k4, k5, bits):
    if k0 == k1 and not (k2 or k3 or k4 or k5):
        return _jet_constant(_over(k0, 1 << bits))
    return k0, k1, k2, k3, k4, k5, None


def _grid_out(a, bits):
    if len(a) == 3:
        return a
    if a[6] is not None:
        return a[6]
    denominator = 1 << bits
    return tuple((_over(a[i], denominator), _over(a[i+1], denominator)) for i in (0, 2, 4))


def _grid_add(a, b, bits):
    if len(a) == 3:
        if a == _JET_ZERO:
            return b
        if len(b) == 3:
            if b == _JET_ZERO:
                return a
            return _jet_constant(a[0][0]+b[0][0])
        a, b = b, a
    elif len(b) == 3:
        if b == _JET_ZERO:
            return a
    else:
        return _grid_made(a[0]+b[0], a[1]+b[1], a[2]+b[2], a[3]+b[3], a[4]+b[4], a[5]+b[5], bits)
    q = b[0][0]
    n, d = q.numerator << bits, q.denominator
    return _grid_made(a[0]+n//d, a[1]-(-n//d), a[2], a[3], a[4], a[5], bits)


def _grid_scale(a, q, bits):
    if q == 0:
        return _JET_ZERO
    if q == 1:
        return a
    if len(a) == 3:
        return _jet_constant(a[0][0]*q)
    n, d = q.numerator, q.denominator
    ks = []
    for i in (0, 2, 4):
        lo, hi = a[i]*n, a[i+1]*n
        if lo > hi:
            lo, hi = hi, lo
        ks += lo//d, -(-hi//d)
    return _grid_made(*ks, bits)


def _grid_mul(a, b, bits):
    if len(a) == 3:
        return _grid_scale(b, a[0][0], bits)
    if len(b) == 3:
        return _grid_scale(a, b[0][0], bits)
    v0, v1 = _grid_product(a[0], a[1], b[0], b[1])
    p0, p1 = _grid_product(a[2], a[3], b[0], b[1])
    q0, q1 = _grid_product(a[0], a[1], b[2], b[3])
    r0, r1 = _grid_product(a[4], a[5], b[0], b[1])
    s0, s1 = _grid_product(a[2], a[3], b[2], b[3])
    t0, t1 = _grid_product(a[0], a[1], b[4], b[5])
    return _grid_made(v0 >> bits, -(-v1 >> bits), (p0+q0) >> bits, -(-(p1+q1) >> bits),
                      (r0+2*s0+t0) >> bits, -(-(r1+2*s1+t1) >> bits), bits)


def _grid_cube(a, bits):
    if len(a) == 3:
        return _jet_constant(a[0][0]**3)
    v0, v1 = _grid_square_product(a[0], a[1])
    p0, p1 = _grid_product(a[2], a[3], a[0], a[1])
    r0, r1 = _grid_product(a[4], a[5], a[0], a[1])
    s0, s1 = _grid_square_product(a[2], a[3])
    square = _grid_made(v0 >> bits, -(-v1 >> bits), (2*p0) >> bits, -(-2*p1 >> bits),
                        (2*(r0+s0)) >> bits, -(-2*(r1+s1) >> bits), bits)
    return _grid_mul(square, a, bits)


def _grid_primitive(lower, upper, primitive, grid, bits):
    if _same_radial(lower, upper) or upper[0][1] <= lower[0][0]:
        return _JET_ZERO, True
    result = _grid_add(primitive(grid(upper)), _grid_scale(primitive(grid(lower)), -1, bits), bits)
    fixed = upper[0][0] >= lower[0][1]
    if not fixed:
        if len(result) == 3:
            result = grid((_mul(result[0], (_ZERO, _ONE)), _ZERO_PAIR, _ZERO_PAIR))
        else:
            result = _grid_made(min(result[0], result[1], 0), max(result[0], result[1], 0), 0, 0, 0, 0, bits)
    return result, fixed


def _donor_radial_pressure_grid(receiver_low, receiver_high, donor_low, donor_high):
    """_donor_radial_pressure, taken on whole numbers when each input is constant or on the grid."""
    bits = _JET_PRECISION.get()
    denominator = 1 << bits
    try:
        read = {}
        for jet in (receiver_low, receiver_high, donor_low, donor_high):
            key = id(jet)
            if key not in read:
                read[key] = _grid_in(jet, denominator)

        def grid(jet):
            converted = read.get(id(jet))
            return _grid_in(jet, denominator) if converted is None else converted
        high = grid(donor_high)
        below_high, first_fixed = _jet_extreme(receiver_high, donor_low, maximum=False)
        below, order_fixed = _grid_primitive(receiver_low, below_high,
            lambda r: _grid_scale(_grid_cube(r, bits), _THIRD, bits), grid, bits)
        below = _grid_mul(below, _grid_add(high, _grid_scale(grid(donor_low), -1, bits), bits), bits)
        middle_low, low_fixed = _jet_extreme(receiver_low, donor_low, maximum=True)
        middle_high, high_fixed = _jet_extreme(receiver_high, donor_high, maximum=False)
        middle, mid_order_fixed = _grid_primitive(middle_low, middle_high,
            lambda r: _grid_add(_grid_scale(_grid_mul(high, (cube := _grid_cube(r, bits)), bits), _THIRD, bits),
                                _grid_scale(_jet_constant(r[0][0]**4) if len(r) == 3 else _grid_mul(cube, r, bits),
                                            _MINUS_QUARTER, bits), bits), grid, bits)
        value = _grid_out(_grid_add(below, middle, bits), bits)
    except _OffGrid:
        return _donor_radial_pressure(receiver_low, receiver_high, donor_low, donor_high)
    return value, all((first_fixed, order_fixed, low_fixed, high_fixed, mid_order_fixed))


_WEDGE_BYTES = 65536
_WEDGE_HEADER_BYTES = 8192
_WEDGE_ENTRIES = 8


def _wedge_payload_size(value, remaining, depth=0):
    """Actual CPython shallow sizes plus every owned immutable descendant.

    Aliases are deliberately counted repeatedly. Depth and remaining bytes
    bound traversal without a visited set. Never normalise or copy geometry.
    None means unsupported or too large; arithmetic exceptions propagate.
    """
    if remaining < 0 or depth > 6:
        return None
    kind = type(value)
    if kind not in (tuple, int, Q, type(None)):
        return None
    size = sys.getsizeof(value)
    if size > remaining:
        return None
    if kind is Q:
        size += sys.getsizeof(value.numerator) + sys.getsizeof(value.denominator)
    elif kind is tuple:
        for child in value:
            extra = _wedge_payload_size(child, remaining-size, depth+1)
            if extra is None:
                return None
            size += extra
    return size if size <= remaining else None


def _wedge_immutable_shape(shape):
    return (type(shape) is tuple and all(type(point) is tuple and len(point) == 2
            and all(type(q) in (int, Q) for q in point) for point in shape))


class _PartitionWedgeCache:
    """Eight fixed slots, one admitted partition, completed values only."""
    __slots__ = ('entries', 'used', 'count')

    def __init__(self):
        self.entries = [None] * _WEDGE_ENTRIES
        self.used = _WEDGE_HEADER_BYTES
        self.count = 0
        # The fixed header covers slots, owner, one key/value pair per slot,
        # and bounded control state. Refuse unsupported object layouts.
        if (sys.getsizeof(self) + sys.getsizeof(self.entries)
                + _WEDGE_ENTRIES * sys.getsizeof((None, None)) > _WEDGE_HEADER_BYTES):
            self.used = _WEDGE_BYTES

    def wedges(self, shape):
        slot = result = None
        try:
            immutable = _wedge_immutable_shape(shape)
            if immutable:
                for slot in self.entries:
                    if slot is not None and slot[0] == shape:
                        return slot[1]
            slot = None  # no old entry kept in an arithmetic-error traceback
            result = _angular_wedges(shape)
            if immutable and self.count < _WEDGE_ENTRIES:
                key_size = _wedge_payload_size(shape, _WEDGE_BYTES-self.used)
                if key_size is not None:
                    value_size = _wedge_payload_size(result, _WEDGE_BYTES-self.used-key_size)
                    if value_size is not None:
                        self.entries[self.count] = (shape, result)
                        self.count += 1
                        self.used += key_size + value_size
            return result
        finally:
            slot = result = None

    def clear(self):
        self.entries.clear()
        self.used = self.count = 0


def _bounded_pressure_partition(receiver, donors, budget):
    """Called only after the original mandatory partition/work admissions."""
    custody = MV.current_custody(budget)
    if not MV._eligible(budget, custody):
        return _pressure_partition_pieces(receiver, donors, _angular_wedges)
    with budget.try_reserve(_WEDGE_BYTES, category='pressure-partition-wedges') as admitted:
        if not admitted:
            return _pressure_partition_pieces(receiver, donors, _angular_wedges)
        cache = None
        try:
            cache = _PartitionWedgeCache()
            return _pressure_partition_pieces(receiver, donors, cache.wedges)
        finally:
            if cache is not None:
                cache.clear()
            cache = None
    # The context and the cache are gone before _integrate_angular is called.


# Source fragment injected into the receiving C module.
_CONTRIBUTION_BYTES = 65536
_CONTRIBUTION_HEADER_BYTES = 8192
_CONTRIBUTION_ENTRIES = 8
_CONTRIBUTION_MISS = object()


def _contribution_payload_size(value, remaining, depth=0):
    # Complete plain jet tuples and flags. Unsupported tuple subclasses,
    # including expression-bearing radial objects, decline retention.
    if remaining < 0 or depth > 6:
        return None
    kind = type(value)
    if kind not in (tuple, int, Q, bool, type(None)):
        return None
    size = sys.getsizeof(value)
    if size > remaining:
        return None
    if kind is Q:
        size += sys.getsizeof(value.numerator) + sys.getsizeof(value.denominator)
    elif kind is tuple:
        for child in value:
            extra = _contribution_payload_size(child, remaining-size, depth+1)
            if extra is None:
                return None
            size += extra
    return size if size <= remaining else None


class _CallbackContributions:
    """Two eight-slot namespaces sharing ONE admitted byte cap."""
    __slots__ = ('profiles', 'donors', 'used', 'profile_count', 'donor_count')

    def __init__(self):
        self.profiles = [None] * _CONTRIBUTION_ENTRIES
        self.donors = [None] * _CONTRIBUTION_ENTRIES
        self.used = _CONTRIBUTION_HEADER_BYTES
        self.profile_count = self.donor_count = 0
        if (sys.getsizeof(self) + sys.getsizeof(self.profiles) + sys.getsizeof(self.donors)
                + 2*_CONTRIBUTION_ENTRIES*sys.getsizeof((None, None)) > _CONTRIBUTION_HEADER_BYTES):
            self.used = _CONTRIBUTION_BYTES

    def get(self, profile, key):
        slot = None
        try:
            if _contribution_payload_size(key, _CONTRIBUTION_BYTES-_CONTRIBUTION_HEADER_BYTES) is None:
                return _CONTRIBUTION_MISS
            for slot in self.profiles if profile else self.donors:
                if slot is not None and slot[0] == key:
                    return slot[1]
            return _CONTRIBUTION_MISS
        finally:
            slot = None

    def put(self, profile, key, value):
        count = self.profile_count if profile else self.donor_count
        if count >= _CONTRIBUTION_ENTRIES:
            return
        key_size = _contribution_payload_size(key, _CONTRIBUTION_BYTES-self.used)
        if key_size is None:
            return
        value_size = _contribution_payload_size(value, _CONTRIBUTION_BYTES-self.used-key_size)
        if value_size is None:
            return
        if profile:
            self.profiles[count] = (key, value)
            self.profile_count += 1
        else:
            self.donors[count] = (key, value)
            self.donor_count += 1
        self.used += key_size + value_size

    def clear(self):
        self.profiles.clear()
        self.donors.clear()
        self.used = self.profile_count = self.donor_count = 0


def _bounded_pressure_callback(original, cached, budget, left, right, data, bits):
    """The original angular add's V._work is already admitted at this entry."""
    custody = MV.current_custody(budget)
    if not MV._eligible(budget, custody):
        return original(left, right, data, bits)
    with budget.try_reserve(_CONTRIBUTION_BYTES, category='pressure-callback-contributions') as admitted:
        if not admitted:
            return original(left, right, data, bits)
        cache = None
        try:
            cache = _CallbackContributions()
            return cached(left, right, data, bits, cache)
        finally:
            if cache is not None:
                cache.clear()
            cache = None


def _pressure_partition_pieces(receiver, donors, wedges):
    minimum, maximum = receiver[0][0], receiver[-1][1]
    events = {}
    def insert(key, left, right, value):
        left, right = max(left, minimum), min(right, maximum)
        if right <= left:
            return
        events.setdefault(left, []).append((key, value))
        events.setdefault(right, []).append((key, None))
    for i, (left, right, entry, exit_) in enumerate(receiver):
        insert((-1, i), left, right, (entry, exit_))
    for i, (shape, low, high, coefficient) in enumerate(donors):
        for j, (left, right, entry, exit_) in enumerate(wedges(shape)):
            insert((i, j), left, right, (entry, exit_, low, high, coefficient))
    active, pieces = {}, []
    knots = sorted(events)
    for left, right in zip(knots, knots[1:]):
        for key, value in events[left]:
            if value is None:
                active.pop(key, None)
            else:
                active[key] = value
        receivers = [value for (i, _), value in active.items() if i == -1]
        if not receivers:
            continue
        rows = tuple(value for (i, _), value in sorted(active.items()) if i != -1)
        pieces.append((left, right, (receivers[0], rows)))
    return pieces


def _integrate_radial_pressure(poly, a, b, profiles, donors, rc, outer, gravity, *,
                               width, max_leaves, budget, midpoint_custody=None):
    """Exact receiver/donor radial pressure, then certified angular integration.

    donors are actual (polygon,bottom,top,g*density_difference*side_weight).
    Angular events retain every polygon-edge change. They are not a mesh or
    a thermal/material projection. All radii and split/overlap tests are exact.
    """
    if not poly:
        return (_ZERO_PAIR,)*3, 0
    count = len(poly)+sum(len(row[0]) for row in donors)
    inputs = (*a, *b, rc, outer, gravity, *(q for row in profiles for q in row),
              *(q for p in poly for q in p),
              *(q for shape, low, high, coefficient in donors for q in
                (*(v for p in shape for v in p), low, high, coefficient)))
    with budget.reserve(65536+2048*count, category='pressure-angular-partition'), V._work(inputs, budget, convert_values=False):
        receiver = _angular_wedges(poly)
        if not receiver:
            return (_ZERO_PAIR,)*3, 0
        pieces = _bounded_pressure_partition(receiver, donors, budget)
        normal = O._cross(a, b)
        constants = MV._chart_constants(a, b, normal)
        def evaluate_original(left, right, data, bits):
            edges, rows = data
            s, factors = _radial_chart_jets(a, b, normal, left, right, bits, constants)
            low, high, fixed, possible = _radial_interval_jets(s, left, right, *edges, rc, outer)
            if not possible:
                return (_JET_ZERO,)*3, True
            total = _JET_ZERO
            for bottom, top, rho, ptop, weight in profiles:
                x, y, selected, exists = _radial_interval_jets(s, left, right, *edges, bottom, top)
                if not exists:
                    continue
                value, ordered = _positive_interval_primitive(x, y,
                    lambda r: _jet_add(_jet_scale((_shared_cube := _jet_power(r, 3)), (ptop+gravity*rho*top)/3),
                                       _jet_scale(_jet_power(r, 4) if _jet_is_constant(r) else _jet_mul(_shared_cube, r),
                                                  -gravity*rho/4)))
                total = _jet_add(total, _jet_scale(value, weight))
                fixed &= selected and ordered
            for entry, exit_, bottom, top, coefficient in rows:
                x, y, selected, exists = _radial_interval_jets(s, left, right, entry, exit_, bottom, top)
                if not exists:
                    continue
                value, ordered = _donor_radial_pressure_grid(low, high, x, y)
                if not selected:
                    value = (_mul(value[0], (_ZERO, _ONE)), _ZERO_PAIR, _ZERO_PAIR)
                total = _jet_add(total, _jet_scale(value, coefficient))
                fixed &= selected and ordered
            return tuple(_jet_mul(factor, total) for factor in factors), fixed

        def evaluate_cached(left, right, data, bits, cache):
            key = saved = None
            try:
                edges, rows = data
                s, factors = _radial_chart_jets(a, b, normal, left, right, bits, constants)
                low, high, fixed, possible = _radial_interval_jets(s, left, right, *edges, rc, outer)
                if not possible:
                    return ((_JET_ZERO,) * 3, True)
                total = _JET_ZERO

                def profile_contribution(bottom, top, rho, ptop):
                    x, y, selected, exists = _radial_interval_jets(s, left, right, *edges, bottom, top)
                    if not exists:
                        return None
                    value, ordered = _positive_interval_primitive(x, y, lambda r: _jet_add(_jet_scale((_shared_cube := _jet_power(r, 3)), (ptop+gravity*rho*top)/3),
                                       _jet_scale(_jet_power(r, 4) if _jet_is_constant(r) else _jet_mul(_shared_cube, r),
                                                  -gravity*rho/4)))
                    return (value, selected, ordered)
                for bottom, top, rho, ptop, weight in profiles:
                    key = (bottom, top, rho, ptop)
                    saved = cache.get(True, key)
                    if saved is _CONTRIBUTION_MISS:
                        saved = profile_contribution(*key)
                        cache.put(True, key, saved)
                    if saved is None:
                        continue
                    value, selected, ordered = saved
                    total = _jet_add(total, _jet_scale(value, weight))
                    fixed &= selected and ordered

                def donor_contribution(entry, exit_, bottom, top):
                    x, y, selected, exists = _radial_interval_jets(s, left, right, entry, exit_, bottom, top)
                    if not exists:
                        return None
                    value, ordered = _donor_radial_pressure_grid(low, high, x, y)
                    if not selected:
                        value = (_mul(value[0], (_ZERO, _ONE)), _ZERO_PAIR, _ZERO_PAIR)
                    return (value, selected, ordered)
                for entry, exit_, bottom, top, coefficient in rows:
                    key = (entry, exit_, bottom, top)
                    saved = cache.get(False, key)
                    if saved is _CONTRIBUTION_MISS:
                        saved = donor_contribution(*key)
                        cache.put(False, key, saved)
                    if saved is None:
                        continue
                    value, selected, ordered = saved
                    total = _jet_add(total, _jet_scale(value, coefficient))
                    fixed &= selected and ordered
                return (tuple((_jet_mul(factor, total) for factor in factors)), fixed)
            finally:
                key = saved = None

        def evaluate(left, right, data, bits):
            return _bounded_pressure_callback(evaluate_original, evaluate_cached, budget, left, right, data, bits)
        def coefficients(data):
            edges, rows = data
            return (*a, *b, rc, outer, gravity, *(q for row in profiles for q in row),
                    *(q for edge in edges if edge is not None for q in edge),
                    *(q for entry, exit_, low, high, coefficient in rows for q in
                      (*(v for edge in (entry, exit_) if edge is not None for v in edge), low, high, coefficient)))
        midpoint = None
        if midpoint_custody is None:
            midpoint_custody = MV.current_custody(budget)
        if midpoint_custody is not None:
            def midpoint(middle, data, bits):
                return MV.attempt_pressure_midpoint(middle, middle, data, bits, a=a, b=b, normal=normal,
                    profiles=profiles, rc=rc, outer=outer, gravity=gravity,
                    refused=PressureCouplingRefused, budget=budget, custody=midpoint_custody, constants=constants)
        return _integrate_angular(tuple(pieces), evaluate, coefficients, width=width,
                                  max_leaves=max_leaves, budget=budget, midpoint=midpoint)


def _pressure(profile, radius, gravity):
    for bottom, top, rho, pressure in profile:
        if bottom <= radius <= top:
            return pressure+rho*gravity*(top-radius)
    raise PressureCouplingRefused('radial pressure evaluation outside prescribed support')


def _radial_linear_mean(points, radial, normal, *, rc=_ZERO):
    """Triangle mean of (r-rc^3/r^2)*(normal cross x), with Hessian bound.

    The linear Taylor term integrates exactly to zero about the centroid.
    ||H(r*l.x)|| <= 3||l||; ||H((l.x)/r^2)|| <= 14||l||/r^3.
    L1 coefficient norms give rational upper bounds without another square root.
    """
    centre = tuple(sum(p[j] for p in points)/3 for j in range(3))
    r = _sqrt(O._dot(centre, centre), 96)
    moment = O._cross(normal, centre)
    # Plan40A G7: one displacement per point, preserving sum order.
    variance = sum(O._dot(offset, offset) for offset in (_minus(p, centre) for p in points))/12
    factor = r[0]-rc**3/r[0]**2, r[1]-rc**3/r[1]**2
    result = []
    for j, value in enumerate(moment):
        norm = sum(abs(normal[k]) for k in range(3) if k != j)
        remainder = norm*(3+14*rc**3/radial[0]**3)*variance/2
        mean = _scale(factor, value)
        result.append((mean[0]-remainder, mean[1]+remainder))
    return tuple(result)


def _ray_length(planes, points, radial, bottom, top):
    """Enclose radial length of [x,outward] intersect one box and one shell."""
    rlo, rhi = radial
    entry = (_ONE, _ONE); exit_ = (top/rhi, top/rlo)
    entry = (max(entry[0], bottom/rhi), max(entry[1], bottom/rlo))
    for plane in planes:
        values = tuple(O._dot(plane[:3], p) for p in points)
        interval = min(values), max(values)
        if interval == (0, 0):
            if plane[3] < 0:
                return _ZERO, _ZERO
        elif interval[0] > 0:
            cap = _divide(Q(plane[3]), interval)
            exit_ = min(exit_[0], cap[0]), min(exit_[1], cap[1])
        elif interval[1] < 0:
            cap = _divide(Q(plane[3]), interval)
            entry = max(entry[0], cap[0]), max(entry[1], cap[1])
        else:
            return _ZERO, max(_ZERO, top-max(bottom, rlo))
    low = max(_ZERO, exit_[0]-entry[1])*rlo
    high = max(_ZERO, exit_[1]-entry[0])*rhi
    return min(low, top-bottom), min(high, top-bottom)


def _wall_sides(contact):
    """A box ending on the wall owns just its own half of the trace."""
    return (contact,) if contact is not None else (0, 1)


def wall_integrals(first, second, profiles, cells, densities, owned_box, *, gravity,
                   support_radius, width, max_leaves, budget):
    """Bound current-minus-archived global torque and current owned wall torque.

    Profiles are exact (bottom radius, top radius, density, top pressure) rows,
    left then right. This kernel has no authority to invent an ownership map.
    Its issued high-level caller supplies the actual disjoint funded grid.
    """
    a, b = tuple(map(Q, first)), tuple(map(Q, second))
    gravity, rc, width = Q(gravity), Q(support_radius), Q(width)
    active = []
    for cell, density in zip(cells, densities):
        poly, side = wall_polygon(cell, a, b)
        if poly:
            sides = tuple((s, _HALF) for s in _wall_sides(side))
            active.append((cell, Q(density), poly, sides, O._box_planes(cell)))
    native_poly, native_side = wall_polygon(owned_box, a, b)
    owned_sides = _wall_sides(native_side)
    allowance = width/max(1, len(active)+1)
    delta = [_ZERO_PAIR for _ in range(3)]
    leaves = 0
    for cell, density, poly, sides, _ in active:
        def anomaly(points, radial, moment):
            difference = _ZERO_PAIR
            for side, weight in sides:
                old = _density_range(profiles[side], radial)
                difference = _add(difference, _scale((density-old[1], density-old[0]), weight))
            if difference[0] == difference[1]:
                average = _radial_linear_mean(points, radial, O._cross(a, b), rc=rc)
                return tuple(_scale(v, -gravity*difference[0]/3) for v in average)
            kernel = radial[0]-rc**3/radial[0]**2, radial[1]-rc**3/radial[1]**2
            return tuple(_scale(_mul(_mul(difference, kernel), v), -gravity/3) for v in moment)
        bounded, used = _integrate(poly, a, b, anomaly, width=allowance, max_leaves=max_leaves, budget=budget)
        delta = [_add(v, w) for v, w in zip(delta, bounded)]; leaves += used
    def pressure(points, radial, moment):
        base = [_ZERO_PAIR for _ in range(3)]
        centre = tuple(sum(p[j] for p in points)/3 for j in range(3))
        linear = O._cross(O._cross(a, b), centre)
        average = _radial_linear_mean(points, radial, O._cross(a, b))
        for side in owned_sides:
            profile = profiles[side]
            row = next((row for row in profile if row[0] <= radial[0] and row[1] >= radial[1]), None)
            if row is not None:
                _, top, rho, ptop = row
                for j in range(3):
                    constant = (ptop+gravity*rho*top)*linear[j]/2
                    base[j] = _add(base[j], _add((constant, constant), _scale(average[j], -gravity*rho/2)))
            else:
                interval = _pressure(profile, radial[1], gravity)/2, _pressure(profile, radial[0], gravity)/2
                base = [_add(v, _mul(interval, w)) for v, w in zip(base, moment)]
        changed = _ZERO_PAIR
        for _, density, _, sides, planes in active:
            for side, weight in sides:
                if side not in owned_sides:
                    continue
                for bottom, top, rho, _ in profiles[side]:
                    if density == rho:
                        continue
                    length = _ray_length(planes, points, radial, bottom, top)
                    changed = _add(changed, _scale(length, gravity*weight*(density-rho)))
        return tuple(_scale(_add(v, _mul(changed, w)), -1) for v, w in zip(base, moment))
    removed, used = _integrate(native_poly, a, b, pressure, width=allowance,
                                max_leaves=max_leaves, budget=budget)
    return tuple(delta), removed, leaves+used


def reference_torque(native, lift):
    """The SAME native discrete pressure reaction, in actual plate virtual work."""
    if native._pressure_reference is None:
        return np.zeros((2, 3))
    reaction = _factored_scale(native._pressure_reference['reaction'].reshape(-1, 3),
        (native._eta0, native._scales.velocity_m_s, native._scales.length_m), (), 'reference reaction')
    return np.einsum('aij,ij->a', lift._full, reaction).reshape(2, 3)


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class OwnedPressureCorrection:
    _snapshot: RegionalMechanicalSnapshot
    _resource: object

    def __init__(self, *args, **kwargs):
        raise TypeError('OwnedPressureCorrection is issued from current funded collar state')

    @property
    def correction_id(self):
        return self._snapshot.result_id

    def descriptor(self):
        return dict(correction_id=self.correction_id, **self._snapshot.descriptor())

    def array(self, name):
        return self._snapshot.array(name)

    def arrays(self):
        return {k: self._snapshot.array(k) for k in self._snapshot.array_names}


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class RadialGravityField:
    _snapshot: RegionalMechanicalSnapshot
    _resource: object

    def __init__(self, *args, **kwargs):
        raise TypeError('RadialGravityField is issued from the actual physical volume map')

    @property
    def field_id(self):
        return self._snapshot.result_id

    def descriptor(self):
        return dict(field_id=self.field_id, **self._snapshot.descriptor())

    def array(self):
        return self._snapshot.array('gravity_m_s2')


def radial_gravity_field(collar, datum, *, budget):
    """Actual sphere-centred constant-magnitude gravity at native Gauss points.

    Directions vary spatially. The evolution consumer multiplies them by the
    CURRENT density every mechanics endpoint, not by an admission density.
    """
    plan = collar.descriptor()
    native = collar._native
    binding = collar._map.record()
    source = native._radial_constitutive
    with budget.reserve(65536+1024*native._n*27, category='owned-radial-gravity'):
        # These are the same declared Gauss points used by the native source;
        # no mechanical solve/operator needs to exist before gravity is issued.
        coordinates = source.array('local_position_m')
        points = collar._origin+coordinates@collar._basis.T
        radius = np.linalg.norm(points, axis=-1)
        gravity = (-datum.gravity_m_s2*points/radius[..., None])@collar._basis
        snapshot = RegionalMechanicalSnapshot(dict(schema='atlas.owned-radial-gravity.v1',
            native_plan_id=native.plan_id, volume_map_id=plan['volume_map_id'],
            embedding=binding['embedding'], datum=datum.record(), datum_id=datum.datum_id,
            rule='local components of -g*x/|x| at actual native volume quadrature; current density is not cached'),
            dict(gravity_m_s2=gravity, physical_position_m=points))
        out = object.__new__(RadialGravityField)
        object.__setattr__(out, '_snapshot', snapshot)
        object.__setattr__(out, '_resource', budget)
        lease = budget.reserve(8192+2*snapshot.nbytes, category='owned-radial-gravity-retained')
        lease.__enter__()
        weakref.finalize(out, lease.__exit__, None, None, None)
        return out


def owned_pressure_correction(sphere, moving, support, base_port, funding, collar, state,
                              *, max_torque_width_n_m, max_leaves, budget):
    """Current fixed-grid density replaces its archived source, spatially.

    The unextracted CSG remainder retains the supplied source geometry/field.
    Rotated or thermally changed remainder needs a new current geometry/field
    producer; this function never treats a fresh funding record as its advance.
    """
    from atlas_tectonics.integration import material as M
    from atlas_tectonics.materials.constitutive import boussinesq_response
    M.bound_moving(moving, sphere)
    funded, plan = funding.descriptor(), collar.descriptor()
    binding = dict(sphere_state_id=sphere.state_id, network_id=sphere.network.network_id,
                   material_id=sphere.material.material_id, moving_id=moving.moving_id)
    native, datum = collar._native, base_port.datum
    material = native._material
    count = math.prod(collar.cells)
    with budget.reserve(262144+16384*(count+support.edges)+8*len(base_port._record)+16*count,
                        category='owned-pressure-source'):
        fields, mass, temperature = collar._fields(state, _caloric=True)
        cells = collar.cell_geometries()
        if [c.record() for c in cells] != funded['cell_geometries']:
            raise PressureCouplingRefused('current cell geometry differs from the funded CSG exclusion union')
        with _component_workspace(collar.cells, len(native._composition), budget) as (scratch, _scratch_owner):
            composition = _component_sum(fields['component_mass_kg'], out=np.empty(collar.cells),
                                         scratch=scratch, weights=native._composition)
            np.divide(composition, mass, out=composition)
            del scratch, _scratch_owner
        response = boussinesq_response(material, temperature, composition, np.zeros(3),
                                      np.zeros((*collar.cells, 3)), budget=budget)
        density = material.density_kg_m3+response['density_anomaly_kg_m3']
        # Actual cell-centred constitutive evaluation; never a whole-patch mean.
        density = tuple(Q(float(v)) for v in density.flat)
        for c in cells:
            low, high = c.radial_bounds_squared_m2
        inner = [c for i, c in enumerate(cells) if all(s.start <= int(j) < s.stop
                 for s, j in zip(collar._inner, np.unravel_index(i, collar.cells)))]
        owned = V.CartesianCell(tuple(min(c.lower_m[j] for c in inner) for j in range(3)),
            tuple(max(c.upper_m[j] for c in inner) for j in range(3)), inner[0].origin_m,
            inner[0].basis, budget=budget)
        rows = base_port.record()['layer_rows']
        offsets = base_port.layer_offsets
        profiles = [tuple(tuple(PH._rational(row[k]) for k in
                    ('bottom_radius_m', 'top_radius_m', 'effective_density_kg_m3', 'pressure_top_pa'))
                    for row in rows[int(offsets[i]):int(offsets[i+1])]) for i in range(base_port.points)]
        order = {p: i for i, p in enumerate(sphere.network.plate_ids)}
        delta = [[_ZERO_PAIR for _ in range(3)] for _ in order]
        removed = [[_ZERO_PAIR for _ in range(3)] for _ in order]
        total_leaves = 0
        outer = V.CartesianCell(tuple(min(c.lower_m[j] for c in cells) for j in range(3)),
            tuple(max(c.upper_m[j] for c in cells) for j in range(3)), cells[0].origin_m,
            cells[0].basis, budget=budget)
        edges = [e for e in range(support.edges) if wall_polygon(outer, support.start[e], support.end[e])[0]]
        width = Q(max_torque_width_n_m)/max(1, len(edges))
        for e in edges:
            d, w, leaves = wall_integrals(support.start[e], support.end[e], profiles[2*e:2*e+2],
                cells, density, owned, gravity=datum.gravity_m_s2, support_radius=datum.support_radius_m,
                width=width, max_leaves=max_leaves, budget=budget)
            total_leaves += leaves
            for side, sign in ((0, 1), (1, -1)):
                plate = order[support.plates[e][side]]
                delta[plate] = [_add(a, _scale(b, sign)) for a, b in zip(delta[plate], d)]
                removed[plate] = [_add(a, _scale(b, sign)) for a, b in zip(removed[plate], w)]
        def project(bounds):
            values = np.asarray([[float((a+b)/2) for a, b in row] for row in bounds])
            residual = [[V._encoded(Q(float(value))-(a+b)/2) for value, (a, b) in zip(row, exact)]
                        for row, exact in zip(values, bounds)]
            return values, residual
        def encode(bounds):
            return [[list(map(V._encoded, pair)) for pair in row] for row in bounds]
        exact_combined = [[(a[0]-b[1], a[1]-b[0]) for a, b in zip(da, re)]
                          for da, re in zip(delta, removed)]
        projections = {name: project(bounds) for name, bounds in
            (('density_update_torque_n_m', delta), ('removed_wall_torque_n_m', removed),
             ('physical_exterior_correction_n_m', exact_combined))}
        arrays = {name: pair[0] for name, pair in projections.items()}
        arrays['current_cell_density_kg_m3'] = np.asarray(list(map(float, density))).reshape(collar.cells)
        metadata = dict(schema='atlas.owned-radial-pressure-correction.v1', source=binding,
            base_port_id=base_port.port_id, support_id=support.support_id, datum_id=datum.datum_id,
            funding_id=funding.funding_id, collar_plan_id=collar.plan_id, collar_state_id=state.result_id,
            native_state_id=state.native_state.result_id, time_s=state.native_state.descriptor()['time_s'],
            native_plan_id=native.plan_id, plate_ids=list(sphere.network.plate_ids),
            volume_map_id=plan['volume_map_id'], owned_box=owned.record(),
            density_update_bounds_n_m=encode(delta), removed_wall_bounds_n_m=encode(removed),
            physical_exterior_correction_bounds_n_m=encode(exact_combined),
            binary64_minus_enclosure_midpoint_n_m={name: pair[1] for name, pair in projections.items()},
            request=dict(max_torque_width_n_m=V._encoded(Q(max_torque_width_n_m)), max_leaves=max_leaves),
            integration_leaves=total_leaves, source_shadow='old owned density subtracted before current density added',
            remainder='unchanged source cone/shell minus the exact funded cell exclusion union',
            pressure='hydrostatic force reference, not solved material mean stress',
            partition='b_exterior=b_D1+delta_density-actual_owned_wall; native Q1 reference counterterm is separate',
            owned_wall_coplanar_rule='side-half-weight',
            scope='current fixed-grid material; unchanged exterior CSG geometry and source field only')
        snapshot = RegionalMechanicalSnapshot(metadata, arrays)
        out = object.__new__(OwnedPressureCorrection)
        object.__setattr__(out, '_snapshot', snapshot)
        object.__setattr__(out, '_resource', budget)
        lease = budget.reserve(8192+2*snapshot.nbytes, category='owned-pressure-retained')
        lease.__enter__()
        weakref.finalize(out, lease.__exit__, None, None, None)
        return out
