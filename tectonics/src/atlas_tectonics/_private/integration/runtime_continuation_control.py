from fractions import Fraction as Q

from pathlib import Path

import json

import os

from atlas_tectonics._fixtures.tests.i04_differential_modes import ORIGINAL_CONTROL

from atlas_tectonics.integration.geometry import differential_trace as T

from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics._private.integration.coupling.initial_pressure_force import prepared_pressure_driving

from atlas_tectonics.integration.geometry import differential_geometry as G

from atlas_tectonics._validation import TectonicsError

def _current_trace(number, *args, **kwargs):
    """The refreshed current-state trace; a refusal keeps its bounded operands.

    Geometry attaches the support, query and unmet measure to the error. They
    are written only on failure and only where the focused artifact folder is
    declared, under a name of this stage, and never replace the refusal.
    """
    try:
        return T.PreparedDifferentialTrace(*args, **kwargs)
    except Exception as error:
        folder = os.environ.get('ATLAS_FOCUSED_ARTIFACT_DIR')
        for attribute, name in (('component_volume_failure', 'component-volume-failure'),
                                ('component_moment_failure', 'component-moment-failure'),
                                ('physical_measure_failure', 'physical-measure-failure')):
            diagnostic = getattr(error, attribute, None)
            if diagnostic is not None and folder:
                try:
                    with (Path(folder)/('continuation-%s-%02d.json' % (name, number))).open(
                            'x', encoding='utf-8', newline='\n') as stream:
                        json.dump(diagnostic, stream, sort_keys=True, indent=2, allow_nan=False)
                        stream.write('\n')
                except Exception as capture_error:
                    error.add_note('Trace failure capture (%s) failed: %s' % (name, capture_error))
        raise

def _retain_trace_inputs(number, partition, volume_map, arguments, budget, *, name='continuation-trace-inputs',
                         scope='inputs of a prepared current-state differential continuation trace'):
    """Inputs of a differential trace, kept for offline replay of EVERY contact query.

    Written only where the focused artifact folder is declared, before the
    trace is built, so that a refusal of any contact can be replayed without
    the workflow (tools/replay_trace_contacts.py). Encoded on the shared
    budget like the other captures. Diagnostic evidence from already issued
    records; never an issued record itself.
    """
    from atlas_shared.execution.profiling import diagnostic_captures_enabled
    folder = os.environ.get('ATLAS_FOCUSED_ARTIFACT_DIR')
    if not folder or not diagnostic_captures_enabled():
        return
    if getattr(partition, '_compact', None) is not None:
        from atlas_tectonics._private.integration.geometry.partition_routing_patch import retain_compact_trace
        return retain_compact_trace(number, partition, volume_map, arguments, budget, name=name, scope=scope)
    from atlas_tectonics._private.integration.runtime_joined_control import _retain_failure
    size = len(partition._json)+sum(len(support._json) for support in partition.supports)+len(volume_map._record)+4096
    if number is None:
        number = 1+sum(1 for _ in Path(folder).glob(name+'-*.json.gz'))
    try:
        _retain_failure(Path(folder)/('%s-%02d.json.gz' % (name, number)), budget, size,
            category='test-'+name+'-encode', scope=scope,
            partition=partition.record, supports=lambda: [support.record() for support in partition.supports],
            volume_map=volume_map.record, arguments=arguments)
    except Exception as error:
        # Retention is diagnostic: a file already present, a budget refusal
        # of the encoding or a write error never decides the workflow's result.
        print('Trace inputs not retained (%s):' % name, type(error).__name__, error, flush=True)

def _retain_trace_failure(error, name):
    """The refused query of a trace, written beside the other captures where the folder is declared."""
    folder = os.environ.get('ATLAS_FOCUSED_ARTIFACT_DIR')
    diagnostic = getattr(error, 'component_moment_failure', None)
    if diagnostic is None or not folder:
        return
    try:
        number = 1+sum(1 for _ in Path(folder).glob(name+'-*.json'))
        with (Path(folder)/('%s-%02d.json' % (name, number))).open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(diagnostic, stream, sort_keys=True, indent=2, allow_nan=False)
            stream.write('\n')
    except Exception as capture_error:
        error.add_note('Trace failure capture (%s) failed: %s' % (name, capture_error))


def continuation_pressure_force(case, workflow, prepared_control, *, force_control=ORIGINAL_CONTROL,
                                endpoint_checkpoints=None,
                                pressure_max_leaves=4096, current_trace_max_leaves=64):
    """Call prepared_control while the refreshed force/trace contexts are live.

    The callback receives driver, pressure, datum, current, partition,
    prior_interval, network, state, spatial_state, owner and provenance, and for
    a control that declares interval-predictor proposals their factory. It may
    propose/certify/publish the next interval, but this factory never does so.
    The actual current state arguments must replace the initial case['state']
    and owner.initial_state in the caller's next PreparedDifferentialIteration.
    """
    budget = case['budget']
    before = workflow.inspect()
    state, spatial_state = workflow.state, workflow.exterior_state
    current, partition, prior = (workflow.current_geometry, workflow.differential_partition,
                                 workflow.differential_interval)
    owner = workflow._exterior_owner
    # endpoint_network is issued GEOMETRY ONLY. No old SphereState/material
    # shadow is constructed around it, and no support is resampled from it.
    network = prior.endpoint_network
    start = network.time_s
    duration = force_control.duration(case)  # Same frozen initial workload, not updated from solved rates/heat.
    end = start+duration
    if Q(end)-Q(start) != Q(duration):
        raise TectonicsError('current force continuation clock cannot represent its interval duration')
    # One funded read of the geometry for the pressure step and the current trace.
    with G._OwnedDecode(current, budget, category='continuation-geometry-record') as (geo, release_geo):
        resolved = force_control.resolve(network)
        interval = network.step, network.step+1, start, end
        trace_number = before['intervals']+1
        from atlas_tectonics._private.integration.funding_transfer import for_workflow
        _funding_transfer = for_workflow(workflow)

        def _trace(*args, **kwargs):
            _retain_trace_inputs(trace_number, partition, case['volume_map'],
                dict(plate_ids=list(kwargs['plate_ids']), endpoint=kwargs['endpoint'],
                     open_side=kwargs['open_side'], max_moment_width=V._encoded(kwargs['max_moment_width']),
                     max_volume_width=V._encoded(Q(kwargs['max_volume_width'])),
                     max_leaves=kwargs['max_leaves']), budget)
            return _current_trace(trace_number, *args, **kwargs)

        # Transfer the only record reference so the driver can release it before the callback.
        decoded_geometry = [geo, release_geo]
        del geo, release_geo
        with prepared_pressure_driving(case, network=network, current=current, partition=partition,
                state=state, spatial_state=spatial_state, exterior_parent_state_id=state.result_id,
                interval=interval, force_control=force_control, resolved=resolved,
                pressure_max_leaves=pressure_max_leaves, trace_max_leaves=current_trace_max_leaves,
                endpoint_checkpoints=endpoint_checkpoints, decoded_geometry=decoded_geometry,
                _runtime_funding_transfer=_funding_transfer, trace_builder=_trace) as ctx:
            pressure, prepared, datum = ctx['pressure'], ctx['prepared'], ctx['datum']
            provenance = dict(scope='prepared current-state differential continuation, not an accepted next interval',
                workflow_id=workflow.workflow_id, accepted_head=before['head'],
                parent_state_id=state.result_id, native_state_id=state.native_state.result_id,
                spatial_state_id=spatial_state.state_id, prior_interval_id=prior.interval_id,
                partition_id=partition.partition_id, current_geometry_id=current.geometry_id,
                network_id=network.network_id, interval=list(interval),
                pressure_id=pressure.forcing_id, forcing_id=ctx['forcing'].forcing_id,
                exterior_prepared_id=prepared.prepared_id,
                authored=dict(torque_n_m=ctx['torques'], basal_drag_pa_s_m=ctx['drag'],
                    basal_drag_radius_m=prepared.basal_drag_radius_m,
                    reservoir_pressure_pa=float(ctx['p0']),
                    reservoir_gradient_pa_m=[float(v) for v in ctx['gradient_pa_m']],
                    extra_body_force_n_m3=0., extra_heat_source_w_m3=0., datum=datum.record(),
                    angular_subspace=force_control.constraint_source,
                    **({'reservoir_origin_world_m': [float(v) for v in ctx['origin_world_m']]}
                       if 'reservoir_pressure' in case else {})),
                updated=['native and positioned exterior component mass, enthalpy and EOS density',
                    'actual accepted boundary/ownership masks and current network drag geometry',
                    'pressure torque and source-bound physical Q2 trace'],
                constitutive='prototype supplies geometry/reference only; next actual mechanics refreshes retained T/history',
                source_role='immutable funding coverage/identity only; no initial field or finite-stock refill')
            return prepared_control(driver=ctx['driver'], pressure=pressure, datum=datum,
                current=current, partition=partition, prior_interval=prior, network=network,
                state=state, spatial_state=spatial_state, owner=owner, provenance=provenance, **ctx['extra'])
