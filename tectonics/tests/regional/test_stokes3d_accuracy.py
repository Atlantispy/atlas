"""#76. Manufactured 3D Stokes solutions and regional accuracy measurements."""
import argparse
import json
import math
import time
import unittest
from unittest import mock

import numpy as np
from numpy.testing import assert_allclose
from scipy import sparse
from scipy.sparse.linalg import spsolve

from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_shared.execution.world_spec import validate_world_spec
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics._private.regional import runtime_regional_source as source_fixture
from atlas_tectonics.integration._column import R
from atlas_tectonics.integration.coupling import radial_strength as strength
from atlas_tectonics.integration.coupling.radial_strength import CreepLaw
from atlas_tectonics.materials.constitutive import strain_rate_invariant
from atlas_tectonics.regional.elements3d import _shape
from atlas_tectonics.regional.execution import RegionalMechanicsScales

from tests.fixtures.seeded_world_fixtures import world
from tests.fixtures.regional_execution3d_fixtures import (
    _RegionalExecutionAssertions, _process_memory, pattern, prepare, quadrature, request, solve, zeros,
)


def _smooth(points, contrast, *, velocity_only=False):
    """Divergence-free trigonometric field with log-linear viscosity."""
    pi = np.pi
    z = points[..., 2]
    sx, sy, sz = np.moveaxis(np.where(points == 1, 0., np.sin(pi*points)), -1, 0)
    cx, cy, cz = np.moveaxis(np.cos(pi*points), -1, 0)
    u = np.stack((sx*cy*cz, cx*sy*cz, -2*cx*cy*sz), axis=-1)
    if velocity_only:
        return u
    slope = math.log(contrast)/1.8*np.array([1., .5, -.3])
    eta = np.exp(points @ slope)
    p = u[..., 0]+1-z
    dp = pi*np.stack((cx*cy*cz, -sx*sy*cz, -sx*cy*sz), axis=-1)
    dp[..., 2] -= 1
    # (grad u + grad u.T) grad(log eta), using the symmetric off-diagonals.
    a, b, c = slope
    xy, xz, yz = -2*sx*sy*cz, sx*cy*sz, cx*sy*sz
    d = cx*cy*cz
    product = pi*np.stack((2*d*a+xy*b+xz*c, xy*a+2*d*b+yz*c, xz*a+yz*b-4*d*c), axis=-1)
    force = dp+eta[..., None]*(3*pi**2*u-product)
    return u, p, eta, force


def _jump(points, contrast, *, velocity_only=False):
    """At x=1/2 the pressure jumps but normal and shear traction agree."""
    pi = np.pi
    x, _, z = np.moveaxis(points, -1, 0)
    eta = np.where(x < .5, 1., contrast)
    a = pi*(x-.5)
    phi = np.sin(a)/pi+(np.cos(a)-1)/eta
    derivative = np.cos(a)-pi*np.sin(a)/eta
    sz, cz = np.sin(pi*z), np.cos(pi*z)
    u = np.stack((phi*cz, np.zeros_like(x), -derivative*sz/pi), axis=-1)
    if velocity_only:
        return u
    p = 2*eta*derivative*cz+np.cos(pi*x)*sz
    # phi'' + pi^2 phi = -pi^2/eta on both sides.
    force = np.stack((-pi**2*cz-pi*np.sin(pi*x)*sz, np.zeros_like(x),
                      -4*pi*eta*derivative*sz+pi*np.cos(pi*x)*cz), axis=-1)
    return u, p, eta, force


def _flow(result, weights, eta, budget):
    data = result.descriptor()
    g = result.array('velocity_gradient_s_inv')
    div = np.trace(g, axis1=-2, axis2=-1)
    shear = strain_rate_invariant((g+g.swapaxes(-1, -2))/2-div[..., None, None]*np.eye(3)/3,
                                  budget=budget)
    shear_norm = np.sqrt(np.sum(weights*shear**2))
    dissipation = data['power_w']['viscous_dissipation']
    div_norm = data['quadrature_divergence_l2']  # all comparison plans use unit scales
    return dict(linear_relative_residual=data['linear_relative_residual'],
                iterations=data['krylov_iterations'], quadrature_divergence_l2=div_norm,
                max_cell_outflow_m3_s=float(np.max(abs(div @ weights))),
                div_rms_over_shear_rms=float(div_norm/shear_norm) if shear_norm else None,
                viscous_dissipation_w=dissipation,
                volumetric_fraction=float(np.sum((2/3)*eta*div**2*weights)/dissipation) if dissipation else None)


def _velocity_l2(diff, weights):
    return float(np.sqrt(np.sum(weights*np.sum(diff**2, axis=-1))))


def _errors(mesh, result, velocity, pressure, *, closed):
    w = mesh.quadrature_weights
    if 'physical_pressure_q_pa' in result.array_names:
        field = result.array('physical_pressure_q_pa')
    else:
        field = result.array('physical_pressure_pa')[mesh.pressure_cells] @ mesh._shape_p.T
    if closed:
        pressure = pressure-np.sum(pressure*w)/(mesh.nc*np.sum(w))
    diff = result.array('velocity_q_m_s')-velocity
    pressure_l2 = float(np.sqrt(np.sum(w*(field-pressure)**2)))
    reference_l2 = float(np.sqrt(np.sum(w*pressure**2)))
    return dict(velocity_l2=_velocity_l2(diff, w),
                pressure_l2=pressure_l2, pressure_reference_l2=reference_l2,
                pressure_relative_l2=pressure_l2/reference_l2)


def _manufactured(n, space, *, budget, method='direct', contrast=10, closed=False, field=_smooth,
                  mutant=False):
    cells = (n, 2, n) if field is _jump else (n, n, n)
    u, p, eta, force = field(quadrature(cells), contrast)
    sides, traction = pattern(), zeros()
    if not closed:
        sides['z0'] = ('traction',)*3
    with prepare(cells=cells, eta=eta, boundary=sides, pressure_space=space, budget=budget,
                 physical_mean_pressure_pa=0. if closed else None, method=method) as plan:
        if not closed:
            x, y, _ = np.moveaxis(plan.coordinates('z0'), -1, 0)
            t = traction['z0'] = np.zeros((*x.shape, 3))
            if field is _smooth:
                # At z=0 both shear components vanish and sigma_zz = -4*pi*eta*cos(x*pi)*cos(y*pi)-p.
                viscosity = np.exp(math.log(contrast)/1.8*(x+.5*y))
                t[..., 2] = 1+np.cos(np.pi*y)*(np.sin(np.pi*x)+4*np.pi*viscosity*np.cos(np.pi*x))
            else:
                # -sigma_zz = p + 2 eta phi' at z=0.
                a = np.pi*(x-.5)
                t[..., 2] = 4*(np.where(x < .5, 1., contrast)*np.cos(a)-np.pi*np.sin(a))
        result = solve(plan, force, field(plan.coordinates('velocity'), contrast, velocity_only=True), traction)
        row = _flow(result, plan._mesh.quadrature_weights, eta, budget)
        row.update(_errors(plan._mesh, result, u, p, closed=closed))
        if mutant:
            wrong = result.array('velocity_q_m_s')+[.1, 0., 0.]
            row['mutant_l2'] = _velocity_l2(wrong-u, plan._mesh.quadrature_weights)
        return row, result


def _endpoint(budget):
    """Small seeded transform. Use the actual constrained projector and FE reaction."""
    from atlas_tectonics._private.integration.coupling.initial_pressure_force import trace_moment_width
    from atlas_tectonics._private.integration.geometry.runtime_spatial_fixture import initial_partition
    from atlas_tectonics._private.integration.heat.runtime_radial_fixture import differential_fixture_for_world
    from atlas_tectonics.integration.geometry.differential_trace import PreparedDifferentialTrace
    from atlas_tectonics.integration.geometry.volume import RadialLayer
    from atlas_tectonics.integration.geometry.wall_measures import _decode

    with differential_fixture_for_world(validate_world_spec(world(plates=2)), budget=budget,
                                         pressure_space='q1-p0') as case:
        current, partition = initial_partition(case, max_components=4096)
        network = case['source'][0].network
        edge = case['force_control'].boundary(network)
        native = case['native']
        layer = RadialLayer(*case['radial_layer'], budget=budget)
        with prepare(cells=native.cells, lengths=native.lengths_m, boundary=native._pattern,
                     frame_id=native._frame, vertical_datum=native._datum, material_source=native.plan_id,
                     pressure_space='q1-p0', physical_mean_pressure_pa=None, method='direct', budget=budget) as plan, \
             PreparedDifferentialTrace(plan, case['volume_map'], current, layer, network=network,
                 plate_ids=(edge.left_plate_id, edge.right_plate_id), endpoint='current', open_side='z0',
                 max_moment_width=trace_moment_width(native), max_volume_width=0, max_leaves=64,
                 budget=budget, component_partition=partition) as trace:
            rates = np.array([[0., 0., .001], [0., 0., -.001]])
            result = solve(plan, velocity=trace.velocity(rates))
            audit = trace.error_and_work(rates, result.array('velocity_constraint_reaction_n'),
                max_l2_error_squared=10000, max_work_error=10000, actual_velocity_m_s=result.array('velocity_m_s'))
            return dict(l2_squared_m4_s2_bounds=[float(_decode(x)) for x in audit['l2_error_squared_bounds']],
                        work_bound_w=math.sqrt(_decode(audit['work_error_squared_upper'])),
                        torques_n_m=audit['projected_plate_torque_n_m'])


def _projection(mesh, smooth):
    """Sparse conforming Q2 L2 projection with one normal integral per closed cell face.

    Local east/north/up coordinates in the seeded 10 m box. Opposite rotations
    about the polar axis give (80+z, 0, 5-x) on one side and its negative on
    the other. Only the synthetic ramp needs sub-face integration.
    """
    faces, samples = [], []
    for side in ('x0', 'x1', 'y0', 'y1', 'z1'):
        axis = 'xyz'.index(side[0])
        cells, shape, weights, points = mesh._face(side)
        keep = np.flatnonzero(np.any(shape, axis=0))
        h = mesh._spacing[1]
        for cell, xyz in zip(cells, points, strict=True):
            nodes = mesh.velocity_cells[cell, keep]
            faces.append((nodes, axis))
            y = mesh._origins[cell, 1]
            cuts = [v for v in (3.75, 6.25) if smooth and axis != 1 and y < v < y+h]
            for low, high in zip([y, *cuts], [*cuts, y+h], strict=True):
                scale = (high-low)/h
                basis = shape[:, keep]
                pos = xyz
                if cuts:
                    pos = xyz.copy()
                    pos[:, 1] = low+(xyz[:, 1]-y)*scale
                    reference = 2*(pos-mesh._origins[cell])/mesh._spacing-1
                    basis = _shape(reference, 2)[0][:, keep]
                x, north, z = pos.T
                sign = np.clip((north-5)/1.25, -1, 1) if smooth else np.sign(north-5)
                target = sign[:, None]*np.stack((80+z, np.zeros_like(x), 5-x), axis=1)
                samples.append((len(faces)-1, basis, weights*scale, target))

    # The three component systems share the scalar mass. A face centre
    # belongs to no other face, so the normal constraints are independent.
    ids, axes = zip(*faces, strict=True)
    nodes, local = np.unique(np.array(ids).ravel(), return_inverse=True)
    local = local.reshape(-1, 9)
    face, basis, w, target = map(np.asarray, zip(*samples, strict=True))
    idx = local[face]
    weighted = basis*w[:, :, None]
    blocks = weighted.transpose(0, 2, 1) @ basis
    mass = sparse.coo_matrix((blocks.ravel(), (np.repeat(idx, 9), np.tile(idx, (1, 9)).ravel())),
                             shape=(len(nodes), len(nodes))).tocsc()
    rhs = np.zeros((len(nodes), 3))
    np.add.at(rhs, idx, weighted.transpose(0, 2, 1) @ target)
    normal = sparse.coo_matrix((weighted.sum(axis=1).ravel(), (np.repeat(face, 9), idx.ravel())),
                               shape=(len(faces), len(nodes))).tocsr()
    flux = np.zeros((len(faces), 3))
    np.add.at(flux, face, (w[:, :, None]*target).sum(axis=1))
    mode = np.zeros((mesh.nv, 3))
    for axis in (0, 2):
        rows = np.asarray(axes) == axis
        c = normal[rows]
        system = sparse.bmat([[mass, c.T], [c, None]], format='csc')
        solution = spsolve(system, np.r_[rhs[:, axis], flux[rows, axis]])
        mode[nodes, axis] = solution[:len(nodes)]
    residual = basis @ mode[nodes[idx]]-target
    squared = np.sum(w*np.sum(residual**2, axis=2))
    return mode, float(squared), nodes, mass


def _plates(n, smooth, budget, method):
    sides = pattern()
    sides['z0'] = ('traction',)*3
    with prepare(cells=(n,)*3, lengths=(10.,)*3, boundary=sides, pressure_space='q1-p0',
                 physical_mean_pressure_pa=None, method=method, budget=budget) as plan:
        mesh = plan._mesh
        mode, squared, nodes, mass = _projection(mesh, smooth)
        fixed = solve(plan, velocity=.001*mode)
        coupled = plan.solve_force_coupled(0., 0., zeros(), mode[None], np.array([.02]), np.array([[.002]]),
                                           coupling_source='opposite polar rotations', **request())
        row, fields = {}, {}
        for name, result, rate in (('fixed', fixed, .001),
                                   ('solved', coupled, float(coupled.array('generalized_rates_s_inv')[0]))):
            r = result.array('velocity_constraint_reaction_n')[nodes]
            error = squared*rate**2
            # Discrete traction Riesz norm on the five prescribed faces.
            row[name] = dict(_flow(result, mesh.quadrature_weights, 2., budget),
                             rate_jump_rad_s=2*rate, torque_n_m=float(np.sum(mode[nodes]*r)),
                             l2_squared_m4_s2=error, discrete_work_bound_w=math.sqrt(error*np.sum(r*spsolve(mass, r))))
            fields[name] = result.array('velocity_m_s').reshape(*((2*n+1,)*3), 3)
        return row, fields


def _hydrostatic(n, budget):
    """Compare identical physical loads. Derive the z0 pressure from the real map."""
    from atlas_tectonics._private.integration.heat.runtime_radial_fixture import differential_fixture_for_world
    from atlas_tectonics.integration.coupling.pressure_coupling import radial_gravity_field
    from atlas_tectonics.integration.coupling.radial_pressure import RadialDatum
    from atlas_tectonics.regional.radial_hydrostatic import radial_hydrostatic_lift

    spec = validate_world_spec(world(collar_cells=[n]*3))
    datum = RadialDatum(100., 1., 1., 70., 1.1, 0., 'zero surface load, radial support')
    sides = pattern()
    sides['z0'] = ('traction',)*3
    with differential_fixture_for_world(spec, budget=budget, pressure_space='q1-p0') as case:
        collar, native = case['collar'], case['native']
        rho = case['material'].density_kg_m3
        gravity = radial_gravity_field(collar, datum, budget=budget)
        parent = case['state'].native_state.result_id
        with prepare(cells=native.cells, lengths=native.lengths_m, boundary=sides,
                     frame_id=native._frame, vertical_datum=native._datum, material_source=native.plan_id,
                     pressure_space='q1-p0', physical_mean_pressure_pa=None, method='direct', budget=budget) as plan:
            lift = radial_hydrostatic_lift(gravity, plan, density_kg_m3=rho,
                                           parent_state_id=parent, time_s=0., budget=budget)
            loads = zeros()
            xyz = collar._origin+plan.coordinates('z0') @ collar._basis.T
            loads['z0'] = np.zeros_like(xyz)
            loads['z0'][..., 2] = rho*datum.gravity_m_s2*(datum.reference_radius_m-np.linalg.norm(xyz, axis=-1))
            pressure = rho*datum.gravity_m_s2*native._radial_constitutive.array('depth_m')
            force = rho*gravity.array()
            nodes = collar._origin+plan.coordinates('pressure') @ collar._basis.T
            nodal = rho*datum.gravity_m_s2*(datum.reference_radius_m-np.linalg.norm(nodes, axis=-1))
            errors = dict(lift_nodal_max_pa=float(np.max(abs(lift.array('pressure_pa')-nodal))),
                          lift_pressure_max_pa=float(np.max(abs(lift.array('pressure_q_pa')-pressure))),
                          lift_traction_max_pa=float(np.max(abs(lift.array('traction:z0')-loads['z0']))))
            for label, options in (('plain', {}), ('lifted', dict(hydrostatic_lift=lift,
                                                                   residual_body_force_n_m3=0.))):
                result = solve(plan, force, tractions=loads, parent_state_id=parent, **options)
                errors[label] = dict(max_speed_m_s=float(np.max(np.linalg.norm(result.array('velocity_m_s'), axis=-1))),
                                     pressure_max_pa=float(np.max(abs(result.array('physical_pressure_q_pa')-pressure))),
                                     linear_relative_residual=result.descriptor()['linear_relative_residual'])
            return errors


def _stokes_rate(coarse, fine, metric):
    a, b = coarse[metric], fine[metric]
    if coarse['space'] != fine['space'] or min(a, b) <= 1e-12:
        return None
    return math.log2(a/b)


class StokesAccuracy(_RegionalExecutionAssertions, unittest.TestCase):
    def test_mapped_hydrostatic_balance(self):
        row = _hydrostatic(2, WorkBudget(1 << 30))
        for key in ('lift_nodal_max_pa', 'lift_pressure_max_pa', 'lift_traction_max_pa'):
            self.assertLessEqual(row[key], 1e-12, key)
        self.assertLessEqual(row['lifted']['pressure_max_pa'], 1e-12)
        self.assertLessEqual(row['lifted']['max_speed_m_s'], 1e-12)
        self.assertGreater(row['plain']['max_speed_m_s'], 1e-12)

    def test_radial_response(self):
        row = self._radial_response(WorkBudget(1 << 30))
        # At 2 Pa the total rate grows at least linearly with stress, so the
        # 2e-11 rate tolerance bounds relative stress error. Here the creep
        # and plastic log slopes are both below 1.5 and work is linear in stress.
        for name, error in row['max_relative_errors'].items():
            self.assertLessEqual(error, 4e-11, name)

    def _radial_response(self, budget):
        spec = validate_world_spec(world())
        with source_fixture.seeded_physical_source(spec, budget, alpha_per_k=.02) as (source, layout):
            sphere, moving = source[:2]
            volume_map = source_fixture.physical_map(source, budget)
            rows = volume_map.record()['cell_sources']
            # Independent input temperatures of the two isothermal columns, before heat conversion.
            t = np.array([moving.cohort(row['cohort_id']).sublayers[0].top_temperature_k
                          for row in rows])[:, None]
            self.assertEqual(set(t[:, 0]), {1.25, 1.75})

            def issue(power, plastic):
                law = CreepLaw((dict(a=.25, n=1., energy_j_mol=2.),
                                dict(a=.01, n=power, energy_j_mol=3., volume_m3_mol=.1)),
                               'two synthetic parallel SI mechanisms')
                material = strength.RadialPlasticity3D(.5, .2, plastic, 1., (0., .6), .5, .8,
                                                       'synthetic partially weakened material')
                return strength.radial_strength_source(moving, sphere, volume_map,
                    materials={'synthetic': material}, creep_laws={'test:constant-creep': law},
                    provenance='seeded two-temperature columns', budget=budget)

            local = issue(3.5, 1.)
            temp = np.broadcast_to(t, (len(rows), 27))
            assert_allclose(local.array('temperature_k'), temp, rtol=0, atol=1e-12)
            zero = np.zeros((*temp.shape, 3, 3))
            stress, pressure = 2., 1.
            linear = .25*np.exp(-2/(R*temp))
            tangent = strength.evaluate_radial_strength(local, zero, pressure, budget=budget)
            assert_allclose(tangent.array('viscosity_pa_s'), .5/linear, rtol=1e-12)
            # At kappa=.3 the weakening interval is half traversed. The pore pressure is zero.
            phi = .2*.9
            y = 6*(.5*.75*math.cos(phi)+pressure*math.sin(phi))/(math.sqrt(3)*(3+math.sin(phi)))
            plastic = (stress-y)/2
            creep = linear*stress+.01*stress**3.5*np.exp(-(3+.1*pressure)/(R*temp))
            shear = zero.copy()
            shear[..., 0, 1] = shear[..., 1, 0] = creep+plastic
            response = strength.evaluate_radial_strength(local, shear, pressure, budget=budget)
            self.assertGreater(response.array('plastic_rate_ii_s_1').min(), 0.)
            assert_allclose(response.array('yield_stress_pa'), y, rtol=1e-12)
            errors = {}
            for key, expected in (('stress_ii_pa', stress),
                                  ('creep_rate_ii_s_1', creep), ('plastic_rate_ii_s_1', plastic),
                                  ('dissipation_w_m3', 2*stress*(creep+plastic))):
                errors[key] = float(np.max(abs(response.array(key)-expected)/expected))

            coupled = issue(3., None)
            with prepare(cells=layout['cells'], lengths=source[4], eta=1., method='direct',
                         frame_id=source[2].region_id, material_source=coupled.source_id,
                         pressure_space='q1-p0', budget=budget) as plan:
                velocity = _smooth(plan.coordinates('velocity')/source[4], 10, velocity_only=True)
                args = (plan, coupled, 0., velocity, zeros())
                inputs = request(epoch_id=sphere.network.epoch_id, parent_state_id=moving.moving_id)
                with mock.patch.object(strength, 'MAX_ITERATIONS', 1):
                    with self.assertRaisesRegex(strength.RadialStrengthRefused, 'did not converge'):
                        strength.solve_radial_strength(*args, **inputs)
                result = strength.solve_radial_strength(*args, **inputs)
                self.assert_gates(result.mechanics)
                self.assertLessEqual(result.constitutive_log_residual, 1e-8)
                stress_tensor = result.mechanics.array('full_cauchy_stress_q_pa')
                mean = -np.trace(stress_tensor, axis1=-2, axis2=-1)/3
                self.assertGreater(np.max(abs(mean-result.mechanics.array('physical_pressure_q_pa'))), 1e-12)
                assert_allclose(result.constitutive.array('physical_mean_pressure_pa'), mean, rtol=1e-12, atol=1e-12)
                return dict(max_relative_errors=errors, constitutive_log_residual=result.constitutive_log_residual)

    def test_smooth(self):
        for space in ('q1-p0', 'q1'):
            for closed in (False, True):
                with self.subTest(space=space, closed=closed):
                    previous = None
                    for n in (2, 4):
                        row, result = _manufactured(n, space, budget=WorkBudget(1 << 30), closed=closed,
                                                    mutant=n == 4 and not closed and space == 'q1-p0')
                        self.assert_gates(result)
                        if space == 'q1-p0':
                            self.assertLessEqual(row['max_cell_outflow_m3_s'], 1e-12)
                        if previous:
                            self._decrease(previous, row)
                            if 'mutant_l2' in row:
                                with self.assertRaisesRegex(AssertionError, 'velocity_l2'):
                                    self._decrease(previous, dict(row, velocity_l2=row['mutant_l2']))
                        previous = row

    def test_earth_scale_shear_reactions(self):
        """Uniform shear between two plates with every face given: forces, moment and power are exact."""
        eta, speed, lengths = 1e21, .05/3.15576e7, np.array([1e6, 1e5, 1e5])
        cells, tau = (2, 2, 2), eta*speed/lengths[1]
        sides, traction = {side: ('traction',)*3 for side in pattern()}, zeros()
        sides['y0'] = sides['y1'] = ('velocity',)*3
        shear = np.full((4, 9, 3), [0., tau, 0.])
        traction['x0'], traction['x1'] = -shear, shear
        with prepare(cells=cells, lengths=lengths, eta=eta, boundary=sides, pressure_space='q1-p0',
                     scales=RegionalMechanicsScales(1e5, speed), reference_viscosity_pa_s=eta,
                     physical_mean_pressure_pa=None, method='direct', budget=WorkBudget(1 << 30)) as plan:
            x = plan.coordinates('velocity')-lengths/2
            exact = np.zeros_like(x)
            exact[:, 0] = speed*(x[:, 1]/lengths[1]+.5)
            result = solve(plan, velocity=exact, tractions=traction)
        self.assert_gates(result)
        assert_allclose(result.array('velocity_m_s'), exact, rtol=0., atol=1e-8*speed)
        reaction, load = result.array('velocity_constraint_reaction_n'), result.array('natural_boundary_force_n')
        force = tau*lengths[0]*lengths[2]
        for sign in (-1, 1):
            plate = np.sum(reaction[sign*x[:, 1] > 0], axis=0)
            assert_allclose(plate, [sign*force, 0., 0.], rtol=0., atol=1e-8*force)
        moment = force*lengths[1]
        for nodal, expected in ((reaction, -moment), (load, moment)):
            assert_allclose(np.sum(np.cross(x, nodal), axis=0), [0., 0., expected], rtol=0., atol=1e-8*moment)
        power = result.descriptor()['power_w']
        for key in ('velocity_constraint_work', 'viscous_dissipation'):
            assert_allclose(power[key], force*speed, rtol=1e-8)
        self.assertLessEqual(abs(power['prescribed_traction_work']), 1e-8*force*speed)

    def test_earth_scale_turning_reactions(self):
        """Plates turning about an axis through the Earth's centre, with body force for the smooth ramp.

        u = omega(y) (z, 0, -x) with omega = c sin(2y/w). The y faces cut the ramp, so
        each plate carries a torque. A ramp that is flat there would need none.
        """
        coarse, fine = (self._turning(n, WorkBudget(1 << 30)) for n in (4, 8))
        for key, error in fine.items():
            self.assertLessEqual(error, 1e-3, key)
        self.assertLess(fine['velocity'], coarse['velocity']/6)

    def _turning(self, n, budget):
        eta, speed, radius, scale = 1e21, .05/3.15576e7, 6.371e6, 1e5
        cells, lengths = (2, n, 2), np.array([1e6, 1e5, 1e5])
        length, width, height = lengths
        origin = np.array([-length/2, -width/2, radius-height])
        amplitude, wave = speed/radius/2/math.sin(1.), 2/width
        sides, traction = pattern(), zeros()
        sides['z0'] = ('traction',)*3

        def mode(x):
            return np.stack((x[..., 2], np.zeros_like(x[..., 0]), -x[..., 0]), axis=-1)

        def velocity(x):
            return amplitude*np.sin(wave*x[..., 1])[..., None]*mode(x)

        points = quadrature(cells, lengths)+origin
        exact = velocity(points)
        body = eta*wave**2*exact
        with prepare(cells=cells, lengths=lengths, eta=eta, boundary=sides, pressure_space='q1-p0',
                     scales=RegionalMechanicsScales(scale, speed), reference_viscosity_pa_s=eta,
                     physical_mean_pressure_pa=None, method='direct', budget=budget) as plan:
            base = plan.coordinates('z0')+origin
            traction['z0'] = np.zeros_like(base)
            traction['z0'][..., 1] = eta*amplitude*wave*np.cos(wave*base[..., 1])*base[..., 0]
            x = plan.coordinates('velocity')+origin
            result = solve(plan, body, velocity(x), traction)
            weights = plan._mesh.quadrature_weights
        self.assert_gates(result)
        reaction, load = result.array('velocity_constraint_reaction_n'), result.array('natural_boundary_force_n')
        force = scale**3*weights[..., None]*body  # weights are in scaled lengths
        for parts in ((reaction, load, force),
                      (np.cross(x, reaction), np.cross(x, load), np.cross(points, force))):
            parts = np.concatenate([part.reshape(-1, 3) for part in parts])
            self.assertLessEqual(np.max(abs(parts.sum(axis=0))), 1e-8*np.sum(abs(parts)))
        # Integral of x^2+z^2 over a y face.
        area = length*height*(length**2/12+(radius**3-(radius-height)**3)/(3*height))
        slope, spin = amplitude*wave*math.cos(1.), speed/radius/2
        square = amplitude**2*wave**2*width/2*(1+math.sin(2.)/2)
        torque = np.sum(mode(x)*reaction, axis=1)
        power = result.descriptor()['power_w']
        measured = dict(minus_torque=(torque[x[:, 1] < 0].sum(), -eta*slope*area),
                        plus_torque=(torque[x[:, 1] > 0].sum(), eta*slope*area),
                        reaction_power=(power['velocity_constraint_work'], 2*eta*slope*area*spin),
                        dissipation=(power['viscous_dissipation'], eta*area*square),
                        body_power=(power['body_work'], eta*area*(square-2*slope*spin)))
        errors = {key: abs(value/reference-1) for key, (value, reference) in measured.items()}
        errors['velocity'] = (_velocity_l2(result.array('velocity_q_m_s')-exact, weights)
                              / _velocity_l2(exact, weights))
        return errors

    def _decrease(self, coarse, fine):
        for key in ('velocity_l2', 'pressure_l2', 'quadrature_divergence_l2'):
            self.assertLess(fine[key], coarse[key], key)

    def test_rate_controls(self):
        coarse = dict(space='q1', error=1.)
        self.assertEqual(_stokes_rate(coarse, dict(coarse, error=.25), 'error'), 2.)
        self.assertIsNone(_stokes_rate(coarse, dict(coarse, error=1e-13), 'error'))
        self.assertIsNone(_stokes_rate(coarse, dict(coarse, space='q1-p0'), 'error'))

    def test_p1_disc_aligned_jump_direct_gmres_and_accuracy(self):
        """Closed 8x2x8 10,000x aligned jump: p1-disc direct/gmres parity and jump accuracy."""
        budget = WorkBudget(2 << 30)
        direct_row, direct_res = _manufactured(8, 'p1-disc', budget=budget, method='direct',
                                               contrast=10000, closed=True, field=_jump)
        gmres_row, gmres_res = _manufactured(8, 'p1-disc', budget=budget, method='gmres',
                                             contrast=10000, closed=True, field=_jump)
        for row, res in ((direct_row, direct_res), (gmres_row, gmres_res)):
            self.assert_gates(res)
            self.assertLessEqual(row['max_cell_outflow_m3_s'], 1e-10)
            self.assertLess(row['pressure_relative_l2'], 0.02)
            self.assertNotIn('relative_pressure_pa', res.array_names)
            self.assertNotIn('physical_pressure_pa', res.array_names)
            self.assertIn('relative_pressure_p1_coefficients_pa', res.array_names)
            self.assertIn('physical_pressure_p1_coefficients_pa', res.array_names)
        u_d, u_g = direct_res.array('velocity_m_s'), gmres_res.array('velocity_m_s')
        p_d, p_g = direct_res.array('physical_pressure_q_pa'), gmres_res.array('physical_pressure_q_pa')
        s_d, s_g = direct_res.array('full_cauchy_stress_q_pa'), gmres_res.array('full_cauchy_stress_q_pa')
        assert_allclose(u_g, u_d, rtol=1e-8, atol=1e-8*max(1., float(np.max(np.abs(u_d)))))
        assert_allclose(p_g, p_d, rtol=1e-7, atol=1e-7*max(1., float(np.max(np.abs(p_d)))))
        assert_allclose(s_g, s_d, rtol=1e-7, atol=1e-7*max(1., float(np.max(np.abs(s_d)))))

    def test_boundary_width_stage1_linear_strip(self):
        """Stage 1 aligned two-plate linear strip s(t) = t on (2, 16, 2) uniform box."""
        from fractions import Fraction as Q
        from atlas_tectonics._private.integration.heat.runtime_radial_fixture import differential_fixture_for_world
        from atlas_tectonics.integration.geometry import differential_geometry as G
        from atlas_tectonics.integration.geometry.differential_trace import (
            PreparedDifferentialTrace, REPORT_ONLY_TRACE_LIMITS, _integral, _restrict_axis,
        )
        from atlas_tectonics.integration.geometry.volume import RadialLayer
        from atlas_tectonics.integration.geometry.wall_measures import _decode
        from atlas_tectonics.integration.resources import json_sha256

        # Self-check partial-rectangle local-coordinate transform + Jacobian once on both axes.
        poly = {(2, 1): Q(3), (0, 2): Q(1)}
        whole = _integral(poly, Q(1), Q(1))
        for axis in (0, 1):
            split_sum = sum((jac*_integral(_restrict_axis(poly, axis, r0, jac), Q(1), Q(1))
                             for r0, jac in ((Q(0), Q(3, 8)), (Q(3, 8), Q(5, 8)))), Q(0))
            self.assertEqual(split_sum, whole)

        budget = WorkBudget(2 << 30)
        spec = validate_world_spec(world(plates=2, collar_cells=[2, 16, 2]))
        with differential_fixture_for_world(spec, budget=budget, pressure_space='q1-p0') as case:
            sphere = case['source'][0]
            network = sphere.network
            current = G.prepare_current_geometry(network, budget=budget)
            native = case['native']
            volume_map = case['volume_map']
            rows = volume_map.record()['cell_sources']
            plate_minus, plate_plus = rows[0]['plate_id'], rows[-1]['plate_id']
            self.assertNotEqual(plate_minus, plate_plus)
            plate_ids = (plate_minus, plate_plus)
            layer = RadialLayer(*case['radial_layer'], budget=budget)
            common_geom = dict(seam_origin_m=5.0, seam_normal='y',
                               plate_minus=plate_minus, plate_plus=plate_plus, label='synthetic')
            linear_both = dict(profile='linear-ramp', width_m=2.5, side='both',
                               width_source='synthetic fixture', geometry=common_geom)
            linear_right = dict(profile='linear-ramp', width_m=2.0, side='right',
                                width_source='synthetic fixture', geometry=common_geom)
            common_args = dict(network=network, plate_ids=plate_ids, endpoint='current', open_side='z0',
                               max_moment_width=Q(1, 100), max_volume_width=0, max_leaves=64, budget=budget)
            opp_rates = np.array([[0., 0., -.001], [0., 0., .001]])
            com_rates = np.array([[0., 0., .001], [0., 0., .001]])

            with prepare(cells=native.cells, lengths=native.lengths_m, boundary=native._pattern,
                         frame_id=native._frame, vertical_datum=native._datum, material_source=native.plan_id,
                         pressure_space='q1-p0', physical_mean_pressure_pa=None, method='direct',
                         budget=budget) as plan:
                # 1. Invalid declared width / side / profile refusal (input level, no solve).
                for bad in (
                    dict(linear_both, width_m=-1.0),
                    dict(linear_both, width_m=float('nan')),
                    dict(linear_both, width_m=12.0),
                    dict(linear_both, side='middle'),
                    dict(linear_both, profile='cubic-hermite'),
                    dict(linear_both, width_source=''),
                ):
                    with self.assertRaises(TectonicsError):
                        PreparedDifferentialTrace(plan, volume_map, current, layer,
                                                  boundary_width_profile=bad, **common_args)

                # 2. Undeclared sharp-jump default & unchanged trace identity (assembly level, no solve).
                with PreparedDifferentialTrace(plan, volume_map, current, layer, **common_args) as sharp:
                    sharp_def = sharp.descriptor()
                    self.assertNotIn('boundary_width_profile', sharp_def)
                    self.assertEqual(sharp.trace_id, json_sha256(
                        {k: v for k, v in sharp_def.items() if k != 'trace_id'}))
                    sharp_id = sharp.trace_id
                    sharp_flux_by_side = {s: 0. for s in ('x0', 'x1', 'y0', 'y1', 'z1')}
                    for rec, row in zip(sharp_def['boundary_cell_faces'], sharp._exact_flux, strict=True):
                        omega = opp_rates.ravel()
                        sharp_flux_by_side[rec['side']] += sum(
                            omega[k]*float(row[k][0]+row[k][1])/2 for k in range(6))

                embedding = volume_map.record()['embedding']
                basis = np.asarray([[float(Q(*map(int, v))) for v in row] for row in embedding['basis']])
                origin_g = np.asarray([float(Q(*map(int, v))) for v in embedding['origin_global_m']])
                # 3. One-sided 'right' placement (assembly/flux level, no solve).
                with PreparedDifferentialTrace(plan, volume_map, current, layer,
                                               boundary_width_profile=linear_right, **common_args) as right:
                    right_def = right.descriptor()
                    self.assertEqual(right_def['boundary_width_profile']['side'], 'right')
                    self.assertEqual(right_def['boundary_width_profile']['geometry']['placement'], 'ONE_SIDED')
                    self.assertEqual(right_def['boundary_width_profile']['geometry']['label'], 'synthetic')
                    self.assertEqual(right.trace_id, json_sha256(
                        {k: v for k, v in right_def.items() if k != 'trace_id'}))
                    self.assertNotEqual(right.trace_id, sharp_id)
                    right_flux_by_side = {s: 0. for s in ('x0', 'x1', 'y0', 'y1', 'z1')}
                    for rec, row in zip(right_def['boundary_cell_faces'], right._exact_flux, strict=True):
                        omega = opp_rates.ravel()
                        right_flux_by_side[rec['side']] += sum(
                            omega[k]*float(row[k][0]+row[k][1])/2 for k in range(6))
                    # On x0/x1 the polar rotation gives constant normal jump along y:
                    # shift = -(w/2) * int_{0}^{10} delta_u_n dz.
                    mesh = plan._mesh
                    for side in ('x0', 'x1', 'z1'):
                        axis = 'xyz'.index(side[0])
                        sign = -1. if side[1] == '0' else 1.
                        _, _, weights, points = mesh._face(side)
                        pts_g = origin_g + points @ basis.T
                        du_n = sign*((np.cross(opp_rates[1]-opp_rates[0], pts_g) @ basis)[..., axis])
                        # Average along the uniform seam direction y (10 m span) gives the seam-constant jump.
                        seam_int = np.sum(weights*du_n)/10.0
                        expected_shift = -0.5*2.0*seam_int
                        assert_allclose(right_flux_by_side[side]-sharp_flux_by_side[side],
                                        expected_shift, rtol=1e-12, atol=1e-12)
                    for side in ('y0', 'y1'):
                        assert_allclose(right_flux_by_side[side]-sharp_flux_by_side[side],
                                        0., rtol=0., atol=1e-12)

                # 4. Aligned symmetric strip: opposing rotation + common rotation reusing one trace.
                with PreparedDifferentialTrace(plan, volume_map, current, layer,
                                               boundary_width_profile=linear_both, **common_args) as both:
                    both_def = both.descriptor()
                    self.assertEqual(both_def['boundary_width_profile']['profile'], 'linear-ramp')
                    self.assertEqual(both_def['boundary_width_profile']['side'], 'both')
                    self.assertNotIn('placement', both_def['boundary_width_profile']['geometry'])
                    self.assertEqual(both_def['boundary_width_profile']['geometry']['label'], 'synthetic')
                    self.assertEqual(both.trace_id, json_sha256(
                        {k: v for k, v in both_def.items() if k != 'trace_id'}))
                    self.assertNotEqual(both.trace_id, sharp_id)
                    self.assertNotEqual(both.trace_id, right.trace_id)

                    coords = plan.coordinates('velocity')
                    pts_g = origin_g + coords @ basis.T
                    b_nodes = both._fixed // 3
                    b_unique = np.unique(b_nodes)
                    s_y = np.clip((coords[b_unique, 1]-3.75)/2.5, 0., 1.)
                    u_minus_b = np.cross(opp_rates[0], pts_g[b_unique]) @ basis
                    u_plus_b = np.cross(opp_rates[1], pts_g[b_unique]) @ basis
                    u_exact_opp = (1.-s_y[:, None])*u_minus_b + s_y[:, None]*u_plus_b

                    # 4a. Opposing rotation vs exact aligned Q2 trace (u_w lies strictly in Q2 on every cell).
                    u_opp = both.velocity(opp_rates)
                    opp_speed = float(np.max(np.linalg.norm(u_plus_b-u_minus_b, axis=-1)))
                    assert_allclose(u_opp[b_unique], u_exact_opp, rtol=1e-12, atol=1e-12*opp_speed)
                    opp_res = solve(plan, velocity=u_opp)
                    self.assert_gates(opp_res)
                    opp_r = opp_res.array('velocity_constraint_reaction_n')
                    opp_audit = both.error_and_work(opp_rates, opp_r,
                                                    actual_velocity_m_s=opp_res.array('velocity_m_s'),
                                                    **REPORT_ONLY_TRACE_LIMITS)
                    opp_energy = float(_decode(opp_audit['rigid_l2_energy_bounds'][1]))
                    opp_l2_hi = float(_decode(opp_audit['l2_error_squared_bounds'][1]))
                    self.assertLessEqual(opp_l2_hi, 1e-24*opp_energy)
                    for row in opp_audit['boundary_cell_normal_integrals']:
                        self.assertLessEqual(float(_decode(row['outside_enclosure'])), 1e-14*opp_speed*10.)
                    opp_torque = np.asarray(opp_audit['projected_plate_torque_n_m'])
                    opp_vw_lhs = float(np.sum(u_opp*opp_r))
                    opp_vw_rhs = float(np.sum(opp_rates*opp_torque))
                    opp_vw_scale = max(float(np.sum(np.abs(u_opp*opp_r))), 1e-30)
                    self.assertLessEqual(abs(opp_vw_lhs-opp_vw_rhs), 1e-11*opp_vw_scale)

                    # 4b. Common rotation vs exact common rigid bulk solution (full weighted integral + abs roundoff).
                    u_com = both.velocity(com_rates)
                    u_rigid_all = np.cross(com_rates[0], pts_g) @ basis
                    rigid_speed = float(np.max(np.linalg.norm(u_rigid_all, axis=-1)))
                    assert_allclose(u_com[b_unique], u_rigid_all[b_unique], rtol=1e-12, atol=1e-12*rigid_speed)
                    com_res = solve(plan, velocity=u_com)
                    self.assert_gates(com_res)
                    assert_allclose(com_res.array('velocity_m_s'), u_rigid_all, rtol=1e-12, atol=1e-12*rigid_speed)
                    com_r = com_res.array('velocity_constraint_reaction_n')
                    com_audit = both.error_and_work(com_rates, com_r,
                                                    actual_velocity_m_s=com_res.array('velocity_m_s'),
                                                    **REPORT_ONLY_TRACE_LIMITS)
                    mesh = plan._mesh
                    exact_rigid_energy = 0.
                    for side in ('x0', 'x1', 'y0', 'y1', 'z1'):
                        _, _, weights, points = mesh._face(side)
                        fg = origin_g + points @ basis.T
                        ug = np.cross(com_rates[0], fg)
                        exact_rigid_energy += float(np.sum(weights*np.sum(ug**2, axis=-1)))
                    com_energy_lo = float(_decode(com_audit['rigid_l2_energy_bounds'][0]))
                    com_energy_hi = float(_decode(com_audit['rigid_l2_energy_bounds'][1]))
                    assert_allclose(com_energy_lo, exact_rigid_energy, rtol=1e-13, atol=0.)
                    assert_allclose(com_energy_hi, exact_rigid_energy, rtol=1e-13, atol=0.)
                    com_l2_hi = float(_decode(com_audit['l2_error_squared_bounds'][1]))
                    self.assertLessEqual(com_l2_hi, 1e-24*exact_rigid_energy)
                    force_scale = 2.*rigid_speed*10.
                    self.assertLessEqual(float(np.max(np.abs(com_r))), 1e-11*force_scale)
                    com_torque = np.asarray(com_audit['projected_plate_torque_n_m'])
                    self.assertLessEqual(float(np.max(np.abs(com_torque))), 1e-11*force_scale*100.)
                    com_vw_lhs = float(np.sum(u_com*com_r))
                    com_vw_rhs = float(np.sum(com_rates*com_torque))
                    self.assertLessEqual(abs(com_vw_lhs-com_vw_rhs), 1e-11*force_scale*rigid_speed)


def _differences(coarse, fine, n):
    # Both fields at the coarse cell centres. At 2 -> 4 the exclusion
    # covers the whole box. No empty mean or invented convergence order.
    for name, current in fine[0].items():
        previous = coarse[0][name]
        for key in ('torque_n_m', 'viscous_dissipation_w'):
            current['delta_'+key] = current[key]-previous[key]
        old = coarse[1][name][1::2, 1::2, 1::2]
        new = fine[1][name][2::4, 2::4, 2::4]
        keep = np.abs(np.arange(n//2)+.5-n/4) > 1
        diff = (old-new)[:, keep]
        current['interior_velocity_rms_difference_m_s'] = (
            float(np.sqrt(np.mean(np.sum(diff**2, axis=-1)))) if diff.size else None)


def _convergence(n16=False):
    """Emit one JSON record per case, including any solver refusal or missed target."""
    failed = False
    controls = StokesAccuracy()

    def measure(label, n, method, run, **options):
        nonlocal failed
        budget = WorkBudget((8 if n == 16 else 2) << 30)
        row = dict(case=label, n=n, method=method, **options)
        start = time.perf_counter()
        try:
            result = run(budget)
            row.update(result)
            if label == 'hydrostatic':
                row['target_met'] = result['lifted']['max_speed_m_s'] <= 1e-12
            elif label == 'radial_response':
                row['target_met'] = max(result['max_relative_errors'].values()) <= 1e-12
            elif method == 'direct' and options.get('space') == 'q1-p0':
                row['target_met'] = result['max_cell_outflow_m3_s'] <= 1e-12
            failed |= 'failure' in row or not row.get('target_met', True)
        except (TectonicsError, MemoryLimitError, AssertionError) as exc:
            row.update(failure=type(exc).__name__, detail=str(exc))
            failed = True
        row.update(seconds=time.perf_counter()-start, budget_bytes=budget.max_bytes,
                   peak_reserved_bytes=budget.peak_reserved_bytes,
                   process_peak_bytes=_process_memory()['peak_working_set_bytes'])
        print(json.dumps(row, allow_nan=False), flush=True)
        return row

    grids = (2, 4, 8, 16) if n16 else (2, 4, 8)

    def series(field, contrast, closed, space, levels):
        previous = None
        for n in levels:
            method = 'gmres' if n >= 8 or contrast in (100, 1000) else 'direct'

            def run(budget):
                values, result = _manufactured(n, space, budget=budget, method=method, field=field,
                                               contrast=contrast, closed=closed)
                try:
                    controls.assert_gates(result)
                except AssertionError as exc:
                    values.update(failure='AssertionError', detail=str(exc),
                                  weak_divergence_max=result.descriptor()['weak_divergence_max'])
                if previous and 'failure' not in previous:
                    values['rates'] = {key: _stokes_rate(previous, dict(values, space=space), key)
                                       for key in ('velocity_l2', 'pressure_l2', 'quadrature_divergence_l2')}
                return values

            previous = measure('aligned' if field is _jump else 'smooth', n, method, run,
                               space=space, contrast=contrast, closed=closed)

    for space in ('q1-p0', 'q1'):
        for closed in (False, True):
            series(_smooth, 10, closed, space, grids)
    for n in (2, 4):
        measure('hydrostatic', n, 'direct', lambda budget: _hydrostatic(n, budget))
    measure('endpoint', 2, 'direct', _endpoint)
    for smooth in (False, True):
        last = None
        for n in grids:
            method = 'direct' if n <= 4 else 'gmres'

            def plates(budget):
                nonlocal last
                values = _plates(n, smooth, budget, method)
                if last:
                    _differences(last, values, n)
                last = values
                return values[0]

            if 'failure' in measure('ramp' if smooth else 'sharp', n, method, plates):
                last = None
    for space in ('q1-p0', 'q1'):
        for contrast in (100, 1000):
            series(_smooth, contrast, False, space, grids[1:])
        series(_jump, 10000, False, space, grids)
    measure('radial_response', 2, 'direct', controls._radial_response)
    return int(failed)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--convergence', action='store_true', required=True)
    parser.add_argument('--n16', action='store_true', help='requires separate heavy-run admission')
    raise SystemExit(_convergence(parser.parse_args().n16))
