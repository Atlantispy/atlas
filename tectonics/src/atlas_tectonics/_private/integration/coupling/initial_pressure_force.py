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

from atlas_tectonics.integration.geometry import wall_measures as W

from atlas_tectonics.integration.coupling.pressure_coupling import radial_gravity_field

from atlas_tectonics.integration.coupling.radial_pressure import RadialDatum

from atlas_tectonics.regional.execution3d import PreparedRegionalStokes3D, SIDES


def pressure_torque_width_n_m(layer):
    """Differential-pressure torque width for a radial layer (#114, torque r2).

    Hydrostatic wall torque grows as loaded outer radius^2 x shell depth^2 (rho_m=1.1
    and g=1.0 are fixed on seeded worlds; a world varying them must carry rho*g). The
    legacy R=10, depth 0..3 world keeps exactly 1/4 N m.
    """
    return Q(1, 4)*(layer.radius_m-layer.top_depth_m)**2*(layer.bottom_depth_m-layer.top_depth_m)**2/900


def trace_moment_width(native):
    """Q2 trace moment width scaled by the smallest native cell face area (#114, post-ALE item 1).

    Enclosure rounding and pose error grow with face area. The legacy 1 m, 2x2x2 box
    (1/4 m2 faces) keeps exactly 1e-24.
    """
    # shortcut: moving trace keeps the legacy 1 s reference time; revisit as a scientific decision if a future world uses longer dt
    edges = tuple(Q(length)/n for length, n in zip(native.lengths_m, native.cells, strict=True))
    return Q(1, 10**24)*min(edges[0]*edges[1], edges[0]*edges[2], edges[1]*edges[2])*4

def check_initial_pressure_force(test, case, current, partition, spatial_state, *, prepared_control=None,
                                 force_control=ORIGINAL_CONTROL, pressure_max_leaves=4096,
                                 initial_trace_max_leaves=64, endpoint_checkpoints=None):
    """Use actual current material, not a forged port or a reconstructed mean.

    Returns the actual same-parent source/flow proposal and reconstructed force
    exchange. No accepted clock, finite stock or store is mutated here.
    An explicit test-only prepared_control may instead consume these live
    prepared objects for the joined acceptance harness. It replaces the
    preliminary source proposal, so that harness does not re-solve it first.
    Explicit leaf keywords change work ceilings only; physical/error limits
    and omitted-keyword behaviour remain the retained control's declarations.
    """
    sphere, moving = case['source'][:2]
    budget, native, collar = case['budget'], case['native'], case['collar']
    state, funding = case['state'], case['funding']
    force_control.validate_case(case)
    test.assertIs(type(current), G.CurrentGeometry)
    test.assertEqual(partition.record()['current_geometry_id'], current.geometry_id)
    datum = RadialDatum(10., 1., 1., 7., 1.1, 0.,
        'synthetic constant-magnitude radial gravity; zero outer load; fixed support sphere')
    if 'radial_datum' in case:  # a seeded world's radius and support sphere; the line above stays a derivation anchor
        from dataclasses import replace as _replace
        datum = _replace(datum, reference_radius_m=case['radial_datum'][0], support_radius_m=case['radial_datum'][1])
    with PreparedRegionalStokes3D(native.cells, native.lengths_m, native._cs.viscosity_pa_s,
            native._pattern, scales=native._ms, reference_viscosity_pa_s=native._cs.viscosity_pa_s,
            frame_id=native._frame, vertical_datum=native._datum, material_source=native.plan_id,
            method='direct', physical_mean_pressure_pa=None, budget=budget,
            **native._pressure_reference_args) as prototype:
        reservoir = P.prescribe_reservoir_pressure(funding, collar, prototype,
            pressure_at_origin_pa=Q(5), gradient_pa_m=(0, 0, 0), origin_world_m=(0, 0, 0),
            source='synthetic explicit5Pa finite-compartment boundary pressure', budget=budget)
        layer = V.RadialLayer(*case.get('radial_layer', (10, 0, 3)), budget=budget)
        torque_width = pressure_torque_width_n_m(layer)
        force = P.differential_pressure_forcing(sphere, sphere.network, current, funding,
            collar, state, spatial_state, prototype, datum, reservoir, source_moving=moving,
            supports=partition.supports, exterior_parent_state_id=sphere.state_id,
            max_torque_width_n_m=torque_width, max_operator_error=Q(1, 10**20),
            max_leaves=pressure_max_leaves, budget=budget, endpoint_checkpoints=endpoint_checkpoints)
        report = force.descriptor()
        test.assertEqual(report['native_state_id'], state.native_state.result_id)
        test.assertEqual(report['spatial_state_id'], spatial_state.state_id)
        # Axisymmetric hemisphere densities need not exert any axial torque;
        # the transform is driven by the separately authored tangential loads.
        boundary = force_control.boundary(sphere.network)
        plates = boundary.left_plate_id, boundary.right_plate_id
        forcing = F.authored_forcing(sphere.network, force_control.torques(sphere.network), drag=.001)
        prepared = D.prepare(sphere.network, forcing)
        duration = force_control.duration(case)
        exterior = D.balance(sphere.network, forcing, prepared=prepared,
            parent_state_id=sphere.state_id, interval=(0, 1, 0., duration))
        basis, global_basis = force_control.basis(sphere.network, plates)
        with T.PreparedDifferentialTrace(prototype, case['volume_map'], current, layer,
                network=sphere.network, plate_ids=plates, endpoint='current', open_side='z0',
                max_moment_width=trace_moment_width(native), max_volume_width=0,
                max_leaves=initial_trace_max_leaves, budget=budget,
                component_partition=partition, endpoint_checkpoints=endpoint_checkpoints) as trace, \
             T.DifferentialPlateBoundaryLift(sphere.network, prototype, case['volume_map'], trace,
                boundary.boundary_id, angular_rate_basis=basis, map_source='actual complete material component masks',
                constraint_source=force_control.constraint_source,
                max_l2_error_squared=10000, max_work_error=10000, budget=budget) as lift, \
             R.PreparedRegionalDriving(sphere.network, forcing, exterior, prepared, lift, budget=budget,
                differential_pressure=force, pressure_native=prototype,
                global_angular_rate_basis=global_basis,
                global_constraint_source=force_control.constraint_source) as driver:
            if prepared_control is not None:
                extra = {}
                if force_control.interval_predictor_proposals:
                    from atlas_tectonics._private.integration.runtime_interval_predictor import interval_predictor
                    extra['predictor'] = interval_predictor(case, network=sphere.network, current=current,
                        prototype=prototype, forcing=forcing, exterior=exterior, prepared=prepared, pressure=force,
                        plates=plates, boundary=boundary, basis=basis, global_basis=global_basis,
                        force_control=force_control, endpoint_checkpoints=endpoint_checkpoints)
                return prepared_control(driver=driver, pressure=force, datum=datum, **extra)
            tractions = {side: (force.array('reservoir_native_traction_pa') if side == 'z0'
                                else np.zeros_like(prototype.coordinates(side))) for side in SIDES}
            stage = collar.source_flow_stage(state, duration, velocity_m_s=0., dynamic_traction_pa=tractions,
                gravity_m_s2=radial_gravity_field(collar, datum, budget=budget), additional_body_force_n_m3=0.,
                driving_source=driver.driving_id, heat_source_w_m3=0., heat_source='no extra heat',
                coupling=driver.coupling())
            result = driver.reconstruct(stage.source_stage.initial_mechanics,
                parent_state_id=state.native_state.result_id, time_s=0.)
            checked = result.exchange.descriptor()
            test.assertEqual(checked['driving']['differential_pressure_partition']['forcing']['forcing_id'], force.forcing_id)
            return dict(stage=stage, force=result.exchange, pressure=force, datum=datum)
