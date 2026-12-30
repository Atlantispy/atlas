import gc
import math
import unittest
from contextlib import ExitStack, contextmanager
from fractions import Fraction as Q

import numpy as np
from scipy import linalg
from scipy.spatial.transform import Rotation

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._fixtures.tests import i03_fixtures as F3, i04_fixtures as F4
from atlas_tectonics._fixtures.tests.i04_differential_modes import CONSTRAINT_SOURCE
from atlas_tectonics._private.integration.coupling.initial_pressure_force import trace_moment_width
from atlas_tectonics._private.integration.geometry import runtime_spatial_fixture as SF
from atlas_tectonics._private.integration.heat import runtime_radial_fixture as RF
from atlas_tectonics._private.integration.runtime_initial_metrics import initial_metrics
from atlas_tectonics.integration import bridges, material
from atlas_tectonics.integration.coupling import driving as D, regional_driving as R
from atlas_tectonics.integration.coupling.pressure_coupling import radial_gravity_field
from atlas_tectonics.integration.coupling.radial_pressure import RadialDatum
from atlas_tectonics.integration.geometry import differential_pressure as DP, differential_trace as T
from atlas_tectonics.integration.geometry import sphere as S, volume as V
from atlas_tectonics.integration.geometry.wall_measures import _decode
from atlas_tectonics.regional.execution3d import SIDES, PreparedRegionalStokes3D

_ROTATION = np.array([[0., 0., -1.], [0., 1., 0.], [1., 0., 0.]])


def _polar_source(layer, budget):
    # physical_source fixes the network at the equator. Rotate the vertices before funding.
    network = F3.three_plates(sphere=F3.sphere(radius=10.), time_s=0.,
        longitudes_deg=(-240., -180., -120., -60., 0., 60.), tilt=Rotation.from_matrix(_ROTATION))
    factor = layer.volume_per_area_m
    shell = F3.material(network, phases=('crust',), basis=None,
        mass_per_area_kg_m2={'crust': float(Q(1.1)*factor)}, thickness_m={'crust': float(factor)})
    sphere = S.initial_sphere(network, shell)
    records = []
    for cohort in shell.cohorts:
        temperature = 1.25 if cohort.cohort_id == 'inherited-A' else 1.75
        sublayer = material.Sublayer('synthetic', 'crust', 3., 1.1, 0., .1, 1., 0.,
            temperature, temperature, 'test:constant-creep', 0.)
        records.append(material.CohortRecord(cohort.cohort_id, 'test:physical-profile', 'test:thermal',
            (sublayer,), 1., None, None, (.3,), material.BondRecord(cohort.cohort_id, False, 'UNKNOWN'),
            volume_convention=V.PHYSICAL_RADIAL_SHELL, reference_radius_m=10., radial_depths_m=(0., 3.)))
    moving = material.declare_moving(sphere, tuple(records), enthalpy_reference_k=1., budget=budget)
    faces = ('s03-b02', 's04-b02')
    footprint = bridges.Footprint('test:regional-owner', faces, 0., math.pi/2, 0., 0., 3., '3d')
    patches = {p.face_id: p.patch_id for p in sphere.material.support.patches}
    sources = tuple((patches[face], 0) for face in faces for _ in range(4))
    return [sphere, moving, footprint, sources, (1., 1., 1.), (-.5, 1., -2.)]


@contextmanager
def _build_setup(*, quarter_turn=False, budget):
    layer = V.RadialLayer(10, 0, 3, budget=budget)
    options = dict(budget=budget, reference_pa=0., pressure_space='q1-p0', material_quadrature=True)
    if quarter_turn:
        fixture = contextmanager(RF._build_differential_fixture)(_polar_source(layer, budget), **options)
        axis = _ROTATION[:, 2]
    else:
        fixture = RF.radial_differential_fixture(**options)
        axis = np.array([0., 0., 1.])
    with fixture as case, ExitStack() as stack:
        sphere = case['source'][0]
        network, native, collar, state = sphere.network, case['native'], case['collar'], case['state']
        current, partition = SF.initial_partition(case, max_components=4096)
        width = Q(32000)
        policy = dict(initial_relative_error=Q(1, 10), max_initial_width_m3=width,
            max_relative_material_error=Q(1), max_l1_material_error_m3=width,
            max_relative_rebase=Q(1), max_l1_rebase_m3=width)
        bounds, mesh = initial_metrics(case, partition, physical_volume_error_m3=width,
            thermal_volume_error_m3=width, max_leaves=1 << 20, max_witness_refinements=32,
            measure_policy=policy)
        owner = stack.enter_context(SF.initial_spatial_owner(case, partition, bounds, mesh,
            created_tracers=('tracer:accumulated_strain_ii',), measure_policy=policy))
        prototype = stack.enter_context(PreparedRegionalStokes3D(native.cells, native.lengths_m,
            native._cs.viscosity_pa_s, native._pattern, scales=native._ms,
            reference_viscosity_pa_s=native._cs.viscosity_pa_s, frame_id=native._frame,
            vertical_datum=native._datum, material_source=native.plan_id, method='direct',
            physical_mean_pressure_pa=None, budget=budget, **native._pressure_reference_args))
        datum = RadialDatum(10., 1., 1., 7., 1.1, 0., 'test datum')
        reservoir = DP.prescribe_reservoir_pressure(case['funding'], collar, prototype,
            pressure_at_origin_pa=Q(5), gradient_pa_m=(0, 0, 0), origin_world_m=(0, 0, 0),
            source='five', budget=budget)
        force = DP.differential_pressure_forcing(sphere, network, current, case['funding'], collar,
            state, owner.initial_state, prototype, datum, reservoir, supports=partition.supports,
            exterior_parent_state_id=sphere.state_id, max_torque_width_n_m=Q(1, 20),
            max_operator_error=Q(1, 10**20), max_leaves=16384, budget=budget)
        pair_basis = np.kron(np.eye(2), axis[:, None])
        global_basis = np.vstack([pair_basis[:3] if p == 'A' else pair_basis[3:] for p in network.plate_ids])
        trace = stack.enter_context(T.PreparedDifferentialTrace(prototype, case['volume_map'],
            current, layer, network=network, plate_ids=('A', 'B'), endpoint='current', open_side='z0',
            max_moment_width=trace_moment_width(native), max_volume_width=0, max_leaves=64,
            budget=budget, component_partition=partition))
        lift = stack.enter_context(T.DifferentialPlateBoundaryLift(network, prototype, case['volume_map'],
            trace, 'boundary-m04', angular_rate_basis=pair_basis, map_source='coaxial test',
            constraint_source=CONSTRAINT_SOURCE, **T.REPORT_ONLY_TRACE_LIMITS, budget=budget))
        tractions = {side: (force.array('reservoir_native_traction_pa') if side == 'z0'
                            else np.zeros_like(prototype.coordinates(side))) for side in SIDES}
        gravity = radial_gravity_field(collar, datum, budget=budget)

        def authored(torque):
            vector = torque*axis
            return F4.authored_forcing(network,
                {'A': tuple(vector), 'B': tuple(-vector), 'C': (0., 0., 0.)}, drag=.001)

        base = authored(0.)
        prepared = D.prepare(network, base)

        def run(torque, check_modes):
            forcing = base if torque == 0. else authored(torque)
            exterior = D.balance(network, forcing, prepared=prepared,
                parent_state_id=sphere.state_id, interval=(0, 1, 0., .001))
            with R.PreparedRegionalDriving(network, forcing, exterior, prepared, lift, budget=budget,
                    differential_pressure=force, pressure_native=prototype,
                    global_angular_rate_basis=global_basis, global_constraint_source=CONSTRAINT_SOURCE) as driver:
                coupling = driver.coupling()
                check_modes(coupling['boundary_modes_m'])
                stage = collar.source_flow_stage(state, .001, velocity_m_s=0., dynamic_traction_pa=tractions,
                    gravity_m_s2=gravity, additional_body_force_n_m3=0., driving_source=driver.driving_id,
                    heat_source_w_m3=0., heat_source='none', coupling=coupling)
                mechanics = stage.source_stage.initial_mechanics
                exchange = driver.reconstruct(mechanics,
                    parent_state_id=state.native_state.result_id, time_s=0.).exchange
                work = exchange.descriptor()
                result = dict(q=exchange.array('native_generalized_rates_s_inv'),
                    omega=exchange.array('omega_rad_s'), torque=exchange.array('regional_resisting_torque_n_m'),
                    exterior=work['exterior_resistance_work_w'], driving=work['external_driving_work_w'],
                    viscous=mechanics.descriptor()['power_w']['viscous_dissipation'])
                return exchange.array('physical_boundary_position_m'), coupling['external_generalized_force_j'], result

        yield network.plate_ids, force.descriptor()['exact_torque_bounds'], run


def _reference(rotation, plate_ids):
    """Independent unit-box Q2/(Q1+P0) virtual work for the three spherical lunes."""
    frame = rotation @ np.array([[0., 0., 1.], [1., 0., 0.], [0., 1., 0.]])
    grid = np.indices((5, 5, 5)).reshape(3, -1).T / 4
    positions = rotation @ [10., 0., 0.] + (grid + [-.5, 1., -2.]) @ frame.T
    nodes = np.arange(125).reshape(5, 5, 5)
    axis = rotation[:, 2]
    pair = np.kron(np.eye(2), axis[:, None])

    # Each cell has side 1/2, so dx/dxi = 1/4 in every direction.
    x, weights = np.polynomial.legendre.leggauss(3)
    weights /= 4
    q2 = np.column_stack((x * (x - 1) / 2, 1 - x*x, x * (x + 1) / 2))
    dq2 = 4 * np.column_stack((x - .5, -2*x, x + .5))
    q1 = np.column_stack((1 - x, 1 + x)) / 2
    face_shape = np.kron(q2, q2)
    face_weights = np.kron(weights, weights)
    face_integrals = face_weights @ face_shape
    face_mass = face_shape.T @ (face_weights[:, None] * face_shape)

    mass = np.zeros((125, 125))
    targets = np.zeros((125, 6, 3))
    rows = [[], [], []]
    fluxes = [[], [], []]
    load = np.zeros((125, 3))
    hydro = np.zeros_like(load)
    for normal, end, i, j in np.ndindex(3, 2, 2, 2):
        wall = np.moveaxis(nodes, normal, 0)[4 * end]
        ids = wall[2*i:2*i+3, 2*j:2*j+3].ravel()
        points = face_shape @ positions[ids]
        pressure = 1.1 * (10 - np.linalg.norm(points, axis=1))
        if (normal, end) == (2, 0):
            load[ids, 2] += face_shape.T @ (face_weights * (5 - pressure))
            continue
        hydro[ids, normal] -= (2*end - 1) * (face_shape.T @ (face_weights * pressure))
        mass[np.ix_(ids, ids)] += face_mass
        owner = end if normal == 0 else i
        block = slice(3*owner, 3*owner + 3)
        # Rigid rotations are affine, hence exact in the nodal Q2 basis.
        rigid = np.cross(np.eye(3), positions[ids, None, :]) @ frame
        targets[ids, block] += np.einsum('ij,jab->iab', face_mass, rigid)
        row, flux = np.zeros(125), np.zeros(6)
        row[ids] = face_integrals
        flux[block] = face_integrals @ rigid[:, :, normal]
        rows[normal].append(row)
        fluxes[normal].append(flux)

    held = mass.diagonal() > 0
    boundary_mass = mass[np.ix_(held, held)]
    full = np.zeros((6, 125, 3))
    for component in range(3):
        constraints = np.array(rows[component])[:, held]
        count = len(constraints)
        kkt = np.block([[boundary_mass, constraints.T],
                        [constraints, np.zeros((count, count))]])
        rhs = np.vstack((targets[held, :, component], fluxes[component]))
        full[:, held, component] = linalg.solve(kkt, rhs)[:-count].T
    modes = np.einsum('ak,aij->kij', pair, full)

    # Common element matrices, with the cell viscosity factored out.
    shape = np.kron(face_shape, q2)
    weight = np.kron(face_weights, weights)
    gradients = np.stack((np.kron(np.kron(dq2, q2), q2),
                          np.kron(np.kron(q2, dq2), q2),
                          np.kron(face_shape, dq2)), axis=-1)
    raw = np.einsum('qaj,ci->qacij', gradients, np.eye(3))
    strain = ((raw + raw.swapaxes(-1, -2)) / 2).reshape(27, 81, 9)
    stiffness = 2 * np.einsum('q,qai,qbi->ab', weight, strain, strain)
    div = -weight[:, None] * gradients.reshape(27, 81)
    continuous = np.kron(np.kron(q1, q1), q1).T @ div
    constant = div.sum(axis=0)
    pressure_nodes = np.arange(27).reshape(3, 3, 3)
    temperature = np.array([1.25, 1.75])
    viscosity = np.exp(1 / (8.31446261815324 * temperature))
    viscous = np.zeros((375, 375))
    divergence = np.zeros((34, 375))
    for number, cell in enumerate(np.ndindex(2, 2, 2)):
        ids = nodes[tuple(slice(2*i, 2*i+3) for i in cell)].ravel()
        pids = pressure_nodes[tuple(slice(i, i+2) for i in cell)].ravel()
        dofs = (3 * ids[:, None] + np.arange(3)).ravel()
        viscous[np.ix_(dofs, dofs)] += viscosity[cell[0]] * stiffness
        divergence[np.ix_(pids, dofs)] += continuous
        if number < 7:  # The continuous space already spans a global constant.
            divergence[27 + number, dofs] = constant
        points = shape @ positions[ids]
        radial = points / np.linalg.norm(points, axis=1, keepdims=True)
        buoyancy = 1.1 * .02 * (temperature[cell[0]] - 1)
        load[ids] += buoyancy * (shape.T @ (weight[:, None] * (radial @ frame)))

    # Solve the loaded problem and both homogeneous lifts together.
    fixed = np.repeat(held, 3)
    free = ~fixed
    saddle = np.block([[viscous[np.ix_(free, free)], divergence[:, free].T],
                       [divergence[:, free], np.zeros((34, 34))]])
    velocity = np.column_stack((np.zeros(375), modes.reshape(2, -1).T))
    coupling = np.vstack((viscous[np.ix_(free, fixed)], divergence[:, fixed]))
    rhs = np.column_stack((np.r_[load.ravel()[free], np.zeros(34)],
                           -coupling @ velocity[fixed, 1:]))
    solution = linalg.lu_solve(linalg.lu_factor(saddle), rhs)
    velocity[free] = solution[:-34]
    stress = viscous @ velocity
    dissipation = velocity.T @ stress
    reaction = stress + divergence.T @ solution[-34:]
    reaction[:, 0] += (hydro - load).ravel()
    torque_map = full.reshape(6, -1) @ reaction
    regional = pair.T @ torque_map

    # Integrate c_d R^4 (I - n n^T) over each pole-to-pole sector.
    limits = {'C': (-240, -120), 'A': (-120, 0), 'B': (0, 120)}
    drag = np.zeros((9, 9))
    basis = np.zeros((9, 2))
    indices = {plate: i for i, plate in enumerate(plate_ids)}
    for plate, i in indices.items():
        a, b = np.radians(limits[plate])
        mean = 4 * (b - a) / 3
        offset = (np.sin(2*b) - np.sin(2*a)) / 3
        xy = (np.cos(2*b) - np.cos(2*a)) / 3
        tensor = np.array([[mean - offset, xy, 0], [xy, mean + offset, 0], [0, 0, mean]])
        block = slice(3*i, 3*i + 3)
        drag[block, block] = 10 * rotation @ tensor @ rotation.T
        basis[block, 0 if plate == 'A' else 1] = axis
    exterior = basis.T @ drag @ basis
    resistance = exterior + regional[:, 1:]
    pair_indices = [indices['A'], indices['B']]

    def solve(drive):
        q = linalg.solve(resistance, drive - regional[:, 0])
        coeff = np.r_[1., q]
        omega = basis @ q
        torque = np.zeros((3, 3))
        torque[pair_indices] = (torque_map @ coeff).reshape(2, 3)
        return dict(q=q, omega=omega.reshape(3, 3), torque=torque,
                    exterior=float(q @ exterior @ q), driving=float(q @ drive),
                    viscous=float(coeff @ dissipation @ coeff))

    return positions, modes, solve


def _pressure_terms():
    """Axial torque on A. Split the reservoir where the first exit changes."""
    nodes, weights = np.polynomial.legendre.leggauss(16)

    def integrate(function, left, right, split=False):
        total = 0.
        for node, weight in zip(nodes, weights, strict=True):
            x = left + (node + 1) * (right - left) / 2
            intervals = ((1., x/4), (x/4, 2.)) if split else ((1., 2.),)
            for low, high in intervals:
                z = low + (nodes + 1) * (high - low) / 2
                values = function(x, z, np.hypot(x, z))
                total += weight * x * (high - low) / 2 * (weights @ values)
        return total * (right - left) / 2

    density = 1.089
    excess = 1.1 - density

    def reservoir(x, z, radius):
        depth = radius * (np.minimum(8/x, 2/z) - 1)
        return density * (10 - radius) + excess * depth

    return {
        'hydrostatic_wall': -excess/3 * integrate(lambda x, z, r: r - 343/r**2, 7.75, 8.),
        'native_owned_wall': -density * integrate(lambda x, z, r: 10 - r, 8., 9.),
        'reservoir_removed_wall': -integrate(reservoir, 7.75, 8., split=True),
        'reservoir_imposed_cut': -335/32,
    }


class RegionalDrivingIndependentReferenceTests(unittest.TestCase):
    def _relative(self, actual, expected, limit, label):
        scale = np.linalg.norm(expected)
        self.assertGreater(scale, 0., label)
        self.assertLessEqual(np.linalg.norm(actual - expected) / scale, limit, label)

    def _pressure(self, bounds, plates, axis):
        terms = _pressure_terms()
        # Both frames have a single signed Cartesian spin component.
        j = int(np.argmax(np.abs(axis)))
        for name, value in terms.items():
            rows = bounds[name + '_torque_n_m']

            def interval(plate, rows=rows):
                pair = rows[plates.index(plate)][j]
                return np.sort([int(axis[j]) * _decode(v) for v in pair])

            for (low, high), target in ((interval('A'), value),
                                        (interval('B') + interval('C'), -value)):
                self.assertLessEqual(float(low) - 1e-11, target, name)
                self.assertLessEqual(target, float(high) + 1e-11, name)
        return (terms['hydrostatic_wall'] - terms['native_owned_wall']
                + terms['reservoir_imposed_cut'] - terms['reservoir_removed_wall'])

    def _exercise(self, budget, quarter_turn):
        rotation = _ROTATION if quarter_turn else np.eye(3)
        with _build_setup(budget=budget, quarter_turn=quarter_turn) as (plates, bounds, run):
            positions, modes, solve = _reference(rotation, plates)
            pressure = self._pressure(bounds, plates, rotation[:, 2])

            def check_modes(actual):
                self._relative(actual, modes, 1e-11, 'projected boundary modes')

            rates = {}
            for torque in ((0.1,) if quarter_turn else (0., 0.1, 0.2)):
                xyz, midpoint, actual = run(torque, check_modes)
                rates[torque] = actual['omega']
                if torque == 0.2:
                    continue
                drive = np.array([1., -1.]) * (pressure + torque)
                continuum = solve(drive)
                # Observed agreement only. The pressure intervals do not bound relative rates.
                self._relative(actual['omega'], continuum['omega'], 1e-4, 'continuum omega')
                isolated = solve(midpoint)
                self._relative(actual['omega'], isolated['omega'], 1e-11, 'midpoint omega')
                if torque == 0.:
                    continue
                np.testing.assert_allclose(xyz, positions, atol=1e-8, rtol=0.)
                for key in ('torque', 'q', 'exterior', 'driving', 'viscous'):
                    self._relative(actual[key], continuum[key], 1e-4, 'continuum ' + key)
                    self._relative(actual[key], isolated[key], 1e-11, 'midpoint ' + key)
                if quarter_turn:
                    _, _, aligned = _reference(np.eye(3), plates)
                    for key, value in aligned(drive).items():
                        if key in ('omega', 'torque'):
                            value = value @ rotation.T
                        self._relative(actual[key], value, 1e-4, 'rotated ' + key)
            if not quarter_turn:
                residual = (rates[0.2] - rates[0.]) - 2 * (rates[0.1] - rates[0.])
                self.assertLessEqual(np.linalg.norm(residual) / np.linalg.norm(rates[0.1]), 1e-11)

    def _check_frame(self, quarter_turn):
        budget = WorkBudget(1 << 30)
        self._exercise(budget, quarter_turn)
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_aligned_coupled_driving_and_affine_linearity(self):
        self._check_frame(False)

    def test_quarter_turn_covariance(self):
        self._check_frame(True)
