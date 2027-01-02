from contextlib import ExitStack, contextmanager, nullcontext

from contextvars import ContextVar

from fractions import Fraction as Q

from pathlib import Path

from typing import Any, Callable, cast

import json

import os

import numpy as np

from atlas_tectonics._fixtures.tests.i04_differential_modes import ORIGINAL_CONTROL
from atlas_tectonics._private.integration.coupling.initial_pressure_force import trace_moment_width


from atlas_tectonics.integration.geometry import differential_geometry as G

from atlas_tectonics.integration.geometry import differential_mesh as H

from atlas_tectonics.integration.geometry import differential_trace as T

from atlas_tectonics.integration.parallel import selection as PS

from atlas_tectonics.integration.geometry import volume as V

from atlas_tectonics.integration.geometry import wall_measures as W

from atlas_tectonics.integration.geometry.differential_coupling import PreparedDifferentialIteration

from atlas_tectonics.integration.heat.mimetic_heat import _q

from atlas_tectonics.integration.geometry.native_projection import project_native_faces, choose_native_directed_volumes

# Separate observer scopes for migrated and fresh intervals, including fresh successors.
_ALE_COMPUTE_CONTEXT = (ContextVar('prepared_ale_compute_context', default=None),
                        ContextVar('fresh_ale_compute_context', default=None))

def _write_overlap_witness(target, budget, graph_id, partition_id, plane, first, second, shared):
    """Bounded optional write at the failure site; no payload survives this call."""
    from atlas_tectonics.integration.coupling.exterior_mesh import _enc
    def small(value):
        return value if isinstance(value, str) and len(value) <= 256 else None
    def identity(item):
        key, sign, ring, ring_index, metadata = item
        support = metadata.get('physical_support')
        support = support if isinstance(support, dict) else {}
        return dict(key=small(key), sign=sign, plane_entry_index=ring_index,
                    source=dict(kind=small(metadata.get('kind')),
                        logical_cell_id=small(metadata.get('logical_cell_id')),
                        physical_cell_id=small(metadata.get('physical_cell_id')),
                        differential_support_id=small(support.get('differential_support_id')),
                        support_logical_cell_id=small(support.get('logical_cell_id')),
                        voxel_id=small(support.get('voxel_id'))))
    rings = (first[2], second[2], shared)
    counts = [len(ring) for ring in rings]
    detail_ok = all(n <= 64 for n in counts)
    if detail_ok:
        for values in (plane, *(point for ring in rings for point in ring)):
            if any(max(q.numerator.bit_length(), q.denominator.bit_length()) > 2048 for q in values):
                detail_ok = False
                break
    with budget.try_reserve(4*1024*1024, category='thermal-overlap-witness') as admitted:
        if not admitted:
            raise ValueError('optional overlap witness reservation declined: '+repr(
                (small(first[0]), first[1], small(second[0]), second[1], first[4] is second[4])))
        payload = dict(schema='atlas.diagnostic.thermal-overlap-witness.v1', graph_id=graph_id,
            partition_id=partition_id, first=identity(first), second=identity(second),
            same_key=first[0] == second[0], same_sign=first[1] == second[1],
            same_candidate=first[4] is second[4],
            ring_counts=counts, detail_status='COMPLETE' if detail_ok else 'DECLINED_SIZE')
        if detail_ok:
            payload.update(plane=list(map(_enc, plane)),
                first_projected=[list(map(_enc, q)) for q in rings[0]],
                second_projected=[list(map(_enc, q)) for q in rings[1]],
                intersection=[list(map(_enc, q)) for q in rings[2]])
        encoded = json.dumps(payload, sort_keys=True, separators=(',', ':'), allow_nan=False)
        if len(encoded) > 1024*1024:
            raise ValueError('overlap witness encoded size exceeds bound')
        created = False
        try:
            stream = Path(target).open('x', encoding='utf8', newline='\n')
            created = True
            with stream:
                stream.write(encoded)
        except BaseException:
            if created:
                Path(target).unlink(missing_ok=True)
            raise

@contextmanager
def ale_compute_context(_fresh_mode, /, factory):
    """Explicit diagnostic scope around the original ALE call only.

    A benchmark may temporarily release its own observation tools while the
    ordinary issuer runs. The caller owns cancellation, resource observation,
    restoration and capture. No context is installed by default.
    The previous scope is restored on exit.
    """
    token = _ALE_COMPUTE_CONTEXT[_fresh_mode].set(factory)
    try:
        yield
    finally:
        _ALE_COMPUTE_CONTEXT[_fresh_mode].reset(token)

def _stream_allowance_with_duration(partition, interval, native_cells, *, force_control=ORIGINAL_CONTROL,
                                    _interval_record=None):
    """Existing relative stream factor, declared before integrating streams.

    The explicit original control uses its full-shell meridian lune; the
    transform control uses relative tangential transport through its real
    Cartesian cut face. Divide either predeclared physical scale by an upper
    bound on ALL directed queries, never an observed error or coarse volume.
    """
    with (nullcontext((_interval_record, lambda: None)) if _interval_record is not None
          else G._OwnedDecode(interval, interval._resource, category='stream-allowance-record')) as (record, _):
        rates = {p: tuple(map(W._decode, row)) for p, row in record['plate_angular_velocity_rad_s'].items()}
        count, pair_sum = G.partition_stream_query_counts(partition)
        queries = 2*(6*count+pair_sum+6*native_cells)
        dt = W._decode(record['duration_s'])
        sweep = force_control.stream_reference_volume(rates, dt)
        return (sweep/Q(10**12*queries), queries), dt


def stream_allowance(partition, interval, native_cells, *, force_control=ORIGINAL_CONTROL,
                     _interval_record=None):
    return _stream_allowance_with_duration(partition, interval, native_cells,
        force_control=force_control, _interval_record=_interval_record)[0]

def created_tracer_bounds(transported, names):
    """Projection error and relative bound of each declared created tracer.

    The owner bounds a tracer its control declared as created by the source
    stage by the total mass: declared before any solve, and loose against
    the inventory actually transported. This is the relative contract of
    every other field, taken on one accepted transport record: 1e-10 of the
    sum of absolute exact input stocks of the field.
    """
    rows = {}
    for name in names:
        inventory = sum((abs(_q(v)) for v in transported['exact_input_stocks'][name]), Q(0))
        rows[name] = (_q(transported['field_errors'][name]['sum_absolute_local_and_binary_residual']),
                      inventory/Q(10**10))
    return rows

def _retain_failure(target, budget, size, *, category, **parts):
    """One failure-only compressed replay capture, encoded on the shared budget.

    A part is plain text or the record() of an issued object, called here so
    that the decoded tables, the JSON text and its ASCII copy exist only
    inside the reservation. ``size`` is the encoded length of those objects
    and the factor is that of the native-directed capture. The file is
    opened once the bytes are complete and removed if its write or its
    close fails, so no partial capture is left; an existing file is never
    replaced.
    """
    import gzip
    with budget.reserve(131072+12*size, category=category):
        capture = {name: part() if callable(part) else part for name, part in parts.items()}
        encoded = json.dumps(capture, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')
        raw = target.open('xb')
        try:
            # Leaving the file closes it even when its last buffered bytes
            # cannot be written, so it can be removed on every platform.
            with raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as packed:
                packed.write(encoded)
        except BaseException:
            raw.close(); target.unlink()
            raise

def _interface_parallel_policy(ale_parallel):
    """The enclosure's scheduling policy: the caller's, or the launch environment's.

    ATLAS_INTERFACE_PARALLEL is auto (also when absent), serial or off, and
    ATLAS_INTERFACE_PROFILE optionally names an observation store outside the
    source tree. Both settings affect scheduling only.
    """
    if ale_parallel is not None:
        return ale_parallel
    mode = os.environ.get('ATLAS_INTERFACE_PARALLEL', 'auto')
    return PS.InterfaceParallelPolicy(mode=mode, child_bytes=PS.ALE_CHILD_BYTES,
                                      profile_path=os.environ.get('ATLAS_INTERFACE_PROFILE') or None)

def _report_interface_parallel(folder, number, previous, error=None):
    """Print, and save beside the other artifacts, what the enclosure's scheduler decided.

    Scheduling evidence only: it is not part of ``progress`` or ``result``. A
    report that cannot be printed or saved becomes a note, never a failure.
    """
    try:
        decision = PS.last_decision()
        if decision is None or previous is not None and decision['sequence'] == previous['sequence']:
            decision = dict(route='serial', reason='no decision recorded',
                            detail='the enclosure ended before its scheduling selection')
        print('ACTUAL_DIFFERENTIAL_PARALLEL', json.dumps(decision, sort_keys=True), flush=True)
        if folder:
            with (Path(folder)/('differential-parallel-%02d.json' % number)).open(
                    'x', encoding='utf-8', newline='\n') as stream:
                json.dump(decision, stream, sort_keys=True, indent=2, allow_nan=False)
                stream.write('\n')
    except Exception as report_error:
        note = 'Interface scheduling report failed: %s: %s' % (type(report_error).__name__, report_error)
        if error is not None:
            error.add_note(note)
        else:
            try:
                print(note, flush=True)
            except Exception:
                pass

def _advance_current_interval(_fresh_mode, /, case, workflow, *, current, parent, owner, driver,
                              pressure, datum, network, prior_interval=None, force_control=ORIGINAL_CONTROL,
                              predictor=None, orientation_max_leaves=64,
                              native_directed_max_leaves=None, native_mask_max_leaves=None,
                              ale_max_leaves=None, final_trace_max_leaves=64,
                              thermal_max_leaves=64, thermal_witness_refinements=8, ale_parallel=None,
                              heat_execution=None, absolute_heat_residual_target=None, cancel=None,
                              before_advance=None, completed_observer=None, max_partition_components=None,
                              endpoint_checkpoints=None, end_geometry_provider_factory=None,
                              end_mesh_scope=nullcontext, partition_context=None, s8_walls=None):
    """One proposal/publication from the actual head; no initial-state fallback.

    The helper's local proposal, iteration and mesh leave scope before a second
    interval is prepared. Return the interval report.
    Optional resource keywords are prospective work ceilings, not changed
    physical accuracy, force controls, retry counts or publication authority.
    ``ale_parallel`` is the enclosure's InterfaceParallelPolicy; None takes it
    from the launch environment. It schedules exact interface queries, and with the
    caller's open ``partition_context`` (an ExecutionContext) the partition's missing rows.
    """
    for callback in (cancel, before_advance, completed_observer):
        if callback is not None and not callable(callback):
            raise TypeError('Optional driver callbacks must be callable')
    # Refused before any expensive work, like the ceilings below.
    ale_parallel = _interface_parallel_policy(ale_parallel)
    if native_directed_max_leaves is None:
        native_directed_max_leaves = force_control.native_directed_max_leaves
    if native_mask_max_leaves is None:
        native_mask_max_leaves = force_control.native_mask_max_leaves
    if ale_max_leaves is None:
        ale_max_leaves = force_control.ale_max_leaves
    for name, value in (('orientation_max_leaves', orientation_max_leaves),
                        ('native_directed_max_leaves', native_directed_max_leaves),
                        ('native_mask_max_leaves', native_mask_max_leaves),
                        ('ale_max_leaves', ale_max_leaves),
                        ('final_trace_max_leaves', final_trace_max_leaves),
                        ('thermal_max_leaves', thermal_max_leaves)):
        if type(value) is not int or value < 1:
            raise ValueError(name+' must be an explicit positive integer work ceiling')
    budget, collar, funding = case['budget'], case['collar'], case['funding']
    sphere = case['source'][0]
    state, spatial_state, before_head = workflow.state, workflow.exterior_state, workflow.inspect()
    start_temperature = case['native']._fields(state.native_state)[3]
    workload = force_control.workload(case)
    workload_account = None
    if workload is not None:
        capacities = np.sum(state.native_state.array('component_mass_kg'), axis=0)*case['material'].heat_capacity_j_kg_k
        minimum_capacity = min(Q(float(v)) for v in capacities.flat)
    from atlas_tectonics._private.integration.continuation_transfer import parent_geometry_transfer
    with PreparedDifferentialIteration(sphere, network, current, parent, funding,
            collar, state, owner, spatial_state, driver, pressure, datum,
            supplies=case['supplies'], sinks=case['sinks'], prior_interval=prior_interval, max_attempts=4,
            max_orientation_leaves=orientation_max_leaves, max_partition_components=max_partition_components,
            endpoint_checkpoints=endpoint_checkpoints,
            _partition_parallel=None if partition_context is None else (ale_parallel, partition_context, cancel),
            heat_source='test:no extra heat; native mechanical source booked once', budget=budget,
            _runtime_transfer=parent_geometry_transfer(workflow, parent)) as iteration, \
            ExitStack() as predictors:
        try:
            proposal = iteration.propose()
            fixed_point = [proposal.force_exchange.array('omega_rad_s').tolist()]
            # Declared same-parent fixed-point proposals. Each next driver
            # freezes the PRECEDING proposal's time-integrated component masks;
            # the accepted-start pressure, force and subspace never change. A
            # bitwise repeated rate is already its own candidate geometry.
            for _ in range(force_control.interval_predictor_proposals):
                with G._OwnedDecode(proposal.interval, budget, category='proposal-interval-record') as (candidate_record, _):
                    candidate_width, _ = stream_allowance(proposal.partition, proposal.interval,
                        int(np.prod(collar.cells)), force_control=force_control,
                        _interval_record=candidate_record)
                    candidate_driver = predictors.enter_context(
                        cast('Callable[..., Any]', predictor)(proposal.interval, proposal.partition, candidate_width,
                            _interval_record=candidate_record))
                    candidate_record = None
                proposal = iteration.propose(candidate_driver)
                fixed_point.append(proposal.force_exchange.array('omega_rad_s').tolist())
                if fixed_point[-1] == fixed_point[-2]:
                    break
        except Exception as error:
            diagnostic = getattr(error, 'differential_force_failure', None)
            folder = os.environ.get('ATLAS_FOCUSED_ARTIFACT_DIR')
            if diagnostic is not None and folder:
                try:
                    record = diagnostic.record()
                    name = 'differential-force-failure-%s-%02d.json' % (record['iteration_id'][:16], record['attempt'])
                    with (Path(folder)/name).open('x', encoding='utf-8', newline='\n') as stream:
                        json.dump(record, stream, sort_keys=True, indent=2, allow_nan=False)
                        stream.write('\n')
                except Exception as dump_error:
                    error.add_note(f'Differential force diagnostic dump failed: {dump_error!r}')
            raise
        interval, partition = proposal.interval, proposal.partition
        source, measured = proposal.source_flow_stage, proposal.native_faces
        if workload is not None:
            audit = source.source_stage.source_audit
            power = sum((Q(float(p))*Q(float(v)) for p, v in zip(
                audit.array('viscous_heat_source_w_m3').flat, audit.array('cell_volume_m3').flat)), Q(0))
            booked = sum((Q(float(a))-Q(float(b)) for a, b in zip(
                audit.array('enthalpy_after_sources_j').flat, audit.array('enthalpy_before_sources_j').flat)), Q(0))
            workload_account = dict(**workload.record(), actual_power_w=V._encoded(power),
                actual_booked_source_energy_j=V._encoded(booked),
                current_minimum_capacity_j_k=V._encoded(minimum_capacity),
                current_cell_capacities_j_k=[V._encoded(Q(float(v))) for v in capacities.flat])
        (width, queries), dt = _stream_allowance_with_duration(
            partition, interval, int(np.prod(collar.cells)), force_control=force_control)
        projection = project_native_faces(measured, funding, budget=budget)
        native_leaf_limit = native_directed_max_leaves
        native_mask_leaf_limit = native_mask_max_leaves
        ale_leaf_limit = ale_max_leaves
        try:
            directed = choose_native_directed_volumes(measured, projection,
                max_width_m3=width, max_leaves=native_leaf_limit, budget=budget)
        except Exception as error:
            folder = os.environ.get('ATLAS_FOCUSED_ARTIFACT_DIR')
            if folder:
                # Capture the exact already-computed operands once, not a
                # replacement flow or a new scientific acceptance condition.
                try:
                    with budget.reserve(131072+12*(len(measured._json)+len(projection._json)),
                                        category='test-native-directed-failure-encode'):
                        diagnostic = dict(native=measured.record(), projection=projection.record(),
                            max_width_m3=V._encoded(width), max_leaves=native_leaf_limit,
                            details=getattr(error, 'directed_details', None), error=str(error))
                        with (Path(folder)/('native-directed-failure-%02d.json' %
                                (before_head['intervals']+1))).open('x', encoding='utf-8', newline='\n') as stream:
                            json.dump(diagnostic, stream, sort_keys=True, indent=2, allow_nan=False)
                            stream.write('\n')
                except Exception as dump_error:
                    error.add_note(f'Native directed diagnostic dump failed: {dump_error!r}')
            raise
        finite = owner._finite.restore(owner._bound(spatial_state)['finite_stock_state'])
        radius = Q(sphere.network.sphere.radius_m)
        volume_error = case.get('ale_volume_error_m3', 32*radius**3)  # a seeded world's shell-scaled bound
        folder = os.environ.get('ATLAS_FOCUSED_ARTIFACT_DIR')
        # Save the small converged-force/source audit BEFORE the expensive ALE
        # operation. This is an unpublished same-parent proposal, not a saved
        # material step or a reusable checkpoint that bypasses source guards.
        progress = dict(stage='converged force and source; before ALE, unpublished',
            proposal=proposal.record(), pressure_forcing_id=pressure.forcing_id,
            actual_plate_rates_rad_s=proposal.force_exchange.array('omega_rad_s').tolist(),
            same_parent_proposal_rates_rad_s=fixed_point,
            conditional_workload=workload_account, stream_width_m3=V._encoded(width),
            native_directed_leaf_limit=native_leaf_limit,
            native_mask_leaf_limit=native_mask_leaf_limit,
            ale_leaf_limit=ale_leaf_limit,
            directed_query_upper_bound=queries, current_budget=budget.statistics())
        if folder:
            with (Path(folder)/('differential-proposal-%02d.json' % (before_head['intervals']+1))).open(
                    'x', encoding='utf-8', newline='\n') as stream:
                json.dump(progress, stream, sort_keys=True, indent=2, allow_nan=False)
                stream.write('\n')
        print('ACTUAL_DIFFERENTIAL_PROPOSAL', json.dumps(progress, sort_keys=True), flush=True)
        scheduled = PS.last_decision()
        try:
            compute_context = _ALE_COMPUTE_CONTEXT[_fresh_mode].get()
            with nullcontext() if compute_context is None else compute_context():
                bounds = G.enclose_differential_ale(partition, interval, funding, collar, source,
                    native_measures=measured, native_projection=projection, native_directed_volumes=directed,
                    finite_stock_state=finite, max_volume_error_m3=volume_error,
                    max_stream_error_m3=width, max_leaves=ale_leaf_limit,
                    max_native_mask_leaves=native_mask_leaf_limit, budget=budget, parallel=ale_parallel,
                    _endpoint_checkpoints=endpoint_checkpoints)
        except Exception as error:
            _report_interface_parallel(folder, before_head['intervals']+1, scheduled, error)
            # Geometry owns these bounded operands. Capture BOTH resource
            # failures and returned-but-unmet physical measures, including a
            # different later operation after the original failure is fixed.
            for attribute, name in (('component_volume_failure', 'component-volume-failure'),
                                    ('component_moment_failure', 'component-moment-failure'),
                                    ('physical_measure_failure', 'physical-measure-failure'),
                                    ('physical_stream_failure', 'physical-stream-failure')):
                diagnostic = getattr(error, attribute, None)
                if diagnostic is not None and folder:
                    try:
                        with (Path(folder)/('%s-%02d.json' % (name, before_head['intervals']+1))).open(
                                'x', encoding='utf-8', newline='\n') as stream:
                            json.dump(diagnostic, stream, sort_keys=True, indent=2, allow_nan=False)
                            stream.write('\n')
                    except Exception as dump_error:
                        error.add_note(f'{name} diagnostic dump failed: {dump_error!r}')
            if folder:
                from atlas_tectonics._private.integration.heat.runtime_radial_fixture import capture_ale_replay
                try:
                    count, size = capture_ale_replay(Path(folder)/('ale-replay-inputs-%02d.jsonl.gz' %
                        (before_head['intervals']+1)), partition=partition, interval=interval,
                        native=measured, projection=projection, directed=directed,
                        width=volume_error, stream_width=width, max_leaves=ale_leaf_limit,
                        max_native_mask_leaves=native_mask_leaf_limit, budget=budget)
                    print('ALE replay retained:', count, 'records;', size, 'uncompressed bytes', flush=True)
                except Exception as capture_error:
                    error.add_note('Complete ALE replay capture failed: '+str(capture_error))
            raise
        _report_interface_parallel(folder, before_head['intervals']+1, scheduled)
        # Stage boundaries of the geometry stage in the run's timing record. Each row is a whole-process stamp, so
        # the span between two of them includes everything nested in it (the enclosure's own phases among them).
        from atlas_shared.execution import profiling as TIMING
        TIMING.checkpoint('geometry-end-bounds-enclosed')
        original_trace = driver._lift._trace
        moment_width = trace_moment_width(case['native'], duration_s=dt)
        try:
            def certify():
                with G._OwnedDecode(interval, budget, category='final-interval-record') as (interval_record, release_final):
                    with T.PreparedDifferentialTrace(original_trace._native, case['volume_map'], interval,
                            V.RadialLayer(*case.get('radial_layer', (10, 0, 3)), budget=budget), network=network, plate_ids=original_trace._plate_ids,
                            endpoint=None, open_side='z0', max_moment_width=moment_width,
                            max_volume_width=width, max_leaves=final_trace_max_leaves,
                            component_partition=partition, budget=budget,
                            endpoint_checkpoints=endpoint_checkpoints,
                            geometry_record=interval_record) as final_trace:
                        solution = iteration.certify(proposal, final_trace, bounds,
                            **T.REPORT_ONLY_TRACE_LIMITS, _interval_record=interval_record)
                    interval_record = None
                    release_final()
                return solution
            solution = iteration.saved_certify(endpoint_checkpoints, proposal, bounds, [
                str(final_trace_max_leaves), str(width), str(moment_width),
                list(case.get('radial_layer', (10, 0, 3))), *T.REPORT_ONLY_TRACE_LIMITS.values()], certify)
        except Exception as error:
            # Failure-only replay operands of the final-rate trace and of the
            # exact carried-volume closure: an unmet plate or component moment
            # query, or the complete infeasible graph (compressed). Nothing is
            # repaired or admitted from them; they avoid repeating the native
            # mechanics and the enclosure to examine the refusal.
            if folder:
                import gzip
                number = before_head['intervals']+1
                for attribute, name in (('physical_measure_failure', 'final-trace-measure-failure'),
                                        ('component_moment_failure', 'final-trace-component-moment-failure'),
                                        ('circulation_failure', 'circulation-failure')):
                    diagnostic = getattr(error, attribute, None)
                    if diagnostic is None:
                        continue
                    try:
                        target = Path(folder)/('%s-%02d.json.gz' % (name, number))
                        with target.open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as packed:
                            packed.write(json.dumps(diagnostic, sort_keys=True, separators=(',', ':'),
                                                    allow_nan=False).encode('ascii'))
                        print('Final trace/closure replay retained:', target.name, flush=True)
                    except Exception as dump_error:
                        error.add_note(f'{name} diagnostic dump failed: {dump_error!r}')
            raise
        TIMING.checkpoint('geometry-final-trace-and-closure-certified')
        # The exact closure names the components that carry material: those
        # are the thermal cells, as the heat solve requires.
        if _fresh_mode:
            from atlas_tectonics.integration.coupling import exterior_mesh as _OVERLAP
            witness_target = None if not folder else Path(folder)/('thermal-overlap-witness-%02d.json' % (before_head['intervals']+1))
            witness_owner = None if witness_target is None else lambda plane, first, second, shared: _write_overlap_witness(
                witness_target, budget, solution.graph.geometry_id, partition.partition_id, plane, first, second, shared)
            witness_token = _OVERLAP._OVERLAP_OWNER.set(witness_owner)
        try:
            if _fresh_mode:
                import atlas_tectonics._private.integration.geometry.publish_mesh_patch as _PUBLISH_MESH
                with end_mesh_scope():
                    mesh = H.build_differential_mesh(funding, bounds, partition.supports, endpoint='end',
                        max_geometry_volume_error_m3=volume_error, max_leaves=thermal_max_leaves,
                        max_witness_refinements=thermal_witness_refinements,
                        closed_graph=solution.graph, budget=budget, max_thermal_span_m=case.get('max_thermal_span_m'),
                        **({} if end_geometry_provider_factory is None else {'end_geometry_provider':
                            end_geometry_provider_factory(interval=interval, partition=partition,
                                funding=funding, bounds=bounds, closed_graph=solution.graph, budget=budget)}),
                        _endpoint_checkpoints=endpoint_checkpoints,
                        **_PUBLISH_MESH.mesh_options(workflow, parallel=ale_parallel))
            else:
                mesh = H.build_differential_mesh(funding, bounds, partition.supports, endpoint='end',
                    max_geometry_volume_error_m3=volume_error, max_leaves=thermal_max_leaves,
                    max_witness_refinements=thermal_witness_refinements,
                    closed_graph=solution.graph, budget=budget, max_thermal_span_m=case.get('max_thermal_span_m'))
        except Exception as error:
            # Failure-only replay operands of the end thermal mesh: the exact
            # closure whose booked volumes name the thermal cells. Nothing is
            # repaired or admitted from them. A capture that fails is a note
            # on this refusal, never its replacement.
            if folder:
                try:
                    target = Path(folder)/('thermal-mesh-failure-%02d.json.gz' % (before_head['intervals']+1))
                    _retain_failure(target, budget, len(solution.graph._json),
                        category='test-thermal-mesh-failure-encode',
                        error=str(error), closed_graph=solution.graph.record,
                        **({'overlap_witness_notes': getattr(error, '__notes__', [])} if _fresh_mode else {}))
                    print('Thermal mesh replay retained:', target.name, flush=True)
                except Exception as capture_error:
                    error.add_note('Thermal mesh replay capture failed: %s: %s' %
                                   (type(capture_error).__name__, capture_error))
            raise
        finally:
            if _fresh_mode:
                _OVERLAP._OVERLAP_OWNER.reset(witness_token)
        if _fresh_mode:
            _PUBLISH_MESH.note_end_mesh(partition, mesh, budget)
            boundary = {name: ('power', 0.) for name in
                        _PUBLISH_MESH.required_boundary_faces(mesh)}
        else:
            boundary = {name: ('power', 0.) for name in mesh.record()['required_thermal_boundary_faces']}
        TIMING.checkpoint('geometry-end-thermal-mesh-built')
        # This owner funds finite stocks, so the caller declares the finite
        # exchanges explicitly: exactly the selection of the exact closure it
        # hands over, which may be empty. Nothing is added or left out here.
        from atlas_tectonics._private.integration.geometry.live_spatial_patch import holder_member
        exchanges = holder_member(solution.graph, 'finite_exchanges', [])
        if type(exchanges) is not list:
            exchanges = list(exchanges)
        arguments = dict(differential_interval=interval, differential_partition=partition,
            differential_solution=solution, heat_boundary=boundary, finite_exchanges=exchanges)
        if s8_walls is not None:
            arguments['s8_walls'] = s8_walls
        if heat_execution is not None or absolute_heat_residual_target is not None:
            arguments.update(heat_execution=heat_execution,
                             absolute_heat_residual_target=absolute_heat_residual_target)
        if before_advance is not None:
            before_advance(source, bounds, mesh, solution)
        try:
            accepted = workflow.advance_spatial(source, bounds, mesh, cancel=cancel,
                                                endpoint_checkpoints=endpoint_checkpoints, **arguments)
        except Exception as error:
            # Retain existing graph and mesh only. The original exception
            # and traceback survive; transport is never repeated here.
            if folder:
                try:
                    target = Path(folder)/('joint-advance-failure-%02d.json.gz' % (before_head['intervals']+1))
                    from atlas_tectonics._private.integration.geometry.live_spatial_patch import holder_bytes
                    if _fresh_mode:
                        mesh_part, mesh_bytes = _PUBLISH_MESH.failure_mesh_operand(mesh)
                        parts = dict(error=str(error), closed_graph=solution.graph.record, thermal_mesh=mesh_part)
                        size = holder_bytes(solution.graph)+mesh_bytes
                    else:
                        parts = dict(error=str(error), closed_graph=solution.graph.record, thermal_mesh=mesh.record)
                        size = holder_bytes(solution.graph)+len(mesh._json)
                    _retain_failure(target, budget, size, category='test-joint-advance-failure-encode', **parts)
                    print('Joint advance replay retained:', target.name, flush=True)
                except Exception as capture_error:
                    error.add_note('Joint advance replay capture failed: %s: %s' %
                                   (type(capture_error).__name__, capture_error))
            raise
        if completed_observer is not None:
            completed_observer(accepted)
        # Bound each declared tracer by the inventory this advance transported.
        if _fresh_mode:
            from atlas_tectonics._private.integration.geometry import live_spatial_patch as _POST_TRANSPORT
            with _POST_TRANSPORT.transport_access(accepted.exterior._transport, scope=getattr(owner, '_record_scope', None)) as transported:
                created = {}
                for name in case.get('created_tracers', ()):
                    created.update(created_tracer_bounds(transported, (name,)))
                    _POST_TRANSPORT.release_columns(transported, 'exact_input_stocks')
                projection_report = {name: [float(_q(row['sum_absolute_local_and_binary_residual'])),
                                            float(_q(row['allowed']))]
                    for name, row in sorted(transported['field_errors'].items())}
        else:
            transported = accepted.exterior._transport.record()
            created = created_tracer_bounds(transported, case.get('created_tracers', ()))
        # Keep the first post-publication inspection inside its meter scope.
        import atlas_shared.execution.process_meter as _meter
        from atlas_tectonics._private.integration.heat.meter_policy import HEAT as _meter_policy
        if _fresh_mode:
            import atlas_tectonics._private.integration.heat.check3_recording as _check3_existing_reread
            with _meter.read_scope(budget, _meter_policy, 'producer-re-read-after-publication'), _check3_existing_reread.existing_reread():
                workflow.inspect()
        else:
            with _meter.read_scope(budget, _meter_policy, 'producer-re-read-after-publication'):
                workflow.inspect()
        ids = (accepted.state.result_id, accepted.exterior.state.state_id,
               accepted.collar.source_stage.source_audit.result_id)
        result = dict(interval_id=interval.interval_id, solution_id=solution.solution_id,
            parent_state_id=state.result_id, parent_exterior_state_id=spatial_state.state_id,
            pressure_forcing_id=pressure.forcing_id,
            actual_plate_rates_rad_s=proposal.force_exchange.array('omega_rad_s').tolist(),
            same_parent_proposals=len(fixed_point),
            stream_width_m3=float(width), directed_query_upper_bound=queries,
            native_directed_leaf_limit=native_leaf_limit,
            native_mask_leaf_limit=native_mask_leaf_limit,
            accepted_native_state_id=ids[0], accepted_exterior_state_id=ids[1],
            source_audit_id=ids[2], peak_accounted_bytes=budget.peak_reserved_bytes,
            native_temperature_change_k=float(np.max(np.abs(
                case['native']._fields(accepted.state.native_state)[3]-start_temperature))),
            native_component_mass_change_kg=float(np.max(np.abs(
                accepted.state.native_state.array('component_mass_kg')-state.native_state.array('component_mass_kg')))),
            native_enthalpy_change_j=V._encoded(sum((Q(float(v)) for v in
                accepted.state.native_state.array('enthalpy_j').flat), Q(0))-
                sum((Q(float(v)) for v in state.native_state.array('enthalpy_j').flat), Q(0))),
            accepted_start_pressure_uses_native_state_id=(pressure_record := pressure.descriptor())['native_state_id'],
            accepted_start_pressure_uses_spatial_state_id=pressure_record['spatial_state_id'],
            finite_exchanges=len(exchanges),
            # Measured against the declared bound of each field, in its units.
            transport_projection_error_and_bound=projection_report if _fresh_mode else {
                name: [float(_q(row['sum_absolute_local_and_binary_residual'])),
                       float(_q(row['allowed']))]
                for name, row in sorted(transported['field_errors'].items())},
            geometry_scope=('coarse construction %s only; not physical/thermal spatial accuracy acceptance'
                            % ('32R^3' if 'ale_volume_error_m3' not in case else 'shell-scaled bound')),
            scope='one actual differential publication from accepted fields; coarse geometry, not resolution acceptance')
        if created:
            # Measured against 1e-10 of the inventory actually transported.
            result['created_tracer_projection_error_and_input_bound'] = {
                name: [float(residual), float(bound)] for name, (residual, bound) in sorted(created.items())}
        if workload_account is not None:
            result['force_control'] = force_control.family
            result['conditional_workload'] = workload_account
        if force_control.family == 'equatorial-transform':
            rates = dict(zip(network.plate_ids, proposal.force_exchange.array('omega_rad_s')))
            relative = rates['north']-rates['south']
            # The native source audit is the actual same-solve heating, before
            # advection. The local second index crosses the real equator.
            viscous = source.source_stage.source_audit.array('viscous_heat_source_w_m3').reshape(collar.cells)
            side_power = [float(np.sum(viscous[:, j, :]))/8 for j in range(2)]
            result['force_control'] = force_control.family
            result['relative_equatorial_slip_m_s_at_radius10'] = 10*abs(float(relative[2]))
            result['side_viscous_power_w'] = side_power
            result['stream_reference'] = 'relative tangential y-cut transport17/4*abs(deltaOmega)*dt; no normal equator sweep'
        folder = os.environ.get('ATLAS_FOCUSED_ARTIFACT_DIR')
        if folder:
            target = Path(folder)/('differential-interval-%02d.json' % (before_head['intervals']+1))
            with target.open('x', encoding='utf-8', newline='\n') as stream:
                json.dump(result, stream, sort_keys=True, indent=2, allow_nan=False)
                stream.write('\n')
        print('ACTUAL_DIFFERENTIAL_JOINED', json.dumps(result, sort_keys=True), flush=True)
        return result


def joined_derivation(fresh):
    return dict(schema='atlas.private.joined-interface.v1', source=__file__,
                route='fresh' if fresh else 'migrated',
                end_mesh='scoped' if fresh else 'plain',
                existing_reread=fresh, scoped_transport=fresh,
                cancellation_scope='Actual advance callback',
                failure_transport_repeated=False, max_partition_components_default=None)
