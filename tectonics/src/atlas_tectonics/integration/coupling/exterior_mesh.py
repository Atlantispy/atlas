"""Source-bound conforming planar geometry for a spatial exterior heat solve.

Planar geometry is a NUMERICAL approximation, not replacement physical support.
The actual support remains cone/shell intersect Cartesian voxel minus the active
grid. Shared radial facets use the continuous Cartesian interpolant of |x|^2;
geometry error is certified against the curved/rotating physical support.
SPDX-License-Identifier: AGPL-3.0-only
"""
from dataclasses import dataclass, field
from contextlib import ExitStack, nullcontext
from contextvars import ContextVar
from fractions import Fraction as Q
import hashlib
import json
import math
import pickle
import weakref

from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import volume_bounds as B
from atlas_tectonics.integration.geometry import volume_overlap as O
from atlas_tectonics.integration.geometry import wall_measures as W
from atlas_shared.exact import filtered_predicates as _filtered
from atlas_shared.exact.exact_arithmetic import reduced_fraction
from atlas_shared.execution.budgets import _workspace
from atlas_tectonics._exact_runtime import selected
from atlas_tectonics.integration.resources import _permissive_json, canonical_json, json_sha256

_lib = selected.library()
_MPQ = None if _lib is None else _lib.mpq
_MPQ_ZERO = None if _MPQ is None else _MPQ(0)
_Q_ZERO = Q(0)
_GMP_EXACT = None if B._gmp is None else B._gmp._exact

# Pose width (c): the stored deviation sum is an outward bound with a short dyadic
# denominator, at most 2**-DEVIATION_STORED_BITS above the exact sum relative.
DEVIATION_STORED_BITS = 64

# Diagnostic-only, scoped owner; normal callers perform no witness work.
_OVERLAP_OWNER = ContextVar('thermal_overlap_owner', default=None)

def _stored_deviation(total, width):
    """Outward short bound of an exact nonnegative sum already checked against width."""
    return _round_stored_deviation(total, width)


def _round_stored_deviation(total, width):
    if total == 0:
        return total
    e = total.numerator.bit_length()-total.denominator.bit_length()
    if Q(2)**e > total:
        e -= 1
    quantum = Q(2)**(e-DEVIATION_STORED_BITS)
    return min(-((-total)//quantum)*quantum, width)


METHOD = 'continuous-cartesian-quadratic-interpolant-exact-mortar-v1'


def _hash(record):
    return json_sha256(record, _permissive_json)


def _enc(q):
    kind = type(q)
    if (_MPQ is not None and kind is _MPQ) or kind is Q:
        return [hex(q.numerator), hex(q.denominator)]
    if kind is int:
        return [hex(q), '0x1']
    q = Q(q)
    return [hex(q.numerator), hex(q.denominator)]


def _point(p):
    return [_enc(q) for q in p]


def resolve_physical_support(record, cell):
    """Expand one exact support declaration from losslessly shared tables.

    This is a record view, not new geometry or a physical admission. The issued
    record hash binds both references and complete table entries.
    """
    if type(record) is ExteriorMesh:
        return record.physical_support(cell)
    tables, refs = record['support_tables'], cell['physical_support']
    if 'differential_support_id' in refs:
        support = tables['differential_supports'][refs['differential_support_id']]
        component = next((r for r in support['components'] if r['logical_cell_id'] == refs['logical_cell_id']), None)
        return json.loads(json.dumps(dict(support=support, component=component), separators=(',', ':')))
    result = dict(voxel=tables['voxels'][refs['voxel_id']])
    if cell['kind'] == 'exterior':
        result.update(radial_layer=tables['radial_layers'][refs['radial_layer_id']],
                      original_cone=tables['cones'][refs['cone_id']],
                      trajectory_id=record['trajectory_id'])
    # Do not return aliases into the caller's record.
    return json.loads(json.dumps(result, separators=(',', ':')))


def _face_normal(ring):
    """Half the closed-ring sum of edge cross products, each evaluated once.

    Every component is the same built-in sum of the same edge terms in ring
    order as three separate passes over the ring would take, so the vector is
    unchanged for every numeric type.
    """
    if not ring:
        return 0, 0, 0
    nx = ny = nz = _MPQ_ZERO if (_MPQ is not None and type(ring[0][0]) is _MPQ) else 0
    ax, ay, az = ring[0]
    for bx, by, bz in ring[1:]:
        nx += ay*bz-az*by; ny += az*bx-ax*bz; nz += ax*by-ay*bx
        ax, ay, az = bx, by, bz
    bx, by, bz = ring[0]
    nx += ay*bz-az*by; ny += az*bx-ax*bz; nz += ax*by-ay*bx
    return nx/2, ny/2, nz/2


def _face_metrics(ring, plane=None):
    if len(ring) < 3:
        return None
    if plane is None:
        normal = _face_normal(ring)
        n0, n1, n2 = normal
        if not (n0 or n1 or n2):
            return None
        an0, an1, an2 = abs(n0), abs(n1), abs(n2)
        if an0 >= an1 and an0 >= an2:
            u, v = 1, 2
        elif an1 >= an2:
            u, v = 0, 2
        else:
            u, v = 0, 1
        zero = _MPQ_ZERO if (_MPQ is not None and (type(n0) is _MPQ or type(n1) is _MPQ or type(n2) is _MPQ)) else _Q_ZERO
    else:
        # The ring lies on plane, which gives the dropped coordinate of the centre.
        p0, p1, p2, p3 = plane
        ap0, ap1, ap2 = abs(p0), abs(p1), abs(p2)
        if ap0 >= ap1 and ap0 >= ap2:
            drop, u, v, pd, pu, pv = 0, 1, 2, p0, p1, p2
        elif ap1 >= ap2:
            drop, u, v, pd, pu, pv = 1, 0, 2, p1, p0, p2
        else:
            drop, u, v, pd, pu, pv = 2, 0, 1, p2, p0, p1
        a, b = ring[0], ring[1]
        au, av, bu, bv = a[u], a[v], b[u], b[v]
        mu = mv = weight2 = _MPQ_ZERO if (_MPQ is not None and type(au) is _MPQ) else _Q_ZERO
        for c in ring[2:]:
            cu, cv = c[u], c[v]
            signed2 = (bu-au)*(cv-av)-(bv-av)*(cu-au)
            weight2 += signed2
            mu += signed2*(au+bu+cu); mv += signed2*(av+bv+cv)
            bu, bv = cu, cv
        if not weight2:
            return None
        nd = -weight2/2 if drop == 1 else weight2/2
        denominator = 3*weight2
        cu, cv = mu/denominator, mv/denominator
        cd = (p3-pu*cu-pv*cv)/pd
        if drop == 0:
            return (nd, nd*p1/p0, nd*p2/p0), (cd, cu, cv)
        if drop == 1:
            return (nd*p0/p1, nd, nd*p2/p1), (cu, cd, cv)
        return (nd*p0/p2, nd*p1/p2, nd), (cu, cv, cd)
    # Twice each fan triangle's signed area: the /2 and /3 cancel into one exact division at the end.
    mx = my = mz = weight2 = zero
    a = ring[0]
    a0, a1, a2 = a
    au, av = a[u], a[v]
    b = ring[1]
    b0, b1, b2 = b
    bu, bv = b[u], b[v]
    for c in ring[2:]:
        c0, c1, c2 = c
        cu, cv = c[u], c[v]
        signed2 = (bu-au)*(cv-av)-(bv-av)*(cu-au)
        weight2 += signed2
        mx += signed2*(a0+b0+c0); my += signed2*(a1+b1+c1); mz += signed2*(a2+b2+c2)
        b0, b1, b2, bu, bv = c0, c1, c2, cu, cv
    if not weight2:
        return None
    denominator = 3*weight2
    return normal, (mx/denominator, my/denominator, mz/denominator)


def _cell_metrics(poly, arena, kernel=None, *, normals=None, normal_owner=None, moment=None,
                  want_centre=True, charge_volume=False):
    # A freshly clipped native polyhedron already owns the sorted vertices.
    points = poly.points if hasattr(poly, 'points') else B._points(poly)
    if not points:
        if normals is not None:
            normals.extend(None for _ in poly)
        return (_MPQ_ZERO if (_MPQ is not None and kernel is not None and kernel is not B) else _Q_ZERO), None
    # The native worker also supplies the volume predicate normally charged by _volume_exact.
    with (kernel._volume_lease(poly, arena) if charge_volume else
          (kernel or B)._arithmetic([q for p in points for q in p], arena.resource)):
        ox, oy, oz = points[0]
        zero = _MPQ_ZERO if (_MPQ is not None and (type(ox) is _MPQ or (kernel is not None and kernel is not B))) else _Q_ZERO
        # Six times each tetrahedron's volume: the /6 and /4 cancel into one exact division at the end.
        mx = my = mz = volume6 = zero
        for ring in poly:
            if len(ring) < 3:
                if normals is not None:
                    normals.append(None)
                continue
            ax, ay, az = ring[0]
            anchored = ax == ox and ay == oy and az == oz
            if anchored and normals is None:
                continue
            nx = ny = nz = _MPQ_ZERO if _MPQ is not None and type(ax) is _MPQ else 0
            dax, day, daz = ax-ox, ay-oy, az-oz
            bx, by, bz = ring[1]
            dbx, dby, dbz = bx-ax, by-ay, bz-az
            oxax, oyay, ozaz = ox+ax, oy+ay, oz+az
            for cx, cy, cz in ring[2:]:
                # Shifting both edges to a preserves the determinant against a-o.
                dcx, dcy, dcz = cx-ax, cy-ay, cz-az
                x, y, z = dby*dcz-dbz*dcy, dbz*dcx-dbx*dcz, dbx*dcy-dby*dcx
                if normals is not None:
                    nx += x
                    ny += y
                    nz += z
                part6 = 0 if anchored else dax*x+day*y+daz*z
                if part6:
                    volume6 += part6
                    mx += part6*(oxax+bx+cx); my += part6*(oyay+by+cy); mz += part6*(ozaz+bz+cz)
                bx, by, bz = cx, cy, cz
                dbx, dby, dbz = dcx, dcy, dcz
            if normals is not None:
                normal = (nx/2, ny/2, nz/2)
                if normal_owner is not None:
                    if kernel is None:
                        normal_owner.keep(normal, 1)
                    else:
                        normal = normal_owner.retain_values(normal, 1)
                normals.append(normal)
        if not volume6:
            return volume6/6, None
        if moment is not None:
            moment.extend((mx/24, my/24, mz/24))    # volume times centroid
        if not want_centre:
            return volume6/6, None
        denominator = 4*volume6
        return volume6/6, (mx/denominator, my/denominator, mz/denominator)


def _normalise_plane_sign(plane):
    p0, p1, p2, p3 = plane
    if (p0 or p1 or p2) < 0:
        return (-p0, -p1, -p2, -p3), -1
    return plane, 1


def _normalised_face(ring, gmp=None, *, normal=None):
    if normal is None:
        normal = _face_normal(ring)
    n0, n1, n2 = normal
    if not (n0 or n1 or n2):
        return None
    r0 = ring[0]
    plane, orientation = _normalise_plane_sign(
        O._plane(normal, n0*r0[0]+n1*r0[1]+n2*r0[2], gmp=gmp))
    # The directed area already gives each projected winding (xz reverses y).
    ap0, ap1, ap2 = abs(plane[0]), abs(plane[1]), abs(plane[2])
    if ap0 >= ap1 and ap0 >= ap2:
        u, v, signed = 1, 2, n0
    elif ap1 >= ap2:
        u, v, signed = 0, 2, -n1
    else:
        u, v, signed = 0, 1, n2
    poly = tuple([(p[u], p[v]) for p in ring])
    if signed < 0:
        poly = poly[::-1]
    # Geometric order: start at the least rotation, so a hole's cut follows its geometry, not the names upstream.
    least = min(poly)
    if poly.count(least) == 1:
        start = poly.index(least)
        if start:
            poly = poly[start:]+poly[:start]
    else:
        poly = min(poly[k:]+poly[:k] for k in range(len(poly)))
    return plane, orientation, poly


def _lines(poly):
    if not poly:
        return ()
    out = []
    ax, ay = poly[0]
    px, py = ax, ay
    for bx, by in poly[1:]:
        out.append((py-by, bx-px, px*by-py*bx))
        px, py = bx, by
    out.append((py-ay, ax-px, px*ay-py*ax))
    return tuple(out)


def _area(poly):
    if not poly:
        return _Q_ZERO
    ax, ay = poly[0]
    total = _MPQ_ZERO if (_MPQ is not None and (type(ax) is _MPQ or type(ay) is _MPQ)) else _Q_ZERO
    px, py = ax, ay
    for bx, by in poly[1:]:
        total += px*by-py*bx
        px, py = bx, by
    return (total+(px*ay-py*ax))/2


def _intersection_with_area(a, b, arena):
    """The clipped polygon and its exact area, or ((), None) when it has no positive area."""
    for line in _lines(b):
        arena.work(16+32*len(a))
        a = W._clip2(a, line, arena)
        if not a:
            break
    area = _area(a)
    return (a, area) if area > 0 else ((), None)


def _intersection(a, b, arena):
    return _intersection_with_area(a, b, arena)[0]


# A coordinate's float may be out by 2**-48 of itself. With any rounding direction that needs a margin of
# 36*2**-52 of the products' size and a floor for underflow. The limit keeps every product finite.
_LIMIT, _MARGIN, _FLOOR = 2.0**500, 2.0**-46, 2.0**-1068


def _near(q):
    low, high = _filtered.rational_bounds(q) or (0.0, math.inf)
    return low if (high-low)*2.0**48 <= abs(low) <= _LIMIT else None


class _Apart:
    """Prove cheaply that two polygons of one plane share no area; False only means undecided.

    They are convex, counterclockwise and in one projection (_normalised_face). Floats must put every
    corner of one beyond an edge of the other. A corner that ends that edge is exactly on its line, so
    neighbours that share an edge are settled too.
    """

    def __init__(self):
        self.names, self.at, self.rings = {}, [], {}

    def _ring(self, key, poly):
        ring = self.rings.get(key)
        if ring is None:
            ring = self.rings[key] = []
            for point in poly:
                name = self.names.setdefault(point, len(self.at))
                if name == len(self.at):
                    x, y = map(_near, point)
                    self.at.append(None if x is None or y is None else (x, y))
                ring.append(name)
        return ring

    def __call__(self, key_a, a, key_b, b):
        a, b = self._ring(key_a, a), self._ring(key_b, b)
        return self._beyond(b, a) or self._beyond(a, b)

    def _beyond(self, ring, corners):
        at = self.at
        for start, end in zip([ring[-1], *ring], ring, strict=False):
            if at[start] is None or at[end] is None:
                continue
            (x0, y0), (x1, y1) = at[start], at[end]
            dx, dy, sx, sy = x1-x0, y1-y0, abs(x1)+abs(x0), abs(y1)+abs(y0)
            for corner in corners:
                if corner == start or corner == end:
                    continue
                if at[corner] is None:
                    break
                x, y = at[corner]
                if not dx*(y-y0)-dy*(x-x0) < -(_MARGIN*(sx*(abs(y)+abs(y0))+sy*(abs(x)+abs(x0)))+_FLOOR):
                    break
            else:
                return True
        return False


def _subtract(poly, holes, arena):
    parts = [poly]
    for hole in holes:
        remaining = []
        for part in parts:
            inside = part
            for line in _lines(hole):
                arena.work(16+32*len(inside))
                l0, l1, l2 = line
                outside = W._clip2(inside, (-l0, -l1, -l2), arena)
                if _area(outside) > 0:
                    remaining.append(outside)
                arena.work(16+32*len(inside))
                inside = W._clip2(inside, line, arena)
                if not inside:
                    break
        parts = remaining
    return parts


def _unmatched_parts(poly, holes, matched_areas, arena, kernel=None):
    """Skip subtraction only after the group's disjointness proof completed.

    Every positive same-side overlap has already been refused by _assemble.
    Thus the opposite intersections of this entry are pairwise disjoint, and
    their exact areas may be added. Equal area leaves no positive-area face;
    all partial matches retain the original polygon subtraction/order. This
    helper alone is not an overlap validator for caller-authored holes.
    """
    arena.work(8*len(poly)+len(matched_areas)+2)
    with (kernel or B)._arithmetic([q for p in poly for q in p]+list(matched_areas), arena.resource):
        original = _area(poly)
        zero = _MPQ_ZERO if (kernel is not None and kernel is not B and _MPQ is not None) else _Q_ZERO
        covered = sum(matched_areas, zero)
        if covered == original:
            return ()
    return _subtract(poly, holes, arena)


def _ring3(plane, poly):
    """Lift a counterclockwise convex polygon that turns at every corner onto its plane.

    Mesh polygons are such: box faces are, and cutting one by a half-plane that leaves some area keeps it so.
    """
    p0, p1, p2, p3 = plane
    ap0, ap1, ap2 = abs(p0), abs(p1), abs(p2)
    if ap0 >= ap1 and ap0 >= ap2:
        drop, a0, a1 = 0, 1, 2
    elif ap1 >= ap2:
        drop, a0, a1 = 1, 0, 2
    else:
        drop, a0, a1 = 2, 0, 1
    ca0, ca1, cd = plane[a0], plane[a1], plane[drop]
    if (cd > 0) if drop == 1 else (cd < 0):
        poly = poly[::-1]
    if drop == 0:
        ring = tuple([((p3-ca0*u-ca1*v)/cd, u, v) for u, v in poly])
    elif drop == 1:
        ring = tuple([(u, (p3-ca0*u-ca1*v)/cd, v) for u, v in poly])
    else:
        ring = tuple([(u, v, (p3-ca0*u-ca1*v)/cd) for u, v in poly])
    start = ring.index(min(ring))
    return ring[start:]+ring[:start] if start else ring


def _candidate_pairs(entries, arena, keep=None):
    """Exact projected-box sweep; pairs retain the former (i,j) order.

    Only measure-zero touching boxes are rejected. Cached rational extents are
    search data, never replacement material support. Charge actual examined
    bounds/pairs and clipping work separately, not 64 times every possible
    coplanar pair before the rejection. Returned pair order preserves the exact
    mortar/subtraction decomposition and canonical output identities.
    """
    extents = []
    for _, _, poly in entries:
        arena.work(4*len(poly))
        x0, y0 = poly[0]
        xmin = xmax = x0
        ymin = ymax = y0
        for x, y in poly[1:]:
            if x < xmin:
                xmin = x
            elif x > xmax:
                xmax = x
            if y < ymin:
                ymin = y
            elif y > ymax:
                ymax = y
        extents.append((xmin, xmax, ymin, ymax))
    (arena.keep if keep is None else keep)([v for bounds in extents for v in bounds], len(entries))
    arena.work(len(entries)*max(1, len(entries).bit_length()))
    order = sorted(range(len(entries)), key=lambda i: (extents[i][0], i))
    active, pairs = [], []
    for i in order:
        low, high, bottom, top = extents[i]
        arena.work(len(active))
        active = [j for j in active if extents[j][1] > low]
        for j in active:
            arena.work(2)
            if top <= extents[j][2] or extents[j][3] <= bottom:
                continue
            arena.keep((), 1)
            pairs.append((min(i, j), max(i, j)))
        active.append(i)
    arena.work(len(pairs)*max(1, len(pairs).bit_length()))
    return sorted(pairs)


def _cleared(values, gmp=None):
    """The same exact rationals as integers over one positive denominator (native integers for gmp)."""
    if gmp is not None:
        if len(values) == 3:
            v0, v1, v2 = values
            denom, numer = gmp.denom, gmp.numer
            d0, d1, d2 = denom(v0), denom(v1), denom(v2)
            scale = gmp.lcm(d0, d1, d2)
            return (numer(v0)*(scale//d0), numer(v1)*(scale//d1), numer(v2)*(scale//d2)), scale
        denominators = tuple(map(gmp.denom, values))
        scale = gmp.lcm(*denominators)
        return tuple(gmp.numer(q)*(scale//d) for q, d in zip(values, denominators, strict=True)), scale
    scale = math.lcm(*(q.denominator for q in values))
    return tuple(q.numerator*(scale//q.denominator) for q in values), scale


def _signed_face(face, sign, centre, centre_scale, *, exact=None, gmp=None):
    """One signed face of a cell in exact integers, for its metric identities.

    Returns whether area.(centroid-centre) <= 0, and the area vector followed
    by centroid (x) area row by row as numerators over one denominator. Every
    denominator is positive, so clearing them keeps the sense of the
    inequality; the centre is given already cleared, with its denominator.
    exact is the face's (centroid, area vector) where assembly kept them.
    Otherwise the encoded record is decoded, to native rationals with gmp.
    """
    if gmp is None:
        normal = (map(W._decode, face['area_vector_m2']) if exact is None else exact[1])
        area, area_scale = _cleared(tuple(sign*q for q in normal))
        at, at_scale = _cleared(tuple(map(W._decode, face['centroid_m'])) if exact is None else exact[0])
    else:
        mpq = gmp.mpq
        if exact is None:
            av = face['area_vector_m2']
            cm = face['centroid_m']
            av0, av1, av2 = av
            cm0, cm1, cm2 = cm
            normal = (mpq(int(av0[0], 16), int(av0[1], 16)),
                      mpq(int(av1[0], 16), int(av1[1], 16)),
                      mpq(int(av2[0], 16), int(av2[1], 16)))
            at_vals = (mpq(int(cm0[0], 16), int(cm0[1], 16)),
                       mpq(int(cm1[0], 16), int(cm1[1], 16)),
                       mpq(int(cm2[0], 16), int(cm2[1], 16)))
        else:
            at_vals, normal = exact
        if sign == -1:
            normal = (-normal[0], -normal[1], -normal[2])
        elif sign != 1:
            normal = tuple([sign*q for q in normal])
        area, area_scale = _cleared(normal, gmp)
        at, at_scale = _cleared(at_vals, gmp)
    ax, ay, az = at
    r0, r1, r2 = area
    moments = [ax*r0, ax*r1, ax*r2, ay*r0, ay*r1, ay*r2, az*r0, az*r1, az*r2]
    nonpositive = ((moments[0]+moments[4]+moments[8])*centre_scale
                   <= (r0*centre[0]+r1*centre[1]+r2*centre[2])*at_scale)
    return nonpositive, ([r0*at_scale, r1*at_scale, r2*at_scale]+moments, area_scale*at_scale)


def _closure_fails(terms, volume):
    """True unless sum(area) == 0 and sum(centroid (x) area) == volume*identity.

    The first moment about the cell centre, sum((centroid-centre) (x) area),
    differs from this one by centre (x) sum(area). A closed cell therefore
    satisfies both or neither, and an open one is refused by either form.
    Faces are added pairwise over least common denominators, smallest first,
    so that no long running total is renormalised for every face. The sums
    are exact integers: their order cannot change the decision.
    """
    terms = sorted(terms, key=lambda term: term[1])
    while len(terms) > 1:
        merged = []
        for at in range(0, len(terms)-1, 2):
            (a, da), (b, db) = terms[at], terms[at+1]
            shared = math.gcd(da, db)
            wa, wb = db//shared, da//shared
            merged.append(([a[k]*wa+b[k]*wb for k in range(12)], da*wa))
        terms = merged+terms[2*len(merged):]
    totals, scale = terms[0] if terms else ([0]*12, 1)
    return bool(any(totals[:3]) or any(totals[3+3*i+j]*volume.denominator != (volume.numerator*scale if i == j else 0)
                                       for i in range(3) for j in range(3)))


_MESH_CLOSURE_REFERENCE = _closure_fails


def _admitted_closure_fails(terms, volume, budget):
    """Select one complete cell check; retain the instrumentable Python oracle."""
    if _closure_fails is not _MESH_CLOSURE_REFERENCE:
        # A substituted oracle sees the reference's ints and Fraction on either route.
        return _closure_fails([([int(v) for v in row], int(scale)) for row, scale in terms],
                              reduced_fraction(volume))
    kernel = B._resident()
    if kernel is B:
        return _closure_fails(terms, volume)
    return kernel._mesh_closure_fails(terms, volume, budget)


def _encoders(kernel):
    """(scalar, point) record encoders: native values leave without intermediate Fraction allocation."""
    if kernel is None or (_GMP_EXACT is not None and getattr(kernel, '_exact', None) is _GMP_EXACT):
        return _enc, _point

    def enc(q):
        return V._encoded(kernel._exact(q))

    def point(p):
        return list(map(enc, p))
    return enc, point


def _native_poly(poly, native):
    """The candidate on GMP rationals: each distinct vertex converted once and settled for this assembly."""
    made = {}

    def point(p):
        q = made.get(id(p))
        if q is None:
            q = made[id(p)] = native.adopt(p)
        return q
    return tuple([tuple([point(p) for p in ring]) for ring in poly])


# The issued ID and the group's plane already exist. Only the dict entry is new.
_FACE_PLANE_ENTRY_BYTES = V._accounting.keep_bytes_from_payload(0, 0, objects=1, base=0)


def _face_items(poly, normals, gmp):
    for ring, normal in zip(poly, normals, strict=True):
        if normal is not None:
            item = _normalised_face(ring, gmp, normal=normal)
            if item is not None:
                yield item


def _retain_metrics(volume, moment, items, owner):
    """Settle each native scalar once, including coordinates shared across projections."""
    # Pickle memoises native rationals but repeats plane integers.
    scalars = {id(q): q for q in (volume, *moment)}
    points = payload = 0
    for plane, _, flat in items:
        payload += sum((v.bit_length()+7)//8 for v in plane)
        points += len(flat)
        for u, v in flat:
            scalars[id(u)] = u
            scalars[id(v)] = v
    # Piece, moment, items, face triples, planes, flats, projected pairs and four ints per plane.
    slots = 7 + 8*len(items) + 3*points
    owner.arena._retain(V._accounting.keep_bytes_from_payload(0, payload+8*slots, base=0))
    original = tuple(scalars.values())
    settled = owner.retain_values(original, 3 + 7*len(items) + points)
    if settled is not original:
        scalars.update(zip(scalars, settled, strict=True))
        volume = scalars[id(volume)]
        moment = tuple(scalars[id(q)] for q in moment)
        items = tuple((plane, sign, tuple((scalars[id(u)], scalars[id(v)]) for u, v in flat))
                      for plane, sign, flat in items)
    return volume, moment, items


def _worker_metrics(poly, scratch, kernel, sink):
    with kernel._NativeRetained(scratch) as owned:
        normals, moment = [], []
        try:
            volume, _ = _cell_metrics(poly, scratch, kernel, normals=normals, normal_owner=owned,
                                      moment=moment, want_centre=False, charge_volume=True)
            if not volume:
                return _Q_ZERO, ()
            items = tuple(_face_items(poly, normals, kernel._library))
            # The worker ledger is private. Reuse the actual charge, including the
            # native limb surcharge, to price this piece's decode in the parent.
            before = scratch.resource.reserved_bytes
            result = _retain_metrics(volume, tuple(moment), items, sink)
            sink.decoded_bytes += scratch.resource.reserved_bytes - before
            return kernel._exact(volume), result
        finally:
            normals.clear()
            poly = volume = moment = items = None


@dataclass(slots=True)
class _MetricsReply:
    """One ordered support. Its candidates consume consecutive pieces in assembly order."""
    raw: bytes
    pieces: list | None = None

    def clear(self):
        self.raw = self.pieces = None

    def take(self, native):
        if self.raw is not None:
            self.pieces = pickle.loads(self.raw)
            self.raw = None
            self.pieces.reverse()
        return _retain_metrics(*self.pieces.pop(), native)


def _assemble(candidates, arena, *, _face_planes=None, _plane_arena=None, _owner_groups=None, _exact=None,
              _exact_owner=None):
    """Exact face overlay, including one full collar face vs many subfaces.

    _owner_groups maps pieces to their aggregate cell: a face between two
    pieces of one cell still covers both, but is not issued.

    _exact receives what _aggregate_cells would decode from the records: each
    piece's (volume, *volume times centroid) and each face's (centroid, area
    vector), by id. _plane_arena books them. On the GMP route _exact_owner,
    a _NativeRetained on that arena, also holds their surcharge.

    On the GMP route the overlay runs on native rationals held only by
    _assembled's frame; their surcharge is released once that frame is gone.
    """
    kernel = B._resident()
    if kernel is B:
        return _assembled(candidates, arena, None, None, _face_planes, _plane_arena, _owner_groups, _exact, None)
    with kernel._NativeRetained(arena) as native:
        return _assembled(candidates, arena, kernel, native, _face_planes, _plane_arena, _owner_groups, _exact,
                          _exact_owner)


def _assembled(candidates, arena, kernel, native, _face_planes, _plane_arena, _owner_groups, _exact, _exact_owner):
    groups, cells, shapes = {}, {}, {}
    capture = _OVERLAP_OWNER.get() is not None
    gmp = None if kernel is None else kernel._library
    enc, point = _encoders(kernel)
    decode = getattr(arena, '_metrics_decode_bytes', 0)
    if decode:
        # The native stack already preserves its workspace on escaping errors.
        window = native.stack.enter_context(ExitStack())
        window.enter_context(arena.resource.reserve(decode+65536, category='support-cell-metrics-decode'))
    for key, poly, metadata in candidates:
        prepared = type(poly) is _MetricsReply
        if native is not None and not prepared:
            poly = _native_poly(poly, native)
        with B._ChildArena(arena) as scratch, (
            kernel._NativeRetained(scratch) if native is not None else nullcontext()
        ) as owned:
            normals, moment = [], None if _exact is None else []
            try:
                if prepared:
                    volume, moment, items = poly.take(native)
                    centre = tuple(m/volume for m in moment) if volume else None
                else:
                    volume, centre = _cell_metrics(poly, arena, kernel, normals=normals, moment=moment,
                                                   normal_owner=scratch if owned is None else owned)
                    items = _face_items(poly, normals, gmp)
                if _exact is not None:
                    measured = volume, *moment
                    if _exact_owner is None:
                        _plane_arena.keep(measured, 1)
                    else:
                        measured = _exact_owner.retain_values(measured, 1)
                    _exact[key] = measured
                cells[key] = dict(metadata, cell_id=key, volume_m3=enc(volume), centroid_m=point(centre), faces=[])
                if native is not None:
                    settled = native.settle_retained((volume,) if centre is None else (volume, *centre))
                    volume, centre = settled[0], None if centre is None else settled[1:]
                shapes[key] = volume, centre
                handle = cells[key] if capture else key
                for plane, sign, flat in items:
                    groups.setdefault(plane, []).append((handle, sign, flat))
            finally:
                normals.clear()
                items = moment = measured = None
    if decode:
        window.close()
    faces, face_keys = [], {}
    def issue(plane, poly, owners, encoded_plane):
        ring = _ring3(plane, poly)
        normal, centre = _face_metrics(ring, plane)
        vertices = [point(p) for p in ring]
        key = _hash(dict(plane=encoded_plane, vertices=vertices))
        owners = sorted(owners, key=lambda owner: -owner[1])  # owners by sign, +1 first
        kinds = {cells[c]['kind'] for c, _ in owners}
        kind = 'collar-exterior' if kinds == {'collar', 'exterior'} else 'interior' if len(owners) == 2 else 'boundary'
        record = dict(face_id=key, centroid_m=point(centre), area_vector_m2=point(normal),
                      owners=[c for c, _ in owners], kind=kind, vertices_m=vertices)
        if native is None:
            (arena if _exact is None else _plane_arena).keep(centre + normal, 1)
        else:
            settled = (_exact_owner or native).retain_values(centre + normal, 1)
            centre, normal = settled[:3], settled[3:]
        face_keys[key] = centre, normal
        if _face_planes is not None:
            _plane_arena._retain(_FACE_PLANE_ENTRY_BYTES)
            _face_planes[key] = plane
        faces.append(record)
        for c, sign in owners:
            cells[c]['faces'].append([key, sign])
    window = arena.stack.enter_context(ExitStack())
    for plane, entries in sorted(groups.items()):
        if _face_planes is not None:
            # The overlay group already interns one tuple for all its fragments.
            _plane_arena.keep(plane, 1)
        encoded_plane = [_enc(q) for q in plane]
        opposite = {i: [] for i in range(len(entries))}
        matched_areas = {i: [] for i in range(len(entries))}
        # Most polygons are here twice, once from each side, so two that miss each other would be clipped up to four times.
        # shortcut: held inside _candidate_pairs' allowance per entry and pair, book them if that allowance shrinks.
        first, empty, apart = {}, set(), None
        try:
            ids = [first.setdefault(poly, i) for i, (_, _, poly) in enumerate(entries)]
            # The extents are vertices _native_poly already settled: only the reference allowance is new.
            for i, j in _candidate_pairs(entries, arena, None if native is None else native.keep):
                handle_a, sign_a, poly_a = entries[i]
                handle_b, sign_b, poly_b = entries[j]
                a = handle_a['cell_id'] if capture else handle_a
                b = handle_b['cell_id'] if capture else handle_b
                # _normalised_face gives both sides one winding and one start: equal polygons cover each other.
                pair = min(ids[i], ids[j]), max(ids[i], ids[j])
                if pair in empty:
                    continue
                twin = ids[i] == ids[j]
                if not twin:
                    if apart is None:
                        widest = max((kernel or V)._bits(q) for poly in first for p in poly for q in p)
                        window.enter_context(_workspace(
                            arena.resource, _filtered.FILTER_BYTES+1024+widest+512*(len(first)+sum(map(len, first))),
                            'thermal-face-separation'))
                        apart = _Apart()
                    arena.work(2*len(poly_a)*len(poly_b))
                shared, area = ((poly_a, None) if twin else
                                ((), None) if apart(ids[i], poly_a, ids[j], poly_b) else
                                _intersection_with_area(poly_a, poly_b, arena))
                if not shared:
                    empty.add(pair)
                    continue
                if sign_a == sign_b or a == b:
                    area = None
                    error = V.VolumeError('positive same-side thermal-face overlap reveals overlapping cells')
                    owner = _OVERLAP_OWNER.get()
                    if owner is not None:
                        if kernel is not None:
                            # The diagnostic owner sees the reference's Fractions.
                            poly_a, poly_b, shared = (tuple(tuple(map(kernel._exact, p)) for p in poly)
                                                      for poly in (poly_a, poly_b, shared))
                        try:
                            owner(plane, (a, sign_a, poly_a, i, handle_a),
                                  (b, sign_b, poly_b, j, handle_b), shared)
                        except Exception as capture_error:
                            error.add_note('Overlap witness failed: %s: %s' %
                                           (type(capture_error).__name__, capture_error))
                    raise error
                if twin:
                    matched_areas[i] = matched_areas[j] = None    # fully covered
                elif matched_areas[i] is not None and matched_areas[j] is not None:
                    # Any other overlap of a covered face meets its twin's side too: a later pair refuses it.
                    try:
                        arena.work(8*len(shared)+2)
                        with (kernel or B)._arithmetic([q for p in shared for q in p], arena.resource):
                            pass    # the clip already made the area; this keeps the width ceiling and its admission
                        # One rational is shared by the two incident lists. This charge
                        # retains its actual width plus both new list references.
                        if native is None:
                            arena.keep((area,), 2)
                            kept = area
                        else:
                            (kept,) = native.retain_values((area,), 2)
                    finally:
                        area = None    # unretained until here: no refusal leaves it in this frame
                    matched_areas[i].append(kept); matched_areas[j].append(kept)
                    opposite[i].append(poly_b); opposite[j].append(poly_a)
                else:
                    area = None    # not recorded, so not booked: nothing may hold it past here
                if _owner_groups is not None and _owner_groups.get(a, a) == _owner_groups.get(b, b):
                    continue
                issue(plane, shared, ((a, sign_a), (b, sign_b)), encoded_plane)
        finally:
            first = ids = empty = apart = None      # no refusal leaves them in this frame
        window.close()
        for i, (handle, sign, poly) in enumerate(entries):
            if matched_areas[i] is None:
                continue
            key = handle['cell_id'] if capture else handle
            for remaining in _unmatched_parts(poly, opposite[i], matched_areas[i], arena, kernel):
                issue(plane, remaining, ((key, sign),), encoded_plane)
    # A numerical order is set by geometry, never by a hash, an id or a set.
    faces.sort(key=lambda f: face_keys[f['face_id']])
    for a, b in zip(faces, faces[1:]):
        if face_keys[a['face_id']] == face_keys[b['face_id']]:
            raise V.VolumeError('two thermal faces share a centroid and area vector')
    if _exact is not None:
        _exact.update(face_keys)
    order = sorted(cells, key=lambda k: shapes[k][1])
    rank = {f['face_id']: i for i, f in enumerate(faces)}
    for cell in cells.values():
        cell['faces'].sort(key=lambda row: rank[row[0]])
    return [cells[k] for k in order], faces


def _qmul(a, b):
    w, x, y, z = a
    v, p, q, r = b
    return w*v-x*p-y*q-z*r, w*p+x*v+y*r-z*q, w*q-x*r+y*v+z*p, w*r+x*q-y*p+z*v


def _segment_quaternion(omega, duration, goal, arena):
    half = tuple(q*duration/2 for q in omega)
    squared, coefficient = O._dot(half, half), sum(map(abs, half))
    cosine = sinc = term_c = term_s = Q(1)
    n = 0
    while True:
        next_c = abs(term_c)*squared/((2*n+1)*(2*n+2))
        next_s = abs(term_s)*squared/((2*n+2)*(2*n+3))
        ratio_c = squared/((2*n+3)*(2*n+4))
        ratio_s = squared/((2*n+4)*(2*n+5))
        if max(ratio_c, ratio_s) < 1:
            error = next_c/(1-ratio_c)+coefficient*next_s/(1-ratio_s)
            if error <= goal:
                return (cosine, *(q*sinc for q in half)), error
        arena.work(64)
        with V._work((*half, squared, term_c, term_s), arena.resource, convert_values=False):
            term_c *= -squared/((2*n+1)*(2*n+2))
            term_s *= -squared/((2*n+2)*(2*n+3))
            cosine += term_c; sinc += term_s
        n += 1


# Pose width (b-quat): the product is rounded after every segment with a nonzero
# error to a dyadic quantum <= 2**-POSE_ROUND_GUARD_QUAT of that segment's error.
POSE_ROUND_GUARD_QUAT = 12


def _pose_round_axis(rates):
    """The first nonzero rate if every nonzero rate is exactly parallel to it, else None."""
    moving = [w for w in rates if any(w)]
    if not moving or any(len(w) != 3 or any(type(q) not in (int, Q) for q in w) for w in moving):
        return None
    if any(any(O._cross(w, moving[0])) for w in moving[1:]):
        return None
    return moving[0]


def _pose_round(quaternion, error, delta, axis):
    """The rounded product and its outward error (exact; delta > 0)."""
    exponent = W._floor_log2(delta)-POSE_ROUND_GUARD_QUAT
    quantum = Q(2)**exponent
    if axis is None:
        quaternion = W._round_to(quaternion, quantum)
    else:
        # (c1, s1 k)(c2, s2 k) = (c1 c2 - s1 s2 |k|^2, (c1 s2 + c2 s1) k): the
        # product of coaxial factors is (w, s k) exactly. Rounding w and s keeps
        # it so; |ds k|_2 <= q_s/2*|k|_1 <= quantum/2.
        j = max(range(3), key=lambda i: abs(axis[i]))
        s = quaternion[1+j]/axis[j]
        step = Q(2)**(exponent-W._ceil_log2(sum(map(abs, axis))))
        s = round(s/step)*step
        quaternion = (round(quaternion[0]/quantum)*quantum, *(s*k for k in axis))
    return quaternion, W._round_up(error+quantum, quantum)


def _representative_pose(segments, operator_goal, arena):
    quaternion, error = (Q(1), Q(0), Q(0), Q(0)), Q(0)
    if not segments:
        return quaternion, error
    goal = operator_goal/(8*len(segments))
    axis = _pose_round_axis([tuple(map(W._decode, record['angular_velocity_rad_s'])) for record in segments])
    for record in segments:
        omega = tuple(map(W._decode, record['angular_velocity_rad_s']))
        duration = W._decode(record['end_time_s'])-W._decode(record['start_time_s'])
        q, delta = _segment_quaternion(omega, duration, goal, arena)
        with V._work((*quaternion, *q, error, delta), arena.resource, convert_values=False):
            quaternion = _qmul(q, quaternion)
            error = (1+delta)*error+delta
            if delta:
                quaternion, error = _pose_round(quaternion, error, delta, axis)
    # Normalising an approximate unit quaternion changes its distance by at
    # most another error. Rotation operator distance is at most twice the unit
    # quaternion distance, hence <=4*error. No square root or float pose is used.
    if error >= 1 or 4*error > operator_goal:
        raise V.VolumeError('rational pose failed its derived placement budget')
    return quaternion, 4*error


def _radial_facets(box, inner_radius, outer_radius):
    centre = tuple(box.origin_m[i]+sum(box.basis[i][j]*(box.lower_m[j]+box.upper_m[j])/2
                   for j in range(3)) for i in range(3))
    square = O._dot(centre, centre)
    residual = sum(((b-a)/2)**2 for a, b in zip(box.lower_m, box.upper_m))
    gradient = tuple(2*q for q in centre)
    return ((*gradient, outer_radius**2+square-residual),
            (*(-q for q in gradient), -inner_radius**2-square+residual))


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class ExteriorMesh:
    _json: bytes = field(repr=False)
    _compact: object = field(repr=False, compare=False)
    _resource: object = field(repr=False, compare=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('ExteriorMesh is issued by build_differential_mesh()')

    @classmethod
    def from_compact(cls, view, *, budget):
        """Admit an exact immutable table view, not a fresh physical certificate."""
        from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import admit_compact_mesh
        return admit_compact_mesh(cls, view, budget=budget)

    def __eq__(self, other):
        if other.__class__ is not self.__class__:
            return NotImplemented
        left, right = getattr(self, '_compact', None), getattr(other, '_compact', None)
        if left is None or right is None:
            # Preserve the legacy byte-representation equality exactly. A
            # compact representation is deliberately a distinct key domain;
            # cross-format scientific identity is the explicit geometry_id.
            return left is right and self._json == other._json
        return left.geometry_id == right.geometry_id

    def __hash__(self):
        compact = getattr(self, '_compact', None)
        if compact is None:
            return hash((self._json,))
        return hash(('compact-exterior-mesh.v1', compact.geometry_id))

    @property
    def is_compact(self):
        return getattr(self, '_compact', None) is not None

    def header(self):
        from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import _view
        return _view(self).header()

    @property
    def cell_count(self):
        from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import _view
        return _view(self).cell_count

    @property
    def face_count(self):
        from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import _view
        return _view(self).face_count

    def cell(self, index):
        from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import _view
        return _view(self).cell(index)

    def face(self, index):
        from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import _view
        return _view(self).face(index)

    def support(self, table, identity):
        from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import _view
        return _view(self).support(table, identity)

    def physical_support(self, index):
        from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import physical_support
        return physical_support(self, index)

    def iter_legacy_json(self):
        from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import _view
        return _view(self).iter_legacy_json()

    def legacy_record(self):
        """Explicit costly compatibility export; retain the returned owner."""
        from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import _view
        return _view(self).legacy_record()

    @property
    def geometry_id(self):
        if getattr(self, '_compact', None) is not None:
            from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import _view
            return _view(self).geometry_id
        return hashlib.sha256(self._json).hexdigest()

    def record(self):
        return json.loads(self._json)

    @classmethod
    def restore(cls, record, *, geometry_id, budget):
        """Restore trusted source/CAS-bound evidence, without re-integration.

        Hash/record admission is not fresh physical certification. The caller
        must bind this record to its saved accepted source and transaction.
        """
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        size = _width(record)
        with budget.reserve(65536+2*size, category='exterior-thermal-mesh-restore'):
            encoded = canonical_json(record)
            lease = budget.reserve(8192+4*len(encoded), category='exterior-thermal-mesh-retained')
            lease.__enter__()
            try:
                result = object.__new__(cls)
                object.__setattr__(result, '_json', encoded); object.__setattr__(result, '_resource', budget)
                weakref.finalize(result, lease.__exit__, None, None, None)
                return result
            except BaseException:
                lease.__exit__(None, None, None)
                raise
