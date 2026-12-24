"""Certified disk/polygon first moments using oriented lines and circular arcs.

The supplied polygon and all its temporal jets share one orthonormal chart
whose origin is the disk centre. No sampling, angle approximation or full-disk
substitution is used. Unproved line/circle topology raises the existing Branch
exception for the caller's original bounded enclosure/refinement.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import contextmanager
from decimal import Decimal, localcontext
from fractions import Fraction as Q

from atlas_tectonics.integration.coupling.q2_directed import _Branch
from . import volume as V

METHOD='disk-polygon-first-moment:oriented-line-arc-jets-v1'


def _sqrt(value,J):
    if value==J.z:
        return J.z
    coefficients=[J.I.sqrt(value[0])]
    denominator=J.I.mul(J.I.point(2),coefficients[0])
    for k in range(1,len(value)):
        tail=J.zero
        for i in range(1,k):
            tail=J.I.add(tail,J.I.mul(coefficients[i],coefficients[k-i]))
        coefficients.append(J.I.div(J.I.sub(value[k],tail),denominator))
    return tuple(coefficients)


def _dot(a,b,J):
    return J.add(J.mul(a[0],b[0]),J.mul(a[1],b[1]))


def _ordered(a,b,J):
    difference=J.sub(b,a)
    if difference==J.z or difference[0][0]>0:
        return a,b
    if difference[0][1]<0:
        return b,a
    raise _Branch()


def _roots(a,b,r2,J,edge,dot_a,dot_b):
    """Return ordered infinite-line intersections, or None if no crossings.

    ``edge`` is this edge's radius-free [d, A, B] table, filled on first use;
    ``dot_a``/``dot_b`` return the endpoints' cached squared lengths.
    """
    if not edge:
        d=tuple(J.sub(y,x) for x,y in zip(a,b))
        edge+=(d,_dot(d,d,J))
    d,A=edge[:2]
    if A==J.z:
        return None
    if A[0][0]<=0:
        raise _Branch()
    if len(edge)==2:
        edge.append(J.scale(_dot(a,d,J),2))
    B=edge[2]
    C=J.sub(dot_a(),J.constant(r2))
    D=J.sub(J.mul(B,B),J.scale(J.mul(A,C),4))
    if D==J.z or D[0][1]<0:
        return None  # Tangency changes no two-dimensional first moment.
    if D[0][0]<=0:
        raise _Branch()
    # Exact endpoint roots must not be re-created by cancelling rounded roots.
    if C==J.z:
        return _ordered(J.z,J.div(J.neg(B),A),J)
    if J.sub(dot_b(),J.constant(r2))==J.z:
        return _ordered(J.constant(1),J.div(C,A),J)
    root=_sqrt(D,J);denominator=J.scale(A,2)
    return J.div(J.sub(J.neg(B),root),denominator),J.div(J.add(J.neg(B),root),denominator)


def _clamp_root(root,J):
    """Position relative to [0,1], proved for the complete temporal interval."""
    if root==J.z or root[0][1]<0:
        return J.z,False
    one=J.constant(1)
    if root==one or root[0][0]>1:
        return one,False
    if root[0][0]>0 and root[0][1]<1:
        return root,True
    raise _Branch()


def _squared_norm_value(point,J):
    """Exact coordinate-box square enclosure; do not multiply x independently.

    This is only a value bound. The supplied physical coordinate derivative
    jets remain unchanged in every circle/root construction.
    """
    total=J.zero
    for coordinate in point:
        lo,hi=coordinate[0]
        left=J.I.mul((lo,lo),(lo,lo));right=J.I.mul((hi,hi),(hi,hi))
        lower=J.I.point(0)[0] if lo<=0<=hi else min(left[0],right[0])
        total=J.I.add(total,(lower,max(left[1],right[1])))
    return total


def _endpoint_root_positions(a,b,r2,roots,J):
    """Ordered quadratic roots from WHOLE-interval endpoint signs.

    With positive length squared, an inside start and outside end imply
    lower<0<upper<=1; reversed signs imply0<=lower<1<upper. The non-inside
    endpoint may lie exactly on the circle. This can certify
    topology when subtractive root arithmetic straddles an endpoint. Only
    the value enclosure is intersected with[0,1]; every derivative and the
    actual on-circle root are retained. Uncertain inward endpoints decline.
    """
    delta=tuple(J.sub(y,x) for x,y in zip(a,b))
    if _squared_norm_value(delta,J)[0]<=0:
        return None
    start=J.I.sub(_squared_norm_value(a,J),J.I.point(r2))
    end=J.I.sub(_squared_norm_value(b,J),J.I.point(r2))
    if start[1]<0 and end[0]>=0:
        interior=1
    elif start[0]>=0 and end[1]<0:
        interior=0
    else:
        return None
    root=roots[interior]
    pair=max(root[0][0],J.I.point(0)[0]),min(root[0][1],J.I.point(1)[1])
    bounded=(pair,*root[1:])
    return (J.z,False,bounded,True) if interior==1 else (bounded,True,J.constant(1),False)


def _segment_box_outside(a,b,r2,arena):
    """Separation of the WHOLE segment from the disk's open interior.

    Endpoint-outside alone is insufficient. The complete interval endpoint
    hull contains every chord point at every time, so its exact minimum
    squared distance is a valid lower bound. For a positive-radius disk,
    equality can only add a tangent point, not an interior line portion.
    Its existing directed radial arc is therefore still the correct term.
    A lower bound below the radius remains undecided, however small the gap.
    """
    bounds=tuple((min(Q(x[0][0]),Q(y[0][0])),max(Q(x[0][1]),Q(y[0][1])))
                 for x,y in zip(a,b))
    with V._work((r2,*(q for pair in bounds for q in pair)),arena.resource,pairs=8, convert_values=False):
        arena.work(32)
        lower=sum((lo*lo if lo>0 else hi*hi if hi<0 else Q(0) for lo,hi in bounds),Q(0))
        return r2>0 and lower>=r2


@contextmanager
def _rectangle_coordinate_jets(polygon,coordinates,J,arena):
    """Intersect issued rectangle-coordinate authority with every jet term.

    The optional coordinates are exact bounds in THIS centred disk chart.
    An active ('rectangle',axis,end) tag certifies a fixed coordinate, not a
    nearby value. Untagged/unsupported identities retain their input jets.
    """
    if coordinates is None:
        yield polygon
        return
    bits=sum(V._bits(q) for pair in coordinates for q in pair)
    # The input polygon/identities remain borrowed. Charge the four exact
    # coordinate conversions, new constant/intersection jets and point/tuple
    # containers while the tightened polygon is live; never retain a cache.
    size=4096+128*bits+512*(4+2*len(polygon))*len(J.z)
    with arena.resource.reserve(size,category='circular-fixed-coordinate-jets'):
        authority=tuple(tuple(J.constant(q) for q in pair) for pair in coordinates)
        work_count = 2 * len(J.z)
        result=[]
        for point in polygon:
            if len(point) < 3:
                result.append(point)
                continue
            j0, j1 = point[0], point[1]
            changed = False
            for tag in point[2]:
                if type(tag) is tuple and len(tag) == 3 and tag[0] == 'rectangle':
                    axis, end = tag[1], tag[2]
                    if type(axis) is int and type(end) is int and (axis == 0 or axis == 1) and (end == 0 or end == 1):
                        arena.work(work_count)
                        auth = authority[axis][end]
                        cur = j0 if axis == 0 else j1
                        tightened = tuple((a[0] if a[0] >= b[0] else b[0], a[1] if a[1] <= b[1] else b[1])
                                          for a, b in zip(cur, auth, strict=False))
                        if axis == 0:
                            j0 = tightened
                        else:
                            j1 = tightened
                        changed = True
            result.append((j0, j1, *point[2:]) if changed else point)
        yield tuple(result)


def annular_first_moments(polygon,outer_r2,inner_r2,J,arena,*,fixed_axis_coordinates=None):
    """Return (outer, inner): jets of integral (x,y) dA on each disk intersection.

    ``polygon`` contains pairs of coordinate jets of a CCW polygon. Optional
    issued rectangle tags may use exact ``fixed_axis_coordinates`` in this
    centred chart; all other incidence tags are ignored. The caller proves
    simplicity/orientation and performs time integration, including its
    original error/leaf ceilings. The first moment of a full circle is zero,
    so each exterior edge portion may use its oriented radial-projection arc
    without an atan or winding branch. Annular moments are outer-inner, not
    disk area.

    One pass serves both radii. The polygon is tightened once; radius-free
    vertex lengths, their roots and edge (d, A, B) products are kept in
    tables filled on first use. Each radius runs the single-disk edge loop
    with its own charges, and the skipped second tightening's work units are
    charged where that tightening ran.
    """
    radii=(Q(outer_r2),Q(inner_r2))
    if len(polygon)<3 or all(r2<=0 for r2 in radii):
        return (J.z,J.z),(J.z,J.z)
    order=len(J.z)-1
    results=[];ran=False;before=arena.work_units
    with _rectangle_coordinate_jets(polygon,fixed_axis_coordinates,J,arena) as polygon, \
            arena.resource.reserve(65536+384*(order+1)**2,category='circular-first-moment-jets'):
        tightening=arena.work_units-before
        points=tuple(raw[:2] for raw in polygon)
        dots=[None]*len(points);norms=[None]*len(points);edges=[[] for _ in points]

        def dot(i):
            if dots[i] is None:
                dots[i]=_dot(points[i],points[i],J)
            return dots[i]

        def norm(i):
            if norms[i] is None:
                norms[i]=_sqrt(dot(i),J)
            return norms[i]

        for r2 in radii:
            if r2<=0:
                results.append((J.z,J.z))
                continue
            if ran and tightening:
                arena.work(tightening)  # the second tightening this pass skips
            ran=True
            results.append(_disk_first_moments(points,r2,J,arena,order,dot,norm,edges))
    return tuple(results)


def _disk_first_moments(points,r2,J,arena,order,dot,norm,edges):
    """One disk's edge loop over the shared vertex/edge tables."""
    radius = _sqrt(J.constant(r2), J)
    jz = J.z
    total0, total1 = jz, jz
    n = len(points)
    r2_third = r2 / 3
    one_sixth = Q(1, 6)
    one_jet = J.constant(1)
    work_edge = 128 * (order + 1) ** 2
    work_branch = 32 * (order + 1) ** 2
    j_add, j_sub, j_mul, j_div, j_scale = J.add, J.sub, J.mul, J.div, J.scale

    def project(point, on_circle, index):
        if on_circle:
            return point
        length = _sqrt(_dot(point, point, J), J) if index is None else norm(index)
        scale = j_div(radius, length)
        return j_mul(point[0], scale), j_mul(point[1], scale)

    def arc(a, b, ia, ib, a_circle=False, b_circle=False):
        nonlocal total0, total1
        a, b = project(a, a_circle, ia), project(b, b_circle, ib)
        total0 = j_add(total0, j_scale(j_sub(b[1], a[1]), r2_third))
        total1 = j_add(total1, j_scale(j_sub(a[0], b[0]), r2_third))

    def line(a, b):
        nonlocal total0, total1
        cross = j_sub(j_mul(a[0], b[1]), j_mul(a[1], b[0]))
        total0 = j_add(total0, j_scale(j_mul(cross, j_add(a[0], b[0])), one_sixth))
        total1 = j_add(total1, j_scale(j_mul(cross, j_add(a[1], b[1])), one_sixth))

    for i in range(n):
        j = (i + 1) % n
        arena.work(work_edge)
        a, b = points[i], points[j]
        if a == b:
            continue
        # A disk is convex: complete endpoint enclosures inside the
        # closed disk certify the complete segment, even if its length
        # vanishes or two exact-equal endpoints have distinct interval
        # representations. Retain both representations and their line
        # integral; do not infer equality or attempt unnecessary roots.
        if dot(i)[0][1] <= r2 and dot(j)[0][1] <= r2:
            line(a, b)
            continue
        # A short/collapsing exterior edge needs no line-circle roots.
        # Prove complete chord separation, not merely outside endpoints;
        # keep its directed arc and all distinct endpoint jets unchanged.
        if _segment_box_outside(a, b, r2, arena):
            arc(a, b, i, j)
            continue
        roots = _roots(a, b, r2, J, edges[i], lambda ii=i: dot(ii), lambda jj=j: dot(jj))
        if roots is None:
            arc(a, b, i, j)
            continue
        try:
            lo, lo_circle = _clamp_root(roots[0], J)
            hi, hi_circle = _clamp_root(roots[1], J)
        except _Branch:
            arena.work(work_branch)
            positions = _endpoint_root_positions(a, b, r2, roots, J)
            if positions is None:
                raise
            lo, lo_circle, hi, hi_circle = positions
        if lo == hi:
            arc(a, b, i, j)
            continue
        delta = edges[i][0]  # _roots filled it: the same b-a jets
        if lo == jz:
            start, i_start = a, i
        elif lo == one_jet:
            start, i_start = b, j
        else:
            start, i_start = (j_add(a[0], j_mul(lo, delta[0])), j_add(a[1], j_mul(lo, delta[1]))), None
        if hi == jz:
            end, i_end = a, i
        elif hi == one_jet:
            end, i_end = b, j
        else:
            end, i_end = (j_add(a[0], j_mul(hi, delta[0])), j_add(a[1], j_mul(hi, delta[1]))), None
        if lo != jz:
            arc(a, start, i, i_start, b_circle=lo_circle)
        line(start, end)
        if hi != one_jet:
            arc(end, b, i_end, j, a_circle=hi_circle)
    return (total0, total1)


def _dec(value):
    if type(value) is Decimal:
        return value
    if type(value) is int:
        return Decimal(value)
    return Decimal(int(value.numerator)) / Decimal(int(value.denominator))


def _atan(x):
    """80-digit Decimal arctan via four exact half-angle reductions (no pi constant)."""
    one = Decimal(1)
    z = x
    for _ in range(4):
        z = z / (one + (one + z * z).sqrt())
    z2 = z * z
    power = z
    total = z
    for k in range(1, 43):
        power = -power * z2
        total += power / Decimal(2 * k + 1)
    return total * Decimal(16)


def _disk_moments_scalar(points, r2):
    zero = Decimal(0)
    one = Decimal(1)
    two = Decimal(2)
    three = Decimal(3)
    four = Decimal(4)
    six = Decimal(6)
    eight = Decimal(8)
    twelve = Decimal(12)
    twenty_four = Decimal(24)
    m0 = mx = my = mxx = mxy = myy = zero
    radius = r2.sqrt()

    def project(p):
        length = (p[0] * p[0] + p[1] * p[1]).sqrt()
        scale = radius / length
        return p[0] * scale, p[1] * scale, length

    def arc(p, q):
        nonlocal m0, mx, my, mxx, mxy, myy
        xp, yp, lp = project(p)
        xq, yq, lq = project(q)
        cross = p[0] * q[1] - p[1] * q[0]
        dot = p[0] * q[0] + p[1] * q[1]
        dtheta = two * _atan(cross / (lp * lq + dot))
        m0 += (r2 / two) * dtheta
        mx += (r2 / three) * (yq - yp)
        my += (r2 / three) * (xp - xq)
        i_sum = (r2 * r2 / four) * dtheta
        i_diff = (r2 / four) * (xq * yq - xp * yp)
        mxx += (i_sum + i_diff) / two
        myy += (i_sum - i_diff) / two
        mxy += (r2 / eight) * (yq * yq - yp * yp)

    def line(a, b):
        nonlocal m0, mx, my, mxx, mxy, myy
        cross = a[0] * b[1] - a[1] * b[0]
        m0 += cross / two
        mx += cross * (a[0] + b[0]) / six
        my += cross * (a[1] + b[1]) / six
        mxx += cross * (a[0] * a[0] + a[0] * b[0] + b[0] * b[0]) / twelve
        myy += cross * (a[1] * a[1] + a[1] * b[1] + b[1] * b[1]) / twelve
        mxy += cross * (two * a[0] * a[1] + a[0] * b[1] + b[0] * a[1] + two * b[1] * b[0]) / twenty_four

    n = len(points)
    for i in range(n):
        a = points[i]
        b = points[(i + 1) % n]
        if a == b:
            continue
        aa = a[0] * a[0] + a[1] * a[1]
        bb = b[0] * b[0] + b[1] * b[1]
        if aa <= r2 and bb <= r2:
            line(a, b)
            continue
        dx, dy = b[0] - a[0], b[1] - a[1]
        A = dx * dx + dy * dy
        if A == zero:
            continue
        B = a[0] * dx + a[1] * dy
        C = aa - r2
        D = B * B - A * C
        if D <= zero:
            arc(a, b)
            continue
        if C == zero:
            t0, t1 = zero, (-two * B) / A
        elif bb == r2:
            t0, t1 = one, C / A
        else:
            sq = D.sqrt()
            t0, t1 = (-B - sq) / A, (-B + sq) / A
        if t0 > t1:
            t0, t1 = t1, t0
        lo = zero if t0 < zero else t0
        hi = one if t1 > one else t1
        if lo >= hi:
            arc(a, b)
            continue
        start = a if lo == zero else (a[0] + lo * dx, a[1] + lo * dy)
        end = b if hi == one else (a[0] + hi * dx, a[1] + hi * dy)
        if lo > zero:
            arc(a, start)
        line(start, end)
        if hi < one:
            arc(end, b)
    return (m0, mx, my, mxx, mxy, myy)


def disk_annular_moments_scalar(polygon, outer_r2, inner_r2):
    """Return 80-digit Decimal (M_0, M_x, M_y, M_xx, M_xy, M_yy) on CCW polygon ∩ annulus.

    Coordinates are in the disk-centred chart without jets or ``_Branch``.
    """
    with localcontext() as ctx:
        ctx.prec = 80
        zero = Decimal(0)
        out_r2 = _dec(outer_r2)
        if len(polygon) < 3 or out_r2 <= zero:
            return (zero, zero, zero, zero, zero, zero)
        pts = tuple((_dec(p[0]), _dec(p[1])) for p in polygon)
        outer = _disk_moments_scalar(pts, out_r2)
        in_r2 = _dec(inner_r2)
        if in_r2 <= zero:
            return outer
        inner = _disk_moments_scalar(pts, in_r2)
        return tuple(o - i for o, i in zip(outer, inner, strict=True))
