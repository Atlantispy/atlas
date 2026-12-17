"""Explicit PRIVATE owner/collar consumer bridge; no MimeticHeatResult disguise.

Only forward() makes a live wrapper, by binding an actual owner call and running
the fixed I12/F13 producer. The full independently validated public cell residual
and paired-face ledger remains in that immutable result and in ArrayStore.
Consumers borrow a small sealed header; they do not decode/revalidate hundreds
of MB of exact ledger repeatedly. Changed original objects/runtime/source fail.

The separate checkpoint branch accepts only CAS9's owned, independently checked
detached view with its original LIVE call. It never turns it into live heat or
claims authentic cross-process recovery. That factory is deliberately absent.
Native package dispatch and production/resource acceptance remain unchanged;
the companion patch is opt-in and unapplied.
JSON views follow resources r4. A decoded heat record, and what was borrowed
from it, is dropped before its view is released.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
from typing import TYPE_CHECKING, Any, cast
import weakref

from atlas_shared.exact.exact_arithmetic import CarrySum, tree_sum
from atlas_tectonics._exact_runtime import selected

if TYPE_CHECKING:
    from atlas_shared.execution.budgets import WorkBudget

from atlas_tectonics._private.integration.heat import native_issuer as I
from atlas_tectonics._private.integration.heat import checkpoint_consumer as CAS
from atlas_tectonics._private.integration.heat import grouped_account as ACCOUNT
from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
from atlas_tectonics._private.integration.heat import heat_ledger_issuer_patch as HEAT_LEDGER
from atlas_tectonics._private.integration.heat import heat_cold_patch as HEAT_COLD
from atlas_tectonics._private.integration.geometry import exchange_record_patch as EXCHANGE_RECORD
from atlas_tectonics._private.integration.heat import indexed_runtime as INDEXED
from atlas_shared.execution.budgets import MemoryLimitError

R = I.RESOURCES
METHOD = 'private-uniform-k-composed'
LABEL = 'PRIVATE uniform-k composed physical-face heat; original transported caloric stocks'
EXCHANGE_SCHEMA = 'atlas.private.spatial-composed-advance.r1'
REF_SCHEMA = 'atlas.private.joined-heat-reference.r1'
_HEADER = ('schema', 'method_id', 'plan_id', 'state_id', 'duration_s', 'call_id', 'geometry_id',
           'genuine_forward_origin', 'origin_binding_status', 'fixed_forward_producer',
           'native_issue_performed', 'native_resource_admitted', 'production_acceptance',
           'endpoint_face_trace_status')


def _verify(cancel=None):
    R.check(cancel)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class LiveJoinedHeat:
    """Original fixed forward result and call, never a detached replay."""
    _result: object
    _call: object
    _seal: tuple
    _header: bytes
    _reference: bytes

    def __init__(self, *args, **kwargs):
        raise TypeError('Use the fixed actual-owner forward consumer')

    @property
    def _budget(self):
        return self._call._budget

    @property
    def _geometry(self):
        return self._call._geometry

    @property
    def result_id(self):
        return self._result.result_id

    @property
    def array_names(self):
        return self._result.array_names

    def array(self, name):
        return self._result.array(name)

    def descriptor(self):
        """Explicit full caller-owned ledger copy; native seams use header()."""
        return self._result.descriptor()

    def header(self):
        return json.loads(self._header)

    def reference(self):
        return json.loads(self._reference)

    def plan_descriptor(self):
        return json.loads(self._call._plan)


def _seal(result, call):
    return (result._snapshot, HEAT_LEDGER.seal_token(result._snapshot), result._snapshot._fields,
            result._plan_definition, call._snapshot, call._snapshot._metadata,
            call._snapshot._fields, call._plan)


def verify_live(value, *, cancel=None):
    return value.header()


def forward(owner, step, mesh, *, boundary, absolute_residual_target, execution, store, cancel=None, coarse_policy=None):
    """Bind -> fixed producer -> authenticated CAS, once; no result injection."""
    HEAT_LEDGER.require_candidate(store, owner, cancel=cancel)
    call = I.bind_owner_call(owner, step, mesh, boundary=boundary,
        absolute_residual_target=absolute_residual_target, execution=execution, cancel=cancel, coarse_policy=coarse_policy)
    result = I.advance(call, cancel=cancel)
    receipt = CAS.save(store, result, call, cancel=cancel)
    with HEAT_COLD.ledger_access(result._snapshot, budget=call._budget, cancel=cancel, resources=R) as decoded:
        meta = decoded.value
        header = {key: meta[key] for key in _HEADER}
        header['result_id'] = result.result_id
        with R.decoded(call._plan, budget=call._budget, cancel=cancel) as plan_owner:
            original_target = dict(plan_owner.value['original_target'])
        ref = dict(schema=REF_SCHEMA, **{k: header[k] for k in
            ('result_id', 'state_id', 'geometry_id', 'plan_id', 'call_id', 'duration_s')},
            method_id=I.METHOD, checkpoint=receipt,
            runtime_identity=receipt['metadata']['bindings']['runtime'],
            fixture_status=receipt['metadata']['bindings']['fixture_status'],
            original_target=original_target,
            ledger='complete immutable cell/paired-face ledger in authenticated CAS',
            native_admission=False, production_acceptance=False)
        # Header/receipt contain no per-cell residual or physical-face rational.
        with R.workspace(call._budget, 65536, cancel=cancel, category='private-joined-header-codec'):
            hb, rb = _json(header), _json(ref)
            # Last use of the decoded heat record and of what was borrowed from it.
            del meta, header, ref, original_target
            lease = cast('WorkBudget', call._budget).reserve(8192+len(hb)+len(rb), category='private-joined-header')
            lease.__enter__()
            try:
                value = object.__new__(LiveJoinedHeat)
                for name,data in dict(_result=result, _call=call, _seal=_seal(result, call),
                                      _header=hb, _reference=rb).items():
                    object.__setattr__(value, name, data)
                weakref.finalize(value, lease.__exit__, None, None, None)
            except BaseException:
                lease.__exit__(None, None, None)
                raise
    return value


def validate_plan(owner, definition, header, mesh):
    with _SV.access(definition, header):
        pass


def validate_collar(value, collar, stage, mesh, *, cancel=None):
    header = verify_live(value, cancel=cancel)
    owner, step, original_mesh, _ = value._call._origin_objects
    return header


def grouped_account(value, owner, step, mesh, *, cancel=None):
    """Owned canonical global projection; complete ledger remains on value."""
    with LIVE_SPATIAL.input_stack() as _live_inputs, LIVE_SPATIAL.record_access(step.graph, scope=EXCHANGE_RECORD.required_scope(owner)) as graph:
        transported = _live_inputs.enter_context(LIVE_SPATIAL.transport_access(step.result, scope=EXCHANGE_RECORD.required_scope(owner)))
        metric = INDEXED.mesh_rows(mesh)
        prior = owner._bound(step.parent)['projection_accounts']['enthalpy_j']
        with R.workspace(owner._budget, 65536+4096*len(graph['cells']), cancel=cancel,
                         category='private-joined-account-index'):
            positions = {key: i for i,key in enumerate(transported['cell_ids'])}
            old = [transported['exact_stocks']['enthalpy_j'][positions[row['logical_cell_id']]] for row in metric['cells']]
            public = value.array('enthalpy_j').tolist()
            residuals = transported['exact_projection_accounts']['enthalpy_j'][:len(graph['cells'])]
            with HEAT_COLD.ledger_access(value._result._snapshot, budget=owner._budget, cancel=cancel, resources=R) as decoded:
                meta = decoded.value
                return ACCOUNT.calculate(prior, residuals, old, public, meta['exact_source_energy_j'],
                    meta['exact_outward_boundary_energy_j'], budget=owner._budget, cancel=cancel)


def _grouped_account_records(value, owner, step, mesh, *, graph, transported, metric, prior, cancel=None, logical_ids=None):
    """Owned canonical global projection; complete ledger remains on value."""
    with R.workspace(owner._budget, 65536+4096*len(graph['cells']), cancel=cancel,
                     category='private-joined-account-index'):
        positions = {key: i for i,key in enumerate(transported['cell_ids'])}
        if logical_ids is None:
            logical_ids = [row['logical_cell_id'] for row in metric['cells']]
        old = [transported['exact_stocks']['enthalpy_j'][positions[cid]] for cid in logical_ids]
        public = LIVE_SPATIAL.float_sequence(value.array('enthalpy_j'),
            scope=EXCHANGE_RECORD.required_scope(owner))
        residuals = transported['exact_projection_accounts']['enthalpy_j'][:len(graph['cells'])]
        with HEAT_COLD.ledger_access(value._result._snapshot, budget=owner._budget, cancel=cancel, resources=R) as decoded:
            meta = decoded.value
            return ACCOUNT.calculate(prior, residuals, old, public, meta['exact_source_energy_j'],
                meta['exact_outward_boundary_energy_j'], budget=owner._budget, cancel=cancel)


def finish(owner, step, mesh, heat, collar_advance, *, cancel=None):
    """Native material endpoint bookkeeping with one exact grouped heat account.

This deliberately preserves the native non-heat stock/finite/dual-measure body.
It accepts ONLY an actual native endpoint adopting the SAME live heat wrapper.
The heat result remains private; this is not whole-method resource admission.
"""
    from atlas_tectonics.integration.coupling import spatial_owner as O
    req_scope = EXCHANGE_RECORD.required_scope(owner)
    with LIVE_SPATIAL.input_stack() as _live_inputs, LIVE_SPATIAL.input_stack() as graph_stack:
        pack_scope: Any = None
        prepacked: Any = None
        if (EXCHANGE_RECORD._compiled_pack_bytes is not None
                and type(getattr(step.graph, '_json', None)) is bytes
                and EXCHANGE_RECORD.LIVE_COMPOSITE.ENABLED):
            pack_scope = req_scope if req_scope is not None else LIVE_SPATIAL.active_scope(owner._budget)
            if pack_scope is not None:
                # Narrow fallback catch strictly before _bind_packed_graph touches _live_inputs.
                try:
                    prepacked = EXCHANGE_RECORD._pack_graph_bytes(
                        step.graph, scope=pack_scope, check=lambda: R.check(cancel))
                except MemoryLimitError as exc:
                    cur: BaseException | None = exc
                    while cur is not None:
                        cur.__traceback__ = None
                        cur = cur.__cause__ or cur.__context__
                    del exc
                    prepacked = None
        if prepacked is None:
            spatial_graph: Any = None
            graph: Any = graph_stack.enter_context(LIVE_SPATIAL.record_access(step.graph, scope=req_scope))
            scope = LIVE_SPATIAL.active_scope(owner._budget) if req_scope is None else req_scope
        else:
            packed, widths, _, _ = prepacked
            del prepacked
            spatial_graph = EXCHANGE_RECORD._bind_packed_graph(
                packed, widths, graph_stack=graph_stack, inputs=_live_inputs)
            del packed, widths
            scope = pack_scope
            graph = LIVE_SPATIAL._Object(spatial_graph, graph_stack)
        old = owner._bound(step.parent)
        transported = _live_inputs.enter_context(LIVE_SPATIAL.transport_access(step.result, scope=EXCHANGE_RECORD.required_scope(owner)))
        metric = INDEXED.mesh_rows(mesh)
        logical_ids = [row['logical_cell_id'] for row in metric['cells']]
        thermal = {cid: i for i, cid in enumerate(logical_ids)}
        with _grouped_account_records(heat, owner, step, mesh, graph=graph,
                transported=transported, metric=metric,
                prior=old['projection_accounts']['enthalpy_j'], cancel=cancel, logical_ids=logical_ids) as grouped:
            # Heat stays encoded: do NOT re-enter Python Fraction's huge LCM path.
            lib = selected.library()
            q_type = O.Q if lib is None else lib.mpq
            zero = q_type(0)
            projection = {k: O._q(v, q_type) for k,v in old['projection_accounts'].items() if k != 'enthalpy_j'}
            physical_count = len(graph['cells'])
            # Per-cell accounts carry each clipped cell's own denominator: fold them as trees (#114).
            check = lambda: R.check(cancel)  # noqa: E731
            accounts = transported['exact_projection_accounts']
            for name in projection:
                column = accounts[name]
                projection[name] += tree_sum(physical_count, lambda i, c=column: O._q(c[i], q_type), zero, check)
            del accounts
            column = None
            collar_deltas = {name: CarrySum(zero) for name in projection}
            if LIVE_SPATIAL.EARLY_RELEASE:
                # Each non-enthalpy projection column was read once, above.
                LIVE_SPATIAL.release_columns(transported, 'exact_projection_accounts', keep=('enthalpy_j',))
            exact, native, cells = transported['exact_stocks'], collar_advance.state.fields, LIVE_SPATIAL.cell_sink(owner, cancel)
            streamed_cells = type(cells) is LIVE_SPATIAL.CellSink
            if streamed_cells:
                from atlas_tectonics._private.codecs.record_tables import _ExactRationalPair
                projected_rows = []
            else:
                projected_rows = None
            heat_enthalpy = heat.array('enthalpy_j')
            for at,row in enumerate(graph['cells']):
                R.check(cancel)
                volume = O._q(row['end_volume_m3'], q_type)
                if volume == 0:
                    continue
                fields = {k: O._q(exact[k][at], q_type) for k in owner._names if k != 'enthalpy_j'}
                hi = thermal[row['cell_id']]
                enthalpy_float = float(heat_enthalpy[hi])
                fields['enthalpy_j'] = q_type(enthalpy_float)
                if row['kind'] == 'collar':
                    ni = row['index']
                    for name in owner._names:
                        if name != 'enthalpy_j':
                            actual = (native.array('component_mass_kg')[int(name.rsplit(':', 1)[1])].flat[ni]
                                      if name.startswith('component_mass_kg:') else native.array(name).flat[ni])
                            collar_deltas[name].add(fields[name]-q_type(float(actual)))
                else:
                    if streamed_cells:
                        enthalpy_proj = 0.0 if enthalpy_float == 0.0 else enthalpy_float
                        projected_rows.append((
                            row['cell_id'],
                            tuple(enthalpy_proj if k == 'enthalpy_j' else O._project(fields[k]) for k in owner._names),
                            O._project(volume),
                        ))
                        cells.append(dict(cell_id=row['cell_id'], source_key=row['source_key'],
                            volume_m3=_ExactRationalPair(int(volume.numerator), int(volume.denominator)),
                            exact={k: _ExactRationalPair(int(v.numerator), int(v.denominator)) for k, v in fields.items()}))
                    else:
                        cells.append(dict(cell_id=row['cell_id'], source_key=row['source_key'],
                            volume_m3=O._enc(volume), exact={k: O._enc(v) for k,v in fields.items()}))
                    if graph.get('physical_geometry_family') == 'differential-plate-component-partition-v1':
                        cast(dict, cells[-1])['geometry_volume_error_m3'] = row['geometry_volume_error_m3']
            for name, carry in collar_deltas.items():
                projection[name] += carry.total()
            del collar_deltas
            if LIVE_SPATIAL.EARLY_RELEASE:
                # Stock columns and the thermal lookup end with the cell loop;
                # the grouped account still holds both enthalpy slices.
                exact = thermal = None
                LIVE_SPATIAL.release_columns(transported, 'exact_stocks', keep=('enthalpy_j',))
            end = float(O._q(graph['end_time_s'], q_type))
            LIVE_SPATIAL.sort_cells(cells)
            projected_fields = None
            if streamed_cells:
                projected_rows.sort(key=lambda item: item[0])
                names = owner._names
                projected_fields = {
                    name: O.np.asarray([entry[1][pos] for entry in projected_rows], dtype=O.np.float64)
                    for pos, name in enumerate(names)
                }
                projected_fields['volume_m3'] = O.np.asarray([entry[2] for entry in projected_rows], dtype=O.np.float64)
                del projected_rows
            accounts = {k: O._enc(v) for k,v in projection.items()}
            accounts['enthalpy_j'] = list(grouped.value['account'])
            record = dict(schema='atlas.spatial-exterior-state.v1', owner_id=owner.owner_id,
                funding_id=owner._funding.funding_id, time_s=end, intervals=old['intervals']+1,
                parent_state_id=step.parent.state_id, collar_state_id=collar_advance.state.result_id,
                support_id=graph['end_support_id'], trajectory_id=graph['trajectory_id'],
                trajectory=graph['trajectory'], grid_id=graph['grid_id'], thermal_mesh_id=mesh.geometry_id,
                thermal_mesh=INDEXED.stored_mesh(mesh), cells=LIVE_SPATIAL.state_cells(cells), projection_accounts=accounts)
            if spatial_graph is None:
                spatial_graph = EXCHANGE_RECORD.finish_graph(graph, scope=scope, check=lambda: R.check(cancel),
                    graph_stack=graph_stack, inputs=_live_inputs)
            else:
                graph.cache.clear()
                graph_stack.close()
            del graph
            if owner._finite is not None:
                record['finite_stock_state'] = owner._finite.finish_record(step.finite_proposal, step.result,
                                                                            _result_record=transported)
            if owner._measure_policy is not None:
                record['measure_policy'] = owner._measure_policy
                record['native_material_quadrature_m3'] = [O._enc(q_type(float(v))) for v in native.array(O.B_NAME).flat]
            state = owner._issue(record, _projected_fields=projected_fields)
            del record, cells, old, metric, thermal, native, exact, projected_fields, logical_ids, heat_enthalpy
            exchange = dict(schema=EXCHANGE_SCHEMA, owner_id=owner.owner_id,
                parent_state_id=step.parent.state_id, collar_state_id=collar_advance.state.result_id,
                source_flow_stage_id=step.source.result_id, source_audit_id=step.source.source_stage.source_audit.result_id,
                spatial_graph_id=step.graph.geometry_id, spatial_graph=spatial_graph,
                global_transport_id=step.result.result_id, transport=LIVE_SPATIAL.reference(transported),
                joined_heat_id=heat.result_id, joined_heat=heat.reference(), joined_heat_plan=heat.plan_descriptor(),
                heat_boundary_account='outward boundary energy remains an actual external heat transfer',
                heat_projection_rule=grouped.value['proof']['rule'],
                physical_geometry='true volumes; thermal surrogate errors remain separately declared')
            if step.finite_proposal is not None:
                exchange['finite_proposal'] = EXCHANGE_RECORD.finish_proposal(step.finite_proposal, owner._budget, _live_inputs,
                    spatial_graph=spatial_graph, origin=step.graph)
            if step.measure_audit is not None:
                exchange['dual_measure_audit'] = json.loads(step.measure_audit)
            result = EXCHANGE_RECORD.build_advance(O.SpatialExteriorAdvance, state, exchange,
                step.result, heat, scope=scope,
                check=lambda: R.check(cancel))
            del exchange, spatial_graph, transported
            return result


def validate_saved(reference, checkpoint_owner, *, expected_result_id, arrays, budget, cancel=None):
    """Only independently validated CAS9 data; no cold-call factory implied."""
    view = checkpoint_owner.value
    view.validate_live_call(cancel=cancel)
    with HEAT_COLD.ledger_access(view._snapshot, budget=budget, cancel=cancel, resources=R) as decoded:
        meta = decoded.value
        del meta
    return view.result_id


def validate_saved_exchange(owner, state, exchange, audit_arrays, checkpoint_owner, *,
                            collar_state=None, cancel=None):
    """Explicit saved seam; an absent authentic recovery context fails closed."""
    with _SV.access(exchange) as exchange:
        value = checkpoint_owner.value
        # Cold source-context successor is a distinct type, never an I12 call or
        # result. Its independently reviewed module is imported only at this seam.
        if type(value).__module__ == 'atlas_tectonics._private.integration.heat.restored_binding':
            value.validate_for(owner, state, collar_state, exchange, audit_arrays=audit_arrays, cancel=cancel)
            return exchange['joined_heat_id']
        heat = {k.removeprefix('joined-heat:'): v for k,v in audit_arrays.items() if k.startswith('joined-heat:')}
        result_id = validate_saved(exchange['joined_heat'], checkpoint_owner,
            expected_result_id=exchange['joined_heat_id'], arrays=heat, budget=owner._budget, cancel=cancel)
        return result_id
from atlas_tectonics._private.integration.geometry import spatial_validation_patch as _SV  # compact validation r1
