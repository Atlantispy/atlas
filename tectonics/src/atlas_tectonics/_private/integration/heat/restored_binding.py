"""Private completed-interval heat binding, distinct from every live issuer.

The caller must independently restore the committed parent/head, actual owner,
transport and source audit. This module authenticates the heat CAS against that
context; it cannot discover/open a workflow or resume an unpublished interval.
No OwnerHeatCall, SpatialOwnerTransport or ComposedHeatResult is constructed.
Historical source-inventory IDs remain authenticated provenance, not re-issued
donor inventories. Exact stored ledger checks reuse the frozen CAS9 equations.
JSON views follow resources r4: every stream hash of the committed exchange,
the owner definition or the runtime provenance is funded by its own codec
scope, and restore releases its decoded views before its closing re-validation.
"""
from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
from typing import cast

from atlas_tectonics._private.integration.heat import checkpoint_consumer as C
from atlas_tectonics._private.integration.heat import issuer_resources as R
from atlas_tectonics._private.integration.heat import native_issuer as I
from atlas_tectonics._private.integration.heat import restored_binding_ram_context as B7
from atlas_tectonics.integration.coupling.spatial_owner import PreparedSpatialOwner, SpatialExteriorState
from atlas_tectonics.regional.collar3d import RegionalCollarState
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
from atlas_tectonics.integration.coupling.exterior_mesh import ExteriorMesh
from atlas_tectonics.integration.heat.mimetic_heat import MimeticGeometry

SCHEMA = 'atlas.private.restored-composed-heat-binding.r1'
EXCHANGE_SCHEMA = 'atlas.private.spatial-composed-advance.r1'
REF_SCHEMA = 'atlas.private.joined-heat-reference.r1'


def _snapshot(snapshot, budget, cancel, *, compact_transport=False):
    from atlas_tectonics._private.codecs.heat_ledger_tables import CompactHeatSnapshot
    from atlas_tectonics._private.integration.live_transport_result import CompactTransportSnapshot
    if compact_transport and type(snapshot) is CompactTransportSnapshot:
        return
    if type(snapshot) is CompactHeatSnapshot:
        snapshot.verify_identity(check=lambda: R.check(cancel))
        return


def _transport_metadata(snapshot, exchange, budget, cancel, work):
    """Borrow compact metadata for exactly this validation's work lifetime."""
    from atlas_tectonics._private.integration.live_transport_result import CompactTransportSnapshot
    if type(snapshot) is CompactTransportSnapshot:
        return _SV._Lazy(snapshot._record, work.stack)
    return work.stack.enter_context(R.decoded(snapshot._metadata, budget=budget, cancel=cancel)).value


def _transport_matches(snapshot, transport, exchange, cancel):
    """Compare the complete transport at the original validation position."""
    from atlas_tectonics._private.integration.live_transport_result import CompactTransportSnapshot
    if type(snapshot) is CompactTransportSnapshot:
        presented = exchange.get('transport')
        projected_id = _SV.excluded_identity(
            presented, ('result_id',), lambda value: R.stream_hash(value, cancel))
        return (projected_id == snapshot._record.identity().sha256 and
                presented.get('result_id') == snapshot.result_id)
    return dict(transport, result_id=snapshot.result_id) == exchange.get('transport')


def _context(owner, parent_spatial_state, parent_collar_state, state, collar_state,
             mesh, transport_snapshot, source_audit, exchange, execution, target, budget, cancel, work,
             geometry=None):
    exchange = work.stack.enter_context(_SV.access(exchange))
    B7._verify(execution, cancel)
    from atlas_tectonics._private.codecs.compact_contracts import proving
    if proving():    # proof mode: the eight snapshot identities
        snapshots = (parent_spatial_state._snapshot, state._snapshot, parent_collar_state.fields,
            parent_collar_state.native_state, collar_state.fields, collar_state.native_state,
            transport_snapshot, source_audit)
        for snapshot in snapshots:
            if _indexed_spatial(snapshot, (parent_spatial_state, state)):
                _indexed_snapshot(snapshot, budget, cancel)
            else:
                _snapshot(snapshot, budget, cancel, compact_transport=snapshot is transport_snapshot)
    # r1 views carried a codec share for life. The stream hashes below are of
    # the committed exchange or a part of it; they are funded here for as long
    # as the caller's scope lives.
    work.stack.enter_context(_SV.codec_scope(exchange, budget, cancel, R.codec_for_value))
    work.stack.enter_context(_HC.state_view(parent_spatial_state._snapshot, budget, cancel, R))
    current = work.stack.enter_context(_HC.state_view(state._snapshot, budget, cancel, R)).value
    if mesh.is_compact:
        thermal = _IndexedThermal(mesh, budget)
    else:
        thermal = work.stack.enter_context(R.decoded(mesh._json, budget=budget, cancel=cancel)).value
    transport = _transport_metadata(transport_snapshot, exchange, budget, cancel, work)
    work.stack.enter_context(R.decoded(source_audit._metadata, budget=budget, cancel=cancel))
    plan, ref = exchange['joined_heat_plan'], exchange['joined_heat']
    plan = _HC.native_plan(plan, work.stack)
    if owner._finite is None and 'finite_proposal' in exchange:
        raise ValueError('Committed finite proposal has no actual stock owner')
    duration = ref['duration_s']
    I._validate_target_plan(plan)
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
    _proved: tuple = field(repr=False)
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
        _, parent, parent_collar, _, _, mesh, transport, audit, execution, target, budget = self._context
        restored, compared = self._proved
        if _SV._reference(exchange) is restored:
            from atlas_tectonics._private.codecs.compact_contracts import proving
            if not proving():
                return    # restore()'s own exchange; proved_for is not asked then
            # restore() derived and checked everything below from these very objects (ruling 4b)
            if audit_arrays is not None and audit_arrays is not compared:
                with R.workspace(budget, 65536, cancel=cancel):
                    expected = {**{'spatial-transport:'+k: transport.array(k) for k in transport.array_names},
                                **{'joined-heat:'+k: self.array(k) for k in C._FIELDS}}
                    if not B7._same_arrays(audit_arrays, expected):
                        raise ValueError('Actual restored transport/heat audit arrays differ')
                    del expected
                object.__setattr__(self, '_proved', (restored, audit_arrays))
            return
        with _SV.codec_scope(exchange, budget, cancel, R.codec_for_value):
            if _SV.identity(exchange, lambda value: R.stream_hash(value, cancel)) != self._exchange_identity:
                raise ValueError('Restored committed exchange changed')
        with R.workspace(budget, 65536, cancel=cancel) as work:
            _context(owner, parent, parent_collar, state, collar_state, mesh, transport, audit,
                     exchange, execution, target, budget, cancel, work, geometry=self._geometry)
            _snapshot(self._snapshot, budget, cancel)
            if audit_arrays is not None:
                expected = {**{'spatial-transport:'+k: transport.array(k) for k in transport.array_names},
                            **{'joined-heat:'+k: self.array(k) for k in C._FIELDS}}
                if not B7._same_arrays(audit_arrays, expected):
                    raise ValueError('Actual restored transport/heat audit arrays differ')
                del expected
        B7._verify(execution, cancel)

    def proved_for(self, owner, state, collar_state, exchange, audit_arrays):
        """True only for restore()'s own objects and an arrays dict validate_for compared, in this process."""
        actual_owner, _, _, actual_state, actual_collar = self._context[:5]
        restored, compared = self._proved
        return (owner is actual_owner and state is actual_state and collar_state is actual_collar and
                _SV._reference(exchange) is restored and audit_arrays is not None and audit_arrays is compared)


def restore(store, receipt, *, owner, parent_spatial_state, parent_collar_state, spatial_state,
            collar_state, mesh, transport_snapshot, source_audit, exchange, execution,
            absolute_residual_target, expected_heat_result_id, budget, cancel=None):
    """Authenticate stored I12 heat against separately restored committed state.

    The workflow reader must provide its committed parent/head and expected ID;
    this is not a replacement for native workflow source/transaction recovery.
    No producer is called. Returned ownership includes every decoded heat view.
    """
    with _SV.access(exchange) as exchange:
        return B7._restore(store, receipt, owner, parent_spatial_state, parent_collar_state, spatial_state,
                           collar_state, mesh, transport_snapshot, source_audit, exchange, execution,
                           absolute_residual_target, expected_heat_result_id, budget, cancel,
                           context_for=_context, binding_type=RestoredHeatBinding,
                           collar_value=B7._collar_value, cold=True)


from atlas_tectonics._private.integration.geometry import spatial_validation_patch as _SV  # compact validation r1

from atlas_tectonics._private.integration.heat import heat_cold_patch as _HC
from atlas_tectonics._private.integration.geometry import spatial_indexed_patch as _INDEXED_SPATIAL
from atlas_tectonics._private.integration.heat import indexed_runtime as _INDEXED_HEAT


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
    if _INDEXED_SPATIAL.snapshot_identity(snapshot) != snapshot.result_id:
        raise ValueError('Restored native snapshot identity differs')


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
        if name in self._WHOLE:
            raise TypeError('Indexed endpoint mesh exposes rows, never a whole table: '+name)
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
        if name in self._WHOLE:
            raise TypeError('Indexed endpoint mesh exposes rows, never a whole table: '+name)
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
        return MimeticGeometry.from_compact(_INDEXED_HEAT.stored_mesh(mesh), budget=budget)
    return geometry
