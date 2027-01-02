"""Closed, space-time finite-volume transport with disappearing cut cells.

The geometry producer owns physical support and the interval flux certificate.
This operator relies on the producer's exact discrete GCL check. Backward-Euler upwinding is an
explicitly selected FIRST-ORDER method, never a fallback from MUSCL/SSPRK2.
Reference: Schlichting & Seis (2018), doi:10.1007/s00211-017-0935-1,
implicit upwind method; moving geometry uses integrated ALE face measures.
The fixed-mesh paper does not establish accuracy of our geometry producer.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from fractions import Fraction as Q
import hashlib
import heapq
import math
import re
import weakref
from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
from atlas_tectonics._private.integration import live_transport_result as LIVE_TRANSPORT

import numpy as np
from scipy import sparse
from scipy.linalg.lapack import get_lapack_funcs
from scipy.sparse.linalg import gmres

from atlas_tectonics._exact_runtime import selected
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics._validation import _float_quanta as _dyadic_integer, _quanta_float
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from atlas_tectonics.integration.coupling.regional_inventory import InventoryRefused, _width, _project
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
from atlas_tectonics.regional.heat3d import _cancel
from atlas_shared.execution.budgets import _GrowingLease, _ResizableLease, _preserve_workspace, _workspace
from atlas_shared.exact.exact_arithmetic import CarrySum, tree_sum
from atlas_tectonics.integration.resources import _difference_bits
from atlas_tectonics.integration.resources import _integer_storage
from atlas_tectonics.integration.resources import _retain_result, canonical_json as _json
from atlas_tectonics.mechanics.stokes_execution import _native_lease

# Iterative refinement of the implicit solve stops at this componentwise
# backward error, after this many corrections, when a correction does not
# converge or fails to halve the largest residual (one that does not reduce
# it is not kept), or when that residual is below the double range.
COMPONENTWISE_BACKWARD_ERROR = Q(1, 2**40)
MAX_REFINEMENTS = 32
# Refinement does not resolve what a double cannot hold. The floor is the
# smallest positive normal double, applied before the binary projection to a
# cell's concentration and, where it has an endpoint volume, to its stock.
_FLOOR = Q(1, 2**1022)
_SCHEMA_V1 = 'atlas.spatial-implicit-transport.v1'
_SCHEMA_V2 = 'atlas.spatial-conservative-transport.v2'
PLM_GL3 = 'conservative-plm-gl3'
PLM_GL3_MI = 'conservative-plm-gl3-mi'
GL3_METHODS = (PLM_GL3, PLM_GL3_MI)
PLM_METHODS = ('conservative-plm', *GL3_METHODS)
_METHODS = ('implicit-upwind', *PLM_METHODS)
MIDPOINT = 'midpoint-annular-clip-v1'
GL3 = 'gl3-annular-clip-v1'
GL3_MI = 'gl3-moving-interface-v1'
_MESH_SCHEMA = 'atlas.source-bound-exterior-thermal-mesh.v1'
_LIMITER_BITS = 53
_FALLBACK_REASONS = ('moving_interface', 'no_directed_flux_moment', 'missing_start_centre',
                     'reservoir', 'no_usable_slope')
_FALLBACK_REASON_SET = frozenset(_FALLBACK_REASONS)
_FALLBACK_SUBREASONS = (
    'no_receipt', 'native_contact', 'two_way_velocity', 'nonpositive_flux',
    'cert_mismatch', 'midpoint_empty', 'midpoint_flux_mismatch', 'outside_face',
    'missing_support', 'no_partition',
)
_RESERVOIR_KINDS = frozenset(('inventory', 'finite-inventory', 'finite-reservoir',
                              'reservoir', 'algebraic-port'))
_MISSING = object()
_QUADRATURE_FIELD = 'material_quadrature_m3'
_COMPONENT_PREFIX = 'component_mass_kg:'
_lib = selected.library()
_MPQ = None if _lib is None else _lib.mpq


def _short(value, up=None):
    """``value`` on a binary step at most 2**-128 of itself: to the nearest, or towards plus or minus infinity."""
    n, d = value.numerator, value.denominator
    if not n:
        return value
    shift = 128+1+d.bit_length()-abs(n).bit_length()
    n, d = n << max(shift, 0), d << max(-shift, 0)
    units = (2*n+d)//(2*d) if up is None else -(-n//d) if up else n//d
    kind = type(value)
    return kind(units << max(-shift, 0))/(1 << max(shift, 0))


def _exact_scalar(value, exact):
    kind = type(value)
    if kind is bool:
        raise TectonicsError('boolean is not a valid exact transport scalar')
    if kind is exact:
        return value
    if kind is list and len(value) == 2 and type(value[0]) is str and type(value[1]) is str:
        return _q(value, exact)
    if kind is float and not math.isfinite(value):
        raise TectonicsError('non-finite float in transport geometry')
    try:
        return exact(value)
    except (ValueError, TypeError, OverflowError, ZeroDivisionError) as exc:
        raise TectonicsError('invalid exact scalar in transport geometry') from exc


def _vec3_exact(raw, exact):
    if type(raw) not in (list, tuple) or len(raw) != 3:
        raise TectonicsError('3-vector required in transport geometry')
    return tuple(_exact_scalar(v, exact) for v in raw)


def _normalise_spec(value):
    kind = type(value)
    if kind is dict:
        return {str(k): _normalise_spec(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if kind in (list, tuple):
        return [_normalise_spec(v) for v in value]
    if kind is Q or (_MPQ is not None and kind is _MPQ):
        return _enc(value)
    if kind is float:
        if not math.isfinite(value):
            raise TectonicsError('non-finite float in transfer geometry')
        return value
    return value


def _point_in_face(point_q, spec, exact):
    """Exact plane + polygon containment; bounds alone suffice only for collar_box."""
    verts_raw = spec.get('face_vertices_m')
    if verts_raw is not None:
        if type(verts_raw) not in (list, tuple) or len(verts_raw) < 3:
            raise TectonicsError('face_vertices_m must be a sequence of at least 3 points')
        verts = [_vec3_exact(v, exact) for v in verts_raw]
        bounds = spec.get('face_bounds_m')
        if bounds is not None:
            if type(bounds) not in (list, tuple) or len(bounds) != 2:
                raise TectonicsError('face_bounds_m must be a [lo, hi] pair')
            lo = _vec3_exact(bounds[0], exact)
            hi = _vec3_exact(bounds[1], exact)
            if any(b < a for a, b in zip(lo, hi, strict=True)):
                raise TectonicsError('face_bounds_m lower bound exceeds upper bound')
            if not all(a <= x <= b for a, x, b in zip(lo, point_q, hi, strict=True)):
                return False
        for axis in range(3):
            coords = [v[axis] for v in verts]
            if not (min(coords) <= point_q[axis] <= max(coords)):
                return False
        v0 = verts[0]
        zero = exact(0)
        normal = None
        for idx in range(1, len(verts) - 1):
            u = tuple(verts[idx][a] - v0[a] for a in range(3))
            w = tuple(verts[idx + 1][a] - v0[a] for a in range(3))
            cross = (u[1]*w[2] - u[2]*w[1], u[2]*w[0] - u[0]*w[2], u[0]*w[1] - u[1]*w[0])
            if any(cross):
                normal = cross
                break
        if normal is None:
            return False
        # Require exact coplanarity for every vertex and the candidate point.
        for v in verts:
            if (normal[0]*(v[0] - v0[0]) + normal[1]*(v[1] - v0[1]) + normal[2]*(v[2] - v0[2])) != zero:
                raise TectonicsError('face_vertices_m must be coplanar')
        if (normal[0]*(point_q[0] - v0[0]) + normal[1]*(point_q[1] - v0[1]) + normal[2]*(point_q[2] - v0[2])) != zero:
            return False
        drop = max(range(3), key=lambda a: abs(normal[a]))
        a0, a1 = (a for a in range(3) if a != drop)
        sign = 0
        for idx, p in enumerate(verts):
            q = verts[(idx + 1) % len(verts)]
            cross2 = (q[a0] - p[a0])*(point_q[a1] - p[a1]) - (q[a1] - p[a1])*(point_q[a0] - p[a0])
            if cross2 != zero:
                cur = 1 if cross2 > zero else -1
                if sign == 0:
                    sign = cur
                elif cur != sign:
                    return False
        return True
    bounds = spec.get('face_bounds_m')
    if bounds is None or spec.get('kind') != 'collar_box':
        return False
    if type(bounds) not in (list, tuple) or len(bounds) != 2:
        raise TectonicsError('face_bounds_m must be a [lo, hi] pair')
    lo = _vec3_exact(bounds[0], exact)
    hi = _vec3_exact(bounds[1], exact)
    if any(b < a for a, b in zip(lo, hi, strict=True)):
        raise TectonicsError('face_bounds_m lower bound exceeds upper bound')
    if not any(a == b for a, b in zip(lo, hi, strict=True)):
        return False
    return all(a <= x <= b for a, x, b in zip(lo, point_q, hi, strict=True))


def _resolve_face_centre(spec, exact, moment_method, *, allow_moving=False):
    """Return (centre_float3, disp_float3, fallback_reason) with zero invented threshold.

    Malformed internal face descriptions raise TectonicsError; fallback is used
    only when the moment is missing, u_n includes zero (or non-positive lower
    denominator), or the centre lies outside the face.
    """
    if spec is None:
        return None, None, 'no_directed_flux_moment'
    if type(spec) is not dict:
        raise TectonicsError('transfer geometry entry must be a dict')
    kind = spec.get('kind')
    if spec.get('moment_method') == GL3_MI:
        if not allow_moving:
            return None, None, 'no_directed_flux_moment'
        # A crossing average spans orientations and has no stationary polygon.
        centre = _vec3_exact(spec['face_centre_m'], exact)
        displacement = _vec3_exact(spec['displacement_m'], exact)
        return tuple(map(_project, centre)), tuple(map(_project, displacement)), None
    if kind == 'moving_interface':
        return None, None, 'moving_interface'
    if spec.get('moment_method') == moment_method:
        disp_raw = spec.get('displacement_m')
        chart = spec.get('face_chart')
        uv_raw = spec.get('midpoint_uv')
        if disp_raw is None or chart is None or uv_raw is None:
            return None, None, 'no_directed_flux_moment'
        if type(chart) is not dict or type(uv_raw) not in (list, tuple) or len(uv_raw) != 2:
            raise TectonicsError(f'{moment_method} requires face_chart dict and midpoint_uv pair')
        disp_q = _vec3_exact(disp_raw, exact)
        disp = tuple(_project(v) for v in disp_q)
        origin_q = _vec3_exact(chart['origin_m'], exact)
        eu_q = _vec3_exact(chart['tangent_u'], exact)
        ev_q = _vec3_exact(chart['tangent_v'], exact)
        u_c_q = _exact_scalar(uv_raw[0], exact)
        v_c_q = _exact_scalar(uv_raw[1], exact)
        centre_q = tuple(origin_q[k] + u_c_q * eu_q[k] + v_c_q * ev_q[k] for k in range(3))
        if not _point_in_face(centre_q, spec, exact):
            return None, None, 'outside_face'
        return tuple(_project(v) for v in centre_q), disp, None
    disp_raw = spec.get('displacement_m')
    if disp_raw is None:
        return None, None, 'no_directed_flux_moment'
    disp_q = _vec3_exact(disp_raw, exact)
    disp = tuple(_project(v) for v in disp_q)
    if kind == 'collar_box' and spec.get('uniform_normal_velocity') is True:
        fc_raw = spec.get('face_centre_m')
        if fc_raw is None:
            return None, None, 'no_directed_flux_moment'
        fc_q = _vec3_exact(fc_raw, exact)
        if not _point_in_face(fc_q, spec, exact):
            return None, None, 'no_directed_flux_moment'
        return tuple(_project(v) for v in fc_q), disp, None
    u_enc = spec.get('u_n_enclosure')
    d_enc = spec.get('flux_denominator_enclosure')
    moment_raw = spec.get('weighted_moment')
    if u_enc is None or d_enc is None or moment_raw is None:
        return None, None, 'no_directed_flux_moment'
    if type(u_enc) not in (list, tuple) or len(u_enc) != 2:
        raise TectonicsError('u_n_enclosure must be a [lo, hi] pair')
    if type(d_enc) not in (list, tuple) or len(d_enc) != 2:
        raise TectonicsError('flux_denominator_enclosure must be a [lo, hi] pair')
    u_lo, u_hi = _exact_scalar(u_enc[0], exact), _exact_scalar(u_enc[1], exact)
    d_lo, d_hi = _exact_scalar(d_enc[0], exact), _exact_scalar(d_enc[1], exact)
    if u_hi < u_lo:
        raise TectonicsError('u_n_enclosure lower bound exceeds upper bound')
    if d_hi < d_lo:
        raise TectonicsError('flux_denominator_enclosure lower bound exceeds upper bound')
    if not (u_lo > 0 or u_hi < 0):
        return None, None, 'no_directed_flux_moment'
    u_sign = 1 if u_lo > 0 else -1
    # Sign-definite u_n alone does not prove a positive lower area enclosure on a clipped face.
    if not ((u_sign > 0 and d_lo > 0) or (u_sign < 0 and d_hi < 0)):
        return None, None, 'no_directed_flux_moment'
    if d_lo != d_hi:
        return None, None, 'no_directed_flux_moment'
    moment_q = _vec3_exact(moment_raw, exact)
    centre_q = tuple(m / d_lo for m in moment_q)
    if not _point_in_face(centre_q, spec, exact):
        return None, None, 'no_directed_flux_moment'
    return tuple(_project(v) for v in centre_q), disp, None


def _graph_cell_index(mc_id, logical, identity_cells, parent_map, keys):
    if identity_cells is not None:
        # Collar cells keep their names and are absent from identity_start_cells.
        if logical is not None and logical in parent_map:
            child_id = parent_map[logical]
        elif mc_id in parent_map:
            child_id = parent_map[mc_id]
        else:
            child_id = logical if (logical is not None and logical in keys) else mc_id
        return keys.get(child_id)
    return keys.get(logical) if logical in keys else keys.get(mc_id)


def _read_start_mesh_compact(start_mesh, geometry, keys, exact, cancel=None, *, start_mesh_id=None, budget=None,
                             plates=None):
    from atlas_tectonics._private.codecs.mesh_tables import _decode_packed_rational
    ident = start_mesh.identity()
    mesh_id = start_mesh_id if start_mesh_id is not None else ident.geometry_id
    parent_map = {}
    identity_cells = geometry.get('identity_start_cells')
    if identity_cells is not None:
        for item in identity_cells:
            _cancel(cancel)
            parent_map[item['parent_cell_id']] = item['cell_id']
    nc_mesh, nf_mesh = start_mesh.cell_count, start_mesh.face_count
    centres = [None] * len(keys)
    kind_counts = dict(volume_centroid=0, surrogate_planar=0, box_centre=0)
    mesh_idx_to_graph = [None] * nc_mesh
    adj = [set() for _ in range(len(keys))]
    a = start_mesh._arrays
    ibytes, offsets, signs, pairs = a['int.bytes'], a['int.offset'], a['int.sign'], a['q.pair']
    in_memory = all(type(col) is np.ndarray for col in (ibytes, offsets, signs, pairs))
    c_mask, c_q, c_tag = a['c.mask'], a['c.q'], a['c.tag']
    f_owner_off, f_owner = a['f.owner_offset'], a['f.owner']

    def cell_tag(tag_idx, gi):
        with _workspace(budget, start_mesh._tag_charge(tag_idx), 'plm-compact-mesh-tag'):
            tag = start_mesh._tag(tag_idx)
            if plates is not None:
                plates[gi] = tag.get('plate_id')
            return tag.get('metric_point_kind'), tag.get('kind')

    with start_mesh._read_context()():
        if in_memory:
            buf = memoryview(ibytes)
            for ci in range(nc_mesh):
                _cancel(cancel)
                mc_id, logical = start_mesh.cell_ids_pair(ci)
                gi = _graph_cell_index(mc_id, logical, identity_cells, parent_map, keys)
                if gi is None:
                    continue
                mesh_idx_to_graph[ci] = gi
                has_volume = int(c_mask[ci]) & 16
                if plates is not None or not has_volume:
                    metric, kind = cell_tag(int(c_tag[ci]), gi)
                if has_volume:
                    centres[gi] = tuple(
                        _project(_decode_packed_rational(buf, offsets, signs, pairs, int(c_q[ci, k]), exact))
                        for k in (7, 8, 9)
                    )
                    kind_counts['volume_centroid'] += 1
                elif metric is None:
                    centres[gi] = tuple(
                        _project(_decode_packed_rational(buf, offsets, signs, pairs, int(c_q[ci, k]), exact))
                        for k in (1, 2, 3)
                    )
                    kind_counts['box_centre' if kind == 'collar' else 'surrogate_planar'] += 1
            for fi in range(nf_mesh):
                _cancel(cancel)
                start, stop = int(f_owner_off[fi]), int(f_owner_off[fi + 1])
                if stop - start != 2:
                    continue
                ga, gb = mesh_idx_to_graph[int(f_owner[start])], mesh_idx_to_graph[int(f_owner[start + 1])]
                if ga is not None and gb is not None and ga != gb:
                    adj[ga].add(gb)
                    adj[gb].add(ga)
        else:
            c_id = a['c.id']
            row_step = 256

            def decode_q3_segmented(q_triple):
                charge, parts = start_mesh._admitted_metric_parts(q_triple, 0)
                with _workspace(budget, charge, 'plm-compact-mesh-row'):
                    vals = []
                    for k in range(0, len(parts), 2):
                        ni, ns, ne = parts[k]
                        di, ds, de = parts[k + 1]
                        num = int(signs[ni:ni + 1][0]) * int.from_bytes(ibytes[ns:ne], 'little')
                        den = int(signs[di:di + 1][0]) * int.from_bytes(ibytes[ds:de], 'little')
                        vals.append(exact(num, den))
                return tuple(_project(v) for v in vals)

            for lo in range(0, nc_mesh, row_step):
                hi = min(nc_mesh, lo + row_step)
                cids, masks, cqs, tags = c_id[lo:hi], c_mask[lo:hi], c_q[lo:hi], c_tag[lo:hi]
                for r in range(hi - lo):
                    _cancel(cancel)
                    mask = int(masks[r])
                    mc_id = start_mesh.ident(int(cids[r, 0]))
                    logical = start_mesh.ident(int(cids[r, 1])) if mask & 1 else None
                    gi = _graph_cell_index(mc_id, logical, identity_cells, parent_map, keys)
                    if gi is None:
                        continue
                    mesh_idx_to_graph[lo + r] = gi
                    if plates is not None or not mask & 16:
                        metric, kind = cell_tag(int(tags[r]), gi)
                    if mask & 16:
                        centres[gi] = decode_q3_segmented(cqs[r, 7:10])
                        kind_counts['volume_centroid'] += 1
                    elif metric is None:
                        centres[gi] = decode_q3_segmented(cqs[r, 1:4])
                        kind_counts['box_centre' if kind == 'collar' else 'surrogate_planar'] += 1
            for lo in range(0, nf_mesh, row_step):
                hi = min(nf_mesh, lo + row_step)
                oo = f_owner_off[lo:hi + 1]
                base, end = int(oo[0]), int(oo[-1])
                owners = f_owner[base:end] if end > base else ()
                for r in range(hi - lo):
                    _cancel(cancel)
                    os_, oe_ = int(oo[r]) - base, int(oo[r + 1]) - base
                    if oe_ - os_ != 2:
                        continue
                    ga, gb = mesh_idx_to_graph[int(owners[os_])], mesh_idx_to_graph[int(owners[os_ + 1])]
                    if ga is not None and gb is not None and ga != gb:
                        adj[ga].add(gb)
                        adj[gb].add(ga)
    return mesh_id, tuple(centres), kind_counts, adj


def _read_start_mesh(start_mesh, geometry, keys, exact, cancel=None, *, start_mesh_id=None, budget=None, plates=None):
    """Single read of start_mesh extracting both centres and zero-flow neighbours."""
    from atlas_tectonics._private.integration.geometry import spatial_indexed_patch as SIP
    if SIP.is_compact(start_mesh):
        return _read_start_mesh_compact(
            start_mesh, geometry, keys, exact, cancel, start_mesh_id=start_mesh_id, budget=budget, plates=plates,
        )
    if type(start_mesh) is not dict or start_mesh.get('schema') != _MESH_SCHEMA:
        raise TectonicsError('conservative-plm start_mesh requires schema ' + _MESH_SCHEMA)
    mesh_id = start_mesh_id if start_mesh_id is not None else hashlib.sha256(_json(start_mesh)).hexdigest()
    parent_map = {}
    identity_cells = geometry.get('identity_start_cells')
    if identity_cells is not None:
        for item in identity_cells:
            _cancel(cancel)
            parent_map[item['parent_cell_id']] = item['cell_id']
    centres = [None] * len(keys)
    kind_counts = dict(volume_centroid=0, surrogate_planar=0, box_centre=0)
    mesh_to_graph = {}
    for mc in start_mesh.get('cells', ()):
        _cancel(cancel)
        mc_id = mc['cell_id']
        logical = mc.get('logical_cell_id')
        gi = _graph_cell_index(mc_id, logical, identity_cells, parent_map, keys)
        if gi is None:
            continue
        mesh_to_graph[mc_id] = gi
        if plates is not None:
            plates[gi] = mc.get('plate_id')
        if mc.get('volume_centroid_m') is not None:
            centres[gi] = tuple(_project(v) for v in _vec3_exact(mc['volume_centroid_m'], exact))
            kind_counts['volume_centroid'] += 1
        elif mc.get('metric_point_kind') is None and mc.get('centroid_m') is not None:
            centres[gi] = tuple(_project(v) for v in _vec3_exact(mc['centroid_m'], exact))
            if mc.get('kind') == 'collar':
                kind_counts['box_centre'] += 1
            else:
                kind_counts['surrogate_planar'] += 1
    adj = [set() for _ in range(len(keys))]
    for face in start_mesh.get('faces', ()):
        _cancel(cancel)
        owners = face.get('owners', ())
        if len(owners) != 2:
            continue
        a, b = mesh_to_graph.get(owners[0]), mesh_to_graph.get(owners[1])
        if a is not None and b is not None and a != b:
            adj[a].add(b)
            adj[b].add(a)
    return mesh_id, tuple(centres), kind_counts, adj


def _plm_geometry_capacity(start_mesh, transfer_geometry):
    from atlas_tectonics._private.integration.geometry import spatial_indexed_patch as SIP
    extra = 0
    if start_mesh is not None:
        if SIP.is_compact(start_mesh):
            extra += 65536 + 256 * start_mesh.cell_count + 128 * start_mesh.face_count
        else:
            extra += 4 * _width(start_mesh)
    if transfer_geometry is not None:
        extra += 4 * _width(transfer_geometry)
    return extra



def _retain(obj, size, budget):
    _retain_result(obj, size, budget, 'spatial-transport-result')


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class SpatialTransportResult:
    _snapshot: RegionalMechanicalSnapshot = field(repr=False)
    _budget: object = field(repr=False, compare=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('spatial transport results are issued by their prepared operator')

    @property
    def result_id(self):
        return self._snapshot.result_id

    def record(self):
        return LIVE_TRANSPORT.result_record(self)

    def arrays(self):
        return {name: self._snapshot.array(name) for name in self._snapshot.array_names}


def _hex_pair_bits(pair):
    # Existing _q remains the validator and numerical decoder.
    if type(pair) is not list or len(pair) != 2 or any(type(v) is not str for v in pair):
        return 1, 1
    return max(1, 4 * len(pair[0])), max(1, 4 * len(pair[1]))


def _exact_bits(value):
    kind = type(value)
    if kind is Q or (_MPQ is not None and kind is _MPQ):
        return max(1, abs(value.numerator).bit_length()), value.denominator.bit_length()
    if kind is int:
        return max(1, abs(value).bit_length()), 1
    return 1, 1


def _rational_storage(bits):
    return 64 + sum(_integer_storage(n) for n in bits)


def _held(bits):
    """What a step books for one exact number it holds. The number takes no more than _rational_storage (measured from
    40 to 4,000 bits); twice that also covers its place in a table and its working copy."""
    return 2 * _rational_storage(bits)


def _rational_encoding_storage(bits):
    return 128 + sum(96 + (n + 3) // 4 for n in bits)


def _sum_profile_bits(profile):
    denominator, numerator, count = profile
    return denominator + numerator + (count + 1).bit_length() + 1, max(1, denominator)


def _add_profile(profile, bits):
    profile[0] += bits[1]
    profile[1] = max(profile[1], bits[0])
    profile[2] += 1


# Any character that ensure_ascii does not emit as itself in one byte: all but
# printable ASCII without the quotation mark and backslash. The pattern is raw
# so that its own parser reads the \x escapes: a literal 0x5d would end the class.
_JSON_ESCAPED = re.compile(r'[^\x20\x21\x23-\x5b\x5d-\x7e]')


def _json_encoding_capacity(value, budget):
    """Prospective capacity for this module's exact ensure_ascii JSON codec.

    No input graph is decoded/copied. ASCII escaping is counted character by
    character, including surrogate pairs. Integer decimal length is bounded
    from bit length without formatting it. The transient allowance covers the
    Unicode result, encoder accumulation/join buffers, scalar chunk headers,
    sort-key item tuples and marker tables. Returned bytes have a separate
    lifetime. The bounded traversal itself owns only its active ancestor set.
    """
    def string_size(text):
        # An exact str with no escaped character costs its two quotes and one
        # byte per character, exactly what the loop below counts; the scan
        # copies nothing. A str subclass may iterate differently from its
        # buffer, so it is always counted by the loop.
        if type(text) is str and _JSON_ESCAPED.search(text) is None:
            return 2 + len(text)
        size = 2
        for char in text:
            n = ord(char)
            size += (2 if char in '"\\\b\f\n\r\t' else 6 if n < 32 or 126 < n <= 65535
                     else 12 if n > 65535 else 1)
        return size

    def atom_size(atom, *, key=False):
        if isinstance(atom, str):
            return string_size(atom)
        if atom is None:
            size = 4
        elif isinstance(atom, bool):
            size = 4 if atom else 5
        elif isinstance(atom, int):
            size = max(1, (abs(atom).bit_length() * 30103) // 100000 + 1) + (atom < 0)
        elif isinstance(atom, float):
            size = 32
        else:
            raise TypeError('Object of type ' + type(atom).__name__ + ' is not JSON serializable')
        return size + (2 if key else 0)

    length = atoms = containers = entries = deepest = 0
    active = set()
    with _workspace(budget, 65536, 'graph-json-accounting-scan') as workspace:
        scan = workspace.enter_context(_GrowingLease(budget))

        def visit(node, depth):
            nonlocal length, atoms, containers, entries, deepest
            if depth > deepest:
                scan.add(2048 * (depth - deepest), category='graph-json-accounting-scan')
                deepest = depth
            if isinstance(node, (dict, list, tuple)):
                identity = id(node)
                active.add(identity)
                containers += 1
                length += 2 + max(0, len(node) - 1)
                try:
                    if isinstance(node, dict):
                        entries += len(node)
                        length += len(node)
                        for key, child in node.items():
                            length += atom_size(key, key=True)
                            atoms += 1
                            visit(child, depth + 1)
                    else:
                        for child in node:
                            visit(child, depth + 1)
                finally:
                    active.remove(identity)
            else:
                length += atom_size(node)
                atoms += 1

        visit(value, 1)
    encoded = 64 + length
    temporary = 65536 + 3 * length + 96 * atoms + 192 * containers + 96 * entries
    return encoded, temporary


def _transport_plan_capacity(rows, faces, budget, *, plm=False):
    """Retained plan versus construction scratch, from actual row/arc shape.

    Per-node incoming/outgoing rational sums use denominator-product bit
    bounds for their own incident arcs. No global denominator is replicated
    over the graph. Floor/division products include the exact 2**1022 scale.
    """
    n, f = len(rows), len(faces)
    with _workspace(budget, 65536 + 1024 * (n + f), 'transport-accounting-scan'):
        indices = {row.get('cell_id'): i for i, row in enumerate(rows)}
        starts = [_hex_pair_bits(row['start_volume_m3']) for row in rows]
        ends = [_hex_pair_bits(row['end_volume_m3']) for row in rows]
        incoming = [[1, 1, 0] for _ in rows]
        outgoing = [[1, 1, 0] for _ in rows]
        duplicate_counts = {(i, i): 1 for i in range(n)}
        retained = 65536 + 512 * (n + f)
        largest = 1
        face_n = face_d = 1
        plm_meta = 0
        if plm:
            retained += 64
        for face in faces:
            bits = _hex_pair_bits(face['volume_m3'])
            retained += _rational_storage(bits)
            if plm:
                retained += 64 + _width(face.get('face_id'))
                plm_meta += 128 + _width(face.get('physical_certificate_id'))
            face_n, face_d = max(face_n, bits[0]), max(face_d, bits[1])
            largest = max(largest, sum(bits))
            donor, receiver = indices.get(face.get('donor')), indices.get(face.get('receiver'))
            if donor is not None and receiver is not None:
                entry = receiver, donor
                duplicate_counts[entry] = duplicate_counts.get(entry, 0) + 1
            for field, profiles in (('donor', outgoing), ('receiver', incoming)):
                at = indices.get(face.get(field))
                if at is not None:
                    _add_profile(profiles[at], bits)
        sums = 0
        for start, end, inc, out in zip(starts, ends, incoming, outgoing, strict=True):
            retained += _rational_storage(start) + _rational_storage(end)
            largest = max(largest, sum(start), sum(end))
            inc_sum, out_sum = _sum_profile_bits(inc), _sum_profile_bits(out)
            sums += _rational_storage(inc_sum) + _rational_storage(out_sum)
            # Exact GCL can form a+incoming-out even for a refused graph.
            gcl = _difference_bits(_difference_bits(start, inc_sum), out_sum)
            largest = max(largest, sum(inc_sum), sum(out_sum), sum(gcl))
            _add_profile(out, end)
            diagonal = _sum_profile_bits(out)
            floor = diagonal[0] + end[1] + 2, diagonal[1] + 1023 + end[0] + 2
            retained += _rational_storage(diagonal) + _rational_storage(floor)
            largest = max(largest, sum(diagonal), sum(floor),
                          face_n + diagonal[1] + face_d + diagonal[0])
        # CSR value/index/pointer storage; COO/conversion/sorting buffers are
        # transient. Eight-byte indices are allowed even on small fixtures.
        csr = 4096 + 48 * (n + f) + 16 * (n + 1)
        retained += csr
        transient = (65536 + 1024 * (n + f) + 4 * csr + sums +
                     64 * _integer_storage(2 * largest + 32))
        # Every entry has its own K: all original coefficients on that pair,
        # including parallel faces. Their integer accumulators coexist.
        transient += sum(_integer_storage(2098 + (count - 1).bit_length())
                         for count in duplicate_counts.values())
        transient += 64 * _integer_storage(2098 + (max(duplicate_counts.values()) - 1).bit_length())
        if plm:
            transient += plm_meta
        return retained, transient


def _dyadic_float(total):
    # One correctly rounded integer division, including at subnormal and
    # overflow boundaries; float(total) could overflow first.
    try:
        return _quanta_float(total)
    except OverflowError:
        return -math.inf if total < 0 else math.inf


def _dyadic_sum(values):
    """Sum finite individually rounded binary64 terms without visit order."""
    total = 0
    for value in values:
        value = float(value)
        if not math.isfinite(value):
            # An invalid Krylov operation is a failed solve, as on the stock
            # route. It must never become a usable finite candidate.
            return math.nan
        total += _dyadic_integer(value)
    return _dyadic_float(total)


def _reproducible_dot(first, second):
    return _dyadic_sum(float(a) * float(b) for a, b in zip(first, second, strict=True))


def _scaled_norm(values):
    maximum = max((abs(float(v)) for v in values), default=0.)
    if not maximum or not math.isfinite(maximum):
        return maximum
    exponent = math.frexp(maximum)[1]
    squares = _dyadic_sum(math.ldexp(float(v), -exponent) ** 2 for v in values)
    try:
        return math.ldexp(math.sqrt(squares), exponent)
    except OverflowError:
        return math.inf


def _reproducible_matvec(matrix, vector):
    result = np.empty(len(vector), dtype=float)
    for row in range(len(vector)):
        result[row] = _dyadic_sum(float(matrix.data[k]) * float(vector[matrix.indices[k]])
            for k in range(matrix.indptr[row], matrix.indptr[row + 1]))
    return result


def _equivariant_gmres(matrix, rhs, max_iterations, callback):
    """Real unpreconditioned restarted recurrence for unresolved row order.

    The stock recurrence's restart, adaptive inner tolerance, breakdown,
    triangular pseudo-solve and legacy inner-iteration ceiling are retained.
    Only reductions and the componentwise basis combination are prescribed.
    """
    n = len(rhs)
    restart = min(40, n)
    x = np.zeros(n, dtype=float)
    bnrm = _scaled_norm(rhs)
    if not bnrm:
        return np.array(rhs, copy=True), 0
    if not math.isfinite(bnrm):
        return x, max_iterations
    tolerance = 1e-13 * bnrm
    epsilon = np.finfo(float).eps
    factor = 1.
    ptol = bnrm * min(factor, tolerance / bnrm)
    lartg = get_lapack_funcs('lartg', dtype=x.dtype)
    basis = np.empty((restart + 1, n), dtype=float)
    h = np.zeros((restart, restart + 1), dtype=float)
    rotations = np.zeros((restart, 2), dtype=float)
    iterations = 0
    residual = np.array(rhs, dtype=float, copy=True)
    rnorm = bnrm
    while iterations < max_iterations:
        norm = rnorm
        if norm < tolerance:
            return x, 0
        if not norm or not math.isfinite(norm):
            return x, max_iterations
        basis[0] = residual / norm
        s = np.zeros(restart + 1, dtype=float)
        s[0] = norm
        breakdown = False
        for col in range(restart):
            w = _reproducible_matvec(matrix, basis[col])
            h0 = _scaled_norm(w)
            for k in range(col + 1):
                coefficient = _reproducible_dot(basis[k], w)
                h[col, k] = coefficient
                w -= coefficient * basis[k]
            h1 = _scaled_norm(w)
            if not math.isfinite(h0) or not math.isfinite(h1):
                return x, max_iterations
            h[col, col + 1] = h1
            basis[col + 1] = w
            if h1 <= epsilon * h0:
                h[col, col + 1] = 0.
                breakdown = True
            else:
                basis[col + 1] /= h1
            for k in range(col):
                c, sn = rotations[k]
                a, b = h[col, k], h[col, k + 1]
                h[col, k], h[col, k + 1] = c * a + sn * b, -sn * a + c * b
            c, sn, magnitude = lartg(h[col, col], h[col, col + 1])
            rotations[col] = c, sn
            h[col, col], h[col, col + 1] = magnitude, 0.
            following = -sn * s[col]
            s[col] *= c
            s[col + 1] = following
            presid = abs(float(following))
            iterations += 1
            callback(presid / bnrm)
            if iterations == max_iterations or presid <= ptol or breakdown:
                break
        if h[col, col] == 0:
            s[col] = 0.
        y = s[:col + 1].copy()
        for k in range(col, 0, -1):
            if y[k] != 0:
                y[k] /= h[k, k]
                y[:k] -= y[k] * h[k, :k]
        if y[0] != 0:
            y[0] /= h[0, 0]
        # Each scalar follows Krylov-index order; no row-position-dependent
        # BLAS reduction is left in this final basis update.
        for row in range(n):
            increment = 0.
            for k in range(col + 1):
                increment += float(y[k]) * float(basis[k, row])
            x[row] += increment
        residual = rhs - _reproducible_matvec(matrix, x)
        rnorm = _scaled_norm(residual)
        if rnorm <= tolerance:
            return x, 0
        if iterations == max_iterations or breakdown or not math.isfinite(rnorm):
            break
        if presid <= ptol:
            factor = max(epsilon, 0.25 * factor)
        else:
            factor = min(1., 1.5 * factor)
        ptol = presid * min(factor, tolerance / rnorm)
    return x, max_iterations


def _equivariant_workspace(n):
    restart = min(40, n)
    # Dots/norms have K=n; a CSR row has at most n distinct terms. Original
    # parallel-face reductions are sized separately during construction.
    bits = 2098 + (max(1, n) - 1).bit_length()
    arrays = ((restart + 1) * n + restart * (restart + 1) +
              2 * restart + 4 * (restart + 1) + 16 * n)
    return 65536 + 8 * arrays + 64 * _integer_storage(bits)


def _contact_sides(sides, cell_ids, plates, rows):
    """Test whether two neighbours lie on opposite sides of a heat contact; None when no contacts exist."""
    if not sides:
        return None
    fixed = [side for side in sides if side[0] == 'cells']
    if not fixed:
        fixed_pair = None
    elif len(fixed) == 1:
        left, right = map(set, fixed[0][1:])

        def fixed_pair(i, j):
            a, b = cell_ids[i], cell_ids[j]
            return a in left and b in right or a in right and b in left
    else:
        left, right = {}, {}      # cell: one bit for each fixed contact it lies on
        for k, side in enumerate(fixed):
            bit = 1 << k
            for at, cells in zip((left, right), side[1:], strict=True):
                for cid in cells:
                    at[cid] = at.get(cid, 0) | bit

        def fixed_pair(i, j):
            a, b = cell_ids[i], cell_ids[j]
            return bool((left.get(a, 0) & right.get(b, 0)) or (right.get(a, 0) & left.get(b, 0)))
    whole, split = set(), set()      # facing plates, and facing plates or collar halves (0/1)
    for side in sides:
        if side[0] != 'plates':
            continue
        _, a, b, collar = side
        if collar:      # supported two-half collar only (8 cells: halves 0 and 1)
            ends = [(plate, *(h for h in (0, 1) if side[1 + h] == plate)) for plate in (a, b)]
            split.update(pair for x in ends[0] for y in ends[1] for pair in ((x, y), (y, x)))
        else:
            whole.update(((a, b), (b, a)))
    if not whole and not split:
        return fixed_pair
    ends = plates if not split else [row['index'] // 4 if row.get('kind') == 'collar' else plate
                                     for row, plate in zip(rows, plates, strict=True)]

    def moving_pair(i, j):
        return (plates[i], plates[j]) in whole or (ends[i], ends[j]) in split
    if fixed_pair is None:
        return moving_pair
    return lambda i, j: fixed_pair(i, j) or moving_pair(i, j)


class PreparedSpatialTransport:
    """One geometry interval, reusable for independent current material fields.

    M*c = old, M_ii=V_end+outflow, M_ji=-F(i->j).
    Columns sum to V_end, rows to V_start by the exact GCL. Each cell must
    reach a positive endpoint-volume cell, which makes M a nonsingular
    M-matrix. Thus the exact solve is nonnegative and conservative even when
    V_end=0. No cell-volume floor, sliver deletion or explicit tiny-cell CFL.

    Actual linear/projection error is calculated with rational arithmetic and
    remains a separate signed account. It is never hidden as added material.
    Caller-supplied absolute error bounds apply to the sum of absolute local
    residuals, not merely the global cancellation. Geometric error is separate.

    The Krylov solve is refined on its exact residual until every cell that
    a double can hold is resolved, not only the field norm. The declared
    error of a refined field is at the rounding level of its one binary
    projection; it is not guaranteed to be below the single solve's. A
    refined field that the positivity, projection or bound check refuses is
    replaced by the single solve's, so those checks pass every field that
    the single solve passes.
    """
    def __init__(self, geometry, *, budget, max_iterations=1000,
                 stock_keys=None, physical_surfaces=None, method='implicit-upwind',
                 start_mesh=None, start_mesh_id=None, transfer_geometry=None,
                 transfer_geometry_provider=None, cancel=None, heat_contact_sides=(), rwall_cells=(),
                 mixed_receiver_donors=(), origin_start_k=None):
        if method not in _METHODS:
            raise TectonicsError(f'unsupported spatial transport method: {method}')
        if method == 'implicit-upwind' and (
            start_mesh is not None or start_mesh_id is not None
            or transfer_geometry is not None or transfer_geometry_provider is not None
        ):
            raise TectonicsError('start_mesh, start_mesh_id and transfer_geometry apply only to PLM methods')
        if transfer_geometry is not None and transfer_geometry_provider is not None:
            raise TectonicsError('pass transfer_geometry or transfer_geometry_provider, not both')
        _cancel(cancel)
        self._closed, self._active, self._guard = False, False, None
        self._budget, self._max_iterations = budget, max_iterations
        self._method = method
        self._plm = None
        # exact_gmp imports this module's workspace during ALE initialisation.
        from atlas_tectonics.integration.coupling.spatial_ale import _physical_cell_keys, _physical_region_width, _tarjan_scc
        rows = geometry.get('cells'); faces = geometry.get('transfers')
        encode_geometry = (
            geometry if isinstance(LIVE_SPATIAL.reference(geometry), LIVE_SPATIAL.RecordRef)
            or LIVE_SPATIAL._issued_content_id(geometry) is not None
            else LIVE_SPATIAL.materialize_receipts_record(geometry)
        )
        encoded_bytes, encoding_scratch = LIVE_SPATIAL.graph_encoding(encode_geometry, budget, _json_encoding_capacity)
        plm = method in PLM_METHODS
        plan_bytes, plan_scratch = _transport_plan_capacity(rows, faces, budget, plm=plm)
        # Physical declarations and ordering tables are call-local; they never
        # enter the persistent graph or its existing encoded identity. The most
        # measured is 1.8 KB a cell, for collars with one port each.
        ordering_bytes = 65536 + 1024 * (4 * len(rows) + len(faces))
        ordering_bytes += 8 * _width((stock_keys, physical_surfaces)) + 8 * _physical_region_width(geometry)
        if plm:
            heat_mask = method in GL3_METHODS and bool(
                heat_contact_sides or rwall_cells or mixed_receiver_donors or origin_start_k)
            if heat_mask:
                ordering_bytes += 8 * _width((heat_contact_sides, rwall_cells, mixed_receiver_donors, origin_start_k))
                fixed_count = fixed_len = 0
                for side in heat_contact_sides:
                    if side[0] == 'cells':
                        fixed_count += 1
                        fixed_len += len(side[1]) + len(side[2])
                ordering_bytes += fixed_count // 7 * fixed_len
            plm_extra = _plm_geometry_capacity(start_mesh, transfer_geometry)
            plan_bytes += 256 * len(rows) + 256 * len(faces) + plm_extra // 2
            plan_scratch += ordering_bytes + plm_extra
        else:
            plan_bytes += 256 * len(rows)
            plan_scratch += ordering_bytes
        self._guard = ExitStack()
        try:
            self._guard.enter_context(budget.reserve(encoded_bytes+plan_bytes,
                category='spatial-transport-plan'))
            self._guard_finalizer = weakref.finalize(self, self._guard.close)
            with _workspace(budget, encoding_scratch, 'spatial-transport-encoding'):
                self._encoded = LIVE_SPATIAL.graph_encoded(encode_geometry, _json)
            self.geometry_id = LIVE_SPATIAL.graph_content_identity(
                encode_geometry,
                lambda value: hashlib.sha256(self._encoded if value is encode_geometry else _json(value)).hexdigest())
            with _workspace(budget, plan_scratch, 'spatial-transport-construction'):
                lib = selected.library()
                exact = Q if lib is None else lib.mpq
                self._exact = exact
                zero = exact(0)
                one = exact(1)
                floor_const = _FLOOR if exact is Q else exact(_FLOOR)
                keys, start, end = {}, [], []
                for row in rows:
                    _cancel(cancel)
                    key = row.get('cell_id')
                    a, b = _q(row['start_volume_m3'], exact), _q(row['end_volume_m3'], exact)
                    keys[key] = len(keys); start.append(a); end.append(b)
                nc = len(keys)
                if plm:
                    transfers = []
                    face_meta = []
                    for row in faces:
                        _cancel(cancel)
                        transfers.append((keys[row.get('donor')], keys[row.get('receiver')],
                                          _q(row['volume_m3'], exact)))
                        face_meta.append((row.get('face_id', _MISSING), row.get('physical_certificate_id')))
                    out = ()
                    diagonal = ()
                    face_ids = [None if fm[0] is _MISSING else fm[0] for fm in face_meta]
                else:
                    face_meta = ()
                    out = [zero]*nc
                    transfers = []
                    face_ids = []
                    for row in faces:
                        donor, receiver = row.get('donor'), row.get('receiver')
                        volume = _q(row['volume_m3'], exact)
                        i, j = keys[donor], keys[receiver]
                        transfers.append((i, j, volume)); out[i] += volume
                        face_ids.append(row.get('face_id'))
                    diagonal = tuple(b+f for b, f in zip(end, out))
                surface_cache = dict(physical_surfaces or {})
                physical, _ = _physical_cell_keys(geometry, stock_keys=stock_keys,
                    physical_surfaces=surface_cache, include_chart=False)
                physical_values = [physical[row['cell_id']] for row in rows]
                if any(v is None for v in physical_values):
                    self._equivariant = True
                    order = tuple(range(nc))
                else:
                    counts = {}
                    for v in physical_values:
                        _cancel(cancel)
                        counts[v] = counts.get(v, 0) + 1
                    if len(counts) == nc:
                        # All chart-free physical keys are distinct: skip secondary wrapper allocation.
                        self._equivariant = False
                        order = tuple(sorted(range(nc), key=physical_values.__getitem__))
                    else:
                        inflows = {i: [] for i, v in enumerate(physical_values) if counts[v] > 1}
                        outflows = {i: [] for i in inflows}
                        for i, j, volume in transfers:
                            _cancel(cancel)
                            if i in outflows:
                                outflows[i].append(volume)
                            if j in inflows:
                                inflows[j].append(volume)
                        # Uniform (physical_key, secondary) shape; singletons use () so types never clash.
                        sort_keys = [
                            (v, (start[i], end[i], tuple(sorted(inflows[i])), tuple(sorted(outflows[i]))))
                            if i in inflows else (v, ())
                            for i, v in enumerate(physical_values)
                        ]
                        self._equivariant = len(set(sort_keys)) != nc
                        order = (tuple(range(nc)) if self._equivariant else
                                 tuple(sorted(range(nc), key=sort_keys.__getitem__)))
                        del inflows, outflows, sort_keys
                    del counts
                inverse = [None] * nc
                for ordered, original in enumerate(order):
                    _cancel(cancel)
                    inverse[original] = ordered
                self._order, self._inverse = order, tuple(inverse)
                self._keys, self._start, self._end = tuple(keys), tuple(start), tuple(end)
                self._face_ids = tuple(face_ids)
                self._transfers, self._diagonal = tuple(transfers), diagonal
                del face_ids
                if plm:
                    self._matrix = None
                    self._floor = ()
                    self._wide = 0
                    self._plm = self._build_plm(rows, keys, self._keys, start, end, transfers, face_meta,
                                                physical_values, inverse, start_mesh,
                                                transfer_geometry, geometry, _tarjan_scc, exact, zero, cancel,
                                                start_mesh_id=start_mesh_id,
                                                transfer_geometry_provider=transfer_geometry_provider,
                                                heat_mask=heat_mask, heat_contact_sides=heat_contact_sides,
                                                rwall_cells=rwall_cells, mixed_receiver_donors=mixed_receiver_donors,
                                                origin_start_k=origin_start_k)
                    self._stats = dict(advances=0, krylov_iterations=0, matrix_builds=0)
                else:
                    # Solve for w=D*c. Column scaling avoids division by the potentially
                    # vanishing endpoint volume and needs no sparse direct factor.
                    # Round every original per-face coefficient before combining
                    # duplicates. COO->CSR is never allowed to choose their sum.
                    entries = {(i, i): _dyadic_integer(1.) for i in range(nc)}
                    for i, j, volume in transfers:
                        pair = inverse[j], inverse[i]
                        entries[pair] = entries.get(pair, 0) + _dyadic_integer(-_project(volume/diagonal[i]))
                    matrix_rows, matrix_cols, data = [], [], []
                    for (j, i), value in entries.items():
                        matrix_rows.append(j); matrix_cols.append(i); data.append(_dyadic_float(value))
                    self._matrix = sparse.coo_matrix((data, (matrix_rows, matrix_cols)), shape=(nc, nc)).tocsr()
                    self._matrix.sum_duplicates()
                    # D*c at which a cell's concentration c and endpoint stock
                    # V_end*c both reach the floor.
                    self._floor = tuple(floor_const*d/(min(b, one) or one) for d, b in zip(diagonal, end))
                    # Width of one exact residual evaluation: a share
                    # volume/diagonal for every transfer and a floor for every cell.
                    self._wide = sum(_width(v)+_width(diagonal[i]) for i, _, v in transfers)+_width(self._floor)
                    self._stats = dict(advances=0, krylov_iterations=0, matrix_builds=1)
                    del matrix_rows, matrix_cols, data, entries
                self._verify()
                # Drop scratch containers before their construction lease.
                del keys, start, end, out, transfers, face_meta
                del physical, physical_values, order, inverse, surface_cache
        except BaseException as error:
            # Locals still own plan arrays/bytes through the escaping frame.
            # Empty self's stack before close detaches its ordinary finalizer.
            _failure_owner = _preserve_workspace(error, self._guard)
            self.close(); raise

    def _build_plm(self, rows, keys, cell_ids, start, end, transfers, face_meta, physical_values,
                   inverse, start_mesh, transfer_geometry, geometry, tarjan_scc, exact, zero, cancel=None,
                   *, start_mesh_id=None, transfer_geometry_provider=None, heat_mask=False,
                   heat_contact_sides=(), rwall_cells=(), mixed_receiver_donors=(), origin_start_k=None):
        check = None if cancel is None else (lambda: _cancel(cancel))
        nc = len(cell_ids)
        in_faces = [[] for _ in range(nc)]
        out_faces = [[] for _ in range(nc)]
        for fi, (i, j, vol) in enumerate(transfers):
            _cancel(cancel)
            out_faces[i].append(fi)
            in_faces[j].append(fi)
        # Canonical outgoing face order for deterministic recentering/summation.
        for i in range(nc):
            _cancel(cancel)
            out_faces[i].sort(key=lambda fi: (inverse[transfers[fi][1]], transfers[fi][2],
                                              str(fi if face_meta[fi][0] is _MISSING else face_meta[fi][0])))
            in_faces[i].sort(key=lambda fi: (inverse[transfers[fi][0]], transfers[fi][2],
                                             str(fi if face_meta[fi][0] is _MISSING else face_meta[fi][0])))
        v_out = tuple(tree_sum(len(out_faces[i]), lambda k, fl=out_faces[i]: transfers[fl[k]][2], zero, check)
                      for i in range(nc))
        total_moved = tree_sum(len(transfers), lambda fi: transfers[fi][2], zero, check)
        # Mandatory section 4.1 partition precedence BEFORE donor reconstruction and S(i).
        groups = []
        for i, row in enumerate(rows):
            _cancel(cancel)
            if v_out[i] > start[i]:
                groups.append('transit')
            elif start[i] == zero:
                # Nodes that send nothing (inactive zero-volume and zero-start zero-outflow receivers).
                groups.append('send_nothing')
            elif row.get('kind') in _RESERVOIR_KINDS or str(row.get('cell_id', '')).startswith('finite-stock:'):
                groups.append('reservoir')
            else:
                groups.append('active')
        transit_nodes = [i for i in range(nc) if groups[i] == 'transit']
        transit_set = set(transit_nodes)
        t_adj = {u: [] for u in transit_nodes}
        indeg = {u: 0 for u in transit_nodes}
        for fi, (u, v, vol) in enumerate(transfers):
            _cancel(cancel)
            if vol > zero and u in transit_set and v in transit_set:
                t_adj[u].append(v)
                indeg[v] += 1
        heap = [(inverse[u], u) for u in transit_nodes if indeg[u] == 0]
        heapq.heapify(heap)
        topo = []
        while heap:
            _cancel(cancel)
            _, u = heapq.heappop(heap)
            topo.append(u)
            for v in t_adj[u]:
                indeg[v] -= 1
                if indeg[v] == 0:
                    heapq.heappush(heap, (inverse[v], v))
        if len(topo) < len(transit_nodes):
            leftover = sorted((u for u in transit_nodes if indeg[u] > 0), key=lambda u: str(cell_ids[u]))
            loc = {u: idx for idx, u in enumerate(leftover)}
            left_adj = [[loc[v] for v in t_adj[u] if v in loc] for u in leftover]
            scc_ids = tarjan_scc(len(leftover), left_adj)
            scc_sizes = {}
            for sid in scc_ids:
                scc_sizes[sid] = scc_sizes.get(sid, 0) + 1
            cycle_members, blocked_cells = [], []
            for idx, u in enumerate(leftover):
                cid = str(cell_ids[u])
                if scc_sizes[scc_ids[idx]] >= 2 or idx in left_adj[idx]:
                    cycle_members.append(cid)
                else:
                    blocked_cells.append(cid)
            raise TectonicsError(
                'cyclic transit outflow exceeds start volume (no backward-Euler fallback): '
                f'cycle_members={cycle_members}, blocked_cells={blocked_cells}')
        plates = [None] * nc if heat_mask and any(s[0] == 'plates' for s in heat_contact_sides) else None
        if start_mesh is not None:
            mesh_id, centres, kind_counts, raw_nbrs = _read_start_mesh(
                start_mesh, geometry, keys, exact, cancel,
                start_mesh_id=start_mesh_id, budget=self._budget, plates=plates,
            )
        else:
            mesh_id = None
            centres = (None,) * nc
            kind_counts = dict(volume_centroid=0, surrogate_planar=0, box_centre=0)
            raw_nbrs = [set() for _ in range(nc)]
        transfer_geom_id = (
            hashlib.sha256(_json(_normalise_spec(transfer_geometry))).hexdigest()
            if (transfer_geometry is not None and transfer_geometry_provider is None) else None
        )
        # Union positive-measure graph transfer endpoints directly into mesh adjacency.
        for i, j, vol in transfers:
            _cancel(cancel)
            if vol > zero and i != j:
                raw_nbrs[i].add(j)
                raw_nbrs[j].add(i)
        all_phys_distinct = all(v is not None for v in physical_values) and len(set(physical_values)) == nc
        eps = float(np.finfo(float).eps)

        def _fit_stencil(i, cand):
            xi = centres[i]
            kept, dirs, dists = [], [], []
            for j in cand:
                xj = centres[j]
                dx = (xj[0] - xi[0], xj[1] - xi[1], xj[2] - xi[2])
                dist = math.sqrt(dx[0]*dx[0] + dx[1]*dx[1] + dx[2]*dx[2])
                if dist > 0.:
                    kept.append(j)
                    dirs.append((dx[0]/dist, dx[1]/dist, dx[2]/dist))
                    dists.append(dist)
            if not kept:
                return (), None
            mat = np.asarray(dirs, dtype=float)
            u_mat, sing, vt_mat = np.linalg.svd(mat, full_matrices=False)
            tol = max(mat.shape) * eps * (float(sing[0]) if sing.size else 0.)
            rank = int(np.sum(sing > tol))
            if rank == 0:
                return tuple(kept), None
            dist_arr = np.asarray(dists, dtype=float)
            # W_i @ (c_nbr - c_i) returns the distance-weighted (w=1/d^2) constrained LS gradient.
            if rank == 1:
                v0 = vt_mat[0]
                mv = mat @ v0
                pinv_w = np.outer(v0, mv / float(mv @ mv)) / dist_arr[None, :]
            else:
                inv_s = 1.0 / sing[:rank]
                pinv_w = (vt_mat[:rank].T * inv_s[None, :]) @ u_mat[:, :rank].T / dist_arr[None, :]
            return tuple(kept), pinv_w

        stencils = [None] * nc
        for i in range(nc):
            _cancel(cancel)
            # Only a donor reads its slope. Cells that send nothing still serve as neighbours.
            if not out_faces[i] or groups[i] != 'active' or centres[i] is None:
                continue
            xi = centres[i]
            # Apply section 4.1 partition precedence when forming S(i): exclude transit, reservoir, send_nothing.
            cand = [j for j in raw_nbrs[i] if j != i and groups[j] == 'active' and centres[j] is not None]
            if all_phys_distinct:
                cand.sort(key=lambda j: physical_values[j])
            else:
                cand.sort(key=lambda j: (
                    centres[j][0] - xi[0], centres[j][1] - xi[1], centres[j][2] - xi[2],
                    start[j], end[j],
                ))
            stencils[i] = _fit_stencil(i, cand)
        stencils = tuple(stencils)
        del raw_nbrs
        fallback_counts = {r: 0 for r in _FALLBACK_REASONS}
        fallback_vols = {r: CarrySum(zero) for r in _FALLBACK_REASONS}
        fallback_subcounts = {r: 0 for r in _FALLBACK_SUBREASONS}
        fallback_subvols = {r: CarrySum(zero) for r in _FALLBACK_SUBREASONS}
        gl3 = self._method in GL3_METHODS
        allow_moving = self._method == PLM_GL3_MI
        moment_method = GL3 if gl3 else MIDPOINT

        def resolve(spec):
            xf, disp, reason = _resolve_face_centre(spec, exact, moment_method, allow_moving=allow_moving)
            if reason is None:
                if not gl3 or spec.get('moment_method') not in (GL3, GL3_MI):
                    disp = tuple(0.5 * d for d in disp)
            return xf, disp, reason

        # Donors that must move every field in proportion to volume, by reason. They need no face geometry.
        bypassed = {}
        if heat_mask:
            walls = set(rwall_cells)
            mixed = set(mixed_receiver_donors)
            shortened = {}
            shortened_bytes = 0
            opposite = _contact_sides(heat_contact_sides, cell_ids, plates, rows)

            heat_plan = self._guard.enter_context(_ResizableLease(self._budget, category='spatial-transport-plan'))
            heat_plan.resize(64 + 8 * nc + _width((heat_contact_sides, rwall_cells)))
            for i, stencil in enumerate(stencils):
                _cancel(cancel)
                if stencil is None or stencil[1] is None:
                    continue
                cid = cell_ids[i]
                if cid in walls:
                    bypassed[i] = 'wall'
                elif cid in mixed:
                    bypassed[i] = 'mixed'
                else:
                    nbrs = stencil[0]
                    kept_h = (tuple(j for j in nbrs if cell_ids[j] not in walls) if opposite is None else
                              tuple(j for j in nbrs if cell_ids[j] not in walls and not opposite(i, j)))
                    origin = origin_start_k.get(cid) if origin_start_k else None
                    if origin_start_k and any(origin_start_k.get(cell_ids[j]) != origin for j in kept_h):
                        bypassed[i] = 'origin'
                    elif len(kept_h) != len(nbrs):
                        size = 160 + 8 * len(kept_h)
                        heat_plan.resize(heat_plan.count + size)
                        shortened_bytes += size
                        shortened[i] = kept_h
            heat_plan.resize(heat_plan.count + 1024 + 112 * len(bypassed))
            del opposite
        elig_by_cell = [() for _ in range(nc)]
        face_offsets = {}
        tgeom = transfer_geometry or {}
        with (_workspace(self._budget, 65536 + 192 * len(transfers), 'plm-needed-faces')
              if transfer_geometry_provider is not None else ExitStack()):
            resolved = {}
            if transfer_geometry_provider is not None:
                needed_indices = []
                for i, stencil in enumerate(stencils):
                    _cancel(cancel)
                    if stencil is not None and stencil[1] is not None and i not in bypassed:
                        needed_indices.extend(out_faces[i])
                needed_indices.sort(key=lambda fi: str(fi if face_meta[fi][0] is _MISSING else face_meta[fi][0]))
                needed_transfers = [
                    (
                        fi,
                        None if face_meta[fi][0] is _MISSING else face_meta[fi][0],
                        face_meta[fi][1],
                        cell_ids[transfers[fi][0]],
                        cell_ids[transfers[fi][1]],
                    )
                    for fi in needed_indices
                ]
                digest = hashlib.sha256(b'{')
                has_spec = False
                with _ResizableLease(self._budget, category='plm-transfer-spec') as spec_lease:
                    for fi, fid, spec, reason in transfer_geometry_provider(needed_transfers):
                        _cancel(cancel)
                        if spec is None:
                            resolved[fi] = (None, None, reason if reason is not None else 'no_receipt')
                            continue
                        spec_lease.resize(65536 + 6 * _width(spec))
                        norm_spec = _normalise_spec(spec)
                        spec_json = _json(norm_spec)
                        fid_json = _json(str(fid))
                        if has_spec:
                            digest.update(b',')
                        digest.update(fid_json)
                        digest.update(b':')
                        digest.update(spec_json)
                        has_spec = True
                        del norm_spec, spec_json, fid_json
                        resolved[fi] = resolve(spec)
                        spec = None
                        spec_lease.resize(0)
                digest.update(b'}')
                transfer_geom_id = digest.hexdigest()
            for i in range(nc):
                _cancel(cancel)
                flist = out_faces[i]
                if not flist or groups[i] in ('send_nothing', 'transit') or i in bypassed:
                    continue
                donor_reason = None
                if groups[i] == 'reservoir':
                    donor_reason = 'reservoir'
                elif centres[i] is None:
                    donor_reason = 'missing_start_centre'
                elif stencils[i] is None or stencils[i][1] is None:
                    donor_reason = 'no_usable_slope'
                if donor_reason is not None:
                    for fi in flist:
                        fallback_counts[donor_reason] += 1
                        fallback_vols[donor_reason].add(transfers[fi][2])
                    continue
                xi = centres[i]
                elig = []
                for fi in flist:
                    if transfer_geometry_provider is not None:
                        xf, disp, reason = resolved[fi]
                    else:
                        fid = None if face_meta[fi][0] is _MISSING else face_meta[fi][0]
                        xf, disp, reason = resolve(tgeom.get(fid))
                    if reason is not None:
                        if reason in _FALLBACK_REASON_SET:
                            fallback_counts[reason] += 1
                            fallback_vols[reason].add(transfers[fi][2])
                        else:
                            fallback_counts['no_directed_flux_moment'] += 1
                            fallback_vols['no_directed_flux_moment'].add(transfers[fi][2])
                            fallback_subcounts[reason] += 1
                            fallback_subvols[reason].add(transfers[fi][2])
                    else:
                        unswept = (xf[0] - xi[0], xf[1] - xi[1], xf[2] - xi[2])
                        swept = (unswept[0] - disp[0], unswept[1] - disp[1], unswept[2] - disp[2])
                        elig.append(fi)
                        face_offsets[fi] = (swept, unswept)
                elig_by_cell[i] = tuple(elig)
        heat_stencils = stencils
        if heat_mask:
            filtered = list(stencils)
            for i in bypassed:
                filtered[i] = ((), None)
            for i, kept_h in shortened.items():
                _cancel(cancel)
                if not elig_by_cell[i]:
                    continue
                if kept_h:
                    heat_plan.resize(heat_plan.count + 264 + 32 * len(kept_h))
                    filtered[i] = _fit_stencil(i, kept_h)
                else:
                    filtered[i] = ((), None)
            heat_stencils = tuple(filtered)
            del shortened
            heat_plan.resize(heat_plan.count - shortened_bytes)
        fb_shares = {
            r: (float(fallback_vols[r].total() / total_moved) if total_moved > zero else 0.0)
            for r in _FALLBACK_REASONS
        }
        fb_subshares = {
            r: (float(fallback_subvols[r].total() / total_moved) if total_moved > zero else 0.0)
            for r in _FALLBACK_SUBREASONS
        }
        binding = dict(
            start_mesh_id=mesh_id,
            start_centres_missing=mesh_id is None,
            centre_extraction_rule='volume_centroid_m preferred over centroid_m; kernel-substituted centroid_m never used; collar uses box_centre',
            centre_kind_counts=kind_counts,
            directed_moment_rule=(
                'Stage 1 exact-point rule (u_n face enclosure excludes zero, exact matching-sign denominator enclosure, '
                'coplanar polygon containment or collar_box bounds); or ' + (
                    'gl3-annular-clip-v1 receipt one-way rule (positive integrated flux, '
                    '80-digit scalar moments, coplanar polygon containment)'
                    + (f'; {GL3_MI} one-way signed flux, estimated crossing and start positions' if allow_moving else '')
                    if gl3 else
                    'midpoint-annular-clip-v1 receipt one-way rule '
                    '(o_hi == 0, d_lo > 0, midpoint F_mid > 0, 80-digit scalar annular clip, coplanar polygon containment; '
                    'no cutoff)'
                )
            ),
            reconstruction='distance-weighted constrained least-squares PLM (w=1/d^2, SVD rank with numpy eps*max(shape)*s0)',
            half_displacement_rule=(
                'GL3 uses full displacement (moving interfaces use averaged crossing minus averaged start), exact points use half'
                if allow_moving else
                'GL3 uses full displacement at flux-weighted crossing time, exact points use half' if gl3 else
                'x_f - 0.5 * displacement_m (exact for pure translation; discrete midpoint approximation for finite rotation)'
            ),
            limiter=('shared exact mixture limiter with donor-included specific bounds, unswept-endpoint MC bounds, '
                     'eligible-only V_rem=0 recentering, floor-down B=53'
                     + ('; separate M_f-weighted specific-enthalpy pass when components and enthalpy_j are present'
                        if gl3 else '')),
            limiter_bits=_LIMITER_BITS,
            option_a=True,
            inter_step_rounding=(
                f'{self._method}: binary64 specific enthalpy (or heat density without components) at outflow or transit mixing, '
                'then binary64 end concentrations; signed local accounts include both projections' if gl3 else
                'single per-cell binary64 end concentration (v1 rule); exact_projection_accounts retains rounding only'
            ),
            transfer_geometry_id=transfer_geom_id,
        )
        if heat_mask:
            # Kept apart from the fallbacks: nobody asked whether these faces had usable geometry.
            report = {}
            for reason in ('wall', 'mixed', 'origin'):
                donors = [i for i, why in bypassed.items() if why == reason]
                moved_v = tree_sum(len(donors), lambda k, d=donors: v_out[d[k]], zero, check)
                report[reason] = dict(cells=tuple(sorted(cell_ids[i] for i in donors)),
                                      faces=sum(len(out_faces[i]) for i in donors),
                                      volume_share=float(moved_v / total_moved) if total_moved else 0.)
            binding.update(heat_contact_sides=heat_contact_sides, rwall_cells=rwall_cells,
                           s8_bypassed_donors=report)
        return dict(
            in_faces=tuple(tuple(x) for x in in_faces),
            out_faces=tuple(tuple(x) for x in out_faces),
            v_out=v_out,
            total_moved=total_moved,
            groups=tuple(groups),
            topo=tuple(topo),
            stencils=stencils,
            heat_stencils=heat_stencils,
            elig_by_cell=tuple(elig_by_cell),
            face_offsets=face_offsets,
            fallback_counts=fallback_counts,
            fallback_shares=fb_shares,
            fallback_subcounts=fallback_subcounts,
            fallback_subshares=fb_subshares,
            binding=binding,
        )

    def _verify(self):
        if self._closed:
            raise TectonicsError('closed or changed spatial transport operator')

    @contextmanager
    def _operation(self, cancel, allowance):
        self._verify(); _cancel(cancel)
        self._active = True
        try:
            # Final verifier/cancellation can retain the advance frame too.
            with _workspace(self._budget, allowance, 'spatial-transport-step') as leases:
                with _native_lease():
                    yield leases
                self._verify(); _cancel(cancel)
        finally:
            self._active = False

    def _layer_terms(self, layer, leases, cancel):
        exact = self._exact
        zero = exact(0)
        raw_h, raw_m = layer.align_indexed(self._keys, self._face_ids, self._transfers)
        _cancel(cancel)
        h_parent = tuple(v if type(v) is exact else exact(v.numerator, v.denominator) for v in raw_h)
        m_faces = tuple(v if type(v) is exact else exact(v.numerator, v.denominator) for v in raw_m)
        dm = [zero] * len(self._keys)
        for (i, j, _), amount in zip(self._transfers, m_faces, strict=True):
            dm[i] += amount
            dm[j] -= amount
        h_end = tuple(hp-d for hp, d in zip(h_parent, dm, strict=True))
        leases.enter_context(self._budget.reserve(16*_width(h_end), category='spatial-transport-step'))
        for i in range(len(self._keys)):
            if self._start[i] == zero and h_parent[i] != zero:
                raise TectonicsError(f'stranded start layer anomaly on zero-volume cell {self._keys[i]}')
            if self._end[i] == zero and h_end[i] != zero:
                raise TectonicsError(f'stranded end layer anomaly on zero-volume cell {self._keys[i]}')
        _cancel(cancel)
        return h_parent, h_end, m_faces

    def _background(self, name, old, h_parent):
        solve_old = tuple(e-h for e, h in zip(old, h_parent, strict=True))
        for i, (e_val, bg_val, vs) in enumerate(zip(old, solve_old, self._start, strict=True)):
            if vs > 0:
                if e_val <= 0 or bg_val <= 0:
                    raise TectonicsError(f'{name} non-positive heat on positive-volume start cell {self._keys[i]}')
                if not (_project(e_val) > 0. and _project(bg_val) > 0.):
                    raise TectonicsError(f'{name} non-positive represented heat on positive-volume start cell {self._keys[i]}')
        return solve_old

    def advance(self, stocks, *, state_id, source_stage_id, max_projection_errors,
                nonnegative_fields, cancel=None, layer_anomaly=None):
        """Exact extensive fields ordered by graph cell IDs, before any diffusion.

        max_projection_errors is an explicit absolute bound in each field's
        units. It cannot establish spatial/time accuracy or physical realism.
        Zero bound is permitted for exactly representable controls.

        field_errors[name] carries componentwise_refinements,
        componentwise_backward_error and componentwise_backward_error_limit
        exactly when the first Krylov solve left that field's componentwise
        backward error above COMPONENTWISE_BACKWARD_ERROR and MAX_REFINEMENTS
        is positive. No correction solve is made for a field without them,
        which has the stocks and record of the single solve. The count is of
        the corrections kept in the recorded stocks and can be zero. The
        error is that of the recorded stocks, the largest
        |account_i|/(|old_i|+|new_i|+sum|transfers of i|) over the cells
        whose old stock and inflow together reach the floor, and can exceed
        the limit recorded beside it when refinement stopped early.
        krylov_iterations counts every solve, kept or not.
        """
        nc = len(self._keys); nf = len(self._transfers)
        has_layer = layer_anomaly is not None
        if has_layer:
            from atlas_tectonics._private.integration.coupling.s8_layer import LayerTransportPlan
            if not isinstance(layer_anomaly, LayerTransportPlan):
                raise TectonicsError('layer_anomaly must be a LayerTransportPlan')
        if self._method in PLM_METHODS:
            active = has_layer and bool(layer_anomaly.active_pairs or layer_anomaly.contact_sides
                                        or layer_anomaly.rwall_cells or layer_anomaly.cell_anomaly_j
                                        or layer_anomaly.transfer_anomaly_j)
            if active and self._method not in GL3_METHODS:
                raise TectonicsError('S8 layer anomaly is excluded on PLM v2 transport methods')
            return self._advance_plm(stocks, state_id=state_id, source_stage_id=source_stage_id,
                                     max_projection_errors=max_projection_errors,
                                     nonnegative_fields=nonnegative_fields, cancel=cancel,
                                     layer_anomaly=layer_anomaly, active=active)
        size = _width(stocks)+_width(max_projection_errors)
        # Refinement holds exact residual arrays as wide as the plan's shares
        # and floors, with a few weights for every cell and transfer.
        allowance = 131072+24*size+512*(nc+nf)*(len(stocks)+2)+8*nc*(min(40, nc)+8)+4*self._wide
        if self._equivariant:
            allowance += _equivariant_workspace(nc)
        # Each cell's clipped volume has its own denominator: exact totals fold as trees (#114).
        check = None if cancel is None else (lambda: _cancel(cancel))
        exact = self._exact
        zero = exact(0)
        two = exact(2)
        backward_limit = COMPONENTWISE_BACKWARD_ERROR if exact is Q else exact(COMPONENTWISE_BACKWARD_ERROR)
        layer_field = None
        if has_layer:
            layer_field = layer_anomaly.field_name
            if layer_field not in stocks:
                raise TectonicsError(f'layer anomaly field {layer_field} missing from stocks')
            allowance += 128*(nc+nf)+16*_width((layer_anomaly.cell_anomaly_j, layer_anomaly.transfer_anomaly_j))
        with self._operation(cancel, allowance) as leases:
            h_parent = h_end = m_faces = None
            if has_layer:
                h_parent, h_end, m_faces = self._layer_terms(layer_anomaly, leases, cancel)
            exact_old, exact_new, exact_faces, exact_residual, binary_residual, projected = {}, {}, {}, {}, {}, {}
            field_errors, iterations = {}, [0]
            for name in sorted(stocks):
                _cancel(cancel)
                try:
                    old = tuple(v if type(v) is exact else exact(v) for v in stocks[name])
                    raw_bound = max_projection_errors[name]
                    bound = raw_bound if type(raw_bound) is exact else exact(raw_bound)
                except (ValueError, TypeError, OverflowError) as exc:
                    raise TectonicsError('finite exact spatial stocks and absolute bounds required') from exc
                exact_old[name] = old
                is_layer_field = layer_anomaly is not None and name == layer_field
                if is_layer_field:
                    solve_old = self._background(name, old, h_parent)
                else:
                    solve_old = old
                refinements, refining, single = 0, False, None
                densities = {v/vol for v, vol in zip(solve_old, self._start) if vol > 0}
                if len(densities) == 1:
                    # Exact free-stream preservation is implied by GCL, not a
                    # fitted solver exception. Empty transit cells are included.
                    concentration = (next(iter(densities)),)*nc
                else:
                    scale = max(map(abs, solve_old), default=zero)
                    if not scale:
                        concentration = (zero,)*nc
                    else:
                        # Every exact right-hand side, floor, residual and
                        # size entry of this field is as wide as its scale.
                        leases.enter_context(self._budget.reserve(8*nc*_width(scale),
                                                                  category='spatial-transport-step'))
                        rhs = tuple(v/scale for v in solve_old)
                        def callback(_):
                            iterations[0] += 1; _cancel(cancel)
                        def solve(values, *, fail=False):
                            ordered = np.asarray(values)[list(self._order)]
                            if self._equivariant:
                                answer, info = _equivariant_gmres(self._matrix, ordered,
                                    self._max_iterations, callback)
                            else:
                                answer, info = gmres(self._matrix, ordered, rtol=1e-13, atol=0.,
                                    restart=min(40, nc), maxiter=self._max_iterations,
                                    callback=callback, callback_type='legacy')
                            if info or not np.isfinite(answer).all():
                                if fail:
                                    status = f'info={info}' if info else 'nonfinite'
                                    raise TectonicsError(
                                        f'spatial transport linear solve failed for {name} ({status})')
                                return None
                            # Restore before exact per-face refinement, fallback,
                            # positivity and every original-position output.
                            return [exact(float(answer[self._inverse[i]])) for i in range(nc)]
                        first = weights = solve([_project(v) for v in rhs], fail=True)
                        # The Krylov residual is small in the norm of the
                        # WHOLE field. Material reaching a cell through a
                        # chain of small volumes can be below it and be lost
                        # entirely: a born cell left with no mass or heat.
                        # Iterative refinement on the exact rational residual
                        # r=b-Mw continues until the componentwise backward
                        # error max|r_i|/(|b_i|+(|M||w|)_i) is at rounding
                        # level. Each correction resolves what is above the
                        # Krylov tolerance of the CURRENT residual, so a chain
                        # of small volumes is resolved link by link while that
                        # error stays at one: progress is judged by the
                        # largest residual, which must at least halve, and an
                        # iterate that does not reduce it is not kept.
                        # Corrections are added exactly; a field the first
                        # solve resolves is unchanged. A correction solve
                        # that does not converge ends refinement with the
                        # iterate reached: only the first solve refuses.
                        # What a double cannot hold is not resolved. While
                        # all that enters a cell, |b_i|+sum|M_ij w_j| over
                        # j!=i, is below its floor, the cell is left out of
                        # the maximum and of the largest residual and its
                        # residual is not corrected. A refined weight below
                        # its floor is not introduced: the cell keeps the
                        # weight it had and the amount stays in its signed
                        # local account.
                        floor = [f/scale for f in self._floor]
                        previous = None
                        while True:
                            defect, size = list(rhs), list(map(abs, rhs))
                            for at, w in enumerate(weights):
                                defect[at] -= w; size[at] += abs(w)
                            for i, j, volume in self._transfers:
                                moved = volume/self._diagonal[i]*weights[i]
                                defect[j] += moved; size[j] += abs(moved)
                            fed = ([s > zero and s-abs(w) >= f for s, w, f in zip(size, weights, floor, strict=True)]
                                   if has_layer else [s-abs(w) >= f for s, w, f in zip(size, weights, floor)])
                            backward = max((abs(r)/s for r, s, k in zip(defect, size, fed) if k), default=zero)
                            largest = max((abs(r) for r, k in zip(defect, fed) if k), default=zero)
                            if previous is None:
                                refining = backward > backward_limit and MAX_REFINEMENTS > 0
                            elif largest >= previous[0]:
                                weights = previous[1]; refinements -= 1
                                break
                            if (backward <= backward_limit or refinements == MAX_REFINEMENTS or
                                    previous is not None and 2*largest > previous[0] or not float(largest)):
                                break
                            # A power of two keeps every weight a short dyadic rational.
                            unit = two**math.frexp(float(largest))[1]
                            correction = solve([float(r/unit) if k else 0. for r, k in zip(defect, fed)])
                            if correction is None:
                                break
                            previous = largest, weights
                            refined = [w+c*unit for w, c in zip(weights, correction)]
                            weights = [v if abs(v) >= f or not v else w for w, v, f in zip(weights, refined, floor)]
                            refinements += 1
                        if refinements:
                            single = first
                        # One explicit binary projection bounds active-state
                        # rational width by current geometry, not number of
                        # preceding intervals. Its actual error is included
                        # in the exact local conservation residual below.
                        concentration = (
                            tuple(exact(_project(w*scale/d)) if d else zero for w, d in zip(weights, self._diagonal, strict=True))
                            if has_layer else
                            tuple(exact(_project(w*scale/d)) for w, d in zip(weights, self._diagonal))
                        )
                while True:
                    try:
                        if name in nonnegative_fields and any(c < 0 for c in concentration):
                            raise TectonicsError('negative implicit concentration; no clipping permitted')
                        if is_layer_field:
                            bg_new = tuple(v*c for v, c in zip(self._end, concentration, strict=True))
                            bg_moved = tuple(_short(volume*concentration[i], None) for i, _, volume in self._transfers)
                            new = tuple(bg+h for bg, h in zip(bg_new, h_end, strict=True))
                            moved = tuple(bm+m for bm, m in zip(bg_moved, m_faces, strict=True))
                            for i, (bg_val, e_val, ve) in enumerate(zip(bg_new, new, self._end, strict=True)):
                                if ve > zero:
                                    background_ok = bg_val > zero and _project(bg_val) > 0.
                                    if background_ok and e_val > zero and _project(e_val) > 0.:
                                        continue
                                    what = 'heat' if bg_val <= zero or e_val <= zero else 'represented heat'
                                    reason = f'{name} non-positive {what} on positive-volume end cell {self._keys[i]}'
                                    if single is None and layer_anomaly.group_fields:
                                        layer_anomaly.refuse_endpoint(i, self._keys, self._transfers,
                                                                      not background_ok, reason)
                                    raise TectonicsError(reason)
                            combined_conc = tuple(n/v if v > zero else c
                                                  for n, v, c in zip(new, self._end, concentration, strict=True))
                        else:
                            new = tuple(v*c for v, c in zip(self._end, concentration))
                            # Exact, these widen the running accounts with every interval. Material volume is
                            # rounded away from concentration 1, so its audit still holds without a tolerance.
                            moved = tuple(_short(volume*concentration[i],
                                                 concentration[i] >= 1 if name == _QUADRATURE_FIELD else None)
                                          for i, _, volume in self._transfers)
                            combined_conc = concentration
                        residual = [a-b for a, b in zip(old, new)]
                        for (i, j, _), amount in zip(self._transfers, moved):
                            residual[i] -= amount; residual[j] += amount
                        binary = np.asarray(list(map(_project, new)))
                        projection = tuple(v-exact(float(f)) for v, f in zip(new, binary))
                        error = (tree_sum(len(residual), lambda i, r=residual: abs(r[i]), zero, check)
                                 + tree_sum(len(projection), lambda i, p=projection: abs(p[i]), zero, check))
                        if error > bound:
                            raise TectonicsError(f'{name} exact local projection residual exceeds declared bound')
                        break
                    except TectonicsError:
                        if single is None:
                            raise
                    # A refused refined candidate gives way to the single
                    # solve's, judged as without refinement: these checks
                    # never refuse a field that the single solve passes.
                    concentration = (
                        tuple(exact(_project(w*scale/d)) if d else zero for w, d in zip(single, self._diagonal, strict=True))
                        if has_layer else
                        tuple(exact(_project(w*scale/d)) for w, d in zip(single, self._diagonal))
                    )
                    refinements, single = 0, None
                exact_new[name], exact_faces[name], exact_residual[name] = new, moved, tuple(residual)
                binary_residual[name] = projection
                # Refinement can fill these tables with exact values as wide
                # as the geometry's rationals. They and their record are
                # reserved by the width they have.
                leases.enter_context(self._budget.reserve(16*sum(map(_width, (old, new, moved, residual, projection))),
                                                          category='spatial-transport-step'))
                # Reported only, so saved as the nearest double: exact, they widen with every interval.
                field_errors[name] = dict(
                    sum_absolute_local_and_binary_residual=_enc(exact(_project(error))), allowed=_enc(bound),
                    signed_total_projection=_enc(exact(_project(tree_sum(len(residual), residual.__getitem__, zero, check)))))
                if refining:
                    # The error of the RECORDED stocks, from their local
                    # accounts and over the same cells: those whose old stock
                    # and inflow together reach the floor.
                    feed = list(map(abs, old))
                    if is_layer_field:
                        denom = [abs(o)+abs(n) for o, n in zip(old, new, strict=True)]
                        for (i, j, _), amount in zip(self._transfers, moved, strict=True):
                            mag = abs(amount)
                            feed[j] += mag
                            denom[i] += mag
                            denom[j] += mag
                        backward = max((abs(r)/den for r, s, den, f in zip(
                            residual, feed, denom, self._floor, strict=True) if s > zero and den > zero and s >= f), default=zero)
                    else:
                        for (_, j, _), amount in zip(self._transfers, moved):
                            feed[j] += abs(amount)
                        if has_layer:
                            backward = max((abs(r)/(s+abs(d*c)) for r, s, d, c, f in zip(
                                residual, feed, self._diagonal, concentration, self._floor, strict=True) if s > zero and s >= f), default=zero)
                        else:
                            backward = max((abs(r)/(s+abs(d*c)) for r, s, d, c, f in zip(
                                residual, feed, self._diagonal, concentration, self._floor) if s >= f), default=zero)
                    field_errors[name].update(componentwise_refinements=refinements,
                        componentwise_backward_error=float(backward),
                        componentwise_backward_error_limit=float(COMPONENTWISE_BACKWARD_ERROR))
                projected['stock:'+name] = binary
                projected['density:'+name] = np.asarray(list(map(_project, combined_conc)))
            metadata = dict(schema='atlas.spatial-implicit-transport.v1', geometry_id=self.geometry_id,
                state_id=state_id, source_stage_id=source_stage_id, cell_ids=list(self._keys),
                method='first-order backward-Euler upwind on exact-GCL integrated directed face measures',
                exact_input_stocks={k: list(map(_enc, v)) for k, v in exact_old.items()},
                exact_stocks={k: list(map(_enc, v)) for k, v in exact_new.items()},
                exact_face_transfers={k: list(map(_enc, v)) for k, v in exact_faces.items()},
                exact_projection_accounts={k: list(map(_enc, v)) for k, v in exact_residual.items()},
                binary_stock_projection_accounts={k: list(map(_enc, v)) for k, v in binary_residual.items()},
                field_errors=field_errors, nonnegative_fields=sorted(nonnegative_fields),
                krylov_iterations=iterations[0],
                numerical_contract='projection accounts are signed numerical errors, never physical sources',
                accuracy='first order; geometry and time/space refinement require independent acceptance')
            if layer_anomaly is not None:
                metadata['s8_layer_binding'] = layer_anomaly.binding_record()
            if LIVE_SPATIAL.EARLY_RELEASE:
                # The metadata now holds every exact table encoded; the
                # rational tuples would otherwise live through the pack.
                del exact_old, exact_new, exact_faces, exact_residual, binary_residual
                if projected:      # the loop ran: with no stock it bound none of these
                    del old, new, moved, residual, projection, concentration, combined_conc, densities
            snapshot = LIVE_TRANSPORT.make_snapshot(metadata, projected, self._budget, RegionalMechanicalSnapshot, check=lambda: _cancel(cancel))
            result = object.__new__(SpatialTransportResult)
            object.__setattr__(result, '_snapshot', snapshot); object.__setattr__(result, '_budget', self._budget)
            LIVE_TRANSPORT.retain(result, 8192+3*_width(metadata)+sum(a.nbytes for a in projected.values()), self._budget, _retain)
            self._verify(); _cancel(cancel)
            self._stats['advances'] += 1; self._stats['krylov_iterations'] += iterations[0]
            return result

    def _advance_plm(self, stocks, *, state_id, source_stage_id, max_projection_errors,
                     nonnegative_fields, cancel=None, layer_anomaly=None, active=False):
        """Explicit conservative limited-slope FFSL-PLM operator (schema v2)."""
        nc = len(self._keys)
        nf = len(self._transfers)
        plm = self._plm
        exact = self._exact
        zero = exact(0)
        one = exact(1)
        scale_b = 1 << _LIMITER_BITS
        check = None if cancel is None else (lambda: _cancel(cancel))
        size = _width(stocks) + _width(max_projection_errors)
        allowance = 131072 + 24 * size + 512 * (nc + nf) * (len(stocks) + 2)
        layer_field = layer_anomaly.field_name if active else None
        if active:
            if layer_field not in stocks:
                raise TectonicsError(f'layer anomaly field {layer_field} missing from stocks')
            allowance += 128*(nc+nf)+16*_width((layer_anomaly.cell_anomaly_j, layer_anomaly.transfer_anomaly_j))
        field_names = tuple(sorted(stocks))
        comp_keys = tuple(k for k in field_names if k.startswith(_COMPONENT_PREFIX))
        b_key = _QUADRATURE_FIELD if _QUADRATURE_FIELD in stocks else None
        spec_keys = tuple(k for k in field_names if k != b_key) if comp_keys else ()
        def _mul_bits(a, b):
            return a[0] + b[0], a[1] + b[1]

        def _div_bits(a, b):
            return a[0] + b[1], max(1, a[1] + b[0])

        def _weighted_sum_bits(indices, value_of):
            prof = [1, 1, 0]
            for fi in indices:
                val = value_of(fi)
                if val != zero:
                    _add_profile(prof, _mul_bits(_exact_bits(transfers[fi][2]), _exact_bits(val)))
            return _sum_profile_bits(prof)

        heat = 'enthalpy_j'
        gl3 = self._method in GL3_METHODS
        temp_heat = gl3 and bool(comp_keys) and heat in field_names
        pass1_names = tuple(k for k in field_names if k != heat) if temp_heat else field_names
        pass1_spec_keys = tuple(k for k in spec_keys if k != heat) if temp_heat else spec_keys
        float_bits = (1024, 1075)

        def heat_density(value):
            try:
                rounded = _project(value)
            except InventoryRefused:
                return value
            if not math.isfinite(rounded) or (rounded == 0. and value != zero):
                return value
            return exact(rounded)

        def heat_space(stock_bits, volume_bits):
            product = _mul_bits(volume_bits, float_bits)
            return _held(float_bits) + _held(product) + _held(_difference_bits(stock_bits, product))

        with self._operation(cancel, allowance) as leases:
            live_lease = leases.enter_context(_ResizableLease(self._budget, category='spatial-transport-step'))
            flux_live_bytes = 0
            exact_old, bounds = {}, {}
            for name in field_names:
                _cancel(cancel)
                try:
                    exact_old[name] = tuple(v if type(v) is exact else exact(v) for v in stocks[name])
                    raw_bound = max_projection_errors[name]
                    bounds[name] = raw_bound if type(raw_bound) is exact else exact(raw_bound)
                except (ValueError, TypeError, OverflowError) as exc:
                    raise TectonicsError('finite exact spatial stocks and absolute bounds required') from exc
            s8_hold_bytes = 0
            if active:
                h_parent, h_end, m_faces = self._layer_terms(layer_anomaly, leases, cancel)
                exact_total_old = exact_old[layer_field]
                s8_hold_bytes = sum(_held(_exact_bits(v)) for v in exact_total_old)
                live_lease.resize(s8_hold_bytes)
                exact_old[layer_field] = self._background(layer_field, exact_total_old, h_parent)
                del h_parent
            transfers = self._transfers
            out_faces = plm['out_faces']
            in_faces = plm['in_faces']
            elig_by_cell = plm['elig_by_cell']
            face_offsets = plm['face_offsets']
            stencils = plm['stencils']
            heat_stencils = plm['heat_stencils']
            groups = plm['groups']
            v_out_all = plm['v_out']
            total_moved = plm['total_moved']
            # Pre-price conc before materialising so wide start denominators times many fields are reserved upfront.
            start_bits = [
                _exact_bits(self._start[i]) if (self._start[i] > zero and groups[i] != 'transit') else None
                for i in range(nc)
            ]
            conc_est = 0
            for name in field_names:
                for i in range(nc):
                    sb = start_bits[i]
                    if sb is not None and exact_old[name][i] != zero:
                        conc_est += _held(_div_bits(_exact_bits(exact_old[name][i]), sb))
                    else:
                        conc_est += _held((1, 1))
            live_lease.resize(s8_hold_bytes + conc_est)
            # Skip divisions on transit nodes (including positive-start transit cells).
            conc = {
                name: tuple(
                    exact_old[name][i] / self._start[i]
                    if (self._start[i] > zero and groups[i] != 'transit') else zero
                    for i in range(nc)
                )
                for name in field_names
            }
            conc_live_bytes = s8_hold_bytes + sum(
                _held(_exact_bits(v))
                for col in conc.values() for v in col
            )
            live_lease.resize(conc_live_bytes)
            del start_bits
            densities = {
                name: {conc[name][i] for i in range(nc) if self._start[i] > zero and groups[i] != 'transit'}
                for name in field_names
            }
            # Constant-field check per field; global fast path requires every cell (including transit) to match.
            is_const = {name: len(densities[name]) == 1 for name in field_names}

            def uniform(name):
                if not is_const[name]:
                    return False
                c0 = next(iter(densities[name]))
                return all(exact_old[name][i] == c0 * self._start[i] for i in plm['topo'])

            uniform_t = False
            has_walls = active and bool(layer_anomaly.rwall_cells)
            if temp_heat and not has_walls:
                t_cells = [j for j in range(nc) if self._start[j] > zero and groups[j] != 'transit']
                t_cells.extend(plm['topo'])
                m_tmp_est = 0
                for j in t_cells:
                    prof = [1, 1, 0]
                    for ck in comp_keys:
                        val = exact_old[ck][j]
                        if val != zero:
                            _add_profile(prof, _exact_bits(val))
                    m_tmp_est = max(m_tmp_est, _held(_sum_profile_bits(prof)))
                live_lease.resize(conc_live_bytes + m_tmp_est)
                m_ref = h_ref = None
                ref_bytes = 0
                uniform_t = True
                for j in t_cells:
                    _cancel(cancel)
                    m_j = tree_sum(len(comp_keys), lambda m, j=j: exact_old[comp_keys[m]][j], zero, check)
                    h_j = exact_old[heat][j]
                    if m_j == zero:
                        if h_j != zero:
                            uniform_t = False
                            break
                    elif m_ref is None:
                        m_ref, h_ref = m_j, h_j
                        ref_bytes = _held(_exact_bits(m_ref)) + _held(_exact_bits(h_ref))
                        live_lease.resize(conc_live_bytes + ref_bytes + m_tmp_est)
                    else:
                        p_bits = (
                            _held(_exact_bits(m_j))
                            + _held(_mul_bits(_exact_bits(h_j), _exact_bits(m_ref)))
                            + _held(_mul_bits(_exact_bits(h_ref), _exact_bits(m_j)))
                        )
                        live_lease.resize(conc_live_bytes + ref_bytes + max(m_tmp_est, p_bits))
                        if h_j * m_ref != h_ref * m_j:
                            uniform_t = False
                            break
                del m_ref, h_ref, t_cells
                live_lease.resize(conc_live_bytes)

            nonuniform_heat = heat in exact_old and (has_walls or (not uniform_t if temp_heat else not uniform(heat)))
            all_const = bool(field_names) and not nonuniform_heat and all(
                uniform(name) for name in field_names if name != heat
            )
            # The unrounded field alone decides the uniform shortcut. Do not create a
            # gradient or a mixing charge for a genuinely uniform non-dyadic field.
            start_error = None
            heat_lease = None
            heat_bytes = 0
            if gl3 and nonuniform_heat and not temp_heat:
                heat_lease = leases.enter_context(_ResizableLease(self._budget, category='spatial-transport-step'))
                heat_bytes = 128 + 32 * nc
                # Room for the widest cell's working values, beside the errors kept so far.
                heat_work = max((
                    heat_space(_exact_bits(exact_old[heat][i]), _exact_bits(self._start[i]))
                    for i in range(nc) if out_faces[i] and conc[heat][i] != zero
                ), default=0)
                heat_lease.resize(heat_bytes + heat_work)
                start_error = [zero] * nc
                densities.pop(heat)
                h = list(conc[heat])
                for i in range(nc):
                    # A stencil-only neighbour sends no factor into the graph. Keep its
                    # exact extrema so that rounding cannot tighten a different donor.
                    if not out_faces[i] or h[i] == zero:
                        continue
                    _cancel(cancel)
                    rounded = heat_density(h[i])
                    if rounded != h[i]:
                        start_error[i] = exact_old[heat][i] - self._start[i] * rounded
                        heat_bytes += _held(_exact_bits(start_error[i]))
                        if heat_bytes + heat_work > heat_lease.count:       # in blocks: a resize a cell costs 14%
                            heat_lease.resize(heat_bytes + heat_work + 65536)
                        h[i] = rounded
                    del rounded
                conc[heat] = tuple(h)
                del h
                heat_lease.resize(heat_bytes)
            # Keep B-G deviation reporting separate so positive-start transit nodes are still reported.
            b_ne_g_cells = 0
            max_abs_b_m1 = zero
            if b_key is not None:
                for i in range(nc):
                    if self._start[i] > zero and exact_old[b_key][i] != self._start[i]:
                        b_ne_g_cells += 1
                        b_val = conc[b_key][i] if groups[i] != 'transit' else exact_old[b_key][i] / self._start[i]
                        dev = abs(b_val - one)
                        if dev > max_abs_b_m1:
                            max_abs_b_m1 = dev
            moved = {name: [zero] * nf for name in field_names}
            zero_corr_vol = {name: CarrySum(zero) for name in field_names}
            zero_corr_all = CarrySum(zero)
            opt_a_cells = dict(e_zero=0, e_nonzero=0)
            opt_a_vols = dict(e_zero=CarrySum(zero), e_nonzero=CarrySum(zero))
            if all_const:
                const_val = {name: next(iter(densities[name])) for name in field_names}
                const_bits = {name: _exact_bits(const_val[name]) for name in field_names}
                const_bytes = 0
                for _, _, vol in transfers:
                    _cancel(cancel)
                    f_bits = _exact_bits(vol)
                    for name in field_names:
                        const_bytes += _held(_mul_bits(const_bits[name], f_bits))
                live_lease.resize(conc_live_bytes + const_bytes)
                for fi, (_, _, vol) in enumerate(transfers):
                    _cancel(cancel)
                    for name in field_names:
                        val = vol * const_val[name]
                        moved[name][fi] = val
                        flux_live_bytes += _held(_exact_bits(val))
                        zero_corr_vol[name].add(vol)
                    zero_corr_all.add(vol)
                del conc, densities, const_val
                live_lease.resize(s8_hold_bytes + flux_live_bytes)
            else:
                # Pre-price and materialise mass_i/specific only for active eligible donor stencils.
                donor_cells = (
                    [i for i in range(nc) if out_faces[i] and groups[i] == 'active' and elig_by_cell[i]]
                    if comp_keys else []
                )
                needed_spec_cells = set()
                for i in donor_cells:
                    needed_spec_cells.add(i)
                    needed_spec_cells.update(stencils[i][0])
                mass_i = {}
                specific = {}
                mass_live_bytes = 0
                spec_live_bytes = 0
                if needed_spec_cells:
                    sorted_spec_cells = sorted(needed_spec_cells)
                    mass_est = 0
                    for j in sorted_spec_cells:
                        m_prof = [1, 1, 0]
                        for ck in comp_keys:
                            val = exact_old[ck][j]
                            if val != zero:
                                _add_profile(m_prof, _exact_bits(val))
                        mass_est += _held(_sum_profile_bits(m_prof))
                    live_lease.resize(conc_live_bytes + mass_est)
                    for j in sorted_spec_cells:
                        _cancel(cancel)
                        mass_i[j] = tree_sum(
                            len(comp_keys), lambda m, j=j: exact_old[comp_keys[m]][j], zero, check,
                        )
                    mass_live_bytes = sum(_held(_exact_bits(v)) for v in mass_i.values())
                    active_spec_cells = set()
                    for i in donor_cells:
                        if mass_i[i] > zero:
                            active_spec_cells.add(i)
                            active_spec_cells.update(j for j in stencils[i][0] if mass_i[j] > zero)
                    pos_spec_cells = sorted(active_spec_cells)
                    if pos_spec_cells:
                        mass_actual_bits = {j: _exact_bits(mass_i[j]) for j in pos_spec_cells}
                        spec_est = 0
                        for name in spec_keys:
                            for j in pos_spec_cells:
                                val = exact_old[name][j]
                                if val != zero:
                                    val_bits = (_mul_bits(_exact_bits(self._start[j]), _exact_bits(conc[name][j]))
                                                if name == heat and start_error is not None and start_error[j] != zero
                                                else _exact_bits(val))
                                    spec_est += _held(_div_bits(val_bits, mass_actual_bits[j]))
                                else:
                                    spec_est += _held((1, 1))
                        live_lease.resize(conc_live_bytes + mass_live_bytes + spec_est)
                        for name in spec_keys:
                            _cancel(cancel)
                            tbl = {}
                            for j in pos_spec_cells:
                                val = (self._start[j] * conc[name][j]
                                       if name == heat and start_error is not None and start_error[j] != zero
                                       else exact_old[name][j])
                                tbl[j] = val / mass_i[j] if val != zero else zero
                            specific[name] = tbl
                        del tbl
                        spec_live_bytes = sum(
                            _held(_exact_bits(v))
                            for tbl in specific.values() for v in tbl.values()
                        )
                    live_lease.resize(conc_live_bytes + mass_live_bytes + spec_live_bytes)
                h_spec = None
                if gl3 and nonuniform_heat and temp_heat:
                    donor_set = set(donor_cells)
                    heat_lease = leases.enter_context(_ResizableLease(self._budget, category='spatial-transport-step'))
                    heat_bytes = 128 + 32 * nc
                    heat_work = max((
                        heat_space(
                            _exact_bits(exact_old[heat][i]),
                            _exact_bits(mass_i[i] if (i in donor_set and mass_i[i] > zero) else self._start[i]),
                        )
                        for i in range(nc)
                        if out_faces[i] and (
                            specific[heat][i] != zero
                            if (i in donor_set and mass_i[i] > zero)
                            else conc[heat][i] != zero
                        )
                    ), default=0)
                    heat_lease.resize(heat_bytes + heat_work)
                    start_error = [zero] * nc
                    h_conc = list(conc[heat])
                    h_spec = specific.get(heat)
                    for i in range(nc):
                        if not out_faces[i]:
                            continue
                        _cancel(cancel)
                        if i in donor_set and mass_i[i] > zero:
                            h_cur = h_spec[i]
                            if h_cur != zero:
                                rounded = heat_density(h_cur)
                                if rounded != h_cur:
                                    start_error[i] = exact_old[heat][i] - mass_i[i] * rounded
                                    heat_bytes += _held(_exact_bits(start_error[i]))
                                    if heat_bytes + heat_work > heat_lease.count:
                                        heat_lease.resize(heat_bytes + heat_work + 65536)
                                    spec_live_bytes += _held(_exact_bits(rounded)) - _held(_exact_bits(h_cur))
                                    h_spec[i] = rounded
                                del rounded
                        elif h_conc[i] != zero:
                            rounded = heat_density(h_conc[i])
                            if rounded != h_conc[i]:
                                start_error[i] = exact_old[heat][i] - self._start[i] * rounded
                                heat_bytes += _held(_exact_bits(start_error[i]))
                                if heat_bytes + heat_work > heat_lease.count:
                                    heat_lease.resize(heat_bytes + heat_work + 65536)
                                conc_live_bytes += _held(_exact_bits(rounded)) - _held(_exact_bits(h_conc[i]))
                                h_conc[i] = rounded
                            del rounded
                    conc[heat] = tuple(h_conc)
                    del h_conc, donor_set
                    heat_lease.resize(heat_bytes)
                    live_lease.resize(conc_live_bytes + mass_live_bytes + spec_live_bytes)
                base_live = conc_live_bytes + mass_live_bytes + spec_live_bytes
                # 1-4. Non-transit donor reconstruction, quantise-first, recentering, shared limiting.
                for i in range(nc):
                    _cancel(cancel)
                    flist = out_faces[i]
                    if not flist or groups[i] in ('send_nothing', 'transit'):
                        continue
                    elig = elig_by_cell[i]
                    if not elig:
                        donor_add = 0
                        for fi in flist:
                            f_bits = _exact_bits(transfers[fi][2])
                            for name in field_names:
                                donor_add += _held(_mul_bits(_exact_bits(conc[name][i]), f_bits))
                        live_lease.resize(base_live + flux_live_bytes + donor_add)
                        for fi in flist:
                            vol = transfers[fi][2]
                            for name in field_names:
                                val = vol * conc[name][i]
                                moved[name][fi] = val
                                flux_live_bytes += _held(_exact_bits(val))
                                zero_corr_vol[name].add(vol)
                            zero_corr_all.add(vol)
                        live_lease.resize(base_live + flux_live_bytes)
                        continue
                    v_start = self._start[i]
                    v_rem = v_start - v_out_all[i]
                    nbrs, pinv_w = stencils[i]
                    dc_scratch = 2 * len(pass1_names) * len(elig) * _held(float_bits)
                    live_lease.resize(base_live + flux_live_bytes + dc_scratch)
                    # Step 1 & 2: raw binary64 gradient/step-back, quantised FIRST to exact dyadic rationals.
                    dc = {name: {} for name in pass1_names}
                    dc_u = {name: {} for name in pass1_names}
                    for name in pass1_names:
                        if is_const[name]:
                            for fi in elig:
                                dc[name][fi] = zero
                                dc_u[name][fi] = zero
                            continue
                        ci_f = _project(conc[name][i])
                        diff = np.asarray([_project(conc[name][j]) - ci_f for j in nbrs], dtype=float)
                        grad = pinv_w @ diff
                        g0, g1, g2 = float(grad[0]), float(grad[1]), float(grad[2])
                        for fi in elig:
                            swept, unswept = face_offsets[fi]
                            raw_s = g0 * swept[0] + g1 * swept[1] + g2 * swept[2]
                            raw_u = g0 * unswept[0] + g1 * unswept[1] + g2 * unswept[2]
                            dc[name][fi] = exact(float(raw_s))
                            dc_u[name][fi] = exact(float(raw_u))
                    dc_live_bytes = dc_scratch
                    # Step 3: eligible-only zero-sum recentering when V_rem == 0.
                    if v_rem == zero:
                        if len(elig) == 1:
                            only_f = elig[0]
                            for name in pass1_names:
                                dc[name][only_f] = zero
                        else:
                            dc_live_bytes = sum(
                                _held(_exact_bits(dc[name][fi]))
                                + _held(_exact_bits(dc_u[name][fi]))
                                for name in pass1_names for fi in elig
                            )
                            f_prof = [1, 1, 0]
                            for fi in elig:
                                _add_profile(f_prof, _exact_bits(transfers[fi][2]))
                            f_elig_est = _held(_sum_profile_bits(f_prof))
                            live_lease.resize(base_live + flux_live_bytes + dc_live_bytes + f_elig_est)
                            f_elig = tree_sum(len(elig), lambda k, el=elig: transfers[el[k]][2], zero, check)
                            f_elig_bits = _exact_bits(f_elig)
                            f_elig_bytes = _held(f_elig_bits)
                            for name in pass1_names:
                                if is_const[name]:
                                    continue
                                old_name_bytes = sum(
                                    _held(_exact_bits(dc[name][fi])) for fi in elig
                                )
                                num_bits = _weighted_sum_bits(elig, lambda fi, nm=name: dc[nm][fi])
                                dbar_bits = _div_bits(num_bits, f_elig_bits)
                                new_name_bytes = sum(
                                    _held(_difference_bits(_exact_bits(dc[name][fi]), dbar_bits))
                                    for fi in elig
                                )
                                dbar_scratch = _held(num_bits) + _held(dbar_bits)
                                live_lease.resize(
                                    base_live + flux_live_bytes + dc_live_bytes
                                    + f_elig_bytes + dbar_scratch + new_name_bytes
                                )
                                dbar = tree_sum(
                                    len(elig),
                                    lambda k, el=elig, nm=name: transfers[el[k]][2] * dc[nm][el[k]],
                                    zero, check,
                                ) / f_elig
                                actual_new_name_bytes = 0
                                for fi in elig:
                                    val = dc[name][fi] - dbar
                                    dc[name][fi] = val
                                    actual_new_name_bytes += _held(_exact_bits(val))
                                dc_live_bytes += actual_new_name_bytes - old_name_bytes
                                del dbar
                                live_lease.resize(base_live + flux_live_bytes + dc_live_bytes + f_elig_bytes)
                            del f_elig
                            live_lease.resize(base_live + flux_live_bytes + dc_live_bytes)
                    # Dependent mass totals computed strictly AFTER step 3.
                    if comp_keys:
                        dm_est = 0
                        for fi in elig:
                            dm_prof = [1, 1, 0]
                            for ck in comp_keys:
                                val = dc[ck][fi]
                                if val != zero:
                                    _add_profile(dm_prof, _exact_bits(val))
                            dm_est += _held(_sum_profile_bits(dm_prof))
                        if v_rem > zero:
                            for fi in elig:
                                dmu_prof = [1, 1, 0]
                                for ck in comp_keys:
                                    val = dc_u[ck][fi]
                                    if val != zero:
                                        _add_profile(dmu_prof, _exact_bits(val))
                                dm_est += _held(_sum_profile_bits(dmu_prof))
                        live_lease.resize(base_live + flux_live_bytes + dc_live_bytes + dm_est)
                        dm = {
                            fi: tree_sum(len(comp_keys), lambda m, fi=fi: dc[comp_keys[m]][fi], zero)
                            for fi in elig
                        }
                        dm_u = (
                            {fi: tree_sum(len(comp_keys), lambda m, fi=fi: dc_u[comp_keys[m]][fi], zero)
                             for fi in elig}
                            if v_rem > zero else {}
                        )
                        dc_live_bytes += (
                            sum(_held(_exact_bits(v)) for v in dm.values())
                            + sum(_held(_exact_bits(v)) for v in dm_u.values())
                        )
                        live_lease.resize(base_live + flux_live_bytes + dc_live_bytes)
                    # Step 4: exact shared theta_i in [0, 1] across constraints 1-6.
                    rem_k = None
                    rem_m = zero
                    if v_rem > zero:
                        rem_est = sum(
                            _held(_weighted_sum_bits(elig, lambda fi, nm=name: dc[nm][fi]))
                            for name in pass1_names
                        )
                        live_lease.resize(base_live + flux_live_bytes + dc_live_bytes + rem_est)
                        rem_k = {
                            name: tree_sum(
                                len(elig),
                                lambda k, el=elig, nm=name: transfers[el[k]][2] * dc[nm][el[k]],
                                zero, check,
                            )
                            for name in pass1_names
                        }
                        rem_live_bytes = sum(_held(_exact_bits(v)) for v in rem_k.values())
                        if comp_keys:
                            rem_m_prof = [1, 1, 0]
                            for ck in comp_keys:
                                val = rem_k[ck]
                                if val != zero:
                                    _add_profile(rem_m_prof, _exact_bits(val))
                            rem_m_est = _held(_sum_profile_bits(rem_m_prof))
                            live_lease.resize(base_live + flux_live_bytes + dc_live_bytes + rem_live_bytes + rem_m_est)
                            rem_m = tree_sum(len(comp_keys), lambda m: rem_k[comp_keys[m]], zero)
                            rem_live_bytes += _held(_exact_bits(rem_m))
                        dc_live_bytes += rem_live_bytes
                        live_lease.resize(base_live + flux_live_bytes + dc_live_bytes)
                    theta_no_a = one
                    def tighten_no_a(margin, deriv):
                        nonlocal theta_no_a
                        if deriv < zero:
                            cand = margin / (-deriv)
                            if cand < theta_no_a:
                                theta_no_a = cand
                    stencil_all = (i, *nbrs)
                    for name in pass1_names:
                        if is_const[name]:
                            continue
                        ci = conc[name][i]
                        vals = [conc[name][j] for j in stencil_all]
                        c_lo, c_hi = min(vals), max(vals)
                        del vals
                        for fi in elig:
                            d = dc[name][fi]
                            tighten_no_a(ci - c_lo, d)
                            tighten_no_a(c_hi - ci, -d)
                            if v_rem > zero:
                                du = abs(dc_u[name][fi])
                                tighten_no_a(ci - c_lo, -du)
                                tighten_no_a(c_hi - ci, -du)
                        if v_rem > zero:
                            rk = rem_k[name]
                            tighten_no_a(v_rem * (ci - c_lo), -rk)
                            tighten_no_a(v_rem * (c_hi - ci), rk)
                    # Mass-specific bounds (3, 4, 5-specific): apply to every field including constant extensive fields.
                    if comp_keys and mass_i[i] > zero:
                        mi = mass_i[i] / v_start
                        pos_nbrs = [j for j in stencil_all if mass_i[j] > zero]
                        for name in pass1_spec_keys:
                            ci = conc[name][i]
                            svals = [specific[name][j] for j in pos_nbrs]
                            s_lo, s_hi = min(svals), max(svals)
                            del svals
                            m_lo = ci - s_lo * mi
                            m_hi = s_hi * mi - ci
                            for fi in elig:
                                df = dc[name][fi]
                                dmf = dm[fi]
                                tighten_no_a(m_lo, df - s_lo * dmf)
                                tighten_no_a(m_hi, s_hi * dmf - df)
                                if v_rem > zero:
                                    duf = dc_u[name][fi]
                                    dmuf = dm_u[fi]
                                    d1 = duf - s_lo * dmuf
                                    d2 = s_hi * dmuf - duf
                                    tighten_no_a(m_lo, d1)
                                    tighten_no_a(m_lo, -d1)
                                    tighten_no_a(m_hi, d2)
                                    tighten_no_a(m_hi, -d2)
                            if v_rem > zero:
                                rk = rem_k[name]
                                tighten_no_a(v_rem * m_lo, -(rk - s_lo * rem_m))
                                tighten_no_a(v_rem * m_hi, rk - s_hi * rem_m)
                    # Constraint 6: Option A B-G sign preservation (active for V_start > 0 regardless of M_i).
                    theta_a = one
                    def tighten_a(margin, deriv):
                        nonlocal theta_a
                        if deriv < zero:
                            cand = margin / (-deriv)
                            if cand < theta_a:
                                theta_a = cand
                    e_i = zero
                    if b_key is not None and not is_const[b_key]:
                        e_i = conc[b_key][i] - one
                        if e_i > zero:
                            for fi in elig:
                                tighten_a(e_i, dc[b_key][fi])
                            if v_rem > zero:
                                tighten_a(v_rem * e_i, -rem_k[b_key])
                        elif e_i < zero:
                            for fi in elig:
                                tighten_a(-e_i, -dc[b_key][fi])
                            if v_rem > zero:
                                tighten_a(v_rem * (-e_i), rem_k[b_key])
                        else:
                            for fi in elig:
                                db = dc[b_key][fi]
                                tighten_a(zero, db)
                                tighten_a(zero, -db)
                            if v_rem > zero:
                                rb = rem_k[b_key]
                                tighten_a(zero, -rb)
                                tighten_a(zero, rb)
                    if theta_a < theta_no_a:
                        bucket = 'e_zero' if e_i == zero else 'e_nonzero'
                        opt_a_cells[bucket] += 1
                        opt_a_vols[bucket].add(v_out_all[i])
                    theta_star = theta_a if theta_a < theta_no_a else theta_no_a
                    theta_num = (theta_star.numerator * scale_b) // theta_star.denominator
                    theta = exact(theta_num, scale_b)
                    elig_set = set(elig)
                    th_bits = _exact_bits(theta)
                    donor_add = 0
                    for fi in flist:
                        f_bits = _exact_bits(transfers[fi][2])
                        if fi not in elig_set:
                            for name in pass1_names:
                                donor_add += _held(_mul_bits(_exact_bits(conc[name][i]), f_bits))
                        else:
                            for name in pass1_names:
                                corr_bits = _mul_bits(th_bits, _exact_bits(dc[name][fi]))
                                sum_bits = _difference_bits(_exact_bits(conc[name][i]), corr_bits)
                                donor_add += _held(_mul_bits(f_bits, sum_bits))
                    live_lease.resize(base_live + flux_live_bytes + dc_live_bytes + donor_add)
                    all_zero_face = {} if temp_heat else None
                    for fi in flist:
                        vol = transfers[fi][2]
                        if fi not in elig_set:
                            for name in pass1_names:
                                val = vol * conc[name][i]
                                moved[name][fi] = val
                                flux_live_bytes += _held(_exact_bits(val))
                                zero_corr_vol[name].add(vol)
                            if not temp_heat:
                                zero_corr_all.add(vol)
                            continue
                        all_zero_f = True
                        for name in pass1_names:
                            corr = theta * dc[name][fi]
                            val = vol * (conc[name][i] + corr)
                            moved[name][fi] = val
                            flux_live_bytes += _held(_exact_bits(val))
                            if corr == zero:
                                zero_corr_vol[name].add(vol)
                            else:
                                all_zero_f = False
                        if temp_heat:
                            all_zero_face[fi] = all_zero_f
                        elif all_zero_f:
                            zero_corr_all.add(vol)
                    del dc, dc_u, rem_k, rem_m
                    if comp_keys:
                        del dm, dm_u
                    live_lease.resize(base_live + flux_live_bytes)
                    # Pass 2 (C = M): limit specific enthalpy h = H / M using Pass 1's exact moved mass M_f.
                    if temp_heat:
                        if mass_i[i] == zero:
                            add_h = sum(
                                _held(_mul_bits(_exact_bits(conc[heat][i]), _exact_bits(transfers[fi][2])))
                                for fi in flist
                            )
                            live_lease.resize(base_live + flux_live_bytes + add_h)
                            for fi in flist:
                                vol = transfers[fi][2]
                                val = vol * conc[heat][i]
                                moved[heat][fi] = val
                                flux_live_bytes += _held(_exact_bits(val))
                                zero_corr_vol[heat].add(vol)
                                if fi not in elig_set or all_zero_face[fi]:
                                    zero_corr_all.add(vol)
                            live_lease.resize(base_live + flux_live_bytes)
                        else:
                            m_est = 0
                            for fi in flist:
                                m_prof = [1, 1, 0]
                                for ck in comp_keys:
                                    val = moved[ck][fi]
                                    if val != zero:
                                        _add_profile(m_prof, _exact_bits(val))
                                m_est += _held(_sum_profile_bits(m_prof))
                            live_lease.resize(base_live + flux_live_bytes + m_est)
                            m_f = {
                                fi: tree_sum(len(comp_keys), lambda m, fi=fi: moved[comp_keys[m]][fi], zero)
                                for fi in flist
                            }
                            m_live_bytes = sum(_held(_exact_bits(v)) for v in m_f.values())
                            h_spec = specific[heat]
                            h_i = h_spec[i]
                            h_i_bits = _exact_bits(h_i)
                            heat_nbrs, heat_pinv_w = heat_stencils[i]
                            can_reconstruct = heat_pinv_w is not None and all(mass_i[j] > zero for j in heat_nbrs) and any(
                                h_spec[j] != h_i for j in heat_nbrs
                            )
                            if can_reconstruct:
                                try:
                                    hi_f = _project(h_i)
                                    h_nbr_f = [_project(h_spec[j]) for j in heat_nbrs]
                                except InventoryRefused:
                                    can_reconstruct = False
                                else:
                                    can_reconstruct = math.isfinite(hi_f) and all(map(math.isfinite, h_nbr_f))
                            if not can_reconstruct:
                                add_h = sum(
                                    _held(_mul_bits(_exact_bits(m_f[fi]), h_i_bits)) for fi in flist
                                )
                                live_lease.resize(base_live + flux_live_bytes + m_live_bytes + add_h)
                                for fi in flist:
                                    vol = transfers[fi][2]
                                    val = m_f[fi] * h_i
                                    moved[heat][fi] = val
                                    flux_live_bytes += _held(_exact_bits(val))
                                    zero_corr_vol[heat].add(vol)
                                    if fi not in elig_set or all_zero_face[fi]:
                                        zero_corr_all.add(vol)
                                del m_f
                            else:
                                dh_scratch = 2 * len(elig) * _held(float_bits)
                                live_lease.resize(base_live + flux_live_bytes + m_live_bytes + dh_scratch)
                                diff_h = np.asarray([nf - hi_f for nf in h_nbr_f], dtype=float)
                                grad_h = heat_pinv_w @ diff_h
                                g0, g1, g2 = float(grad_h[0]), float(grad_h[1]), float(grad_h[2])
                                dh = {}
                                dh_u = {}
                                for fi in elig:
                                    swept, unswept = face_offsets[fi]
                                    dh[fi] = exact(float(g0 * swept[0] + g1 * swept[1] + g2 * swept[2]))
                                    dh_u[fi] = exact(float(g0 * unswept[0] + g1 * unswept[1] + g2 * unswept[2]))
                                dh_live_bytes = m_live_bytes + dh_scratch
                                if v_rem == zero:
                                    if len(elig) == 1:
                                        dh[elig[0]] = zero
                                    else:
                                        dh_live_bytes = m_live_bytes + sum(
                                            _held(_exact_bits(dh[fi])) + _held(_exact_bits(dh_u[fi])) for fi in elig
                                        )
                                        m_el_prof = [1, 1, 0]
                                        for fi in elig:
                                            if m_f[fi] != zero:
                                                _add_profile(m_el_prof, _exact_bits(m_f[fi]))
                                        m_el_est = _held(_sum_profile_bits(m_el_prof))
                                        live_lease.resize(base_live + flux_live_bytes + dh_live_bytes + m_el_est)
                                        m_elig = tree_sum(len(elig), lambda k, el=elig: m_f[el[k]], zero, check)
                                        if m_elig == zero:
                                            for fi in elig:
                                                dh[fi] = zero
                                        else:
                                            m_el_bits = _exact_bits(m_elig)
                                            num_prof = [1, 1, 0]
                                            for fi in elig:
                                                if m_f[fi] != zero and dh[fi] != zero:
                                                    _add_profile(num_prof, _mul_bits(_exact_bits(m_f[fi]), _exact_bits(dh[fi])))
                                            num_bits = _sum_profile_bits(num_prof)
                                            dbar_bits = _div_bits(num_bits, m_el_bits)
                                            new_dh_bytes = sum(
                                                _held(_difference_bits(_exact_bits(dh[fi]), dbar_bits)) for fi in elig
                                            )
                                            live_lease.resize(
                                                base_live + flux_live_bytes + dh_live_bytes
                                                + _held(m_el_bits) + _held(num_bits) + _held(dbar_bits) + new_dh_bytes
                                            )
                                            dbar_h = tree_sum(
                                                len(elig), lambda k, el=elig: m_f[el[k]] * dh[el[k]], zero, check,
                                            ) / m_elig
                                            for fi in elig:
                                                dh[fi] = dh[fi] - dbar_h
                                            del dbar_h
                                            dh_live_bytes = m_live_bytes + sum(
                                                _held(_exact_bits(dh[fi])) + _held(_exact_bits(dh_u[fi])) for fi in elig
                                            )
                                        del m_elig
                                        live_lease.resize(base_live + flux_live_bytes + dh_live_bytes)
                                m_rem = zero
                                r_h = zero
                                if v_rem > zero:
                                    mf_prof = [1, 1, 0]
                                    rh_prof = [1, 1, 0]
                                    for fi in flist:
                                        if m_f[fi] != zero:
                                            _add_profile(mf_prof, _exact_bits(m_f[fi]))
                                    for fi in elig:
                                        if m_f[fi] != zero and dh[fi] != zero:
                                            _add_profile(rh_prof, _mul_bits(_exact_bits(m_f[fi]), _exact_bits(dh[fi])))
                                    m_rem_bits = _difference_bits(_exact_bits(mass_i[i]), _sum_profile_bits(mf_prof))
                                    r_h_bits = _sum_profile_bits(rh_prof)
                                    live_lease.resize(
                                        base_live + flux_live_bytes + dh_live_bytes
                                        + _held(m_rem_bits) + _held(r_h_bits)
                                    )
                                    m_rem = mass_i[i] - tree_sum(len(flist), lambda k, fl=flist: m_f[fl[k]], zero, check)
                                    r_h = tree_sum(
                                        len(elig), lambda k, el=elig: m_f[el[k]] * dh[el[k]], zero, check,
                                    )
                                    dh_live_bytes += _held(_exact_bits(m_rem)) + _held(_exact_bits(r_h))
                                    live_lease.resize(base_live + flux_live_bytes + dh_live_bytes)
                                theta_h = one
                                def tighten_h(margin, deriv):
                                    nonlocal theta_h
                                    if deriv < zero:
                                        cand = margin / (-deriv)
                                        if cand < theta_h:
                                            theta_h = cand
                                heat_stencil_all = stencil_all if heat_nbrs is nbrs else (i, *heat_nbrs)
                                h_vals = [h_spec[j] for j in heat_stencil_all]
                                h_lo, h_hi = min(h_vals), max(h_vals)
                                del h_vals
                                for fi in elig:
                                    if m_f[fi] > zero:
                                        d = dh[fi]
                                        tighten_h(h_i - h_lo, d)
                                        tighten_h(h_hi - h_i, -d)
                                        if v_rem > zero:
                                            du = abs(dh_u[fi])
                                            tighten_h(h_i - h_lo, -du)
                                            tighten_h(h_hi - h_i, -du)
                                if v_rem > zero:
                                    if m_rem > zero:
                                        tighten_h(m_rem * (h_i - h_lo), -r_h)
                                        tighten_h(m_rem * (h_hi - h_i), r_h)
                                    elif r_h != zero:
                                        theta_h = zero
                                th_h_num = (theta_h.numerator * scale_b) // theta_h.denominator
                                theta_h = exact(th_h_num, scale_b)
                                th_h_bits = _exact_bits(theta_h)
                                add_h = 0
                                for fi in flist:
                                    mf_bits = _exact_bits(m_f[fi])
                                    if fi not in elig_set:
                                        add_h += _held(_mul_bits(mf_bits, h_i_bits))
                                    else:
                                        corr_bits = _mul_bits(th_h_bits, _exact_bits(dh[fi]))
                                        add_h += _held(_mul_bits(mf_bits, _difference_bits(h_i_bits, corr_bits)))
                                live_lease.resize(base_live + flux_live_bytes + dh_live_bytes + add_h)
                                for fi in flist:
                                    vol = transfers[fi][2]
                                    if fi not in elig_set:
                                        val = m_f[fi] * h_i
                                        moved[heat][fi] = val
                                        flux_live_bytes += _held(_exact_bits(val))
                                        zero_corr_vol[heat].add(vol)
                                        zero_corr_all.add(vol)
                                        continue
                                    corr_h = theta_h * dh[fi]
                                    val = m_f[fi] * (h_i + corr_h)
                                    moved[heat][fi] = val
                                    flux_live_bytes += _held(_exact_bits(val))
                                    if corr_h == zero:
                                        zero_corr_vol[heat].add(vol)
                                        if all_zero_face[fi]:
                                            zero_corr_all.add(vol)
                                del m_f, dh, dh_u, m_rem, r_h
                        del all_zero_face
                        live_lease.resize(base_live + flux_live_bytes)
                del mass_i, specific, h_spec, conc, densities
                live_lease.resize(s8_hold_bytes + flux_live_bytes)
                # Topological transit pass (V_out > V_start, including zero-start algebraic ports).
                for u in plm['topo']:
                    _cancel(cancel)
                    in_f = in_faces[u]
                    out_f = out_faces[u]
                    vol_prof = [1, 1, 0]
                    if self._start[u] > zero:
                        _add_profile(vol_prof, _exact_bits(self._start[u]))
                    for fi in in_f:
                        _add_profile(vol_prof, _exact_bits(transfers[fi][2]))
                    vol_scratch = _held(_sum_profile_bits(vol_prof))
                    live_lease.resize(s8_hold_bytes + flux_live_bytes + vol_scratch)
                    avail_vol = tree_sum(
                        1 + len(in_f),
                        lambda k, u=u, inf=in_f: self._start[u] if k == 0 else transfers[inf[k - 1]][2],
                        zero, check,
                    )
                    if avail_vol <= zero:
                        raise TectonicsError('transit cell has non-positive available volume')
                    actual_vol_bits = _exact_bits(avail_vol)
                    vol_scratch = _held(actual_vol_bits)
                    fan_f_bits = [_exact_bits(transfers[fi][2]) for fi in out_f]
                    for name in field_names:
                        st_prof = [1, 1, 0]
                        if exact_old[name][u] != zero:
                            _add_profile(st_prof, _exact_bits(exact_old[name][u]))
                        for fi in in_f:
                            _add_profile(st_prof, _exact_bits(moved[name][fi]))
                        st_bits = _sum_profile_bits(st_prof)
                        ctr_bits = _div_bits(st_bits, actual_vol_bits)
                        if name == heat and start_error is not None:
                            heat_lease.resize(heat_bytes + heat_space(st_bits, actual_vol_bits))
                            ctr_bits = (max(ctr_bits[0], float_bits[0]), max(ctr_bits[1], float_bits[1]))
                        fan_add = sum(_held(_mul_bits(fb, ctr_bits)) for fb in fan_f_bits)
                        field_scratch = vol_scratch + _held(st_bits) + _held(ctr_bits)
                        live_lease.resize(s8_hold_bytes + flux_live_bytes + field_scratch + fan_add)
                        avail_stock = tree_sum(
                            1 + len(in_f),
                            lambda k, u=u, inf=in_f, nm=name: exact_old[nm][u] if k == 0 else moved[nm][inf[k - 1]],
                            zero, check,
                        )
                        c_tr = avail_stock / avail_vol
                        if name == heat and start_error is not None:
                            rounded = heat_density(c_tr)
                            if rounded != c_tr:
                                start_error[u] = avail_stock - avail_vol * rounded
                                heat_bytes += _held(_exact_bits(start_error[u]))
                            c_tr = rounded
                            del rounded
                        for fi in out_f:
                            val = transfers[fi][2] * c_tr
                            moved[name][fi] = val
                            flux_live_bytes += _held(_exact_bits(val))
                            zero_corr_vol[name].add(transfers[fi][2])
                        del avail_stock, c_tr
                        live_lease.resize(s8_hold_bytes + flux_live_bytes + vol_scratch)
                    for fi in out_f:
                        zero_corr_all.add(transfers[fi][2])
                    del avail_vol
                    live_lease.resize(s8_hold_bytes + flux_live_bytes)
            # Step 5: retain the full signed balance, project only the moving stock.
            exact_new, exact_faces, exact_residual, binary_residual, projected = {}, {}, {}, {}, {}
            field_errors = {}
            results_bytes = 0
            meta_enc_pre = 0
            for name in field_names:
                _cancel(cancel)
                old = exact_old[name]
                is_layer_field = name == layer_field
                mv = moved[name]
                shifts = start_error if name == heat else None
                new_list, res_list, c_end_list = [], [], []
                max_f_nb = max_f_db = 1
                max_s_nb = max_s_db = 1
                total_f_bytes = 0
                exact_mv_bytes = mv_bytes_name = 0
                est_field_bytes = 0
                for fi, val in enumerate(mv):
                    bits = _exact_bits(val)
                    exact_mv_bytes += _held(bits)
                    # Rounded below: the change being booked, the amount, and what the change adds to two residuals. The
                    # smaller the amount, the finer its step and the longer all of them.
                    extra = 131+max(0, bits[1]-bits[0])
                    est_field_bytes += _held((bits[0]+extra, bits[1]+extra))+4*_held((extra, extra))
                    if is_layer_field:
                        short_bg_bits = (bits[0] + extra, bits[1] + extra)
                        est_field_bytes += _held(_difference_bits(short_bg_bits, _exact_bits(m_faces[fi])))
                for i in range(nc):
                    in_prof = [1, 1, 0]
                    for fi in in_faces[i]:
                        _add_profile(in_prof, _exact_bits(mv[fi]))
                    out_prof = [1, 1, 0]
                    for fi in out_faces[i]:
                        _add_profile(out_prof, _exact_bits(mv[fi]))
                    ne_bits = _difference_bits(
                        _difference_bits(_exact_bits(old[i]), _sum_profile_bits(in_prof)),
                        _sum_profile_bits(out_prof),
                    )
                    ni_bits = _mul_bits(_exact_bits(self._end[i]), float_bits) if self._end[i] > zero else (1, 1)
                    res_bits = _difference_bits(ne_bits, ni_bits)
                    if is_layer_field:
                        est_field_bytes += _held(ni_bits)
                        ni_bits = _difference_bits(ni_bits, _exact_bits(h_end[i]))
                        if self._end[i] > zero:
                            est_field_bytes += _held(_div_bits(ni_bits, _exact_bits(self._end[i])))
                    proj_bits = _difference_bits(ni_bits, float_bits)
                    if shifts is not None and shifts[i] != zero:
                        shift_bits = _exact_bits(shifts[i])
                        working = _difference_bits(ne_bits, shift_bits)
                        end_error = _difference_bits(res_bits, shift_bits)
                        est_field_bytes += (_held(working)
                                            + (_held(_div_bits(working, _exact_bits(self._end[i])))
                                               if self._end[i] > zero else 0)
                                            + _held(end_error) + _held(_difference_bits(end_error, shift_bits)))
                    est_field_bytes += _held(ne_bits) + _held(ni_bits) + _held(res_bits) + _held(proj_bits)
                live_lease.resize(s8_hold_bytes + flux_live_bytes + results_bytes + est_field_bytes)
                for i in range(nc):
                    in_f = in_faces[i]
                    out_f = out_faces[i]
                    in_sum = tree_sum(len(in_f), lambda k, inf=in_f: mv[inf[k]], zero, check)
                    out_sum = tree_sum(len(out_f), lambda k, outf=out_f: mv[outf[k]], zero, check)
                    new_exact = (old[i] + in_sum) - out_sum
                    v_end = self._end[i]
                    if v_end > zero:
                        working_stock = new_exact if shifts is None or shifts[i] == zero else new_exact - shifts[i]
                        c_end = exact(_project(working_stock / v_end))
                        new_i = v_end * c_end
                        del working_stock
                    else:
                        c_end = zero
                        new_i = zero
                    res_list.append(new_exact - new_i)
                    if is_layer_field:
                        new_i += h_end[i]
                        c_end = new_i / v_end if v_end > zero else zero
                    nb, db = _exact_bits(new_i)
                    if nb > max_s_nb:
                        max_s_nb = nb
                    if db > max_s_db:
                        max_s_db = db
                    new_list.append(new_i)
                    c_end_list.append(c_end)
                # The contents are settled. Round only the booked amounts, and put the difference in both cells' residuals.
                # Rounding up when the receiver's residual is the larger, else down, never lowers the sum of their sizes,
                # so the check that transport moves no material further from its geometry can't become harder to pass.
                for fi, (i, j, _) in enumerate(self._transfers):
                    amount = _short(mv[fi], res_list[j] >= res_list[i])
                    change = amount-mv[fi]
                    if is_layer_field:
                        amount += m_faces[fi]
                    mv[fi] = amount
                    res_list[i] -= change
                    res_list[j] += change
                    bits = _exact_bits(amount)
                    max_f_nb, max_f_db = max(max_f_nb, bits[0]), max(max_f_db, bits[1])
                    total_f_bytes += _rational_encoding_storage(bits)
                    mv_bytes_name += _held(bits)
                new = tuple(new_list)
                moved_t = tuple(mv)
                residual = tuple(res_list)
                binary = np.asarray(list(map(_project, new)))
                if is_layer_field:
                    for i, v_end in enumerate(self._end):
                        if v_end > zero and not (new[i] > zero and binary[i] > 0.):
                            what = 'heat' if new[i] <= zero else 'represented heat'
                            reason = f'{name} non-positive {what} on positive-volume end cell {self._keys[i]}'
                            if layer_anomaly.group_fields:
                                layer_anomaly.refuse_endpoint(i, self._keys, self._transfers, False, reason)
                            raise TectonicsError(reason)
                projection = tuple(v - exact(float(f)) for v, f in zip(new, binary, strict=True))
                if shifts is None:
                    local = tree_sum(nc, lambda i, r=residual: abs(r[i]), zero, check)
                else:
                    # Opposite start and end errors must not cancel in the absolute allowance.
                    local = tree_sum(nc, lambda i: abs(residual[i]) if shifts[i] == zero else
                                     abs(shifts[i]) + abs(residual[i] - shifts[i]), zero, check)
                    shifts = start_error = None
                    heat_lease.resize(0)
                error = local + tree_sum(nc, lambda i, p=projection: abs(p[i]), zero, check)
                del local
                if error > bounds[name]:
                    raise TectonicsError(f'{name} exact local projection residual exceeds declared bound')
                exact_new[name], exact_faces[name], exact_residual[name] = new, moved_t, residual
                binary_residual[name] = projection
                # Account cumulatively across all simultaneously retained fields (matching v1:1187).
                flux_live_bytes = max(0, flux_live_bytes - exact_mv_bytes)
                results_bytes += mv_bytes_name
                meta_enc_pre += 4 * total_f_bytes
                if is_layer_field:
                    old = exact_old[name] = exact_total_old
                    del exact_total_old
                    s8_hold_bytes = 0
                for vec in (old, new, residual, projection):
                    for bits in map(_exact_bits, vec):
                        results_bytes += _held(bits)
                        meta_enc_pre += 4 * _rational_encoding_storage(bits)
                # Round only the two reports, then book their actual encodings.
                reported = exact(_project(error))
                del error
                signed = exact(_project(tree_sum(nc, residual.__getitem__, zero, check)))
                packing = 4 * sum(_rational_encoding_storage(_exact_bits(x)) for x in (reported, bounds[name], signed))
                live_lease.resize(live_lease.count + packing)
                results_bytes += packing
                field_errors[name] = dict(
                    sum_absolute_local_and_binary_residual=_enc(reported),
                    allowed=_enc(bounds[name]),
                    signed_total_projection=_enc(signed),
                    max_transfer_bits=[max_f_nb, max_f_db],
                    max_stock_bits=[max_s_nb, max_s_db],
                    encoded_transfer_bytes_est=total_f_bytes,
                )
                del signed, reported
                projected['stock:' + name] = binary
                projected['density:' + name] = np.asarray(list(map(_project, c_end_list)))
                del c_end_list
                live_lease.resize(s8_hold_bytes + flux_live_bytes + results_bytes)
            zero_share = {
                name: (float(zero_corr_vol[name].total() / total_moved) if total_moved > zero else 0.0)
                for name in field_names
            }
            zero_all_share = float(zero_corr_all.total() / total_moved) if total_moved > zero else 0.0
            opt_a_e0_vol = opt_a_vols['e_zero'].total()
            opt_a_en_vol = opt_a_vols['e_nonzero'].total()
            pre_meta_bytes = (
                65536
                + 3 * (meta_enc_pre + _width(plm['binding']) + _width(list(self._keys)) + _width(field_errors))
            )
            if layer_anomaly is not None:
                binding_scratch = 4 * _width((layer_anomaly.active_pairs, layer_anomaly.retired_pairs,
                                              layer_anomaly.closed_faces, layer_anomaly.contact_sides,
                                              layer_anomaly.rwall_cells, layer_anomaly.mixed_receiver_donors))
                live_lease.resize(results_bytes + pre_meta_bytes + binding_scratch)
                s8_binding = layer_anomaly.binding_record()
                pre_meta_bytes += 3 * _width(s8_binding)
            live_lease.resize(results_bytes + pre_meta_bytes)
            metadata = dict(
                schema=_SCHEMA_V2,
                geometry_id=self.geometry_id,
                state_id=state_id,
                source_stage_id=source_stage_id,
                cell_ids=list(self._keys),
                method=(f'explicit conservative limited-slope FFSL-PLM (B=53, Option A, {self._method})'
                        if gl3 else 'explicit conservative limited-slope FFSL-PLM (B=53, Option A, single end-concentration rounding)'),
                geometry_binding=plm['binding'],
                exact_input_stocks={k: list(map(_enc, v)) for k, v in exact_old.items()},
                exact_stocks={k: list(map(_enc, v)) for k, v in exact_new.items()},
                exact_face_transfers={k: list(map(_enc, v)) for k, v in exact_faces.items()},
                exact_projection_accounts={k: list(map(_enc, v)) for k, v in exact_residual.items()},
                binary_stock_projection_accounts={k: list(map(_enc, v)) for k, v in binary_residual.items()},
                field_errors=field_errors,
                nonnegative_fields=sorted(nonnegative_fields),
                first_order_fallback_transfers=dict(plm['fallback_counts']),
                first_order_fallback_volume_share=dict(plm['fallback_shares']),
                first_order_fallback_subcounts=dict(plm['fallback_subcounts']),
                first_order_fallback_subvolume_share=dict(plm['fallback_subshares']),
                zero_effective_correction_volume_share=zero_share,
                zero_effective_correction_volume_share_all_fields=zero_all_share,
                option_a_limited_cells=dict(
                    e_zero=opt_a_cells['e_zero'],
                    e_nonzero=opt_a_cells['e_nonzero'],
                    total=opt_a_cells['e_zero'] + opt_a_cells['e_nonzero'],
                ),
                option_a_limited_volume_share=dict(
                    e_zero=float(opt_a_e0_vol / total_moved) if total_moved > zero else 0.0,
                    e_nonzero=float(opt_a_en_vol / total_moved) if total_moved > zero else 0.0,
                    total=float((opt_a_e0_vol + opt_a_en_vol) / total_moved) if total_moved > zero else 0.0,
                ),
                b_ne_g_cells=b_ne_g_cells,
                max_abs_b_minus_1=float(max_abs_b_m1),
                numerical_contract=('signed numerical accounts only; enthalpy allowance charges absolute start or '
                                    'mixing, end and binary stock errors separately' if gl3 else
                                    'projection accounts are signed numerical errors, never physical sources'),
                accuracy='first-order fallback where directed moment, centre or slope unavailable; FFSL-PLM limited-slope otherwise',
            )
            if layer_anomaly is not None:
                metadata['s8_layer_binding'] = s8_binding
            enc_est = 8192 + 3 * _width(metadata)
            if results_bytes + enc_est > live_lease.count:
                live_lease.resize(results_bytes + enc_est)
            if LIVE_SPATIAL.EARLY_RELEASE:
                del exact_old, exact_new, exact_faces, exact_residual, binary_residual, moved
                live_lease.resize(enc_est)
            snapshot = LIVE_TRANSPORT.make_snapshot(
                metadata, projected, self._budget, RegionalMechanicalSnapshot,
                check=lambda: _cancel(cancel),
            )
            result = object.__new__(SpatialTransportResult)
            object.__setattr__(result, '_snapshot', snapshot)
            object.__setattr__(result, '_budget', self._budget)
            LIVE_TRANSPORT.retain(
                result, enc_est + sum(a.nbytes for a in projected.values()),
                self._budget, _retain,
            )
            self._verify()
            _cancel(cancel)
            self._stats['advances'] += 1
            return result

    def statistics(self):
        return dict(self._stats)

    def close(self):
        if not self._closed:
            self._closed = True
            self._matrix = None
            # Closed plans retain identity/statistics, not uncharged bulk data.
            for name in ('_encoded', '_keys', '_start', '_end', '_face_ids', '_transfers', '_diagonal', '_floor',
                         '_order', '_inverse', '_plm'):
                setattr(self, name, None)
            if self._guard is not None:
                self._guard.__exit__(None, None, None); self._guard = None
            finalizer = getattr(self, '_guard_finalizer', None)
            if finalizer is not None:
                finalizer.detach()

    def __enter__(self):
        self._verify(); return self

    def __exit__(self, *_):
        self.close()
