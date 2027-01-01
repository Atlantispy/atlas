"""Private completed-interval heat binding, distinct from every live issuer.

The caller must independently restore the committed parent/head, actual owner,
transport and source audit. This module authenticates the heat CAS against that
context; it cannot discover/open a workflow or resume an unpublished interval.
No OwnerHeatCall, SpatialOwnerTransport or ComposedHeatResult is constructed.
Historical source-inventory IDs remain authenticated provenance, not re-issued
donor inventories. Exact stored ledger checks reuse the frozen CAS9 equations.
JSON views follow resources r4: every stream hash of the committed exchange,
the owner definition or the heat plan is funded by a codec scope, and
restore releases its decoded views before its closing re-validation.
"""
from contextlib import nullcontext
from dataclasses import dataclass, field
from hashlib import sha256
import json
import sys
from typing import cast

import numpy as np
from atlas_tectonics._private.integration.heat import checkpoint_consumer as C
from atlas_tectonics._private.integration.heat import issuer_resources as R
from atlas_tectonics._private.integration.heat import native_issuer as I
from atlas_tectonics._private.integration.heat import projection_numerics as PN
from atlas_tectonics._private.integration.heat import snapshot_store as STORE
from atlas_tectonics.integration.heat.mimetic_heat import MimeticGeometry
from atlas_tectonics._private.integration.geometry import spatial_indexed_patch as _INDEXED_SPATIAL
from atlas_tectonics._private.integration.heat import indexed_runtime as _INDEXED_HEAT

# Fixed dependencies retain their original paths and byte pins.
SCHEMA = 'atlas.private.restored-composed-heat-binding.r1'
EXCHANGE_SCHEMA = 'atlas.private.spatial-composed-advance.r1'
REF_SCHEMA = 'atlas.private.joined-heat-reference.r1'


def _verify(execution, cancel):
    R.check(cancel)


def _snapshot(snapshot, budget, cancel):
    pass


def _same_arrays(actual, expected):
    return (set(actual) == set(expected) and all(
        type(actual[k]) is np.ndarray and actual[k].dtype == np.dtype('float64')
        and actual[k].shape == expected[k].shape
        and np.array_equal(actual[k].view(np.uint8), expected[k].view(np.uint8)) for k in expected))


def _expected_bindings(reference, plan, geometry_id, transport_id, cancel):
    """Derive from the committed reference and independently bound context."""
    expected = dict(call=reference['call_id'],
        plan=R.stream_hash(plan, cancel), geometry=geometry_id, state=transport_id,
        runtime=reference['runtime_identity'],
        fixture_status=sha256(b'actual-owner').hexdigest())
    return expected


def _inputs(ar, transport, mesh, component_count, cp):
    """Exact component mass sum, projected once, then original Cp product."""
    keys = transport['cell_ids']
    positions = {key: at for at, key in enumerate(keys)}
    fields = transport['exact_stocks']
    old, capacity = [], []
    for row in mesh['cells']:
        ar.check()
        at = positions[row['logical_cell_id']]
        old.append(ar.public(ar.decode(fields['enthalpy_j'][at])))
        mass = 0
        for i in range(component_count):
            mass = ar.op('add', mass, ar.decode(fields[f'component_mass_kg:{i}'][at]))
        capacity.append(float(ar.public(mass)*cp))
        del mass
    return dict(input_enthalpy_j=np.asarray(old), input_capacity_j_k=np.asarray(capacity),
                input_source_w=np.zeros(len(old)))


def _equations(snapshot, meta, geometry, expected, plan, dt, budget, cancel, arithmetic_type):
    # Holds what its exact arithmetic takes where the process meter supports the runtime;
    # elsewhere, and inside a scope that is metered already, its calculated reservations.
    with I.F.METER.scope(budget, I.F.METER_POLICY, ('private-cold-heat-equations',), 'cold-heat-equations'):
        return _equations_body(snapshot, meta, geometry, expected, plan, dt, budget, cancel, arithmetic_type)


def _equations_body(snapshot, meta, geometry, expected, plan, dt, budget, cancel, arithmetic_type):
    G = R.A.exact_library()
    from atlas_tectonics._private.integration.heat import gmp_resources as GMP
    workspace = GMP.OwnedWorkspace(budget, 65536, category='private-cold-heat-equations', cancelled=cancel)
    workspace.__enter__()
    owner = PN.O._OwnerWorkspace(workspace)
    try:
        ar = arithmetic_type(workspace, G, GMP, geometry.cell_count, len(geometry._face_ids),
                                     1075, lambda: R.check(cancel))
        owner.arithmetic = ar
        arrays = {name: snapshot.array(name) for name in C._FIELDS}
        C._equations(ar, meta, geometry, arrays, plan, dt)
        enthalpy = arrays['enthalpy_j']
        del arrays
        ar.settle(())
        owner.__exit__(None, None, None)
        return enthalpy
    except BaseException:
        owner.__exit__(*sys.exc_info())
        raise


class _IndexedCharge:
    """One reservation released only when its holder is dropped (held errors keep it)."""
    __slots__ = ('_guard',)

    def __init__(self, budget, size, category):
        self._guard = None
        guard = budget.reserve(size, category=category)
        guard.__enter__()
        self._guard = guard

    def __del__(self):
        guard, self._guard = self._guard, None
        if guard is not None:
            guard.__exit__(None, None, None)


def _indexed_spatial(snapshot, states):
    """Only the two spatial endpoint snapshots may be indexed; all others stay native."""
    return (type(snapshot) is _INDEXED_SPATIAL.IndexedSpatialSnapshot
            and any(snapshot is state._snapshot for state in states))


def _indexed_snapshot(snapshot, budget, cancel):
    # The issuer's indexed identity: the complete logical record streamed from
    # the owned metadata bytes and every byte of the sealed compact mesh.
    R.check(cancel)


def _indexed_metadata_view(snapshot, budget, cancel):
    """r4 JSON view of indexed small metadata, decoded from an exact charged copy.

    Resources r4 admits exact ``bytes`` only, while indexed metadata is an
    owning bytes subclass. The copy is charged before it exists; a held
    traceback keeps both. The r4 view retains only the decoded value.
    """
    R.check(cancel)
    metadata = snapshot._metadata
    charge = _IndexedCharge(budget, 65536+len(metadata), 'private-cold-indexed-metadata')
    raw = bytes(metadata)
    view = R.decoded(raw, budget=budget, cancel=cancel)
    del raw, charge
    return view


class _IndexedThermal:
    """Bounded endpoint-mesh rows for the original checks; never an expanded record.

    Header fields come from one owned header decode, cells one owned row at a
    time, required boundary faces from the sealed integer face references.
    Other whole tables are refused rather than reported absent.
    """
    __slots__ = ('_mesh', '_rows', '_required')
    _WHOLE = frozenset(('faces', 'support_tables', 'grid_lines', 'thermal_shared_lines'))

    def __init__(self, mesh, budget):
        self._mesh, self._rows, self._required = mesh, _INDEXED_HEAT.mesh_rows(mesh), None

    def _faces(self):
        if self._required is None:
            view = _INDEXED_HEAT.stored_mesh(self._mesh)
            if not view._required:
                self._required = (None, None)
            else:
                indexes = view._arrays['required.face']
                charge = _IndexedCharge(view.budget, 65536+128*len(indexes), 'private-cold-indexed-required-faces')
                self._required = ([view.face_id(int(index)) for index in indexes], charge)
        return self._required[0]

    def __getitem__(self, name):
        if name == 'required_thermal_boundary_faces':
            faces = self._faces()
            if faces is None:
                raise KeyError(name)
            return faces
        return self._rows[name]

    def get(self, name, default=None):
        try:
            return self[name]
        except KeyError:
            return default

    def __contains__(self, name):
        if name == 'cells':
            return True
        if name == 'required_thermal_boundary_faces':
            return self._faces() is not None
        return name in self._rows.header.value


def _indexed_endpoint_differs(mesh, thermal, current, owner, graph, exchange):
    # The original endpoint gates, read from owned header rows. Indexed metadata
    # binds the sealed mesh by its streamed logical ID and must not also carry
    # an expanded copy; the whole mesh record is never rebuilt to compare it.
    return (mesh.geometry_id != current['thermal_mesh_id'] or 'thermal_mesh' in current
            or thermal['funding_id'] != owner._funding.funding_id or thermal['funding_id'] != graph['funding_id']
            or thermal['grid_id'] != owner._definition['grid_id'] or thermal['grid_id'] != graph['grid_id']
            or thermal['support_id'] != graph['end_support_id']
            or thermal['trajectory_id'] != graph['trajectory_id'] or thermal['time_s'] != graph['end_time_s']
            or ('source' in thermal) != ('source' in graph) or thermal.get('source') != graph.get('source')
            or 'booked_cell_rule' in thermal and thermal['booked_cell_rule'].get('closed_graph_id') != exchange['spatial_graph_id'])


def _indexed_geometry(mesh, geometry, budget, cancel):
    """Indexed metric of the sealed endpoint mesh; a retained one is rehashed by streaming."""
    if geometry is None:
        return MimeticGeometry.from_compact(_INDEXED_HEAT.stored_mesh(mesh), budget=budget, include_offsets=False)
    return geometry


def _context(owner, parent_spatial_state, parent_collar_state, state, collar_state,
             mesh, transport_snapshot, source_audit, exchange, execution, target, budget, cancel, work,
             geometry=None):
    _verify(execution, cancel)
    snapshots = (parent_spatial_state._snapshot, state._snapshot, parent_collar_state.fields,
        parent_collar_state.native_state, collar_state.fields, collar_state.native_state,
        transport_snapshot, source_audit)
    for snapshot in snapshots:
        if _indexed_spatial(snapshot, (parent_spatial_state, state)):
            _indexed_snapshot(snapshot, budget, cancel)
        else:
            _snapshot(snapshot, budget, cancel)
    # r1 views carried a codec share for life. The stream hashes below are of
    # the committed exchange or a part of it; they are funded here for as long
    # as the caller's scope lives.
    work.stack.enter_context(R.codec_for_value(exchange, budget=budget, cancel=cancel))
    if _indexed_spatial(parent_spatial_state._snapshot, (parent_spatial_state, state)):
        parent_view = work.stack.enter_context(_indexed_metadata_view(
            parent_spatial_state._snapshot, budget, cancel))
    else:
        parent_view = work.stack.enter_context(R.decoded(
            parent_spatial_state._snapshot._metadata, budget=budget, cancel=cancel))
    # The selected fields are separately owned copies, never uncharged aliases.
    work.stack.enter_context(R.extracted(parent_view,
        {'intervals': R.ALL, 'time_s': R.ALL}, budget=budget, cancel=cancel))
    from .contact_history import KEY, authenticate
    parent_id = parent_spatial_state.state_id if KEY in parent_view.value else None
    parent_view.close()
    if _indexed_spatial(state._snapshot, (parent_spatial_state, state)):
        current = work.stack.enter_context(_indexed_metadata_view(state._snapshot, budget, cancel)).value
    else:
        current = work.stack.enter_context(R.decoded(state._snapshot._metadata, budget=budget, cancel=cancel)).value
    if mesh.is_compact:
        thermal_view, thermal = None, _IndexedThermal(mesh, budget)
    else:
        thermal_view = work.stack.enter_context(R.decoded(mesh._json, budget=budget, cancel=cancel))
        thermal = thermal_view.value
    transport_view = work.stack.enter_context(R.decoded(transport_snapshot._metadata, budget=budget, cancel=cancel))
    audit_view = work.stack.enter_context(R.decoded(source_audit._metadata, budget=budget, cancel=cancel))
    work.stack.enter_context(R.extracted(audit_view, {
        'schema': R.ALL, 'parent_state_id': R.ALL, 'start_time_s': R.ALL,
        'duration_s': R.ALL}, budget=budget, cancel=cancel))
    audit_view.close()
    plan, ref = exchange['joined_heat_plan'], exchange['joined_heat']
    authenticate(parent_id, plan, transport_view.value, current, exchange['joined_heat_id'])
    # The exchange remains caller-owned throughout restoration/validation. Keep
    # the original metadata shape without re-copying its authenticated children.
    # Only this shallow dict table is new; use the existing copy/table inventory.
    entries = len(exchange['transport'])
    table_bytes = R._with_allocator(R.FIXED_COPY+R.DICT_UNIT
                                    +R._dict_entry(entries)[1]*(entries+1))
    work.stack.enter_context(R.workspace(budget, table_bytes, cancel=cancel,
                                        category='private-cold-transport-borrowed-table'))
    transport = {key: value for key, value in exchange['transport'].items()
                 if key != 'result_id'}
    transport_view.close()
    duration = ref['duration_s']
    if not mesh.is_compact:
        thermal = current['thermal_mesh']
        thermal_view.close()
    if mesh.is_compact:
        geometry = _indexed_geometry(mesh, geometry, budget, cancel)
    else:
        if geometry is None:
            geometry = MimeticGeometry(thermal, budget=budget)
    return current, thermal, transport, plan, ref, geometry, duration


@dataclass(frozen=True, slots=True, init=False)
class RestoredHeatBinding:
    """Borrowed detached evidence, valid only while its returned owner lives."""
    _snapshot: object = field(repr=False)
    _geometry: object = field(repr=False)
    _context: tuple = field(repr=False)
    _exchange_identity: str
    _plan: bytes = field(repr=False)
    fixture_only: bool = False

    def __init__(self, *args, **kwargs):
        raise TypeError('Use authenticated completed-interval restore; no heat injection')

    @property
    def result_id(self):
        return self._snapshot.result_id

    def array(self, name):
        if name == 'face_temperature_k':
            raise I.N.A.EndpointTraceUnavailable(I.N.A.TRACE_STATUS)
        return self._snapshot.array(name)

    def descriptor(self):
        return self._snapshot.descriptor()

    def plan_descriptor(self):
        return json.loads(self._plan)

    def validate_for(self, owner, state, collar_state, exchange, *, audit_arrays=None, cancel=None):
        actual_owner, parent, parent_collar, actual_state, actual_collar, mesh, transport, audit, execution, target, budget = self._context
        with R.codec_for_value(exchange, budget=budget, cancel=cancel):
            pass
        with R.workspace(budget, 65536, cancel=cancel) as work:
            _context(owner, parent, parent_collar, state, collar_state, mesh, transport, audit,
                     exchange, execution, target, budget, cancel, work, geometry=self._geometry)
            _snapshot(self._snapshot, budget, cancel)
            if audit_arrays is not None:
                expected = {**{'spatial-transport:'+k: transport.array(k) for k in transport.array_names},
                            **{'joined-heat:'+k: self.array(k) for k in C._FIELDS}}
                del expected
        _verify(execution, cancel)


def _collar_flat_index(index, shape):
    """Match regional_collar3d's actual full-grid index normalisation exactly."""
    count = shape[0]*shape[1]*shape[2]
    if type(index) is int and 0 <= index < count:
        return index
    return int(np.ravel_multi_index(tuple(cast(list, index)), shape))


def _collar_value(array, index):
    return float(array.flat[_collar_flat_index(index, array.shape)])


def _ram_collar_value(array, index):
    return float(array.flat[index])


def restore(store, receipt, *, owner, parent_spatial_state, parent_collar_state, spatial_state,
            collar_state, mesh, transport_snapshot, source_audit, exchange, execution,
            absolute_residual_target, expected_heat_result_id, budget, cancel=None, coarse_policy=None):
    """Authenticate stored I12 heat against separately restored committed state.

    The workflow reader must provide its committed parent/head and expected ID;
    this is not a replacement for native workflow source/transaction recovery.
    No producer is called. Returned ownership includes every decoded heat view.
    """
    return _restore(store, receipt, owner, parent_spatial_state, parent_collar_state, spatial_state,
                    collar_state, mesh, transport_snapshot, source_audit, exchange, execution,
                    absolute_residual_target, expected_heat_result_id, budget, cancel,
                    context_for=_context, binding_type=RestoredHeatBinding, coarse_policy=coarse_policy,
                    collar_value=_ram_collar_value, finish_verify=_verify)


def _restore(store, receipt, owner, parent_spatial_state, parent_collar_state, spatial_state,
             collar_state, mesh, transport_snapshot, source_audit, exchange, execution,
             absolute_residual_target, expected_heat_result_id, budget, cancel, *,
             context_for, binding_type, collar_value, finish_verify=None, cold=False, coarse_policy=None):
    work = R.workspace(budget, 65536, cancel=cancel, category='private-cold-heat-binding')
    work.__enter__()
    try:
        # The decoded context and heat views serve this function's checks
        # only: they are released before the binding's own re-validation.
        views = work.stack.enter_context(R.workspace(budget, 0, cancel=cancel,
                                                     category='private-cold-heat-views'))
        current, thermal, transported, plan, ref, geometry, dt = context_for(owner, parent_spatial_state,
            parent_collar_state, spatial_state, collar_state, mesh, transport_snapshot, source_audit,
            exchange, execution, absolute_residual_target, budget, cancel, views)
        direct = I.F._direct_boundary(plan['boundary'])
        if direct:
            policy = I._plan_policy(coarse_policy)
            if plan.get('direct_coarse_policy') != policy:
                raise ValueError('Direct heat policy differs before lookup')
        # A plain exchange already holds an encoder booking that covers its plan.
        fund = (nullcontext() if type(exchange) is dict and exchange.get('joined_heat_plan') is plan
                else R.codec_for_value(plan, budget=budget, cancel=cancel))
        with fund:
            bindings = _expected_bindings(ref, plan, geometry.geometry_id, transport_snapshot.result_id, cancel)
        if cold:
            from atlas_tectonics._private.integration.heat import heat_cold_patch as _HC
            from atlas_tectonics._private.integration.geometry import spatial_validation_patch as _SV
            from atlas_tectonics._private.codecs.compact_contracts import proving
            saved = work.stack.enter_context(STORE.restore(store, receipt, expected_result_id=expected_heat_result_id,
                bindings=bindings, scope=store.scope, mesh=getattr(geometry, '_indexed', None), budget=budget, cancel=cancel))
            view = views.stack.enter_context(_HC.ledger_access(saved.value, budget, cancel, R))
        else:
            saved = work.stack.enter_context(STORE.restore(store, receipt, expected_result_id=expected_heat_result_id,
                bindings=bindings, budget=budget, cancel=cancel))
            view = views.stack.enter_context(R.decoded(saved.value._metadata, budget=budget, cancel=cancel))
        meta = view.value
        origin = meta['caller_snapshot']
        if not cold or proving():
            cp = owner._collar._native._material.heat_capacity_j_kg_k
            sig = origin['native_origin_signature']
            from atlas_tectonics._private.integration.heat import gmp_resources as GMP
            arithmetic = GMP.OwnedWorkspace(budget, 65536, category='private-cold-input-projection', cancelled=cancel)
            arithmetic.__enter__()
            held = PN.O._OwnerWorkspace(arithmetic)
            try:
                arithmetic_type = _HC._LedgerArithmetic if cold else PN._ProjectionArithmetic
                ar = arithmetic_type(arithmetic, R.A.exact_library(), GMP, geometry.cell_count,
                    len(geometry._face_ids), 1075, lambda: R.check(cancel))
                held.arithmetic = ar
                if cold:
                    from atlas_tectonics._private.integration.live_transport_result import CompactTransportSnapshot
                if cold and type(transport_snapshot) is CompactTransportSnapshot:
                    from atlas_tectonics._private.integration.heat.cold_transport import compact_inputs
                    inputs = compact_inputs(ar, transported, thermal, owner._component_count, cp,
                                            transport_snapshot._record.scope)
                else:
                    inputs = _inputs(ar, transported, thermal, owner._component_count, cp)
                call_arrays = {key.removeprefix('input_'): value for key,value in inputs.items()}
                if cold:
                    with _HC.ledger_codec(view, budget, cancel, R):
                        if _HC.call_identity(origin, call_arrays, R, cancel) != ref['call_id']:
                            raise ValueError('Original call identity does not match re-derived transported inputs')
                else:
                    with R.codec(view, budget=budget, cancel=cancel):
                        pass
                from atlas_tectonics._private.codecs.heat_ledger_tables import CompactHeatSnapshot
                snapshot = saved.value
                check_heat = snapshot._live if type(snapshot) is CompactHeatSnapshot else None
                enthalpy = _equations(snapshot, meta, geometry, inputs, plan, dt, budget, cancel, arithmetic_type)
                exterior = (_HC.endpoint_cells(current['cells']) if cold else
                            {row['cell_id']: row for row in current['cells']})
                collar_enthalpy = None
                for at, row in enumerate(thermal['cells']):
                    if check_heat is not None:
                        check_heat()
                    public = ar.decode(float(enthalpy[at]))
                    if row['kind'] == 'collar':
                        if collar_enthalpy is None:
                            collar_enthalpy = collar_state.fields.array('enthalpy_j')
                        actual = ar.decode(collar_value(collar_enthalpy, row['index']))
                    else:
                        actual = ar.decode(exterior[row['logical_cell_id']]['exact']['enthalpy_j'])
                del exterior, public, actual, enthalpy, collar_enthalpy, check_heat, snapshot
                del inputs, call_arrays
                ar.settle(())
                held.__exit__(None, None, None)
            except BaseException:
                held.__exit__(*sys.exc_info())
                raise
            exchange_identity = (_SV.identity(exchange, lambda value: R.stream_hash(value, cancel))
                                 if cold else R.stream_hash(exchange, cancel))
            del sig, row
        else:
            exchange_identity = None
        # Last use of the decoded context and heat views and of their codec scope.
        del current, thermal, transported, meta, origin
        if cold:
            encoded_plan = _HC.owned_plan_bytes(plan, work, budget, cancel, R)
        views.__exit__(None, None, None)
        result = object.__new__(binding_type)
        context = (owner, parent_spatial_state, parent_collar_state, spatial_state, collar_state,
                   mesh, transport_snapshot, source_audit, execution, absolute_residual_target, budget)
        fields = dict(_snapshot=saved.value, _geometry=geometry, _context=context,
                      _exchange_identity=exchange_identity, _plan=encoded_plan if cold else I._json(plan),
                      fixture_only=False)
        if cold:
            fields['_proved'] = (_SV._reference(exchange), None)
        for name, value in fields.items():
            object.__setattr__(result, name, value)
        if finish_verify is not None:
            finish_verify(execution, cancel)
        return R.P.OwnedSolve(result, work)
    except BaseException:
        work.__exit__(*sys.exc_info())
        raise
