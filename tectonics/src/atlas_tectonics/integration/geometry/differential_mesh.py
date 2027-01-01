"""Thermal metrics on the actual differential ALE component partition.

The same issued convex components identify material and heat cells. Planar
thermal facets approximate curved physical support with a declared volume-error
bound; they never supply the physical material volume or erase a sliver.
SPDX-License-Identifier: AGPL-3.0-only
"""
from fractions import Fraction as Q
from bisect import bisect_right, insort
from contextlib import closing, contextmanager, nullcontext
from itertools import pairwise, product
from io import BytesIO
import json
import math
import weakref
from typing import Any

from atlas_shared.exact.exact_arithmetic import CarrySum, reduced_fraction

from . import volume as V
from . import volume_bounds as B
from . import volume_overlap as O
from . import wall_measures as W
from atlas_tectonics.integration.coupling import exterior_mesh as E
from . import component_volume_auto as AE
from .component_volume_batch import ComponentVolumeQueries
from . import differential_geometry as D
from atlas_tectonics.integration.parallel import selection as S
# Read as H.FullCellFunding / H.SpatialALEBounds by endpoint_geometry_provider (H is this module).
from atlas_tectonics.integration.geometry.collar_geometry import FullCellFunding  # noqa: F401
from atlas_tectonics.integration.coupling.spatial_ale import SpatialALEBounds  # noqa: F401
from atlas_tectonics.integration.coupling.regional_inventory import _width
from atlas_tectonics.integration.geometry.poly_tiles import clipped_tiles
from atlas_tectonics.integration.resources import canonical_json
from atlas_tectonics.integration.coupling.exterior_mesh import _round_stored_deviation, _stored_deviation as _stored_deviation

# Pose width (c): the stored deviation sum is an outward bound with a short dyadic
# denominator, at most 2**-DEVIATION_STORED_BITS above the exact sum relative.
DEVIATION_STORED_BITS = 64


# One owner entry and its set. Plane payloads are charged separately.
_RADIAL_ENTRY_BYTES = V._accounting.keep_bytes_from_payload(0, 0, objects=3, base=0)


def _classify_faces(faces, face_planes, boxes, radials, by_cell, scratch):
    # Mesh polygons have no collinear vertices, so the supporting plane is unique.
    box_planes, radial_planes = {}, {}
    required_thermal = []
    for face in faces:
        plane = face_planes.get(face['face_id'])
        points = None
        if plane is None or not any(plane[:3]):
            points = [tuple(map(W._decode, v)) for v in face['vertices_m'][:3]]
        cartesian = []
        for key in face['owners']:
            box = boxes[key]
            if key not in box_planes:
                index = {}
                oriented = O._box_planes(box)
                for j in range(3):
                    for e in (0, 1):
                        canonical, _ = E._normalise_plane_sign(oriented[2*j+1-e])
                        index.setdefault(canonical, []).append((j, e))
                scratch.keep(tuple(q for pl in index for q in pl), 3 + 3*len(index) + 6)
                box_planes[key] = index
            index = box_planes[key]
            if points is None:
                matches = index.get(plane, ())
            else:
                matches = sorted(pair for pl, pairs in index.items()
                                 if all(O._dot(pl[:3], p) == pl[3] for p in points) for pair in pairs)
            for j, e in matches:
                coordinate = (box.lower_m if e == 0 else box.upper_m)[j]
                cartesian.append(dict(cell_id=key, physical_voxel_id=box.cell_id,
                    axis=j, end=e, local_coordinate_m=E._enc(coordinate)))
        radial_hit = False
        if not cartesian:
            for key in face['owners']:
                if key not in radials:
                    continue
                if key not in radial_planes:
                    planes = set()
                    scratch._retain(_RADIAL_ENTRY_BYTES)
                    for pl in radials[key]:
                        if not any(pl[:3]):
                            if not pl[3]:
                                planes.add(None)
                            continue
                        canonical, _ = E._normalise_plane_sign(O._plane(pl[:3], pl[3]))
                        if canonical not in planes:
                            scratch.keep(canonical, 1)
                            planes.add(canonical)
                    radial_planes[key] = planes
                planes = radial_planes[key]
                if None in planes or (plane in planes if points is None else any(
                        all(O._dot(pl[:3], p) == pl[3] for p in points) for pl in planes)):
                    radial_hit = True
                    break
        if cartesian:
            face.update(geometry_kind='cartesian', cartesian_support=cartesian,
                relative_advection='actual native flow or issued component face-time measure')
        elif radial_hit:
            face.update(geometry_kind='radial-facet',
                relative_advection='zero on actual spherical radial interface, not surrogate facet')
        else:
            face.update(geometry_kind='differential-component-interface',
                relative_advection='issued physical moving-interface measure, never assumed comoving')
        if len(face['owners']) == 1 and by_cell[face['owners'][0]]['kind'] == 'collar':
            face['boundary_role'] = 'finite-basal-reservoir'
            required_thermal.append(face['face_id'])
    return required_thermal


def _reservoir_thermal_boundaries(faces, cells, native_boxes, basal, budget, arena):
    """Require declared heat conditions on every surface of the carved union.

    The finite compartments are not spatial heat cells. Their complete exposed
    surface, not only the native basal face, is therefore an external thermal
    boundary. Exact rectangles are shared with the physical pressure closure.
    """
    if not basal:
        return []
    from atlas_tectonics.integration.geometry.differential_pressure import _cut_faces
    first = native_boxes[0]
    lo = tuple(min(c.lower_m[j] for c in native_boxes) for j in range(3))
    hi = tuple(max(c.upper_m[j] for c in native_boxes) for j in range(3))
    native = V.CartesianCell(lo, hi, first.origin_m, first.basis, budget=budget)
    boxes = tuple(V.CartesianCell.from_record(r, budget=budget)
                  for r in basal['excluded_cells'])
    cuts = tuple(_cut_faces(boxes, native, budget))
    if not cuts:
        return []
    # Prefilter cuts by the first vertex's world-frame projection along each active local axis.
    index = {}
    for order, cut in enumerate(cuts):
        cell, axis, end = cut
        by_axis = index.setdefault((cell.origin_m, cell.basis), {})
        entry = by_axis.get(axis)
        if entry is None:
            terms = tuple((i, cell.basis[i][axis]) for i in range(3) if cell.basis[i][axis])
            shift = sum((b*cell.origin_m[i] for i, b in terms), Q(0))
            single, scale = terms[0] if len(terms) == 1 else (None, None)
            entry = by_axis[axis] = (single, terms, shift, scale, {})
        single, _, shift, scale, by_target = entry
        at = (cell.lower_m, cell.upper_m)[end][axis]
        target = at + shift if scale is None else (at + shift) / scale
        by_target.setdefault(target, []).append((order, cut))
    planes = tuple((single, terms, by_target)
                   for by_axis in index.values()
                   for single, terms, _, _, by_target in by_axis.values())
    del index
    required = []
    for face in faces:
        if len(face['owners']) != 1:
            continue
        raw = face['vertices_m']
        p0 = tuple(map(W._decode, raw[0]))
        hits = []
        for single, terms, by_target in planes:
            coord = p0[single] if single is not None else sum((b*p0[i] for i, b in terms), Q(0))
            found = by_target.get(coord)
            if found is not None:
                hits.extend(found)
        if not hits:
            continue
        if len(hits) > 1:
            hits.sort(key=lambda item: item[0])
        points = (p0, *(tuple(map(W._decode, p)) for p in raw[1:]))
        first_match = None
        locals_by_frame = {}
        for _, (cell, axis, end) in hits:
            frame = (cell.origin_m, cell.basis)
            local = locals_by_frame.get(frame)
            if local is None:
                local = tuple(tuple(sum(cell.basis[i][j]*(p[i]-cell.origin_m[i]) for i in range(3))
                                    for j in range(3)) for p in points)
                locals_by_frame[frame] = local
            at = (cell.lower_m, cell.upper_m)[end][axis]
            if not all(p[axis] == at for p in local[1:]):
                continue
            tangents = tuple(j for j in range(3) if j != axis)
            polygon = tuple((p[tangents[0]], p[tangents[1]]) for p in local)
            area = E._area(polygon)
            if area < 0:
                polygon, area = tuple(reversed(polygon)), -area    # reversing negates the shoelace sum exactly
            u, v = tangents
            rectangle = ((cell.lower_m[u], cell.lower_m[v]), (cell.upper_m[u], cell.lower_m[v]),
                         (cell.upper_m[u], cell.upper_m[v]), (cell.lower_m[u], cell.upper_m[v]))
            overlap, overlap_area = E._intersection_with_area(polygon, rectangle, arena)
            if overlap:
                if overlap_area != area:
                    raise V.VolumeError('thermal face straddles a reservoir cut; refine its conforming partition')
                if first_match is None:
                    first_match = dict(cell_id=cell.cell_id, axis=axis, end=end)
        if first_match is not None:
            face.update(boundary_role='finite-basal-reservoir-exterior-cut',
                        reservoir_cut=first_match)
            required.append(face['face_id'])
    return required


def _thermal_boxes(voxel, subdivisions, budget, *, shared_lines=None, poly=None):
    """A shared dyadic lattice, identical on either side of a voxel face."""
    if subdivisions == 1 and shared_lines is None:
        yield voxel
        return
    lines = (tuple(tuple(a+(b-a)*Q(i, subdivisions) for i in range(subdivisions+1))
                   for a, b in zip(voxel.lower_m, voxel.upper_m)) if shared_lines is None else
             tuple(tuple(q for q in shared_lines[j] if voxel.lower_m[j] <= q <= voxel.upper_m[j])
                   for j in range(3)))
    ranges = tuple(range(len(axis)-1) for axis in lines)
    if poly:
        vertices = B._points(poly)
        local = tuple(tuple(sum(voxel.basis[i][j]*(p[i]-voxel.origin_m[i]) for i in range(3))
                            for j in range(3)) for p in vertices)
        ranges = tuple(tuple(i for i in ranges[j] if lines[j][i] < max(p[j] for p in local)
                            and lines[j][i+1] > min(p[j] for p in local)) for j in range(3))
    for at in product(*ranges):
        yield V.CartesianCell(tuple(lines[j][at[j]] for j in range(3)),
            tuple(lines[j][at[j]+1] for j in range(3)), voxel.origin_m, voxel.basis, budget=budget)


def _aggregate_cells(cells, faces, groups, boxes, arena, exact=None):
    """Cancel only internal facets and sum exact moments, never physical stocks.

    The result is admitted only with a centre in its strict star-shaped kernel.
    HMM needs that kernel and the full first-moment identity, not convexity of
    each original radial approximation. No face, capacity or material is lost.
    On the GMP route the sums run on native rationals held only by _aggregated's frame.
    exact is what _assemble kept of these pieces and faces. Without it their records are decoded.
    """
    route = B._resident()
    if route is B:
        return _aggregated(cells, faces, groups, boxes, arena, None, None, exact)
    with route._NativeRetained(arena) as native:
        return _aggregated(cells, faces, groups, boxes, arena, route, native, exact)


def _aggregated(cells, faces, groups, boxes, arena, route, native, exact=None):
    gmp = None if route is None else route._library
    mpq = None if gmp is None else gmp.mpq
    zero = Q(0) if mpq is None else mpq(0)
    decode = W._decode if mpq is None else (lambda pair: W._decode_mpq(pair, mpq))
    enc, encode_point = E._encoders(route)
    by_piece = {c['cell_id']: c for c in cells}
    signs = {c['cell_id']: dict(c['faces']) for c in cells}
    arena.keep((), 4*len(cells)+3*len(faces)+sum(len(c['faces']) for c in cells))
    grouped = {}
    for key, cell in by_piece.items():
        grouped.setdefault(groups.get(key, key), []).append(cell)
    merged, metrics = {}, {}
    for key, pieces in grouped.items():
        if len(pieces) == 1:
            p0 = pieces[0]
            volume = decode(p0['volume_m3'])
            c0, c1, c2 = p0['centroid_m']
            centre = (decode(c0), decode(c1), decode(c2))
            merged[key] = dict(p0, cell_id=key, volume_m3=p0['volume_m3'], centroid_m=list(p0['centroid_m']), faces=[])
        else:
            volume = mx = my = mz = zero
            for c in pieces:
                if exact is None:
                    v = decode(c['volume_m3'])
                    x, y, z = (v*decode(q) for q in c['centroid_m'])
                else:
                    v, x, y, z = exact[c['cell_id']]
                volume += v
                mx += x
                my += y
                mz += z
            centre = (mx/volume, my/volume, mz/volume)
            merged[key] = dict(pieces[0], cell_id=key, volume_m3=enc(volume), centroid_m=encode_point(centre), faces=[])
        if native is not None:
            volume, *centre = native.settle_retained((volume, *centre))
        # The stored record decodes to these same values: kept, not decoded again below.
        metrics[key] = volume, tuple(centre)
    kept = []
    for face in faces:
        owners = [groups.get(k, k) for k in face['owners']]
        if len(owners) == 2 and owners[0] == owners[1]:
            continue
        emitted = dict(face, owners=owners)
        kept.append(emitted)
        for old, new in zip(face['owners'], owners):
            sign = signs[old][face['face_id']]
            merged[new]['faces'].append([face['face_id'], sign])
    by_face = {f['face_id']: f for f in kept}
    points = {}
    for key, cell in merged.items():
        cell_volume, centre = metrics[key]
        about, scale = E._cleared(centre, gmp)
        rows = [E._signed_face(by_face[fid], sign, about, scale, exact=None if exact is None else exact[fid], gmp=gmp)
                for fid, sign in cell['faces']]
        # normal.centre >= normal.centroid is area.(centroid-centre) <= 0. The
        # rational planes are built only for a cell that needs a kernel point,
        # with the same values in the same order for the same clips.
        if any(nonpositive for nonpositive, _ in rows):
            planes = []
            for fid, sign in cell['faces']:
                face = by_face[fid]
                av0, av1, av2 = face['area_vector_m2']
                cm0, cm1, cm2 = face['centroid_m']
                n0, n1, n2 = sign*decode(av0), sign*decode(av1), sign*decode(av2)
                planes.append((n0, n1, n2, n0*decode(cm0)+n1*decode(cm1)+n2*decode(cm2)))
            if route is not None:
                with B._ChildArena(arena) as owner:
                    kpoly = None
                    try:
                        kpoly = route._owned_box(boxes[key], owner)
                        for rp in planes:
                            # exact_gmp._plane calls V._bits, which requires int/Fraction rather than mpq.
                            plane_q = rp if mpq is None else tuple(map(reduced_fraction, rp))
                            kpoly = route._clip(kpoly, route._plane(plane_q), owner)
                            if not kpoly:
                                break
                        volume, candidate = E._cell_metrics(kpoly, owner, route)
                        c0, c1, c2 = candidate if candidate is not None else (zero, zero, zero)
                        if volume <= 0 or any(p[0]*c0+p[1]*c1+p[2]*c2 >= p[3] for p in planes):
                            raise V.VolumeError('aggregated thermal cell has no strict star-shaped kernel; refine physical partition')
                        centre = native.settle_retained(candidate)
                        kpoly = None
                    except BaseException:
                        kpoly = None  # noqa: F841 -- cleared before owner unwinds
                        raise
                encoded_centre = encode_point(centre)
            else:
                kernel = B._box(boxes[key])
                for plane in planes:
                    kernel = B._clip(kernel, plane, arena)
                    if not kernel:
                        break
                volume, candidate = E._cell_metrics(kernel, arena)
                c0, c1, c2 = candidate if candidate is not None else (Q(0), Q(0), Q(0))
                if volume <= 0 or any(p[0]*c0+p[1]*c1+p[2]*c2 >= p[3] for p in planes):
                    raise V.VolumeError('aggregated thermal cell has no strict star-shaped kernel; refine physical partition')
                encoded_centre = E._point(candidate)
                centre = candidate if native is None else native.adopt(candidate)
            cell['volume_centroid_m'] = cell['centroid_m']
            cell['centroid_m'] = encoded_centre
            cell['metric_point_kind'] = 'strict kernel point; not the volume centroid'
        # The closure and first-moment identity holds about every point or
        # none (E._closure_fails), so it is the same about a kernel point.
        if E._admitted_closure_fails([term for _, term in rows], cell_volume, arena.resource):
            raise V.VolumeError('aggregated thermal metric closure or first-moment identity failed')
        points[key] = centre
    # Geometric order: merged cells by their stored point; kept is in _assemble's geometric face order.
    # On the GMP route every point is already settled: only the reference allowance is new.
    (arena.keep if native is None else native.keep)(tuple(q for p in points.values() for q in p), len(points))
    order = sorted(merged, key=points.__getitem__)
    rank = {f['face_id']: i for i, f in enumerate(kept)}
    for cell in merged.values():
        cell['faces'].sort(key=lambda row: rank[row[0]])
    return [merged[k] for k in order], kept


def _compact_witness(box, encoded, component, posed, layer):
    """Short dyadic chart coordinates, proved strictly inside true support.

    The original exact witness can have large coprime denominators. Introducing
    those into every subsequent mesh intersection needlessly grows rationals.
    A derived open-neighbourhood bound, NOT an accuracy tolerance, permits a
    shorter point. Its membership is rechecked with exact inequalities.
    """
    point = tuple(map(W._decode, encoded))
    local = tuple(sum(box.basis[i][j]*(point[i]-box.origin_m[i]) for i in range(3))
                  for j in range(3))
    margin = min(*(x-a for x, a in zip(local, box.lower_m)),
                 *(b-x for x, b in zip(local, box.upper_m)))
    square = O._dot(point, point)
    radial = min(square-layer.bottom_radius_m**2, layer.top_radius_m**2-square)
    lipschitz = max(sum(map(abs, row)) for row in box.basis)
    delta = min(Q(1), margin/2, radial/(2*(2*lipschitz*sum(map(abs, point))+3*lipschitz**2)))
    constraints = []
    for name, sign in component['constraints']:
        item = posed['constraints'][name]
        if type(item) is tuple:       # the mesh's own pose: exact values, never written as text
            normal, error, offset = tuple(sign*v for v in item[0]), item[1], sign*item[2]
        else:
            normal = tuple(sign*W._decode(v) for v in item['normal'])
            offset, error = sign*W._decode(item['offset']), W._decode(item['error_euclidean'])
        slack = O._dot(normal, point)-offset-error*sum(map(abs, point))
        rate = lipschitz*(sum(map(abs, normal))+3*error)
        if slack <= 0:
            raise V.VolumeError('certified witness has no strict physical constraint neighbourhood')
        if rate:
            delta = min(delta, slack/(2*rate))
        constraints.append((normal, offset, error))
    span = max(b-a for a, b in zip(box.lower_m, box.upper_m))
    scale = 1
    while span >= 2*delta*scale:
        scale *= 2
    result = []
    for x, a, b in zip(local, box.lower_m, box.upper_m):
        t = (x-a)*scale/(b-a)
        nearest = (2*t.numerator+t.denominator)//(2*t.denominator)
        result.append(a+(b-a)*Q(nearest, scale))
    result = tuple(result)
    physical = tuple(box.origin_m[i]+sum(box.basis[i][j]*result[j] for j in range(3)) for i in range(3))
    if (not all(a < x < b for x, a, b in zip(result, box.lower_m, box.upper_m)) or
            not layer.bottom_radius_m**2 < O._dot(physical, physical) < layer.top_radius_m**2 or
            any(O._dot(n, physical)-d <= e*sum(map(abs, physical)) for n, d, e in constraints)):
        raise V.VolumeError('compact thermal witness failed exact true-support membership')
    return result


def _booked_end_volumes(closed_graph, budget):
    """Each closure cell's booked end volume, from the two members of the closed graph that carry them.

    Only those members are read, found in one pass; the rest of the issued graph,
    mostly measure receipts, stays the bytes it is. A member's rows are decoded
    one at a time from one text copy of its bytes, so the temporary held is that
    copy and a row, released with this reservation: only the volumes are kept.
    """
    from atlas_tectonics._private.codecs.compact_restart_patch import member_spans
    blob, names = closed_graph._json, ('cells', 'inactive_zero_measure_cells')    # a later member's row overrides
    found, decode, booked = member_spans(blob, names, budget=budget), json.JSONDecoder().raw_decode, {}
    # Four bytes a byte read: the widest a text copy of a member can be.
    with budget.reserve(65536+4*sum(end-start for start, end in found.values()),
                        category='differential-thermal-mesh-closure-view'):
        for name in names:
            start, end = found[name]
            text = str(memoryview(blob)[start:end], 'utf-8')
            if text[:1] != '[' or text[-1:] != ']':
                raise ValueError('closed graph rows required: '+name)
            at, last = 1, len(text)-1
            while at < last and text[at].isspace():
                at += 1
            while at < last:
                row, at = decode(text, at)
                booked[row['cell_id']] = W._decode(row['end_volume_m3'])
                while text[at] == ',' or text[at].isspace():
                    at += 1
            del text
    return booked


def _unbooked(booked, logical):
    """True when the exact closure carries no material in this component.

    The heat solve requires the mesh cells to be exactly the components with a
    positive BOOKED end volume. With the closure in hand that inventory, and
    no size threshold, decides which components receive a cell: a component
    with no booked material needs none, whether its certified volume is zero,
    undecided (two cones that only touch keep ``[0, tiny]`` at every pose
    precision) or positive. The difference between its true and its booked
    volume is already the closure's own signed geometry-error account, not a
    thermal surrogate error. Booked material without a certified positive
    subset still refuses. Without a closure nothing is decided here.
    """
    return booked is not None and not booked.get(logical, Q(0))


def _unposed(booked, row):
    """True when the exact closure books no material in any component of a support.

    Neither mesh pass measures such a support or gives it a cell. The piece pass
    lists its components as unbooked. The witness pass still cuts the ones that
    straddle the inner sphere (``_empty_corners``). Without a closure every support is posed.
    """
    return booked is not None and all(_unbooked(booked, c['logical_cell_id']) for c in row['components'])


def _angular(voxel, component, planes, K, owner):
    """One voxel cut by one component's own planes, before any radial cut. Empty when nothing is left."""
    try:
        poly = B._box(voxel) if K is B else K._owned_box(voxel, owner)
        for name, sign in component['constraints']:
            normal, offset = planes[name]
            poly = K._clip(poly, K._plane((*(-sign*q for q in normal), -sign*offset)), owner)
            if not poly:
                break
        return poly
    except BaseException:
        # Native values go before the owner unwinds, not with the traceback.
        poly = None
        raise


def _empty_corners(row, components, box, layer, plane, budget, arena):
    """Corners, as (point, squared radius), of components that get no cell and end inside the inner sphere.

    Thermal cells stop at the facet surface, which lies outside the sphere except at knots. Where a
    component without a cell reaches past that surface, its neighbours leave a gap. The squared radius
    of the facet surface is convex, so with every corner on or inside the sphere, knots at the corners
    close the whole gap. One corner outside the sphere rules the component out: it has real volume, and
    knots at the others would move its neighbours without closing anything.
    """
    inner = layer.bottom_radius_m**2
    low, high = box._radial_bounds()
    if not low < inner < high:
        return
    K = B._resident()
    axes = tuple(zip(*box.basis, strict=True))
    planes, sides = {}, {}

    def reaches(name, sign):
        # Whether the box has a corner strictly on the kept side. Otherwise the cut leaves nothing.
        if name not in planes:
            normal, offset = planes[name] = plane(row['constraints'][name])
            with V._work((*normal, offset, *box._geometry()), budget, convert_values=False):
                arena.work(32)
                start = O._dot(normal, box.origin_m)-offset
                slopes = [O._dot(normal, axis) for axis in axes]
                ends = [(q*a, q*b) for q, a, b in zip(slopes, box.lower_m, box.upper_m, strict=True)]
                sides[name] = start+sum(map(min, ends)) < 0, start+sum(map(max, ends)) > 0
        return sides[name][sign > 0]

    for component in components:
        if not component['constraints'] or not all(reaches(name, sign) for name, sign in component['constraints']):
            continue
        with (nullcontext(arena) if K is B else B._ChildArena(arena)) as owner:
            try:
                poly = _angular(box, component, planes, K, owner)
                points = [tuple(map(K._exact, p)) for p in K._points(poly)] if poly else []
            finally:
                poly = None  # noqa: F841 -- as in _support_cells, before the owner unwinds
        with V._work([v for p in points for v in p], budget, convert_values=False):
            arena.work(32*len(points))
            squares = [O._dot(p, p) for p in points]
        if all(square <= inner for square in squares):
            yield from zip(points, squares, strict=True)


def _support_cells(support, *, endpoint, integration_width, max_leaves, budget, arena,
                   subdivisions=1, shared_lines=None, measures=None, missing=None,
                   retain_polys=True, booked=None, unbooked=None, pose_memo=None, endpoints=None,
                   _checkpoint=None, _precomputed=None):
    """One convex thermal cell per actual physical component, or exact zero.

    This private geometry seam does not establish complete source coverage. The
    public builder below requires the complete issued ALE component inventory.
    """
    row = D._support_kept(support)[0] if hasattr(support, '_json') else support.record()
    if endpoints is not None:
        AE.bind_support(endpoints, support, row)
    if _unposed(booked, row):
        if unbooked is not None:
            unbooked.extend(c['logical_cell_id'] for c in row['components'])
        return []
    if booked is None:
        posed = D._posed_support_data(row, support.support_id, endpoint=endpoint, budget=budget)
    else:
        posed = D._mesh_posed_support_data(support, row, endpoint=endpoint, booked=booked,
                                           budget=budget, pose_memo=pose_memo, arena=arena, _raw=True)
    voxel = V.CartesianCell.from_record(row['voxel'], budget=budget)
    layer = V.RadialLayer(*(W._decode(row['radial_layer'][k]) for k in
                            ('radius_m', 'top_depth_m', 'bottom_depth_m')), budget=budget)
    planes = {
        k: (r[0], r[2]) if type(r) is tuple else (tuple(map(W._decode, r['normal'])), W._decode(r['offset']))
        for k, r in posed['constraints'].items()}
    result = []
    with ComponentVolumeQueries(support, budget=budget, _record=row,
                                _charge=getattr(support, 'take_charge', None), _geometry=(layer, voxel)) as volumes:
        for component in row['components']:
            logical = component['logical_cell_id']
            if _unbooked(booked, logical):
                if unbooked is not None:
                    unbooked.append(logical)
                continue
            cache_key = (support.support_id, logical, endpoint)
            measure = None if measures is None else measures.get(cache_key)
            if measure is None:
                measure = AE.measure_endpoint(volumes, endpoints, logical, endpoint=endpoint,
                    max_width_m3=integration_width, max_leaves=max_leaves,
                    positive_witness=True, _end_shell=endpoint == 'end',
                    _funded=(None if endpoints is None else endpoints.claim), _checkpoint=_checkpoint).record()
                if measures is not None:
                    measures[cache_key] = measure
            lo, hi = W._decode(measure['lower_m3']), W._decode(measure['upper_m3'])
            if hi == 0:
                # A curved-support proof of EXACT zero takes precedence over a
                # phantom positive planar approximation. This is not sliver culling.
                continue
            if lo <= 0:
                raise V.VolumeError('differential thermal cell has no certified positive physical subset: '
                    +str(dict(support_id=support.support_id, logical_cell_id=logical,
                              lower_m3=str(lo), upper_m3=str(hi), leaves=measure['leaves'])))
            # One exact kernel for the component's clips. On the GMP route its native polyhedra
            # and their surcharge end with this component (work still goes straight to arena).
            K = B._resident()
            with (nullcontext(arena) if K is B else B._ChildArena(arena)) as owner:
                try:
                    poly = angular = _angular(voxel, component, planes, K, owner)
                    pieces, volume = [], Q(0)
                    for tile, angular_piece in clipped_tiles(voxel, angular, subdivisions=subdivisions,
                            shared_lines=shared_lines, arena=arena, kernel=K, layer=layer):
                        with B._Arena(budget) as scratch:
                            try:
                                poly = angular_piece
                                radial = E._radial_facets(tile, layer.bottom_radius_m, layer.top_radius_m)
                                for plane in radial:
                                    poly = K._clip(poly, K._plane(plane), scratch)
                                if _precomputed is not None:
                                    amount, poly = E._worker_metrics(poly, scratch, K, _precomputed) if poly else (Q(0), ())
                                else:
                                    amount = K._volume_exact(poly, scratch)
                                    if K is not B:
                                        # The kept piece leaves as Fractions before its native charge ends.
                                        exact = {p: tuple(map(K._exact, p)) for p in K._points(poly)} if amount and retain_polys else {}
                                        poly = tuple(tuple(exact[p] for p in ring) for ring in poly) if exact else ()
                                        del exact  # its keys are native points charged to this scratch
                                del angular_piece
                                work = scratch.work_units
                            except BaseException:
                                # Native values go before the scratch unwinds, not with the traceback (as _Chain2.clip).
                                poly = angular_piece = exact = None
                                raise
                        arena.work(work)
                        volume += amount
                        if amount and retain_polys:
                            if _precomputed is None:
                                arena.keep(tuple(q for p in B._points(poly) for q in p), sum(map(len, poly)))
                            pieces.append((poly, radial, amount))
                    del angular, poly
                except BaseException:
                    # Likewise before the component's owner unwinds.
                    poly = angular = angular_piece = None  # noqa: F841 -- cleared for the traceback, never read
                    raise
            if volume == 0:
                if hi != 0:
                    if missing is not None and lo > 0 and measure.get('positive_witness_point_m') is not None:
                        missing.append((voxel, _compact_witness(voxel,
                            measure['positive_witness_point_m'], component, posed, layer)))
                        continue
                    raise V.VolumeError('positive or unresolved differential material has no thermal surrogate; refine geometry: '
                        +str(dict(support_id=support.support_id, logical_cell_id=logical,
                            source_key=row['source_key'], voxel_index=row.get('voxel_index'),
                            lower_m3=str(lo), upper_m3=str(hi),
                            positive_witness_m3=measure['positive_witness_m3'])))
                continue
            error = max(abs(volume-lo), abs(volume-hi))
            metadata = dict(kind='exterior', logical_cell_id=logical, source_key=row['source_key'],
                plate_id=row['plate_id'], material_support_kind=row['kind'],
                physical_support=dict(differential_support_id=support.support_id, logical_cell_id=logical),
                physical_volume_bounds_m3=list(map(E._enc, (lo, hi))),
                geometry_volume_max_deviation_m3=E._enc(error))
            for index, (poly, radial, _) in enumerate(pieces):
                result.append((logical, poly, metadata, voxel, radial, error if index == 0 else Q(0)))
    return result


def _thermal_span(value, max_witness_refinements, end_geometry_provider):
    """The validated exact thermal span cap, or None when there is none."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, Q, float)) or (
            isinstance(value, float) and not math.isfinite(value)):
        raise V.VolumeError('max_thermal_span_m must be a finite real number')
    span = Q(value)
    if span <= 0:
        raise V.VolumeError('max_thermal_span_m must be positive')
    if not max_witness_refinements:
        # The cap acts on the witness grid's knots; without witness refinement there is no grid to cap.
        raise V.VolumeError('max_thermal_span_m needs max_witness_refinements > 0')
    if end_geometry_provider is not None:
        # The provider supplies its own end witness grid; a cap there would be silently unused.
        raise V.VolumeError('max_thermal_span_m cannot be combined with an end_geometry_provider')
    return span


def _capped_spans(lines, span, arena):
    """Each axis's knots with every gap wider than ``span`` split evenly, exactly; the original knots stay.

    Thermal-only: the witness grid starts from these knots, so the planar facets of the exterior heat cells follow the
    curved shell more closely. Physical supports and their measured volumes are unchanged. The added knots are
    counted and charged to the arena before any is made.
    """
    parts = []
    for axis in lines:
        row = []
        for a, b in pairwise(axis):
            ratio = (b-a)/span
            row.append(-(-ratio.numerator//ratio.denominator))
        parts.append(row)
    # a+(b-a)k/n = ((n-k)p_a q_b + k p_b q_a)/(q_a q_b n) is no wider than a, b, the larger denominator and n
    # twice (with a carry bit each); charge every added knot before making any.
    added = payload = 0
    for axis, row in zip(lines, parts, strict=True):
        for (a, b), n in zip(pairwise(axis), row, strict=True):
            if n > 1:
                added += n-1
                payload += (n-1)*((V._bits(a)+V._bits(b)+max(a.denominator.bit_length(), b.denominator.bit_length())
                                   + 2*(n.bit_length()+1)+7)//8)
    arena._retain(V._accounting.keep_bytes_from_payload(added, payload, 2*added))
    capped = []
    for axis, row in zip(lines, parts, strict=True):
        knots = [axis[0]]
        for (a, b), n in zip(pairwise(axis), row, strict=True):
            knots.extend(a+(b-a)*Q(k, n) for k in range(1, n))
            knots.append(b)
        capped.append(tuple(knots))
    return tuple(capped)


def _witness_grid(supports, lines, *, endpoint, integration_width, max_leaves,
                  max_refinements, budget, arena, measures=None, booked=None,
                  pose_memo=None, endpoints=None, _checkpoint=None):
    """Refine one continuous radial interpolant at certified interior points.

    Squared radius in an orthogonal chart is a sum of three one-dimensional
    quadratics. Inserting all coordinates of an interior point makes the
    shared interpolant exact there. Thus a certified positive physical piece
    has a positive thermal neighbourhood, without altering its real volume.
    The common axis knots prevent cracks between different source components.
    Refining an interpolant of a convex quadratic can only decrease it, while
    it remains above the true squared radius. Consequently a STRICT interior
    witness already inside the outer interpolant remains inside both radial
    bounds after later insertions. One pointwise pass suffices; repeatedly
    constructing every Cartesian product tile here serves no mathematical
    purpose and needlessly consumes the finite predicate-work allowance.

    A component that gets no cell can still have thermal volume at the inner
    sphere, which its neighbours would leave as a gap. After the witnesses, its
    corners get knots until the facet surface no longer passes outside them.
    """
    knots = [set(axis) for axis in lines]
    measures = {} if measures is None else measures
    items, empty, poses = [], {}, {}
    refined = False
    # The same representative planes as the neighbouring cells (_support_cells), or the corners would not meet.
    pose = (D._make_mesh_constraint_pose(arena, pose_memo=pose_memo) if booked is not None else
            lambda value, time: D._constraint_pose(value, time, time, 24, arena))

    def insert(local, square, enough):
        nonlocal refined
        # The interpolation error is separable even for a translated,
        # rationally rotated orthogonal chart: all cross/linear terms
        # interpolate exactly. Insert the largest remaining error
        # term first, and no gratuitous extra knots.
        errors = _radial_interpolation_errors(ordered, local)
        arena.work(32+sum(map(len, ordered)))
        for axis in sorted(range(3), key=lambda j: errors[j], reverse=True):
            if enough(square+sum(errors)):
                break
            if local[axis] not in knots[axis]:
                knots[axis].add(local[axis])
                insort(ordered[axis], local[axis])
            arena.keep((local[axis],), 1)
            errors[axis] = Q(0)
            refined = True
        return square+sum(errors)

    def note_empty(support, row, components, box=None, layer=None):
        if not any(c['constraints'] for c in components):
            return
        if box is None:
            box = V.CartesianCell.from_record(row['voxel'], budget=budget)
            layer = V.RadialLayer(*(W._decode(row['radial_layer'][k]) for k in
                ('radius_m', 'top_depth_m', 'bottom_depth_m')), budget=budget)
        time = D._support_pose_input(support, endpoint, budget, row)[1]

        def plane(value):
            # Many supports share a moving plane, so each distinct one is posed once.
            key = time, canonical_json(value)
            if key not in poses:
                normal, _, offset = pose(value, time)
                poses[key] = normal, offset = tuple(map(Q, normal)), Q(offset)
                arena.keep((*normal, offset), 4)
                arena._retain(len(key[1]))
            return poses[key]

        inner = layer.bottom_radius_m**2
        for point, square in _empty_corners(row, components, box, layer, plane, budget, arena):
            if (*point, inner) in empty:
                continue
            with V._work((*point, *box._geometry()), budget, convert_values=False):
                local = tuple(sum(box.basis[i][j]*(point[i]-box.origin_m[i]) for i in range(3)) for j in range(3))
            arena.keep((*point, inner, square, *local), 4)
            empty[(*point, inner)] = local, square

    for support in supports:
        row = D._support_kept(support)[0] if hasattr(support, '_json') else support.record()
        if endpoints is not None:
            AE.bind_support(endpoints, support, row)
        if _unposed(booked, row):
            note_empty(support, row, row['components'])
            continue
        dropped = []
        posed = (
            D._posed_support_data(row, support.support_id, endpoint=endpoint, budget=budget) if booked is None else
            D._mesh_posed_support_data(support, row, endpoint=endpoint, booked=booked,
                                       budget=budget, pose_memo=pose_memo, arena=arena, _raw=True))
        box = V.CartesianCell.from_record(row['voxel'], budget=budget)
        layer = V.RadialLayer(*(W._decode(row['radial_layer'][k]) for k in
            ('radius_m', 'top_depth_m', 'bottom_depth_m')), budget=budget)
        with ComponentVolumeQueries(support, budget=budget, _record=row,
                                    _charge=getattr(support, 'take_charge', None), _geometry=(layer, box)) as volumes:
            for component in row['components']:
                logical = component['logical_cell_id']
                if _unbooked(booked, logical):
                    dropped.append(component)
                    continue
                key = (support.support_id, logical, endpoint)
                measure = measures.get(key)
                if measure is None:
                    measure = AE.measure_endpoint(volumes, endpoints, logical, endpoint=endpoint,
                        max_width_m3=integration_width, max_leaves=max_leaves,
                        positive_witness=True, _end_shell=endpoint == 'end',
                        _funded=(None if endpoints is None else endpoints.claim), _checkpoint=_checkpoint).record()
                    arena._retain(4096+2*_width(measure), category='thermal-certified-volume-cache')
                    measures[key] = measure
                low, high = map(W._decode, (measure['lower_m3'], measure['upper_m3']))
                if high == 0:
                    dropped.append(component)
                    continue
                values = tuple(map(W._decode, measure['positive_witness_point_m']))
                with V._work((*values, *box._geometry(), *layer._geometry()), budget, convert_values=False):
                    local = _compact_witness(box, measure['positive_witness_point_m'], component, posed, layer)
                    physical = tuple(box.origin_m[i]+sum(box.basis[i][j]*local[j] for j in range(3))
                                     for i in range(3))
                    square = O._dot(physical, physical)
                arena._retain(1024+4*sum((V._bits(v)+7)//8 for v in (*physical, *local, square)),
                              category='thermal-certified-volume-cache')
                items.append(((*physical, layer.top_radius_m, layer.bottom_radius_m, *local), values, box, layer,
                              local, square))
        note_empty(support, row, dropped, box, layer)
    # Geometric order: the greedy insertion below depends on the order of the points, so they are taken in a geometric
    # order (the full key: physical point, the layer's radii, the chart point), never the given order, which
    # follows a hash of names upstream.
    items.sort(key=lambda item: item[0])
    ordered = [sorted(axis) for axis in knots]    # kept sorted: a witness adds at most three knots
    for _, values, box, layer, local, square in items:
        with V._work((*values, *box._geometry(), *layer._geometry()), budget, convert_values=False):
            surrogate = insert(local, square, lambda r: r < layer.top_radius_m**2)
            if not layer.bottom_radius_m**2 < surrogate < layer.top_radius_m**2:
                raise V.VolumeError('certified interior knot failed to produce a positive thermal cell')
    # Later knots only lower the facet surface, so neither group undoes the other. Geometric order, as above.
    for (*_, inner), (local, square) in sorted(empty.items()):
        with V._work((*local, square, inner), budget, convert_values=False):
            insert(local, square, lambda r: r <= inner)
    return tuple(map(tuple, ordered)), measures, int(refined)


def _radial_interpolation_errors(lines, point):
    """Exact q_h(x)-|x|² terms in an orthogonal Cartesian chart."""
    result = []
    for axis, x in zip(lines, point):
        at = bisect_right(axis, x)-1
        result.append((x-axis[at])*(axis[min(at+1, len(axis)-1)]-x))    # zero on the last knot
    return result


def _encode_mesh_record(record):
    """Encode the complete mesh while decoding one issued support at a time.

    Each ordinary JSON call keeps the value's original container depth, so
    nested values retain the full encoder's recursion and failure behaviour.
    Only fixed wrapper punctuation is removed; every field is encoded.
    """
    with BytesIO() as output:
        output.write(b'{')
        for at, (key, value) in enumerate(sorted(record.items())):
            if at:
                output.write(b',')
            if key != 'support_tables':
                encoded = canonical_json({key: value})
                output.write(encoded[1:-1])
                continue
            output.write(b'"support_tables":{')
            for table_at, (name, table) in enumerate(sorted(value.items())):
                if table_at:
                    output.write(b',')
                if name != 'differential_supports':
                    encoded = canonical_json({'support_tables': {name: table}})
                    output.write(encoded[len(b'{"support_tables":{'):-2])
                    continue
                output.write(b'"differential_supports":{')
                for support_at, (ident, support) in enumerate(sorted(table.items())):
                    if support_at:
                        output.write(b',')
                    encoded = canonical_json({'support_tables': {'differential_supports': {ident: support.record()}}})
                    output.write(encoded[len(b'{"support_tables":{"differential_supports":{'):-3])
                output.write(b'}')
            output.write(b'}')
        output.write(b'}')
        return output.getvalue()


def _validate_mesh_supports(supports, foreign, fields=None):
    # A PartitionV2 inventory is read in place: the fields foreign() reads and each component's logical id.
    # A structural refusal there, or a foreign support, leaves the decision to the decoding passes below;
    # budget, contract and cancellation failures propagate.
    view = getattr(supports, 'view', None)
    if fields is not None and view is not None:
        from atlas_tectonics._private.integration.geometry import (
            partition_native_patch as P,
        )
        if P._is_v2(view):
            try:
                component_ids = P.v2_mesh_inventory(view, fields, foreign)
            except (KeyError, TypeError, V.VolumeError):
                component_ids = None
            if component_ids is not None:
                return component_ids
    # Preserve the original parse-before-validation failure order without
    # retaining a decoded copy of every complete support at the same time.
    # While every support parses and passes, one decode serves the interval
    # check and the component inventory (and warms D._support_records for the
    # subsequent passes). The first support that does not, for any reason
    # those two readings can raise, sends the whole inventory through the
    # three ordered passes, which alone decide the failure.
    component_ids, staged = [], False
    for support in supports:
        has_json = hasattr(support, '_json')
        r, cached = D._support_cached_or_decode(support) if has_json else (support.record(), False)
        try:
            staged = bool(foreign(r))
            if not staged:
                component_ids.extend([c['logical_cell_id'] for c in r['components']])
                if has_json and not cached:
                    D._support_cache_put(support, r)
        except Exception:
            staged = True
        del r
        if staged:
            break
    if staged:
        for support in supports:
            support.record()
        if any(foreign(r) for r in (s.record() for s in supports)):
            raise V.VolumeError('thermal support belongs to a different physical interval')
        component_ids = [c['logical_cell_id'] for s in supports for c in s.record()['components']]
    return component_ids


def _passing(supports, endpoints):
    """The supports for one pass over them: an in-memory PartitionV2 is decoded straight from its columns.

    Each row equals the issued support's decoded canonical bytes. Any other source is passed through.
    """
    from atlas_tectonics._private.codecs import record_views as RV
    from atlas_tectonics._private.integration.geometry import (
        partition_native_patch as P,
    )
    view = getattr(supports, 'view', None)
    if (type(supports) is P._Supports and view is not None and P._is_v2(view)
            and type(view._record._columns) is RV._Memory):
        return closing(P.direct_supports(view, refs=endpoints is not None))
    return nullcontext(supports)


@contextmanager
def _endpoint_pass(supports, *, endpoint, booked, local_width, max_leaves, budget, parallel, measures=None):
    """Scope optional endpoint workers strictly to one active CVB pass. An end pass has none: the shell stop leaves too little work."""
    if parallel is None:
        yield None
        return
    prefilled = frozenset(k[1] for k in measures) if measures else None
    if booked is None and not prefilled:
        keep = None
    elif booked is None:
        def keep(key):
            return key not in prefilled
    elif not prefilled:
        def keep(key):
            return not _unbooked(booked, key)
    else:
        def keep(key):
            return not _unbooked(booked, key) and key not in prefilled
    automatic = S.open_automatic(budget=budget, max_width_m3=local_width,
                                 max_leaves=max_leaves, policy=parallel)
    endpoints = None
    try:
        endpoints = AE.open_automatic_endpoints(automatic, local_width,
                                                keep=keep, endpoints=(endpoint,))
        if endpoints is not None:
            endpoints.prepare(supports)
        yield endpoints
    finally:
        try:
            if endpoints is not None:
                endpoints.close()
        finally:
            try:
                automatic.close()
            finally:
                automatic.finish()


def _support_ids(supports):
    """The supports' identifiers. A compact partition gives them from its view: walking it would issue a
    handle (export, encoding and digest) for each support only to read its name."""
    view = getattr(supports, 'view', None)
    return ([s.support_id for s in supports] if view is None else
            [view.support_id(index) for index in range(len(supports))])


def _support_json_bytes(supports):
    """The summed canonical sizes of the supports. A compact partition's index holds each size: walking it
    would issue a handle (export, encoding and digest) for every support only to measure it."""
    view = getattr(supports, 'view', None)
    if view is not None:
        from atlas_tectonics._private.integration.geometry.partition_native_patch import _is_v2
        if _is_v2(view):
            view.identity()
            return sum(identity.canonical_bytes for identity in view._index.value[2])
    return sum(len(s._json) for s in supports)


def _build_differential_mesh(funding, bounds, supports, *, endpoint,
                            max_geometry_volume_error_m3, max_leaves, budget,
                            thermal_subdivisions=1, max_witness_refinements=0, closed_graph=None,
                            witness_observer=None, end_geometry_provider=None, parallel=None,
                            max_thermal_span_m=None, compact=False, _endpoint_checkpoints=None):
    """Build the complete endpoint mesh bound to the actual ALE inventory.

    Basal compartment exclusions are actual funded Cartesian supports. Only the
    declared open basal faces may have no neighbouring spatial thermal cell;
    both these faces and all exposed reservoir cuts require an explicit thermal
    condition from the heat caller.
    Any other face with one owner is kept without a condition, and the heat
    solve treats it as insulated. A caller that expects a closed domain checks
    that itself: this builder does not look for gaps.

    ``closed_graph`` is the exact carried-volume closure of these interval
    bounds. With it the cells are the components that carry booked material,
    as the heat solve requires: a component with no booked end volume gets no
    cell and is not measured, and the declared geometry error is shared among
    the booked components only, since the others have no surrogate at all.
    A support none of whose components is booked is read, and its components
    listed as unbooked (``_unposed``). The witness pass still cuts the ones that
    straddle the inner sphere, to place grid lines that leave no gap there.
    Every booked component still needs its certified volume within that share
    and a certified positive subset. The closure must name these bounds by
    identity and hold every component of the supports as an active or
    inactive cell; its own identity is recorded, and the heat solve accepts
    the mesh only with that same graph. Without it nothing changes.
    """
    _LIVE_MESH = None
    if compact:
        # Compact output only: the native route imports no private packing code.
        from atlas_tectonics._private.integration.geometry import live_mesh_patch as _LIVE_MESH
    if end_geometry_provider is not None:
        from atlas_tectonics._private.integration.geometry import endpoint_factory as _Q297_AUTHORITY
        _Q297_AUTHORITY.require_claim(end_geometry_provider, funding=funding, bounds=bounds,
            supports=supports, closed_graph=closed_graph, budget=budget, endpoint=endpoint)
    static = type(bounds) is D.DifferentialInitialBounds
    width = W._q(max_geometry_volume_error_m3)
    if (type(thermal_subdivisions) is not int or thermal_subdivisions < 1 or
            thermal_subdivisions & (thermal_subdivisions-1) or thermal_subdivisions**3 > max_leaves):
        raise V.VolumeError('shared dyadic thermal subdivision within the declared leaf ceiling required')
    from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
    f = funding.descriptor()
    if type(bounds) is SpatialALEBounds and not LIVE_SPATIAL.LIVE_COMPOSITE.is_compact(bounds._json):
        b = LIVE_SPATIAL.holder_members(
            bounds,
            (
                'cells', 'grid_id', 'grid_lines', 'interval_id',
                'parent_partition_id', 'partition_id',
                endpoint + '_support_id', endpoint + '_time_s',
                'trajectory_id' if endpoint == 'end' else 'prior_trajectory_id',
            ),
            budget=budget,
        )
    else:
        b = bounds.record()
    booked = None
    if closed_graph is not None:
        booked = _booked_end_volumes(closed_graph, budget)
    ids = _support_ids(supports)
    def foreign(r):
        return ((r.get('current_geometry_id') != b['current_geometry_id'] or r['start_time_s'] != b['time_s'])
                if static else (r['interval_id'] != b['interval_id'] or r[endpoint+'_time_s'] != b[endpoint+'_time_s']))
    component_ids = _validate_mesh_supports(supports, foreign, ('current_geometry_id', 'start_time_s') if static
                                            else ('interval_id', endpoint+'_time_s'))
    bounded = {r['cell_id']: r for r in b['cells'] if r['kind'] == 'exterior'}
    support_id = b['support_id'] if static else b[endpoint+'_support_id']
    with budget.reserve(131072+2*funding._snapshot.nbytes+2*LIVE_SPATIAL.holder_bytes(bounds)+
                        2*_support_json_bytes(supports), category='differential-thermal-mesh'), B._Arena(budget) as arena:
        candidates, boxes, radials, groups = [], {}, {}, {}
        errors = CarrySum(Q(0))
        pose_memo = {}
        if booked is not None:
            arena.keep(tuple(booked.values()), len(booked))
        carried = (component_ids if booked is None else
                   [key for key in component_ids if not _unbooked(booked, key)])
        local_width = width/(2*max(1, len(carried)))
        shared, measures, refinements = None, None, 0
        if max_witness_refinements:
            lines = tuple(tuple(map(W._decode, axis)) for axis in b['grid_lines'])
            if max_thermal_span_m is not None:
                lines = _capped_spans(lines, max_thermal_span_m, arena)
            measures = {}
            if static:
                # One identity of the immutable issued bounds serves every row.
                bounds_id = bounds.bounds_id
                for row in bounded.values():
                    low, high = map(W._decode, row['volume_bounds_m3'])
                    if high-low <= local_width and (high == 0 or
                            low > 0 and row.get('positive_witness_point_m') is not None):
                        key = (row['support_id'], row['cell_id'], endpoint)
                        measures[key] = dict(lower_m3=row['volume_bounds_m3'][0],
                            upper_m3=row['volume_bounds_m3'][1], met=True,
                            positive_witness_m3=row['positive_witness_m3'],
                            positive_witness_point_m=row.get('positive_witness_point_m'),
                            source_initial_bounds_id=bounds_id)
                arena.stack.enter_context(budget.reserve(4096+2*_width(list(measures.values())),
                    category='thermal-certified-volume-cache'))
            if end_geometry_provider is None:
                with _endpoint_pass(supports, endpoint=endpoint, booked=booked, local_width=local_width,
                                    max_leaves=max_leaves, budget=budget,
                                    parallel=None if endpoint == 'end' else parallel,
                                    measures=measures) as endpoints, _passing(supports, endpoints) as passing:
                    shared, measures, refinements = _witness_grid(passing, lines, endpoint=endpoint,
                        integration_width=local_width, max_leaves=max_leaves,
                        max_refinements=max_witness_refinements, budget=budget, arena=arena, measures=measures,
                        booked=booked, pose_memo=pose_memo, endpoints=endpoints, _checkpoint=_endpoint_checkpoints)
            else:
                shared, measures, refinements = _Q297_AUTHORITY.prepare(end_geometry_provider,
                    funding=funding, bounds=bounds, supports=supports, closed_graph=closed_graph,
                    endpoint=endpoint, lines=lines, integration_width=local_width, max_leaves=max_leaves,
                    max_refinements=max_witness_refinements, budget=budget, arena=arena, measures=measures,
                    booked=booked, bounds_record=b)
            if witness_observer is not None:
                witness_observer(tuple(map(len, shared)), refinements, budget.peak_reserved_bytes)
        aggregate = thermal_subdivisions != 1 or shared is not None
        # A native record encodes support.record(); the compact store streams shared support rows instead.
        tables = dict(voxels={}, differential_supports=_LIVE_MESH.support_table(supports) if _LIVE_MESH is not None else
                      {ids[at]: s for at, s in enumerate(supports)})
        native = {r['physical_cell_id']: r for r in b['cells'] if r['kind'] == 'collar'}
        for cell_record in f['cell_geometries']:
            cell = V.CartesianCell.from_record(cell_record, budget=budget)
            bound = native.get(cell.cell_id)
            if bound is None:
                raise V.VolumeError('actual native cell is absent from the ALE inventory')
            logical = bound['cell_id']
            key = E._hash(dict(logical_cell_id=logical, support_id=support_id))
            tables['voxels'][cell.cell_id] = cell.record()
            metadata = dict(kind='collar', index=bound['index'], logical_cell_id=logical,
                physical_cell_id=cell.cell_id, physical_support=dict(voxel_id=cell.cell_id),
                physical_volume_bounds_m3=[E._enc(cell.volume_m3)]*2,
                geometry_volume_max_deviation_m3=E._enc(0))
            candidates.append((key, B._box(cell), metadata)); boxes[key] = cell
        unbooked = []
        support_cells = _support_cells if end_geometry_provider is None else (lambda support, **options: _Q297_AUTHORITY.support_cells(end_geometry_provider, support, **options))
        with (_endpoint_pass(supports, endpoint=endpoint, booked=booked, local_width=local_width,
                             max_leaves=max_leaves, budget=budget, parallel=None if endpoint == 'end' else parallel)
              if end_geometry_provider is None and measures is None else nullcontext(None)) as endpoints, \
                (_passing(supports, endpoints) if end_geometry_provider is None else nullcontext(supports)) as passing:
            extra = (dict(pose_memo=pose_memo, endpoints=endpoints, _checkpoint=_endpoint_checkpoints)
                     if end_geometry_provider is None else {})
            options = dict(endpoint=endpoint, integration_width=local_width, max_leaves=max_leaves,
                budget=budget, arena=arena, subdivisions=thermal_subdivisions,
                shared_lines=shared, measures=measures, booked=booked, unbooked=unbooked, **extra)
            if parallel is not None and measures is not None and end_geometry_provider is None:
                from .support_cells_parallel import support_rows
                rows = support_rows(passing, parallel, options, _precompute=aggregate)
            else:
                rows = (support_cells(support, **options) for support in passing)
            try:
                for pieces in rows:
                    for piece, (logical, poly, metadata, box, radial, error) in enumerate(pieces):
                        bound = bounded.get(logical)
                        if bound is None:
                            raise V.VolumeError('positive physical thermal component is missing from ALE bounds')
                        key = E._hash(dict(logical_cell_id=logical, support_id=support_id))
                        part = key if not aggregate else E._hash(dict(cell_id=key, piece=piece))
                        candidates.append((part, poly, metadata)); boxes[key] = box
                        radials.setdefault(key, []).extend(radial)
                        groups[part] = key
                        if error:
                            errors.add(error)
                    del pieces
            finally:
                rows.close()
                del options, extra
        # Cache, bounds rows, collar rows and component IDs end with the support loop.
        del measures, bounded, native, component_ids
        total_error = errors.total()
        if total_error > width:
            raise V.VolumeError('differential thermal surrogate exceeds declared physical geometry error')
        total_error = _round_stored_deviation(total_error, width)
        with B._ChildArena(arena) as match_scratch:
            face_planes = {}
            route, exact = B._resident(), {} if aggregate else None
            with (nullcontext() if route is B or not aggregate else route._NativeRetained(match_scratch)) as held:
                cells, faces = E._assemble(_LIVE_MESH.drain(candidates) if _LIVE_MESH is not None else candidates,
                                           arena, _face_planes=face_planes, _plane_arena=match_scratch,
                                           _owner_groups=groups, _exact=exact, _exact_owner=held)
                del candidates
                if aggregate:
                    cells, faces = _aggregate_cells(cells, faces, groups, boxes, arena, exact)
                    exact.clear()    # before their surcharge ends
            by_cell = {c['cell_id']: c for c in cells}
            required_thermal = _classify_faces(faces, face_planes, boxes, radials, by_cell, match_scratch)
            del face_planes
        basal = f.get('basal_inventory')
        native_boxes = [boxes[k] for k in by_cell if by_cell[k]['kind'] == 'collar']
        if basal:
            required_thermal.extend(_reservoir_thermal_boundaries(faces, by_cell, native_boxes,
                dict(basal, excluded_cells=f['excluded_static_cells']), budget, arena))
        # Assembly and boundary indexes end before packaging.
        del boxes, radials, groups, by_cell, native_boxes
        trajectory_id = b['trajectory_id' if static or endpoint == 'end' else 'prior_trajectory_id']
        record: dict[str, Any] = dict(schema='atlas.source-bound-exterior-thermal-mesh.v1', method=E.METHOD,
            physical_geometry_family='differential-plate-component-partition-v1',
            funding_id=funding.funding_id, source=f['source'], support_id=support_id,
            trajectory_id=trajectory_id, endpoint=endpoint,
            support_ids=ids,
            time_s=b['time_s'] if static else b[endpoint+'_time_s'], grid_id=b['grid_id'], grid_lines=b['grid_lines'],
            cells=cells, faces=faces, support_tables=tables,
            required_thermal_boundary_faces=sorted(required_thermal),
            geometry_volume_max_deviation_m3=E._enc(total_error), max_geometry_volume_error_m3=E._enc(width),
            radial_rule='continuous piecewise-affine Cartesian interpolant of squared radius',
            scope='thermal metrics on actual material components; no physical volume replacement or stock creation')
        if booked is not None:
            record['booked_cell_rule'] = dict(closed_graph_id=closed_graph.geometry_id,
                booked_components=len(carried), components_without_booked_material=len(unbooked),
                rule='cells are the components with a positive exactly booked end volume; the others are not '
                     'measured and have no surrogate; the geometry error is shared among booked components')
        if static:
            record.update(current_geometry_id=b['current_geometry_id'], partition_id=b['partition_id'],
                          initial_bounds_id=bounds.bounds_id)
        else:
            record.update(interval_id=b['interval_id'], ale_bounds_id=bounds.bounds_id,
                          partition_id=b['partition_id'], parent_partition_id=b['parent_partition_id'])
        if thermal_subdivisions != 1:
            record['thermal_subdivisions'] = thermal_subdivisions
        if shared is not None:
            record['thermal_shared_lines'] = [list(map(E._enc, axis)) for axis in shared]
            if max_thermal_span_m is not None:
                record['max_thermal_span_m'] = E._enc(max_thermal_span_m)
            record['max_thermal_witness_refinements'] = max_witness_refinements
        if aggregate:
            record['thermal_aggregation'] = 'exact same-physical-cell volume/moments and internal-facet cancellation'
        if _LIVE_MESH is not None:
            return _LIVE_MESH.own_record(record, budget)
        return _owned_mesh(_encode_mesh_record(record), budget)


def _owned_mesh(encoded, budget):
    """The ExteriorMesh of a canonical record, its retained bytes booked for its life."""
    lease = budget.reserve(8192+4*len(encoded), category='differential-thermal-mesh-retained')
    lease.__enter__()
    try:
        result = object.__new__(E.ExteriorMesh)
        object.__setattr__(result, '_json', encoded); object.__setattr__(result, '_resource', budget)
        weakref.finalize(result, lease.__exit__, None, None, None)
        return result
    except BaseException:
        lease.__exit__(None, None, None)
        raise


def build_differential_mesh(funding, bounds, supports, *, endpoint,
                            max_geometry_volume_error_m3, max_leaves, budget,
                            thermal_subdivisions=1, max_witness_refinements=0, closed_graph=None, compact_context=None,
                            witness_observer=None, end_geometry_provider=None, parallel=None,
                            max_thermal_span_m=None, _endpoint_checkpoints=None):
    authority = None
    if end_geometry_provider is not None:
        from atlas_tectonics._private.integration.geometry import endpoint_factory as authority
        authority.claim(end_geometry_provider, funding=funding, bounds=bounds, supports=supports,
                        closed_graph=closed_graph, budget=budget, endpoint=endpoint)
    try:
        max_thermal_span_m = _thermal_span(max_thermal_span_m, max_witness_refinements, end_geometry_provider)
        kwargs: dict[str, Any] = dict(endpoint=endpoint, max_geometry_volume_error_m3=max_geometry_volume_error_m3,
            max_leaves=max_leaves, budget=budget, thermal_subdivisions=thermal_subdivisions,
            max_witness_refinements=max_witness_refinements, closed_graph=closed_graph,
            witness_observer=witness_observer, end_geometry_provider=end_geometry_provider,
            parallel=parallel, max_thermal_span_m=max_thermal_span_m, _endpoint_checkpoints=_endpoint_checkpoints)
        saved = None
        if end_geometry_provider is None:
            # #91: a mesh is saved whole as it completes and taken by a later run of the same build (a compact
            # build saves its record before packing, which then runs on the taken record as on a built one).
            from atlas_tectonics._private.integration.geometry import mesh_saves
            saved = mesh_saves.open_save(funding, bounds, lambda: _support_ids(supports),
                endpoint=endpoint, closed_graph=closed_graph, compact=compact_context is not None,
                options=dict(max_geometry_volume_error_m3=max_geometry_volume_error_m3, max_leaves=max_leaves,
                             thermal_subdivisions=thermal_subdivisions, max_witness_refinements=max_witness_refinements,
                             max_thermal_span_m=max_thermal_span_m))
        data = None if saved is None else saved.take(budget)
        if compact_context is None:
            if data is not None:
                mesh = _owned_mesh(data, budget)
                saved.note_restored(len(data))
                return mesh
            mesh = _build_differential_mesh(funding, bounds, supports, **kwargs)
            if saved is not None:
                saved.save(mesh._json)
            return mesh
        from atlas_tectonics._private.integration.geometry.live_mesh_patch import (
            _record_bytes, build, own_record, support_table)
        taken = [] if data is None else [data]
        restored_bytes = len(data) if data is not None else 0
        del data

        def builder(*args, **options):
            if taken:
                return own_record(mesh_saves.restored_record(taken.pop(), support_table(supports), budget), budget)
            held = _build_differential_mesh(*args, **options)
            if saved is not None:
                with budget.reserve(_record_bytes(held.value), category='differential-thermal-mesh-save-text'):
                    saved.save(mesh_saves.encoded_record(held.value))
            return held
        mesh = build(builder, (funding, bounds, supports), kwargs | {'compact': True}, compact_context)
        if restored_bytes:
            saved.note_restored(restored_bytes)
        return mesh
    finally:
        if authority is not None:
            authority.release(end_geometry_provider)
