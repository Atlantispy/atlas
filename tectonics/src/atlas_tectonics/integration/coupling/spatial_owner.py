"""Retained spatial exterior stocks, coupled to actual native donor fields.

Initial source stocks are partitioned ONCE over certified physical cells. Later
steps consume the carried fields, never source temperatures or patch averages.
The heat mesh is a numerical operator geometry; it cannot set material volume.
Atomic storage/publication belongs to CollarWorkflow, not this proposal owner.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import ExitStack
from dataclasses import dataclass, field
from fractions import Fraction as Q
import hashlib
import json
import weakref
import sys
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from collections.abc import Sized
from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
from atlas_tectonics._private.integration.geometry import exchange_record_patch as _EXCHANGE_RECORD

import numpy as np
from atlas_tectonics.regional.caloric import component_sum as _component_sum, component_workspace as _component_workspace

from atlas_tectonics._exact_runtime import selected
from atlas_tectonics._validation import TectonicsError
from atlas_shared.exact.exact_arithmetic import CarrySum, tree_sum
from atlas_shared.execution.budgets import _workspace
from atlas_tectonics.integration.heat.mimetic_heat import EXTREMUM, MimeticGeometry, PreparedMimeticHeat3D, _enc, _q
from atlas_tectonics.integration.coupling.regional_inventory import ComponentRegistry, _width, _project
from atlas_tectonics.integration.coupling.spatial_ale import SpatialALEGraph, close_spatial_ale
from atlas_tectonics.integration.coupling.spatial_transport import (
    GL3, GL3_METHODS, GL3_MI, MIDPOINT, PLM_GL3 as PLM_GL3, PLM_GL3_MI, PLM_METHODS,
    PreparedSpatialTransport, SpatialTransportResult,
)
from atlas_tectonics.integration.coupling.spatial_reservoir import FiniteStockProposal, PreparedFiniteStocks
from atlas_tectonics.regional.collar3d import RegionalCollarSourceFlowStage
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
from atlas_tectonics.integration.resources import _retain_result, canonical_json as _json, json_sha256 as _hash
from atlas_tectonics.integration.reuse import content_record
from atlas_tectonics.integration.geometry.dual_measures import B_NAME, policy_record, transport_audit

TRANSPORT_SAVE_SCHEMA = 'private.completed-spatial-transport.v1'
TRANSPORT_SAVE_CONTRACT = 'atlas.spatial-transport-save.v2'
TRANSPORT_GL3_TEMP_SAVE_CONTRACT = 'atlas.spatial-transport-save.v3'
TRANSPORT_S8_LAYER_SAVE_CONTRACT = 'atlas.spatial-transport-save.v4'



def _capacity_add_shape(left, right):
    a, b = left
    c, d = right
    u, v = a+d, c+b
    n, h = max(u, v)+1, b+d
    return (n, h), (a+b)+(c+d)+u+v+2*(n+h)


def _capacity_shape(fields, components, at, *, energy=False, residual_cp=None):
    """Prospective Python arithmetic widths; no exact stock is decoded here."""
    denominator_bits, excess = 1, 0
    for i in range(components):
        pair = fields['component_mass_kg:'+str(i)][at]
        numerator, denominator = (4*len(v)+1 for v in pair)
        denominator_bits += denominator
        excess = max(excess, numerator-denominator)
    # Sharp common envelope of the former fold over component orders.
    shape = denominator_bits+components+excess, denominator_bits
    peak = 8*sum(shape)
    if energy:
        peak = max(peak, 8*sum(4*len(v)+1 for v in fields['enthalpy_j'][at]))
    residual = None
    if residual_cp is not None:
        numerator, denominator = residual_cp.as_integer_ratio()
        cp_shape = max(1, abs(numerator).bit_length()), denominator.bit_length()
        ideal = shape[0]+cp_shape[0], shape[1]+cp_shape[1]
        peak = max(peak, sum(shape)+sum(cp_shape)+2*sum(ideal))
        residual, expression = _capacity_add_shape(ideal, (1024, 1075))
        peak = max(peak, expression, 8*sum(ideal), 8*sum(residual))
    return peak, residual


def _capacity_work_bytes(bits):
    integer = (sys.getsizeof(0)+sys.int_info.sizeof_digit*
               ((bits+sys.int_info.bits_per_digit-1)//sys.int_info.bits_per_digit))
    return 65536+128*bits+256*12+12*(sys.getsizeof(Q(0))+2*integer)


def _capacity_pair_bytes(shape):
    # Four simultaneous string/list/encoded-metadata generations, with the
    # existing conservative four-byte character and scalar-header policy.
    return 4*(256+4*((shape[0]+3)//4+(shape[1]+3)//4+8))


def _retain(obj, size, budget):
    _retain_result(obj, size, budget, 'spatial-owner-retained')


def _carried_start_cells(state, geometry):
    """Exact identity transfer into new geometric labels, without remapping.

    The issued differential partition proves the old accepted chart is one
    same-support child at the next start. The owner additionally requires a
    complete one-to-one field transfer and unchanged material lineage. Nothing
    here splits, averages, advects or reconstructs a physical field.
    """
    previous = _SV.start_rows(state['cells'])
    if geometry.get('physical_geometry_family') != 'differential-plate-component-partition-v1':
        return previous
    mapping = geometry.get('identity_start_cells')
    carried = _SV.carried_rows(previous)
    for item in mapping:
        parent, child = item['parent_cell_id'], item['cell_id']
        old = _SV.lineage_row(previous, parent)
        if old is None:
            continue
        _SV.carry(carried, child, parent, old)
    return carried


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class SpatialExteriorState:
    _snapshot: RegionalMechanicalSnapshot = field(repr=False)
    _budget: object = field(repr=False, compare=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('spatial exterior states are issued by their owner')

    @property
    def state_id(self):
        return self._snapshot.result_id

    @property
    def time_s(self):
        from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import IndexedSpatialSnapshot
        if type(self._snapshot) is IndexedSpatialSnapshot:
            return self._snapshot.time_s
        return self._snapshot.descriptor()['time_s']

    def record(self):
        return dict(state_id=self.state_id, **self._snapshot.descriptor())

    def compact_record(self, *, mesh_reference):
        """Owned explicit compact persistence envelope; no legacy expansion."""
        from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import compact_record
        return compact_record(self, mesh_reference=mesh_reference)

    def indexed_record(self):
        """Owned logical state with a sealed indexed mesh, not JSON wire."""
        from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import indexed_record
        return indexed_record(self)

    def arrays(self):
        return {k: self._snapshot.array(k) for k in self._snapshot.array_names}


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class SpatialOwnerTransport:
    parent: SpatialExteriorState
    source: RegionalCollarSourceFlowStage
    graph: SpatialALEGraph
    result: SpatialTransportResult
    finite_proposal: object = field(repr=False, compare=False)
    measure_audit: bytes = field(repr=False, compare=False)
    _owner: object = field(repr=False, compare=False)
    layer_plan: object = field(default=None, repr=False, compare=False)
    _graph_times: object = field(default=None, repr=False, compare=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('spatial owner transport is issued from actual carried stocks')

    @property
    def result_id(self):
        return _hash(dict(parent=self.parent.state_id, source=self.source.result_id,
                          graph=self.graph.geometry_id, transport=self.result.result_id))


@dataclass(frozen=True)
class SpatialExteriorAdvance:
    state: SpatialExteriorState
    _record: object = field(repr=False)
    _transport: SpatialTransportResult = field(repr=False)
    _heat: object = field(repr=False)

    _result_id: str | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self):
        _EXCHANGE_RECORD.initialise(self)

    @property
    def result_id(self):
        return _EXCHANGE_RECORD.result_id(self, _hash)

    def record(self):
        return _EXCHANGE_RECORD.record(self, _hash)

    def header(self, *, fields=_EXCHANGE_RECORD.HEADER_FIELDS):
        return _EXCHANGE_RECORD.header(self, fields=fields)

    def close(self):
        _EXCHANGE_RECORD.close(self)

    def audit_arrays(self):
        """The actual accepted numerical results, without re-solving or reseeding."""
        return {**{'spatial-transport:'+k: v for k, v in self._transport.arrays().items()},
                **{'joined-heat:'+k: self._heat.array(k) for k in self._heat.array_names}}


# Joined heat discretisations an owner may declare. The label is recorded in the
# owner definition (and so in its identity); the second entry selects the plan.
HEAT_METHODS = {
    'private-uniform-k-composed': ('PRIVATE uniform-k composed physical-face heat; original transported caloric stocks', 'PRIVATE'),
    'hybrid-mimetic': ('hybrid-mimetic backward Euler; actual current capacities', 'refuse'),
    EXTREMUM: ('cell-centred extremum-preserving backward Euler; actual current capacities', EXTREMUM),
}


def _proved_composed(checkpoint, owner, state, collar_state, exchange, audit_arrays):
    # The restored binding already proved the graph, exchange and transport identities for these objects (ruling 4b).
    value = getattr(checkpoint, 'value', None)
    if type(value).__module__ != 'atlas_tectonics._private.integration.heat.restored_binding':
        return False
    from atlas_tectonics._private.integration.heat.restored_binding import RestoredHeatBinding
    return type(value) is RestoredHeatBinding and value.proved_for(owner, state, collar_state, exchange, audit_arrays)


_PLM_RECEIPT_NAMES = (
    'support_id', 'logical_cell_id',
    'outward_volume_bounds_m3', 'inward_volume_bounds_m3',
)
_PLM_FACE_NAMES = ('origin_m', 'tangent_u', 'tangent_v', 'outward_normal', 'coordinate_bounds_m')
_PLM_MOVING_NAMES = ('other_support_id', 'other_logical_cell_id', 'constraint_name')


def _read_receipt(record, certificate, names, face_names, moving_names=()):
    from atlas_tectonics._private.codecs.record_views import RecordRef

    def native_receipt(table):
        try:
            with table.field(certificate) as receipt:
                try:
                    with receipt.field('normal_polynomial'):
                        return {'has_normal_polynomial': True}
                except KeyError:
                    pass
                with receipt.field('kind') as member, member.export() as owned:
                    kind = owned.value
                fields, face_fields = LIVE_SPATIAL.receipt_projection(kind, names, face_names, moving_names)
                out = {'kind': kind}
                for name in fields:
                    with receipt.field(name) as member, member.export() as owned:
                        out[name] = owned.value
                if face_fields:
                    with receipt.field('face') as face_ref:
                        face_out = {}
                        for fn in face_fields:
                            with face_ref.field(fn) as member, member.export() as owned:
                                face_out[fn] = owned.value
                        out['face'] = face_out
                return out
        except KeyError:
            return None

    reference = LIVE_SPATIAL.reference(record)
    if isinstance(reference, RecordRef):
        try:
            with reference.field('physical_measure_receipts') as table:
                return native_receipt(table)
        except KeyError:
            return None
    table = record.get('physical_measure_receipts')
    if table is None:
        return None
    if isinstance(table, RecordRef):
        return native_receipt(table)
    if type(table) is LIVE_SPATIAL.ReceiptSpan:
        return table.receipt_fields(record, certificate, names, face_names=face_names, moving_names=moving_names)
    receipt = table.get(certificate) if hasattr(table, 'get') else None
    if not hasattr(receipt, 'get'):
        return None
    if 'normal_polynomial' in receipt:
        return {'has_normal_polynomial': True}
    kind = receipt.get('kind')
    if kind is None:
        return None
    names, face_names = LIVE_SPATIAL.receipt_projection(kind, names, face_names, moving_names)
    if any(name not in receipt for name in names):
        return None
    out = {'kind': kind, **{name: receipt[name] for name in names}}
    if face_names:
        face = receipt.get('face')
        if not hasattr(face, 'get') or any(fn not in face for fn in face_names):
            return None
        out['face'] = {fn: face[fn] for fn in face_names}
    return out


def _moving_flux_node(receipt, record, component, other, neighbour, layer, cell, omega, donor_sign):
    """Prepare one directed chart. The receipt bounds volume. Both positions are estimates."""
    from atlas_tectonics.integration.geometry import circular_moments as CM
    from atlas_tectonics.integration.geometry import differential_geometry as G
    from atlas_tectonics.integration.geometry import volume as V
    from atlas_tectonics.integration.geometry import volume_overlap as O
    from atlas_tectonics.integration.geometry import wall_measures as W

    name = receipt['constraint_name']
    raw = record['constraints']
    face = raw[name]
    decoded_face = G._decode_constraint_inputs(face, retain_history=False)
    rays = decoded_face[1]
    relative = [tuple(map(CM._dec, O._minus(omega, ray[2]))) for ray in rays]
    inverse = tuple(-q for q in omega)
    cuts = {}                                       # a cut that both sides share is clipped once
    for key, sign in component['constraints']:
        if key == name:
            direction = -donor_sign * sign
        else:
            cuts[(G._decode_constraint_inputs(raw[key], retain_history=False), sign)] = None
    plane = G._support_plane(receipt['support_id'], name, face, decoded=decoded_face)
    for key, sign in neighbour['constraints']:
        item = other['constraints'][key]
        if item is face:
            continue
        decoded = G._decode_constraint_inputs(item, retain_history=False)
        entry = (decoded, sign)
        if entry in cuts:
            continue
        match = G._support_plane(receipt['other_support_id'], key, item, decoded=decoded)
        if match is not None and match[0] == plane[0]:
            continue
        cuts[entry] = None
    planes = O._box_planes(cell)
    radius = layer.top_radius_m
    outer, inner = radius ** 2, layer.bottom_radius_m ** 2
    half_square = ((radius, Q(0)), (radius, radius), (-radius, radius), (-radius, Q(0)))

    def node(time, weight, arena):
        a, b = (tuple(CM._dec((lo + hi) / 2) for lo, hi in G._eval_decoded_ray(ray, time, time, 10, arena))
                for ray in rays)
        normal = V._cross(a, b)
        length = V._dot(a, a).sqrt()
        jac = V._dot(normal, normal).sqrt()
        if not length or not jac:
            return
        e1 = tuple(x / length for x in a)
        e2 = V._cross(tuple(x / jac for x in normal), e1)
        b1 = V._dot(b, e1)
        u, v = tuple(map(Q, e1)), tuple(map(Q, e2))
        poly = W._clip2(half_square, (Q(jac / length), -Q(b1), Q(0)), arena)
        for cut, sign in cuts:
            box, offset = G._eval_decoded_constraint(cut, time, time, 10, arena)
            m = tuple((lo + hi) / 2 for lo, hi in box)
            poly = W._clip2(poly, (sign * O._dot(m, u), sign * O._dot(m, v), -sign * offset), arena)
            if not poly:
                return
        for voxel in planes:
            m = voxel[:3]
            poly = W._clip2(poly, (-O._dot(m, u), -O._dot(m, v), voxel[3]), arena)
            if not poly:
                return
        arena._retain(65536 + 16 * _width((poly, outer, inner, time, u, v)) + 2048 * len(poly),
                      category='plm-decimal-moments')
        area, mx, my, mxx, mxy, myy = CM.disk_annular_moments_scalar(poly, outer, inner)
        if area <= 0:
            return
        ca = V._dot(V._cross(relative[0], a), normal)
        cb = V._dot(V._cross(relative[1], b), normal)
        cu = direction * ca / (length * jac)
        cv = direction * (length * cb - ca * b1) / (jac * jac)
        mu = weight * (cu * mxx + cv * mxy)
        mv = weight * (cu * mxy + cv * myy)
        crossing = tuple(mu * x + mv * y for x, y in zip(e1, e2, strict=True))
        start, _ = W._rotated_normal(tuple(map(Q, crossing)), inverse, time, time, level=10, arena=arena)
        return weight * (cu * mx + cv * my), crossing, tuple(map(CM._dec, start))

    return node


def _plm_geometry_provider(geometry, needed_transfers, *, differential_partition, volume_tolerance, budget,
                           gl3=False, moving_interfaces=False):
    """Each moving face's flux centre. Its estimated volume may differ from the recorded one by ``volume_tolerance``
    (relative) beyond the record's own bounds; otherwise the face falls back to first order."""
    from decimal import Decimal, localcontext
    from itertools import product
    from atlas_shared.execution.budgets import _ResizableLease
    from atlas_tectonics.integration.geometry import circular_moments as CM
    from atlas_tectonics.integration.geometry import differential_geometry as G
    from atlas_tectonics.integration.geometry import volume_bounds as B
    from atlas_tectonics.integration.geometry import volume_overlap as O
    from atlas_tectonics.integration.geometry import wall_measures as W

    # The caller's decimal precision must not reach the sample times or the tolerance.
    with localcontext() as ctx:
        ctx.prec = 80
        tolerance = CM._dec(volume_tolerance)
        first_share = (1 - (Decimal(3) / 5).sqrt()) / 2
        last_share = 1 - first_share
    supports = None if differential_partition is None else differential_partition.supports
    compact_view = getattr(supports, 'view', None) if supports is not None else None
    has_support_index = compact_view is not None and hasattr(compact_view, 'support_index')
    plain_support_map = None
    support_motion = {}
    motion_bytes = 0
    with ExitStack() as stream_stack:
        motion_lease = stream_stack.enter_context(_ResizableLease(budget, category='plm-support-motion'))
        face_lease = stream_stack.enter_context(_ResizableLease(budget, category='plm-face-scratch'))
        for fi, fid, cert, donor, receiver in needed_transfers:
            if type(cert) is not str:
                yield fi, fid, None, 'no_receipt'
                continue
            receipt = _read_receipt(geometry, cert, _PLM_RECEIPT_NAMES, _PLM_FACE_NAMES,
                                    _PLM_MOVING_NAMES if moving_interfaces else ())
            if receipt is None:
                yield fi, fid, None, 'no_receipt'
                continue
            if receipt.get('has_normal_polynomial'):
                yield fi, fid, None, 'native_contact'
                continue
            kind = receipt.get('kind')
            interface = kind == 'component-moving-radial-interface'
            if interface and (not moving_interfaces or receipt['other_support_id'] is None):
                yield fi, fid, None, 'moving_interface'
                continue
            if not interface and kind != 'component-fixed-voxel-face':
                yield fi, fid, None, 'no_directed_flux_moment'
                continue
            logical_cell_id = receipt['logical_cell_id']
            if logical_cell_id == donor:
                s = 1
                d_bounds = receipt['outward_volume_bounds_m3']
                o_bounds = receipt['inward_volume_bounds_m3']
            elif (receipt['other_logical_cell_id'] == donor if interface else logical_cell_id == receiver):
                s = -1
                d_bounds = receipt['inward_volume_bounds_m3']
                o_bounds = receipt['outward_volume_bounds_m3']
            else:
                yield fi, fid, None, 'cert_mismatch'
                continue
            d_lo, d_hi = W._decode(d_bounds[0]), W._decode(d_bounds[1])
            o_hi = W._decode(o_bounds[1])
            # Single receipt one-way check; _resolve_face_centre does not repeat it.
            if o_hi != 0:
                yield fi, fid, None, 'two_way_velocity'
                continue
            if d_lo <= 0:
                yield fi, fid, None, 'nonpositive_flux'
                continue
            if supports is None:
                yield fi, fid, None, 'no_partition'
                continue
            support_id = receipt['support_id']
            if not has_support_index and plain_support_map is None:
                stream_stack.enter_context(
                    LIVE_SPATIAL.workspace(budget, 65536 + 256 * len(supports))
                )
                plain_support_map = {sup.support_id: idx for idx, sup in enumerate(supports)}
            lookup = compact_view.support_index if has_support_index else plain_support_map.get
            support_idx = lookup(support_id)
            if support_idx is None:
                yield fi, fid, None, 'missing_support'
                continue
            support = supports[support_idx]
            if not interface:
                record_sup, component, layer, _cell = G._support_component(support, logical_cell_id, budget)
            else:
                kept = G._support_kept(support)
                record_sup, component, layer, _cell = G._unpack_support_component(kept, logical_cell_id, budget)
                other_id = receipt['other_support_id']
                if other_id != support_id:
                    other_idx = lookup(other_id)
                    if other_idx is None:
                        kept = record_sup = component = layer = _cell = support = None
                        yield fi, fid, None, 'missing_support'
                        continue
                    kept = G._support_kept(supports[other_idx])
                other, cells = kept
                neighbour = G._find_component(cells, receipt['other_logical_cell_id'])
                cells = None
                if neighbour is None:
                    component = other = None
                kept = None
            if component is None:
                record_sup = layer = _cell = support = other = neighbour = None
                yield fi, fid, None, 'missing_support'
                continue
            if support_id in support_motion:
                omega_d, dt = support_motion[support_id]
            else:
                raw_omega = record_sup['material_angular_velocity_rad_s']
                raw_dt = record_sup['duration_s']
                decode_est = 4096 + 16 * _width((raw_omega, raw_dt))
                motion_lease.resize(motion_bytes + decode_est)
                omega_d = G._load_vec(raw_omega)
                dt = W._decode(raw_dt)
                motion_bytes += 4096 + 8 * _width((omega_d, dt))
                motion_lease.resize(motion_bytes)
                support_motion[support_id] = (omega_d, dt)
            face_raw = receipt['constraint_name'] if interface else receipt['face']
            if interface and record_sup['constraints'][face_raw]['kind'] != 'moving-ray-edge':
                other = neighbour = record_sup = component = layer = _cell = support = None
                yield fi, fid, None, 'moving_interface'
                continue
            face_bytes = 65536 + 16 * _width((face_raw, d_bounds, o_bounds, omega_d, dt))
            face_lease.resize(face_bytes)
            spec = None
            skip_reason = None
            try:
                raw = record_sup['constraints']
                cuts = component['constraints']
                cut_bytes = 2 * sum(_width(raw[name]) for name, _ in cuts)
                if interface:
                    cut_bytes += 2 * sum(_width(other['constraints'][name]) for name, _ in neighbour['constraints'])
                with _workspace(budget, cut_bytes, 'plm-face-constraints'), localcontext() as ctx:
                    ctx.prec = 80
                    if interface:
                        node = _moving_flux_node(receipt, record_sup, component, other, neighbour, layer, _cell, omega_d, s)
                        moving = True
                    else:
                        origin_q = G._load_vec(face_raw['origin_m'])
                        eu_q = G._load_vec(face_raw['tangent_u'])
                        ev_q = G._load_vec(face_raw['tangent_v'])
                        n_q = G._load_vec(face_raw['outward_normal'])
                        bounds_q = tuple((W._decode(b[0]), W._decode(b[1])) for b in face_raw['coordinate_bounds_m'])
                        face_tuple = (origin_q, eu_q, ev_q, n_q, bounds_q)
                        a, b, _c = W._wall_velocities(face_tuple, omega_d)
                        a_t, b_t = s * a, s * b
                        shift = (O._dot(origin_q, eu_q), O._dot(origin_q, ev_q))
                        offset2 = O._dot(origin_q, n_q) ** 2
                        outer_r2 = layer.top_radius_m ** 2 - offset2
                        inner_r2 = layer.bottom_radius_m ** 2 - offset2
                        constraints = [(G._decode_constraint_inputs(raw[name], retain_history=False), sign)
                                       for name, sign in cuts]
                        moving = gl3 and any(c[0] != 'fixed-plane' for c, _ in constraints)
                        a_d, b_d = CM._dec(a_t), CM._dec(b_t)
                        sx, sy = map(CM._dec, shift)
                    rule = ((first_share, 5), (Decimal('.5'), 8), (last_share, 5)) if moving else ((Decimal('.5'), 18),)
                    dt_d = CM._dec(dt)
                    lo, hi = CM._dec(d_lo), CM._dec(d_hi)
                    mid = (lo + hi) / 2
                    allowed = mid * tolerance + (hi - lo) / 2
                    # A cut that enters or leaves the face during the step bends its flow in time: take shorter panels.
                    for panels in (1, 4, 16) if moving else (1,):
                        flux = mu = mv = mt = Decimal(0)
                        if interface:
                            crossing = [flux] * 3
                            start = [flux] * 3
                        for panel, (share, weight) in product(range(panels), rule):
                            share = (panel + share) / panels
                            time = dt * Q(share)
                            with B._Arena(budget) as arena:
                                if interface:
                                    sample = node(time, weight, arena)
                                    if sample is not None:
                                        flux += sample[0]
                                        for axis in range(3):
                                            crossing[axis] += sample[1][axis]
                                            start[axis] += sample[2][axis]
                                    sample = None
                                    continue
                                poly = W._rectangle(bounds_q)
                                for constraint, sign in constraints:
                                    box, offset = G._eval_decoded_constraint(constraint, time, time, 10, arena)
                                    normal = tuple((lo + hi) / 2 for lo, hi in box)
                                    line = tuple(sign * q for q in W._line(face_tuple, normal, offset))
                                    poly = W._clip2(poly, line, arena)
                                    if not poly:
                                        break
                                if not poly:
                                    continue
                                arena._retain(
                                    65536 + 16 * _width((poly, shift, outer_r2, inner_r2, time, a_t, b_t))
                                    + 2048 * len(poly), category='plm-decimal-moments',
                                )
                                centred = tuple((u + shift[0], v + shift[1]) for u, v in poly)
                                m0, mx, my, mxx, mxy, myy = CM.disk_annular_moments_scalar(centred, outer_r2, inner_r2)
                                if m0 <= 0:
                                    continue
                                if not gl3:
                                    # Preserve the stored midpoint method's Decimal operation order.
                                    flux = dt_d * (a_d * mx + b_d * my)
                                    if flux > 0:
                                        if abs(flux - mid) > allowed:
                                            skip_reason = 'midpoint_flux_mismatch'
                                        else:
                                            mu = dt_d * (a_d * (mxx - sx * mx) + b_d * (mxy - sx * my))
                                            mv = dt_d * (a_d * (mxy - sy * mx) + b_d * (myy - sy * my))
                                    break
                                f = weight * (a_d * mx + b_d * my)
                                flux += f
                                mu += weight * (a_d * mxx + b_d * mxy) - sx * f
                                mv += weight * (a_d * mxy + b_d * myy) - sy * f
                                mt += share * f
                        if not interface and not gl3:
                            break
                        if (not interface or flux > 0) and abs(dt_d * flux / (18 * panels) - mid) <= allowed:
                            break
                    else:
                        skip_reason = 'midpoint_flux_mismatch'
                    if flux <= 0:
                        skip_reason = 'midpoint_empty'
                    elif skip_reason is None and interface:
                        x_f = tuple(Q(float(q / flux)) for q in crossing)
                        x_start = tuple(Q(float(q / flux)) for q in start)
                        disp_q = tuple(x - y for x, y in zip(x_f, x_start, strict=True))
                        face_lease.resize(max(face_bytes, 65536 + 32 * _width((x_f, disp_q))))
                        spec = dict(moment_method=GL3_MI, face_centre_m=[_enc(q) for q in x_f],
                                    displacement_m=[_enc(q) for q in disp_q])
                    elif skip_reason is None:
                        u_c_q, v_c_q = Q(float(mu / flux)), Q(float(mv / flux))
                        rotation_time = Q(float(dt_d * mt / flux)) if gl3 else dt
                        x_f = W._point(face_tuple, (u_c_q, v_c_q))
                        with B._Arena(budget) as arena:
                            x_start, _ = W._rotated_normal(
                                x_f, tuple(-q for q in omega_d), rotation_time, rotation_time, level=10, arena=arena,
                            )
                            disp_q = tuple(x - y for x, y in zip(x_f, x_start, strict=True))
                            spec_est = 65536 + 32 * _width((origin_q, eu_q, ev_q, u_c_q, v_c_q, rotation_time, disp_q, bounds_q))
                            face_lease.resize(max(face_bytes, spec_est))
                            corners = tuple(W._point(face_tuple, uv) for uv in W._rectangle(bounds_q))
                            spec = dict(
                                moment_method=GL3 if gl3 else MIDPOINT,
                                face_chart=dict(
                                    origin_m=[_enc(q) for q in origin_q],
                                    tangent_u=[_enc(q) for q in eu_q],
                                    tangent_v=[_enc(q) for q in ev_q],
                                ),
                                midpoint_uv=[_enc(u_c_q), _enc(v_c_q)],
                                face_vertices_m=[[_enc(q) for q in c] for c in corners],
                                displacement_m=[_enc(q) for q in disp_q],
                            )
                    # Drop the last loop aliases as well as the list before releasing the workspace.
                    node = other = neighbour = None
                    arena = centred = poly = constraints = constraint = box = offset = normal = line = None
                raw = cuts = None
                record_sup = component = layer = _cell = support = receipt = None
                if spec is None:
                    face_lease.resize(0)
                    yield fi, fid, None, skip_reason
                else:
                    yield fi, fid, spec, None
                    spec = None
            finally:
                arena = centred = poly = raw = cuts = constraints = constraint = box = offset = normal = line = None
                face_lease.resize(0)


class PreparedSpatialOwner:
    """Implicit first-order backward-Euler upwinding and one joined finite-cell heat solve.

    This route is selected at construction and recorded in the workflow identity.
    It never replaces the ordinary prepared donor-cell or MUSCL method silently.
    All numerical projection allowances are caller supplied in field units.
    """
    def __init__(self, funding, collar, initial_bounds, initial_mesh, *,
                 method, max_projection_errors, budget, measure_policy, finite_stocks=None,
                 heat_method='hybrid-mimetic', s8_birth=None):
        from atlas_tectonics.integration.geometry.differential_geometry import DifferentialInitialBounds
        self._closed, self._guard = False, None
        self._heat_label = HEAT_METHODS[heat_method][0]
        self._finite, self._owns_finite = None, False
        self._initial_geometry = None
        self._measure_policy = policy_record(measure_policy)
        static = type(initial_bounds) is DifferentialInitialBounds
        f, b, mesh = funding.descriptor(), initial_bounds.record(), initial_mesh.record()
        support_id = b['support_id'] if static else b['start_support_id']
        prior = b['trajectory_id'] if static else b['prior_trajectory_id']
        history = b['trajectory']['segments'] if static else b['trajectory']['segments'][:-1]
        if static:
            self._initial_geometry = dict(family='differential-plate-component-partition-v1',
                initial_bounds_id=initial_bounds.bounds_id, partition_id=b['partition_id'],
                current_geometry_id=b['current_geometry_id'])
        self._funding, self._collar, self._budget = funding, collar, budget
        self._configure_fields(f, finite_stocks)
        self._errors = {k: Q(v) for k, v in max_projection_errors.items()}
        self._guard = budget.reserve(65536+3*_width(f)+3*_width(b), category='spatial-owner-plan')
        self._guard.__enter__()
        try:
            exterior = [r for r in b['cells'] if r['kind'] == 'exterior']
            mesh_ids = {r['logical_cell_id'] for r in mesh['cells'] if r['kind'] == 'exterior'}
            allocated = {}
            for remainder in funding.exterior_remainder():
                key = (remainder['patch_id'], remainder['sublayer'])
                rows = sorted((r for r in exterior if tuple(r['source_key']) == key), key=lambda r: r['cell_id'])
                stock = remainder['stocks']; total = _q(stock['volume_m3'])
                # Complete source coverage was established by the actual grid
                # producer. This selects within each enclosure, never fills a
                # geometric gap or changes the original finite source total.
                key_bounds = 'volume_bounds_m3' if static else 'start_volume_bounds_m3'
                from atlas_tectonics.integration.geometry.dual_geometry import initial_allocation
                admitted = initial_allocation({r['cell_id']: tuple(map(_q, r[key_bounds])) for r in rows}, total,
                    relative_limits={r['cell_id']: _q(self._measure_policy['initial_relative_error']) for r in rows},
                    max_total_width=_q(self._measure_policy['max_initial_width_m3']), budget=budget)
                volumes = tuple(admitted['booked'][r['cell_id']] for r in rows)
                for row, volume in zip(rows, volumes):
                    if volume == 0:
                        continue
                    if row['cell_id'] not in mesh_ids:
                        raise TectonicsError('funded physical cell has no thermal representation')
                    fields = dict.fromkeys(self._names, Q(0))
                    fields['component_mass_kg:'+str(self._keys.index(key))] = _q(stock['mass_kg'])*volume/total
                    fields['enthalpy_j'] = _q(stock['enthalpy_j'])*volume/total
                    fields['tracer:source_kappa'] = _q(stock['source_kappa_mass_kg'])*volume/total
                    fields[B_NAME] = volume
                    allocated[row['cell_id']] = dict(cell_id=row['cell_id'], source_key=row['source_key'],
                        volume_m3=_enc(volume), exact={k: _enc(v) for k, v in fields.items()})
                    if static:
                        allocated[row['cell_id']]['geometry_volume_error_m3'] = [
                            _enc(_q(value)-volume) for value in row[key_bounds]]
            layer_history = selection = None
            if s8_birth is not None:
                from atlas_tectonics._private.integration.heat import contact_history
                layer_history = contact_history.birth(*s8_birth, allocated, f['time_s'], mesh['cells'])
                selection = _hash(layer_history) if layer_history is not None else 'unresolved'
            self._definition = self._make_definition(f, b['grid_id'], initial_mesh.geometry_id, method,
                                                     s8=selection)
            self.owner_id = _hash(content_record(self._definition))
            initial = dict(schema='atlas.spatial-exterior-state.v1', owner_id=self.owner_id,
                funding_id=funding.funding_id, time_s=f['time_s'], intervals=0, parent_state_id=None,
                collar_state_id=None, support_id=support_id, trajectory_id=prior,
                trajectory={'segments': history}, grid_id=b['grid_id'],
                thermal_mesh_id=initial_mesh.geometry_id, thermal_mesh=mesh,
                cells=[allocated[k] for k in sorted(allocated)],
                projection_accounts={k: _enc(0) for k in self._names})
            if self._finite is not None:
                initial['finite_stock_state'] = self._finite.initial().record()
            if layer_history is not None:
                initial['s8-layer-v1'] = layer_history
            initial['measure_policy'] = self._measure_policy
            arrays = funding.arrays()
            represented = arrays['component_mass_kg']
            with _component_workspace(represented.shape[1:], represented.shape[0], budget) as (scratch, _scratch_owner):
                native_b = _component_sum(represented, out=np.empty(represented.shape[1:]), scratch=scratch)
                del scratch, _scratch_owner
            np.divide(native_b, collar._native._material.density_kg_m3, out=native_b)
            initial['native_material_quadrature_m3'] = [_enc(Q(float(v))) for v in native_b.flat]
            self._initial = self._issue(initial)
            # The decoded funding/bounds tables above are construction scratch,
            # not retained owner state. Funding, mesh and issued inventories have
            # their own leases; do not keep charging abandoned scratch on every
            # future transport/heat interval.
            retained = budget.reserve(8192+3*_width(self._definition)+_width(self._errors)+_width(self._names),
                                      category='spatial-owner-definition')
            retained.__enter__()
            self._guard.__exit__(None, None, None)
            self._guard = retained
        except BaseException:
            self.close(); raise

    def _configure_fields(self, funding, finite_stocks):
        self._keys = tuple(map(tuple, funding['component_keys']))
        self._registry = None
        if 'component_registry' in funding:
            self._registry = ComponentRegistry.from_record(funding['component_registry'], budget=self._budget)
        self._component_count = len(self._registry.rows) if self._registry is not None else len(self._keys)
        self._names = tuple('component_mass_kg:'+str(i) for i in range(self._component_count))
        self._names += ('enthalpy_j',)+tuple(sorted(k for k in self._funding.arrays() if k.startswith('tracer:')))
        self._names += (B_NAME,)
        self._nonnegative = tuple(k for k in self._names if k != 'enthalpy_j')
        self._finite = finite_stocks

    def _make_definition(self, funding, grid_id, initial_mesh_id, method, *, s8=None):
        definition: dict[str, Any] = dict(schema='atlas.spatial-exterior-owner.v1', funding_id=self._funding.funding_id,
            collar_plan_id=self._collar.plan_id, source=funding['source'], grid_id=grid_id,
            initial_mesh_id=initial_mesh_id, component_keys=funding['component_keys'],
            native_initial_state_id=funding['native_initial_state_id'], epoch_s=funding['time_s'],
            method=method, heat_method=self._heat_label,
            projection_allowances={k: _enc(v) for k, v in self._errors.items()},
            conductivity_w_m_k=self._collar._native._material.conductivity_w_m_k,
            heat_capacity_j_kg_k=self._collar._native._material.heat_capacity_j_kg_k,
            source_fields='initialise once; retain every spatial field thereafter',
            scope='finite funded common-rigid exterior and actual regional grid, not arbitrary global plate evolution')
        if self._registry is not None:
            definition['component_registry'] = self._registry.record()
        if self._finite is not None:
            definition['finite_stocks'] = self._finite.definition()
        if self._initial_geometry is not None:
            definition['initial_geometry'] = self._initial_geometry
            definition['scope'] = 'finite funded differential exterior and complete regional grid; explicit supported motion family'
        if s8 is not None:
            definition['s8-layer-v1'] = s8
        definition['measure_policy'] = self._measure_policy
        return definition

    @classmethod
    def from_migrated_checkpoint(cls, **arguments):
        """Explicit evolved admission, never ordinary root restore or funding."""
        from atlas_tectonics._private.integration.geometry.spatial_transfer import admit_migrated_spatial_owner
        return admit_migrated_spatial_owner(**arguments)

    @classmethod
    def from_saved(cls, funding, collar, definition, initial_record, initial_arrays, *, budget):
        """Rebuild a prepared owner from its bound root, without any flow replay.

        The workflow verifies its immutable root/blob identities. This method
        independently checks the live source/material plan, the saved initial
        source allocation and the actual field arrays. It does not recalculate
        an accepted trajectory, material flux, heat solve or native source.
        """
        self = object.__new__(cls)
        self._closed, self._guard, self._initial = False, None, None
        self._finite, self._owns_finite = None, False
        self._initial_geometry = None
        self._measure_policy = policy_record(definition['measure_policy'])
        # The saved definition names its heat discretisation; an unknown one is
        # refused, never mapped to a default.
        self._heat_label = definition.get('heat_method')
        self._funding, self._collar, self._budget = funding, collar, budget
        try:
            with budget.reserve(65536+3*_width(definition)+2*_width(initial_record),
                                category='spatial-owner-restore'):
                f = funding.descriptor()
                if 'finite_stocks' in definition:
                    fd = definition['finite_stocks']
                    self._finite = PreparedFiniteStocks(fd['registry_id'], fd['initial_stocks'],
                        field_names=fd['field_names'], nonnegative_fields=fd['nonnegative_fields'], budget=budget)
                    self._owns_finite = True
                self._configure_fields(f, self._finite)
                errors = definition.get('projection_allowances', {})
                self._errors = {k: _q(v) for k, v in errors.items()}
                if 'initial_geometry' in definition:
                    initial = definition['initial_geometry']
                    self._initial_geometry = json.loads(_json(initial))
                self._definition = self._make_definition(f, definition['grid_id'],
                                                         definition['initial_mesh_id'], definition['method'],
                                                         s8=definition.get('s8-layer-v1'))
                self.owner_id = _hash(content_record(self._definition))
                guard = budget.reserve(8192+3*_width(self._definition)+_width(self._errors)+_width(self._names),
                                       category='spatial-owner-definition')
                guard.__enter__()
                self._guard = guard
                self._initial = self.restore(initial_record, initial_arrays)
            return self
        except BaseException:
            self.close(); raise

    def _verify(self):
        pass

    def descriptor(self):
        return dict(owner_id=self.owner_id, **json.loads(_json(self._definition)))

    @property
    def initial_state(self):
        return self._initial

    def _issue(self, record, *, _projected_fields=None):
        from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import is_compact, issue
        if is_compact(record.get('thermal_mesh')):
            return issue(self, record, _projected_fields=_projected_fields)
        # Geometry is encoded once as provenance, not multiplied into field
        # workspaces. Exact field stocks and binary reporting arrays are bound.
        with self._budget.reserve(65536+3*_width(record)+32*len(record['cells'])*(len(self._names)+1),
                                  category='spatial-state-encoding'):
            fields = {k: np.asarray([_project(_q(r['exact'][k])) for r in record['cells']]) for k in self._names}
            fields['volume_m3'] = np.asarray([_project(_q(r['volume_m3'])) for r in record['cells']])
            snapshot = RegionalMechanicalSnapshot(record, fields)
            result = object.__new__(SpatialExteriorState)
            object.__setattr__(result, '_snapshot', snapshot); object.__setattr__(result, '_budget', self._budget)
            _retain(result, 8192+snapshot.nbytes, self._budget)
        return result

    def _bound(self, state):
        from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import logical_record
        r = logical_record(state)
        return r

    def close_graph(self, state, source, bounds):
        """Close actual interval geometry using carried volumes, not a reseed."""
        # The closure only passes the receipts through, so they stay the bytes they are.
        with (LIVE_SPATIAL.shared_read(bounds),
              LIVE_SPATIAL.record_access(bounds, scope=getattr(self, '_record_scope', None)) as b):
            r = self._bound(state)
            carried = _carried_start_cells(r, b)
            starts = {key: _q(row['volume_m3']) for key, row in carried.items()}
            for row in b['cells']:
                if row['kind'] == 'collar':
                    lo, hi = map(_q, row['start_volume_bounds_m3'])
                    starts[row['cell_id']] = lo
            family = b.get('physical_geometry_family')
            if family == 'differential-plate-component-partition-v1':
                if self._finite is None:
                    raise TectonicsError('differential supply/export closure requires its actual finite stock owner')
                from atlas_tectonics.integration.geometry.differential_geometry import close_differential_ale
                retained = cast(PreparedFiniteStocks, self._finite).restore(r['finite_stock_state'])
                errors = {key: tuple(map(_q, row['geometry_volume_error_m3']))
                          for key, row in carried.items()}
                errors.update({row['cell_id']: (Q(0), Q(0)) for row in b['cells'] if row['kind'] == 'collar'})
                booked = {}
                for row in b['cells']:
                    key = row['cell_id']
                    if row['kind'] == 'algebraic-port':
                        continue
                    starts.setdefault(key, Q(0))
                    booked[key] = (_q(r['native_material_quadrature_m3'][row['index']])
                        if row['kind'] == 'collar' else
                        _q(carried[key]['exact'][B_NAME]) if key in carried else Q(0))
                return close_differential_ale(bounds, starts, retained, budget=self._budget,
                    geometry_volume_errors=errors, material_quadrature_m3=booked)
            return close_spatial_ale(bounds, starts, budget=self._budget)

    def transport(self, state, source, graph, *, finite_exchanges=None, cancel=None,
                  endpoint_checkpoints=None, differential_partition=None, layer_plan=None):
        """One joint solve from actual native donor fields and spatial history."""
        from atlas_tectonics.regional.heat3d import _cancel
        _cancel(cancel)
        if endpoint_checkpoints is not None:
            from atlas_shared.execution.budgets import _ResizableLease
            from atlas_tectonics._private.integration import live_transport_result as LIVE_TRANSPORT
            from atlas_tectonics.integration import endpoint_checkpoints as EC
            from atlas_tectonics.integration.coupling import spatial_reservoir as SR
            from atlas_tectonics.integration.coupling import spatial_transport as ST

            exchanges_digest = (None if finite_exchanges is None
                                else _hash(finite_exchanges))
            transport_request = dict(
                parent_state_id=state.state_id,
                source_id=source.result_id,
                graph_id=graph.geometry_id,
                owner_id=self.owner_id,
                finite_exchanges_sha256=exchanges_digest,
            )

            if layer_plan is not None:
                transport_request['layer_plan_sha256'] = _hash(layer_plan.binding_record())

            def _span(raw, limit, label):
                if (type(raw) is not list or len(raw) != 2
                        or any(type(v) is not int for v in raw)
                        or not 0 <= raw[0] <= raw[1] <= limit):
                    raise EC.CheckpointRefused(f'saved transport {label} is invalid')
                return (raw[0], raw[1])

            def _restore_transport(meta, data):
                if (type(meta) is not dict or type(meta.get('result_id')) is not str
                        or type(meta.get('has_finite_proposal')) is not bool):
                    raise EC.CheckpointRefused('saved transport index metadata is invalid')
                if meta['has_finite_proposal'] != (self._finite is not None):
                    raise EC.CheckpointRefused('saved transport owner capabilities disagree with index')
                raw_gt = meta.get('graph_times')
                if raw_gt is not None and (type(raw_gt) is not list or len(raw_gt) != 2):
                    raise EC.CheckpointRefused('saved transport graph_times is invalid')
                parts, raw_fields = EC.unpack_blob_parts(meta.get('manifest'), data)
                meta_view = parts.pop('metadata', None)
                proposal_view = parts.pop('finite_proposal', None)
                audit_view = parts.pop('measure_audit')
                del parts
                if meta_view is None:
                    raise EC.CheckpointRefused('saved transport blob lacks metadata payload')

                expected_prop_id = meta.get('proposal_id')
                gcid = meta.get('proposal_graph_content_id')
                gspan = meta.get('proposal_graph_span')
                pspan = meta.get('proposal_parent_span')
                dspans = meta.get('proposal_delta_spans')
                gspan_t = pspan_t = dspans_t = None
                if meta['has_finite_proposal']:
                    if proposal_view is None or type(expected_prop_id) is not str:
                        raise EC.CheckpointRefused('saved transport blob lacks finite_proposal payload')
                    if gcid is not None and type(gcid) is not str:
                        raise EC.CheckpointRefused('saved transport proposal_graph_content_id is invalid')
                    if gspan is not None:
                        gspan_t = _span(gspan, len(proposal_view), 'proposal_graph_span')
                    if pspan is not None:
                        pspan_t = _span(pspan, len(proposal_view), 'proposal_parent_span')
                    if dspans is not None:
                        if type(dspans) is not dict:
                            raise EC.CheckpointRefused('saved transport proposal_delta_spans is invalid')
                        span_limit = (gspan_t[1] - gspan_t[0]) if gspan_t is not None else len(proposal_view)
                        dspans_t = {}
                        for k, v in dspans.items():
                            if type(k) is not str:
                                raise EC.CheckpointRefused('saved transport proposal_delta_spans key is invalid')
                            dspans_t[k] = _span(v, span_limit, 'proposal_delta_spans')

                scope = LIVE_SPATIAL.active_scope(self._budget)
                with EC.decoded_blob_json(
                    meta_view, self._budget, category='transport-checkpoint-metadata',
                    invalid_message='saved transport metadata is invalid',
                ) as metadata:
                    del meta_view
                    if type(metadata) is not dict:
                        raise EC.CheckpointRefused('saved transport metadata must be an object')
                    if scope is None:
                        snapshot = EC.restore_mechanical_snapshot(
                            metadata, raw_fields, self._budget, category='transport-checkpoint-arrays',
                            invalid_message='saved transport field payload is invalid')
                        del raw_fields
                        if snapshot.result_id != meta['result_id']:
                            raise EC.CheckpointRefused('saved transport result_id disagrees with its payload')
                        transport_result = object.__new__(SpatialTransportResult)
                        object.__setattr__(transport_result, '_snapshot', snapshot)
                        object.__setattr__(transport_result, '_budget', self._budget)
                        LIVE_TRANSPORT.retain(transport_result, 8192 + snapshot.nbytes, self._budget, ST._retain)
                    else:
                        field_bytes = sum(len(raw) for _, raw in raw_fields.values())
                        with self._budget.reserve(65536 + field_bytes, category='transport-checkpoint-arrays'):
                            try:
                                arrays = {k: np.frombuffer(raw, dtype=np.float64).reshape(shape)
                                          for k, (shape, raw) in raw_fields.items()}
                            except (ValueError, TypeError) as error:
                                raise EC.CheckpointRefused('saved transport field payload is invalid') from error
                            del raw_fields
                            snapshot = LIVE_TRANSPORT.make_snapshot(
                                metadata, arrays, self._budget, RegionalMechanicalSnapshot,
                                check=lambda: _cancel(cancel))
                            del arrays
                        if snapshot.result_id != meta['result_id']:
                            raise EC.CheckpointRefused('saved transport result_id disagrees with its payload')
                        transport_result = object.__new__(SpatialTransportResult)
                        object.__setattr__(transport_result, '_snapshot', snapshot)
                        object.__setattr__(transport_result, '_budget', self._budget)

                finite_proposal = None
                if meta['has_finite_proposal']:
                    if scope is None:
                        retained = ExitStack()
                        fin = None
                        try:
                            held = retained.enter_context(
                                _ResizableLease(self._budget, category='finite-spatial-stock-record'))
                            has_spans = (gspan_t is not None and pspan_t is not None and dspans_t is not None
                                         and type(getattr(graph, '_json', None)) is bytes)
                            chunks = (SR._restore_proposal_chunks(proposal_view, gspan_t, pspan_t, dspans_t, graph)
                                      if has_spans else None)
                            if chunks is not None:
                                if hashlib.sha256(proposal_view).hexdigest() != expected_prop_id:
                                    raise EC.CheckpointRefused('saved finite proposal_id disagrees with its payload')
                                held.resize(8192 + chunks.own_bytes)
                                del proposal_view
                                finite_proposal = object.__new__(FiniteStockProposal)
                                object.__setattr__(finite_proposal, '_raw', None)
                                object.__setattr__(finite_proposal, '_chunks', chunks)
                                object.__setattr__(finite_proposal, '_proposal_id', expected_prop_id)
                            else:
                                held.resize(8192 + len(proposal_view))
                                proposal_bytes = bytes(proposal_view)
                                del proposal_view
                                finite_proposal = object.__new__(FiniteStockProposal)
                                object.__setattr__(finite_proposal, '_raw', proposal_bytes)
                                object.__setattr__(finite_proposal, '_chunks', None)
                                del proposal_bytes
                            object.__setattr__(finite_proposal, '_owner', self._finite)
                            if gcid is not None:
                                object.__setattr__(finite_proposal, '_graph_content_id', gcid)
                            if has_spans:
                                object.__setattr__(finite_proposal, '_graph_span', gspan_t)
                                object.__setattr__(finite_proposal, '_parent_span', pspan_t)
                                object.__setattr__(finite_proposal, '_delta_spans', dspans_t)
                                object.__setattr__(finite_proposal, '_graph_origin', weakref.ref(graph))
                            fin = weakref.finalize(finite_proposal, retained.close)
                            if chunks is None and finite_proposal.proposal_id != expected_prop_id:
                                raise EC.CheckpointRefused('saved finite proposal_id disagrees with its payload')
                        except BaseException:
                            if fin is not None:
                                fin.detach()
                            retained.close()
                            raise
                    else:
                        with EC.decoded_blob_json(
                            proposal_view, self._budget, category='transport-checkpoint-proposal',
                            invalid_message='saved finite proposal payload is invalid',
                        ) as proposal_record:
                            del proposal_view
                            if type(proposal_record) is not dict:
                                raise EC.CheckpointRefused('saved finite proposal payload must be an object')
                            finite_proposal = SR._issue(FiniteStockProposal, proposal_record, self._finite)
                        if finite_proposal.proposal_id != expected_prop_id:
                            raise EC.CheckpointRefused('saved finite proposal_id disagrees with its payload')

                graph_times = (tuple(raw_gt) if raw_gt is not None and type(getattr(graph, '_json', None)) is bytes
                               else None)
                step = object.__new__(SpatialOwnerTransport)
                with self._budget.reserve(65536 + len(audit_view), category='transport-checkpoint-audit'):
                    measure_audit = bytes(audit_view)
                    del audit_view
                    _retain(step, 4096 + len(measure_audit), self._budget)
                for k, v in dict(parent=state, source=source, graph=graph, result=transport_result,
                                 finite_proposal=finite_proposal, measure_audit=measure_audit, _owner=self, layer_plan=layer_plan,
                                 _graph_times=graph_times).items():
                    object.__setattr__(step, k, v)
                return step

            save_contract = (
                TRANSPORT_GL3_TEMP_SAVE_CONTRACT
                if (self._definition['method'] in GL3_METHODS
                    and self._component_count > 0
                    and 'enthalpy_j' in self._names)
                else TRANSPORT_SAVE_CONTRACT
            )
            if layer_plan is not None:
                save_contract = TRANSPORT_S8_LAYER_SAVE_CONTRACT
            restored = endpoint_checkpoints.blob_before(
                'transport', TRANSPORT_SAVE_SCHEMA, save_contract,
                transport_request, self._budget, _restore_transport)
            if restored is not None:
                return restored
        # A failed step keeps what the finite proposal reserved while its error is held, then gives it back.
        with _workspace(self._budget, 0, 'spatial-transport-inputs') as inputs, LIVE_SPATIAL.record_access(graph, scope=getattr(self, '_record_scope', None)) as g:
            r = self._bound(state)
            previous = _carried_start_cells(r, g)
            donor = {k: source.inventory.array(k) for k in source.inventory.array_names}
            stocks = {k: [] for k in self._names}
            for row in g['cells']:
                if row['kind'] == 'collar':
                    at = row['index']
                    values = {('component_mass_kg:'+str(i)): Q(float(donor['component_mass_kg'][i].flat[at]))
                              for i in range(self._component_count)}
                    values.update({k: Q(float(donor[k].flat[at])) for k in self._names if not k.startswith('component_mass_kg:')})
                else:
                    before = previous.get(row['cell_id'])
                    if before is None:
                        values = dict.fromkeys(self._names, Q(0))
                    else:
                        values = {k: _q(v) for k, v in before['exact'].items()}
                for k in stocks:
                    stocks[k].append(values[k])
            finite_proposal = None
            transport_graph = g
            if self._finite is not None:
                retained = self._finite.restore(r['finite_stock_state'])
                finite_proposal, transport_graph, stocks = self._finite._prepare_joined(retained, g, stocks, finite_exchanges,
                    source_stage_id=source.result_id, transport_parent_id=state.state_id, inputs=inputs,
                    base_graph=graph if isinstance(graph, SpatialALEGraph) and type(graph._json) is bytes else None)
            from atlas_tectonics.integration.coupling.spatial_ale import _stock_physical_key
            stock_rows = () if self._finite is None else r['finite_stock_state']['stocks']
            with LIVE_SPATIAL.workspace(self._budget, 65536 + 8 * _width(stock_rows)) as key_workspace:
                stock_keys = {'finite-stock:' + row['stock_id']: _stock_physical_key(row['lineage'])
                              for row in stock_rows}
                method = self._definition['method']

                def construct(geometry):
                    extra = (
                        dict(
                            method=method,
                            start_mesh=r['thermal_mesh'],
                            start_mesh_id=r['thermal_mesh_id'],
                            transfer_geometry_provider=lambda needed_transfers: _plm_geometry_provider(
                                geometry, needed_transfers,
                                differential_partition=differential_partition,
                                # The run's allowance between two calculations of the same volume.
                                volume_tolerance=_q(self._measure_policy['max_relative_rebase']),
                                budget=self._budget, gl3=method in GL3_METHODS, moving_interfaces=method == PLM_GL3_MI,
                            ),
                            cancel=cancel,
                        ) if method in PLM_METHODS else {}
                    )
                    if method in GL3_METHODS and layer_plan is not None:
                        extra.update(heat_contact_sides=layer_plan.contact_sides, rwall_cells=layer_plan.rwall_cells,
                                     mixed_receiver_donors=layer_plan.mixed_receiver_donors,
                                     origin_start_k=layer_plan.origin_start_k)
                    return PreparedSpatialTransport(
                        geometry, budget=self._budget, stock_keys=stock_keys,
                        physical_surfaces=getattr(graph, '_physical_surfaces', None), **extra,
                    )
                if transport_graph is not None:
                    if finite_proposal is None:
                        known = graph.geometry_id if type(graph._json) is bytes else None
                    else:
                        known = getattr(finite_proposal, '_graph_content_id', None)
                    with LIVE_SPATIAL.issued_identity(transport_graph, known):
                        prepared = construct(transport_graph)
                else:
                    # Compact proposal fields stay borrowed from their owning record.
                    transport_graph, stocks, prepared = cast(tuple, finite_proposal._transport_operator(construct))
                with prepared as operator:
                    result = operator.advance(stocks, state_id=state.state_id, source_stage_id=source.result_id,
                        max_projection_errors=self._errors, nonnegative_fields=self._nonnegative, cancel=cancel,
                        **({} if layer_plan is None else dict(layer_anomaly=layer_plan)))
                del stock_keys, construct, prepared, stocks
            del key_workspace
            prior = {}
            inventory = {} if self._finite is None else {
                'finite-stock:'+v['stock_id']: v for v in r['finite_stock_state']['stocks']}
            for row in transport_graph['cells']:
                key = row['cell_id']
                prior[key] = (_q(inventory[key]['volume_m3']) if key in inventory else
                    _q(previous[key]['volume_m3']) if key in previous else
                    _q(row['start_volume_m3']) if row['kind'] == 'collar' else Q(0))
            measure_audit = _json(transport_audit(transport_graph, result.record(), prior, self._measure_policy,
                                                  budget=self._budget))
            del transport_graph
            step = object.__new__(SpatialOwnerTransport)
            for k, v in dict(parent=state, source=source, graph=graph, result=result,
                             finite_proposal=finite_proposal, measure_audit=measure_audit, _owner=self, layer_plan=layer_plan,
                             # For the heat binding, which reads these two and the cells of a graph kept as bytes:
                             # with them it need not decode the graph again.
                             _graph_times=(g['start_time_s'], g['end_time_s'])
                             if type(graph._json) is bytes and 'start_time_s' in g and 'end_time_s' in g
                             else None).items():
                object.__setattr__(step, k, v)
            _retain(step, 4096 + len(measure_audit), self._budget)
            if endpoint_checkpoints is not None:
                from atlas_tectonics.integration import endpoint_checkpoints as EC
                snap = step.result._snapshot
                compact_snap = type(snap) is not RegionalMechanicalSnapshot
                snap_bytes = snap.nbytes
                proposal = step.finite_proposal
                prop_chunks = None if proposal is None else getattr(proposal, '_chunks', None)
                compact_prop = proposal is not None and LIVE_SPATIAL.LIVE_COMPOSITE.is_compact(proposal._raw)
                prop_bytes = (0 if proposal is None else
                              prop_chunks.total_bytes if prop_chunks is not None else
                              len(proposal._raw) if not compact_prop else
                              proposal._raw.identity().canonical_bytes)
                data_bytes = snap_bytes + prop_bytes + len(step.measure_audit)
                copy_bytes = (snap_bytes if compact_snap else 0) + (prop_bytes if compact_prop else 0)
                pack_bytes = 65536 + data_bytes + copy_bytes
                with endpoint_checkpoints.blob_pack_room('transport', data_bytes, pack_bytes, self._budget) as pack_lease:
                    if pack_lease is not None:
                        if not compact_snap:
                            meta_bytes, field_triples = snap._metadata, snap._fields
                        else:
                            meta_buf = bytearray()
                            with snap._record.root() as root:
                                root._feed_json(meta_buf.extend, raw=True)
                            meta_bytes = bytes(meta_buf)
                            del meta_buf
                            field_triples = tuple(
                                (name, shape, bytes(raw)) for name, shape, raw in snap._fields_owner.value)
                        parts = {'metadata': meta_bytes}
                        del meta_bytes
                        proposal_id = proposal_gcid = proposal_gspan = proposal_pspan = proposal_dspans = None
                        if proposal is not None:
                            proposal_id = proposal.proposal_id
                            if not compact_prop:
                                parts['finite_proposal'] = (prop_chunks.parts() if prop_chunks is not None
                                                            else proposal._raw)
                                proposal_gcid = getattr(proposal, '_graph_content_id', None)
                                gspan = getattr(proposal, '_graph_span', None)
                                pspan = getattr(proposal, '_parent_span', None)
                                dspans = getattr(proposal, '_delta_spans', None)
                                if gspan is not None and pspan is not None and dspans is not None:
                                    proposal_gspan = list(gspan)
                                    proposal_pspan = list(pspan)
                                    proposal_dspans = {k: list(v) for k, v in dspans.items()}
                            else:
                                prop_buf = bytearray()
                                with proposal._raw.root() as root:
                                    root._feed_json(prop_buf.extend, raw=True)
                                parts['finite_proposal'] = bytes(prop_buf)
                                del prop_buf
                        parts['measure_audit'] = step.measure_audit
                        manifest, data = EC.pack_blob_parts(parts, field_triples)
                        del parts, field_triples
                        pack_lease.resize(65536 + len(data))
                        save_meta = dict(
                            result_id=step.result.result_id,
                            has_finite_proposal=proposal is not None,
                            proposal_id=proposal_id,
                            proposal_graph_content_id=proposal_gcid,
                            proposal_graph_span=proposal_gspan,
                            proposal_parent_span=proposal_pspan,
                            proposal_delta_spans=proposal_dspans,
                            graph_times=None if step._graph_times is None else list(step._graph_times),
                            manifest=manifest,
                        )
                        endpoint_checkpoints.blob_after('transport', save_meta, data, self._budget)
                        del manifest, data, save_meta
            return step

    def heat(self, step, mesh, *, boundary=None, cancel=None, execution=None,
             absolute_residual_target=None, checkpoint_store=None):
        """One heat solve from current spatial material, with no extra source."""
        if self._heat_label == 'PRIVATE uniform-k composed physical-face heat; original transported caloric stocks':
            from atlas_tectonics._private.integration.heat import joined_consumer as J
            return J.forward(self, step, mesh, boundary=boundary,
                absolute_residual_target=absolute_residual_target, execution=execution,
                store=checkpoint_store, cancel=cancel)
        with ExitStack() as _live_inputs, LIVE_SPATIAL.cells_access(step.graph, scope=getattr(self, '_record_scope', None)) as g:
            t = _live_inputs.enter_context(LIVE_SPATIAL.transport_access(step.result, scope=getattr(self, '_record_scope', None)))
            m = LIVE_SPATIAL.mesh_input(mesh)
            with LIVE_SPATIAL.workspace(self._budget, 65536+1024*(
                    12*len(cast('Sized', m['cells']))+4*len(g['cells'])+len(cast('Sized', t['cell_ids']))+self._component_count+64)) as _capacity_tables:
                columns = {key: i for i, key in enumerate(t['cell_ids'])}
                positive = {row['cell_id'] for row in g['cells'] if _q(row['end_volume_m3']) > 0}
                if {row['logical_cell_id'] for row in m['cells']} != positive:
                    raise TectonicsError('physical endpoint cells and thermal mesh differ; no material may be omitted')
                cp = self._collar._native._material.heat_capacity_j_kg_k
                E, C = [], []
                for row in m['cells']:
                    at = columns[row['logical_cell_id']]
                    bits, _ = _capacity_shape(t['exact_stocks'], self._component_count, at, energy=True)
                    with LIVE_SPATIAL.workspace(self._budget, _capacity_work_bytes(bits)) as _capacity_cell:
                        energy = _project(_q(t['exact_stocks']['enthalpy_j'][at]))
                        mass = sum((_q(t['exact_stocks']['component_mass_kg:'+str(i)][at])
                                    for i in range(self._component_count)), Q(0))
                        capacity = float(_project(mass)*cp)
                        del mass
                    del _capacity_cell
                    E.append(energy); C.append(capacity)
                geometry = LIVE_SPATIAL.thermal_geometry(mesh, m, self._budget, MimeticGeometry)
                selection = next(option for label, option in HEAT_METHODS.values() if label == self._heat_label)
                with PreparedMimeticHeat3D(geometry, self._definition['conductivity_w_m_k'], budget=self._budget,
                                           positivity_method=selection) as plan:
                    return plan.advance(E, C, step.source.duration_s, state_id=step.result.result_id,
                                        source_w=0., boundary=boundary, cancel=cancel)

    def finish(self, step, mesh, heat, collar_advance, *, cancel=None):
        """Bind both actual endpoints; this still does not publish either one."""
        if self._heat_label == 'PRIVATE uniform-k composed physical-face heat; original transported caloric stocks':
            from atlas_tectonics._private.integration.heat import joined_consumer as J
            return J.finish(self, step, mesh, heat, collar_advance, cancel=cancel)
        scope = _EXCHANGE_RECORD.required_scope(self)
        with ExitStack() as _live_inputs, ExitStack() as graph_stack:
            graph = graph_stack.enter_context(LIVE_SPATIAL.record_access(step.graph, scope=scope))
            if scope is None:
                scope = LIVE_SPATIAL.active_scope(self._budget)
            old = self._bound(step.parent)
            transported = _live_inputs.enter_context(LIVE_SPATIAL.transport_access(step.result, scope=getattr(self, '_record_scope', None)))
            metric, heat_meta = LIVE_SPATIAL.mesh_input(mesh), heat.descriptor()
            heat_plan = heat.plan_descriptor()
            lib = selected.library()
            q_type = Q if lib is None else lib.mpq
            zero = q_type(0)
            thermal = {row['logical_cell_id']: i for i, row in enumerate(metric['cells'])}
            cells, projection = LIVE_SPATIAL.cell_sink(self, cancel), {k: _q(v, q_type) for k, v in old['projection_accounts'].items()}
            physical_count = len(graph['cells'])
            # Per-cell accounts carry each clipped cell's own denominator: fold them as trees (#114).
            check = lambda: LIVE_SPATIAL.check_cancel(cancel)  # noqa: E731
            accounts = transported['exact_projection_accounts']
            for name in self._names:
                # Finite inventory nodes carry their OWN residual accounts; include
                # only physical rows here so the combined workflow counts each once.
                column = accounts[name]
                projection[name] += tree_sum(physical_count, lambda i, c=column: _q(c[i], q_type), zero, check)
            del accounts
            column = None
            deltas = {name: CarrySum(zero, check) for name in self._names}
            if LIVE_SPATIAL.EARLY_RELEASE:
                # Every projection column was read once, above.
                LIVE_SPATIAL.release_columns(transported, 'exact_projection_accounts')
            exact = transported['exact_stocks']
            native = collar_advance.state.fields
            heat_in = heat_out = None
            heat_residuals = heat_meta['exact_cell_storage_residual_j']
            for at, row in enumerate(graph['cells']):
                volume = _q(row['end_volume_m3'], q_type)
                if volume == 0:
                    continue
                if heat_in is None:
                    heat_in = heat.array('input_enthalpy_j')
                    heat_out = heat.array('enthalpy_j')
                fields = {k: _q(exact[k][at], q_type) for k in self._names}
                hi = thermal[row['cell_id']]
                # The binary HMM solve consumes projected transported energy. Its
                # actual local energy equation supplies the signed residual below;
                # no correction is added to the solved temperature or material.
                deltas['enthalpy_j'].add(fields['enthalpy_j']-q_type(float(heat_in[hi]))
                                         - _q(heat_residuals[hi], q_type))
                fields['enthalpy_j'] = q_type(float(heat_out[hi]))
                if row['kind'] == 'collar':
                    ni = row['index']
                    for name in self._names:
                        actual = (native.array('component_mass_kg')[int(name.rsplit(':', 1)[1])].flat[ni]
                                  if name.startswith('component_mass_kg:') else native.array(name).flat[ni])
                        if name != 'enthalpy_j':
                            deltas[name].add(fields[name]-q_type(float(actual)))
                else:
                    cells.append(dict(cell_id=row['cell_id'], source_key=row['source_key'],
                        volume_m3=_enc(volume), exact={k: _enc(v) for k, v in fields.items()}))
                    if graph.get('physical_geometry_family') == 'differential-plate-component-partition-v1':
                        cast(dict, cells[-1])['geometry_volume_error_m3'] = row['geometry_volume_error_m3']
            for name, carry in deltas.items():
                projection[name] += carry.total()
            del deltas
            if LIVE_SPATIAL.EARLY_RELEASE:
                # Stock columns and the thermal lookup end with the cell loop.
                exact = thermal = None
                LIVE_SPATIAL.release_columns(transported, 'exact_stocks')
            end = float(_q(graph['end_time_s'], q_type))
            LIVE_SPATIAL.sort_cells(cells)
            record = dict(schema='atlas.spatial-exterior-state.v1', owner_id=self.owner_id,
                funding_id=self._funding.funding_id, time_s=end, intervals=old['intervals']+1,
                parent_state_id=step.parent.state_id, collar_state_id=collar_advance.state.result_id,
                support_id=graph['end_support_id'], trajectory_id=graph['trajectory_id'],
                trajectory=graph['trajectory'], grid_id=graph['grid_id'], thermal_mesh_id=mesh.geometry_id,
                thermal_mesh=LIVE_SPATIAL.mesh_value(mesh, metric), cells=LIVE_SPATIAL.state_cells(cells),
                projection_accounts={k: _enc(v) for k, v in projection.items()})
            spatial_graph = _EXCHANGE_RECORD.finish_graph(graph, scope=scope, check=lambda: LIVE_SPATIAL.check_cancel(cancel),
                graph_stack=graph_stack, inputs=_live_inputs)
            del graph
            if self._finite is not None:
                record['finite_stock_state'] = self._finite.finish_record(step.finite_proposal, step.result,
                                                                           _result_record=transported)
            record['measure_policy'] = self._measure_policy
            record['native_material_quadrature_m3'] = [_enc(q_type(float(v))) for v in native.array(B_NAME).flat]
            state = self._issue(record)
            del record, cells, old, metric, thermal, native, exact
            exchange = dict(schema='atlas.spatial-exterior-advance.v1', owner_id=self.owner_id,
                parent_state_id=step.parent.state_id, collar_state_id=collar_advance.state.result_id,
                source_flow_stage_id=step.source.result_id, source_audit_id=step.source.source_stage.source_audit.result_id,
                spatial_graph_id=step.graph.geometry_id, spatial_graph=spatial_graph,
                global_transport_id=step.result.result_id, transport=LIVE_SPATIAL.reference(transported),
                joined_heat_id=heat.result_id, joined_heat=heat_meta, joined_heat_plan=heat_plan,
                heat_boundary_account='outward boundary energy remains an actual external heat transfer',
                physical_geometry='true volumes; thermal surrogate errors remain separately declared')
            if step.finite_proposal is not None:
                exchange['finite_proposal'] = _EXCHANGE_RECORD.finish_proposal(step.finite_proposal, self._budget, _live_inputs,
                    spatial_graph=spatial_graph, origin=step.graph)
            exchange['dual_measure_audit'] = json.loads(step.measure_audit)
            if scope is not None:
                result = _EXCHANGE_RECORD.build_advance(SpatialExteriorAdvance, state, exchange,
                    step.result, heat, scope=scope, check=lambda: LIVE_SPATIAL.check_cancel(cancel))
            else:
                with self._budget.reserve(65536+3*_width(exchange), category='spatial-exchange-encoding'):
                    result = SpatialExteriorAdvance(state, _json(exchange), step.result, heat)
                    _retain(result, 8192+len(result._record), self._budget)
            del exchange, spatial_graph, transported
            return result

    def restore(self, record, arrays, *, _validate_only=False):
        """Restore immutable saved fields, never recompute their heat or motion."""
        body = {k: v for k, v in record.items() if k != 'state_id'}
        if self._finite is not None:
            self._finite.restore(body.get('finite_stock_state'))
        if _validate_only:
            return None
        result = self._issue(body)
        return result

    def validate_exchange(self, state, exchange, *, audit_arrays=None,
                          composed_checkpoint=None, collar_state=None, cancel=None):
        """Verify the saved chain's actual bindings without repeating a solve."""
        from atlas_tectonics._private.codecs.compact_contracts import proving
        if not proving():
            return    # only the open calls this; it then neither proves nor asks proved_for
        with _SV.access(exchange) as exchange:
            r = self._bound(state)
            composed = _SV.is_record(exchange) and exchange.get('schema') == 'atlas.private.spatial-composed-advance.r1'
            proved = composed and _proved_composed(composed_checkpoint, self, state, collar_state, exchange, audit_arrays)
            if not proved:
                _SV.exchange_identity(exchange, state.state_id, _hash, audit_arrays)
            transport = {k.removeprefix('spatial-transport:'): v for k, v in cast(dict, audit_arrays).items()
                         if k.startswith('spatial-transport:')}
            with self._budget.reserve(65536+_SV.native_workspace(exchange, _width)+3*sum(v.nbytes for v in cast(dict, audit_arrays).values()),
                                      category='spatial-audit-restore'):
                None if proved else _SV.snapshot(exchange['transport'], transport, RegionalMechanicalSnapshot)
                if composed:
                    from atlas_tectonics._private.integration.heat import joined_consumer as J
                    J.validate_saved_exchange(self, state, exchange, audit_arrays,
                        composed_checkpoint, collar_state=collar_state, cancel=cancel)
                else:
                    heat = {k.removeprefix('joined-heat:'): v for k, v in cast(dict, audit_arrays).items()
                            if k.startswith('joined-heat:')}
                    RegionalMechanicalSnapshot(exchange['joined_heat'], heat)
                if self._finite is not None:
                    finite = exchange.get('finite_proposal')
                    self._finite.validate_saved(r['finite_stock_state'], finite, exchange['transport'])
                audit = exchange['dual_measure_audit']
                graph = (exchange['finite_proposal']['graph'] if self._finite is not None
                         else exchange['spatial_graph'])
                transport_audit(graph, exchange['transport'],
                    {k: _q(v) for k, v in audit['prior_geometry_m3'].items()}, self._measure_policy,
                    budget=self._budget)
                positions = {k: i for i, k in enumerate(exchange['transport']['cell_ids'])}
                transported_b = exchange['transport']['exact_stocks'][B_NAME]
                for cell in exchange['spatial_graph']['cells']:
                    if cell['kind'] == 'collar':
                        _enc(Q(_project(_q(transported_b[positions[cell['cell_id']]]))))

    def close(self):
        if not self._closed:
            self._closed = True
            self._initial = None
            if self._owns_finite and self._finite is not None:
                self._finite.close()
            self._registry = None
            if self._guard is not None:
                self._guard.__exit__(None, None, None); self._guard = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
from atlas_tectonics._private.integration.geometry import spatial_validation_patch as _SV  # compact validation r1
