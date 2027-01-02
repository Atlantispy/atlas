from contextlib import contextmanager, nullcontext
from fractions import Fraction as Q

import numpy as np

from atlas_tectonics._fixtures.tests import i04_fixtures as F

from atlas_tectonics._fixtures.tests.i04_differential_modes import ORIGINAL_CONTROL

from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.geometry import differential_pressure as P

from atlas_tectonics.integration.geometry import differential_trace as T

from atlas_tectonics.integration.coupling import driving as D

from atlas_tectonics.integration.coupling import regional_driving as R

from atlas_tectonics.integration.geometry import volume as V


from atlas_tectonics.integration.coupling.pressure_coupling import radial_gravity_field

from atlas_tectonics.integration.coupling.radial_pressure import RadialDatum

from atlas_tectonics.regional.execution3d import PreparedRegionalStokes3D, SIDES


def pressure_torque_width_n_m(layer, *, density_kg_m3=Q(11, 10), gravity_m_s2=Q(1),
                              alpha_per_k=Q(1, 50), delta_t_k=Q(1, 2)):
    """Differential-pressure torque width for a radial layer (#114, torque r2; #145).

    Hydrostatic wall torque grows as rho*g*alpha*dT*(loaded outer radius)^2*(shell depth)^2.
    Default legacy/seeded parameters (1.1, 1.0, 0.02, 0.5) keep the R=10, depth 0..3 world
    at exactly 1/4 N m and the R=100, depth 20..50 world at 1600 N m.
    """
    ref = Q(11, 10)*Q(1)*Q(1, 50)*Q(1, 2)
    scale = Q(density_kg_m3)*Q(gravity_m_s2)*Q(alpha_per_k)*Q(delta_t_k)/ref
    return Q(1, 4)*(layer.radius_m-layer.top_depth_m)**2*(layer.bottom_depth_m-layer.top_depth_m)**2/900*scale


def trace_moment_width(native, *, duration_s=Q(1)):
    """Q2 trace moment width scaled by the smallest native cell face area and time span.

    Static traces (endpoint='current') use duration_s=1 (m^2). Durations below 1 s
    clamp to 1 s so moving traces keep w/(A*max(1, dt)) = 4e-24 (#145).
    """
    edges = tuple(Q(length)/n for length, n in zip(native.lengths_m, native.cells, strict=True))
    return Q(1, 10**24)*min(edges[0]*edges[1], edges[0]*edges[2], edges[1]*edges[2])*4*max(Q(1), Q(duration_s))


def reservoir_pressure_inputs(case, funding, collar, budget):
    """Return (p0, gradient_pa_m, origin_world_m, source) for prescribe_reservoir_pressure.

    Legacy and default seeded worlds keep the constant 5 Pa law. Worlds declaring
    ``case['reservoir_pressure']`` derive the box-base centre from collar.box_geometry()
    and the radial hydrostatic gradient from the funded chart basis (not chart.origin_m).
    """
    spec = case.get('reservoir_pressure')
    if spec is None:
        return Q(5), (0, 0, 0), (0, 0, 0), 'synthetic explicit5Pa finite-compartment boundary pressure'
    chart0 = V.CartesianCell.from_record(funding.descriptor()['cell_geometries'][0], budget=budget)
    box = collar.box_geometry()
    base_local = ((box.lower_m[0]+box.upper_m[0])/2, (box.lower_m[1]+box.upper_m[1])/2, box.lower_m[2])
    origin_world_m = tuple(box.origin_m[i]+sum(box.basis[i][j]*base_local[j] for j in range(3)) for i in range(3))
    gradient_pa_m = tuple(-spec['density_kg_m3']*spec['gravity_m_s2']*chart0.basis[i][2] for i in range(3))
    return spec['pressure_at_origin_pa'], gradient_pa_m, origin_world_m, spec['source']


def _pressure_prototype(native, budget):
    """Direct-plan geometry and pressure identity only. Evolution owns the actual solve."""
    return PreparedRegionalStokes3D(native.cells, native.lengths_m, native._cs.viscosity_pa_s,
            native._pattern, scales=native._ms, reference_viscosity_pa_s=native._cs.viscosity_pa_s,
            frame_id=native._frame, vertical_datum=native._datum, material_source=native.plan_id,
            # Keep 'direct' in the plan identity even though the prototype builds no solver.
            method='direct', physical_mean_pressure_pa=None, budget=budget,
            _pressure_prototype=True, **native._pressure_reference_args)


@contextmanager
def prepared_pressure_driving(case, *, network, current, partition, state, spatial_state,
                              exterior_parent_state_id, interval, force_control, resolved,
                              pressure_max_leaves, trace_max_leaves,
                              endpoint_checkpoints=None,
                              decoded_geometry=None, _runtime_funding_transfer=None,
                              trace_builder=None, include_predictor=True):
    """Build pressure forcing, current Q2 trace, lift, driving and optional predictor once."""
    sphere = case['source'][0]
    budget, native, collar, funding = (case[k] for k in ('budget', 'native', 'collar', 'funding'))
    boundary, basis, global_basis = resolved
    plates = boundary.left_plate_id, boundary.right_plate_id
    datum = RadialDatum(10., 1., 1., 7., 1.1, 0.,
        'synthetic constant-magnitude radial gravity; zero outer load; fixed support sphere')
    if 'radial_datum' in case:  # a seeded world's radius and support sphere; the line above stays a derivation anchor
        from dataclasses import replace as _replace
        datum_spec = case['radial_datum']
        datum = datum_spec if isinstance(datum_spec, RadialDatum) else _replace(
            datum, reference_radius_m=datum_spec[0], support_radius_m=datum_spec[1])
    with _pressure_prototype(native, budget) as prototype:
        # This is the SAME externally authored pressure, not a hydrostatic
        # profile inferred from depleted/mixed reservoir stocks or locations.
        p0, gradient_pa_m, origin_world_m, pressure_source = reservoir_pressure_inputs(case, funding, collar, budget)
        reservoir = P.prescribe_reservoir_pressure(funding, collar, prototype,
            pressure_at_origin_pa=p0, gradient_pa_m=gradient_pa_m, origin_world_m=origin_world_m,
            source=pressure_source, budget=budget,
            _runtime_funding_transfer=_runtime_funding_transfer)
        layer = V.RadialLayer(*case.get('radial_layer', (10, 0, 3)), budget=budget)
        torque_width = pressure_torque_width_n_m(layer, **case.get('torque_width_args', {}))
        with (G._OwnedDecode(current, budget, category='initial-geometry-record')
              if decoded_geometry is None else nullcontext()) as owned:
            if owned is None:
                geometry_record, release_geometry = decoded_geometry
                decoded_geometry.clear()
            else:
                geometry_record, release_geometry = owned
                owned = None
            pressure = P.differential_pressure_forcing(sphere, network, current, funding,
                collar, state, spatial_state, prototype, datum, reservoir,
                geometry_record=geometry_record, supports=partition.supports, endpoint='end',
                exterior_parent_state_id=exterior_parent_state_id, max_torque_width_n_m=torque_width,
                max_operator_error=Q(1, 10**20), max_leaves=pressure_max_leaves, budget=budget,
                _runtime_funding_transfer=_runtime_funding_transfer,
                endpoint_checkpoints=endpoint_checkpoints)
            # Axisymmetric hemisphere densities need not exert any axial torque;
            # the transform is driven by the separately authored tangential loads.
            torques = force_control.torques(network, boundary=boundary)
            drag = case.get('basal_drag_pa_s_m', .001)
            forcing = F.authored_forcing(network, torques, drag=drag)
            prepared = D.prepare(network, forcing)
            exterior = D.balance(network, forcing, prepared=prepared,
                parent_state_id=exterior_parent_state_id, interval=interval)
            moment_width = trace_moment_width(native)
            make_trace = T.PreparedDifferentialTrace if trace_builder is None else trace_builder
            with make_trace(prototype, case['volume_map'], current, layer,
                    geometry_record=geometry_record, network=network, plate_ids=plates,
                    endpoint='current', open_side='z0', max_moment_width=moment_width,
                    max_volume_width=0, max_leaves=trace_max_leaves,
                    component_partition=partition, endpoint_checkpoints=endpoint_checkpoints,
                    budget=budget) as trace, \
                 T.DifferentialPlateBoundaryLift(network, prototype, case['volume_map'], trace,
                    boundary.boundary_id, angular_rate_basis=basis,
                    map_source='actual complete material component masks',
                    constraint_source=force_control.constraint_source,
                    **T.REPORT_ONLY_TRACE_LIMITS, budget=budget) as lift, \
                 R.PreparedRegionalDriving(network, forcing, exterior, prepared, lift, budget=budget,
                    differential_pressure=pressure, pressure_native=prototype,
                    global_angular_rate_basis=global_basis,
                    global_constraint_source=force_control.constraint_source) as driver:
                geometry_record = None
                release_geometry()
                extra = {}
                if include_predictor and force_control.interval_predictor_proposals:
                    from atlas_tectonics._private.integration.runtime_interval_predictor import interval_predictor
                    extra['predictor'] = interval_predictor(case, network=network, current=current,
                        prototype=prototype, forcing=forcing, exterior=exterior, prepared=prepared,
                        pressure=pressure, plates=plates, boundary=boundary, basis=basis,
                        global_basis=global_basis, force_control=force_control,
                        endpoint_checkpoints=endpoint_checkpoints)
                yield dict(driver=driver, pressure=pressure, datum=datum, prototype=prototype,
                           forcing=forcing, prepared=prepared, torques=torques, drag=drag,
                           p0=p0, gradient_pa_m=gradient_pa_m, origin_world_m=origin_world_m,
                           extra=extra)


def check_initial_pressure_force(case, current, partition, spatial_state, *, prepared_control=None,
                                 force_control=ORIGINAL_CONTROL, pressure_max_leaves=4096,
                                 initial_trace_max_leaves=64, endpoint_checkpoints=None):
    """Use actual current material, not a forged port or a reconstructed mean.

    Returns the actual same-parent source/flow proposal and reconstructed force
    exchange. No accepted clock, finite stock or store is mutated here.
    The interval driver passes prepared_control to consume the live objects
    directly and avoid solving a preliminary source proposal.
    Explicit leaf keywords change work ceilings only; physical/error limits
    and omitted-keyword behaviour remain the retained control's declarations.
    """
    sphere = case['source'][0]
    resolved = force_control.resolve(sphere.network)
    force_control.validate_case_scale(case)
    duration = force_control.duration(case)
    state = case['state']
    with prepared_pressure_driving(case, network=sphere.network, current=current, partition=partition,
            state=state, spatial_state=spatial_state, exterior_parent_state_id=sphere.state_id,
            interval=(0, 1, 0., duration), force_control=force_control, resolved=resolved,
            pressure_max_leaves=pressure_max_leaves, trace_max_leaves=initial_trace_max_leaves,
            endpoint_checkpoints=endpoint_checkpoints, include_predictor=prepared_control is not None) as ctx:
        driver, force, datum = ctx['driver'], ctx['pressure'], ctx['datum']
        if prepared_control is not None:
            return prepared_control(driver=driver, pressure=force, datum=datum, **ctx['extra'])
        prototype, collar, budget = ctx['prototype'], case['collar'], case['budget']
        tractions = {side: (force.array('reservoir_native_traction_pa') if side == 'z0'
                            else np.zeros_like(prototype.coordinates(side))) for side in SIDES}
        stage = collar.source_flow_stage(state, duration, velocity_m_s=0., dynamic_traction_pa=tractions,
            gravity_m_s2=radial_gravity_field(collar, datum, budget=budget), additional_body_force_n_m3=0.,
            driving_source=driver.driving_id, heat_source_w_m3=0., heat_source='no extra heat',
            coupling=driver.coupling())
        result = driver.reconstruct(stage.source_stage.initial_mechanics,
            parent_state_id=state.native_state.result_id, time_s=0.)
        return dict(stage=stage, force=result.exchange, pressure=force, datum=datum)
