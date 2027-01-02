"""Seeded worlds before mechanics (design seeded-world-iv-chain-r3): profile admission, placement and refusals,
the seeded fixture's controls and bounds, and the fixture routes that must not move."""
from contextlib import nullcontext
import dataclasses
from fractions import Fraction as Q
import io
import itertools
import json
import os
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_shared.execution.world_spec import validate_world_spec
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics._private.integration import run_fresh_interval as F
from atlas_tectonics._private.integration import fresh_interval_driver as DRIVER
from atlas_tectonics._private.integration import runtime_collar_funding as FUNDING
from atlas_tectonics._private.integration import runtime_interval_predictor as PREDICTOR
from atlas_tectonics._private.integration import runtime_joined_control as JOINED
from atlas_tectonics._private.integration import world_preflight as PREFLIGHT
from atlas_tectonics._private.integration.heat import initial_spatial_owner as SPATIAL
from atlas_tectonics.integration.geometry import differential_coupling as COUPLING
from atlas_tectonics.integration.geometry import differential_geometry as GEOMETRY
from atlas_tectonics.integration.geometry import differential_mesh as MESH
from atlas_tectonics.integration.geometry import differential_trace as TRACE
from atlas_tectonics._private.integration.heat import runtime_radial_fixture as RF
from atlas_tectonics._private.integration.world_preflight import world_preflight
from atlas_tectonics._private.regional import runtime_regional_source as S
from atlas_tectonics.regional.execution3d import PreparedRegionalStokes3D


if __package__ == 'integration':
    from fixtures.seeded_world_fixtures import world
else:
    from ..fixtures.seeded_world_fixtures import world


class ProfileAdmission(unittest.TestCase):
    """FreshProfile.read checks the world block before anything else in the profile is used."""

    def read(self, extra, environment):
        fields = {'schema', 'workspace', 'completed_query_store', 'qualification_status', 'native_root', 'import_roots',
                  'modules', 'advance_driver', 'output_directory', 'store_directory', 'completed_query_directory',
                  'completed_query_limits', 'historical_inputs'}
        row = dict(dict.fromkeys(fields), schema=F.PROFILE_SCHEMA, **extra)
        with mock.patch.object(F.RUN, 'ordinary', lambda path: path), \
                mock.patch.object(F.RUN, 'pinned_json', lambda path, pin: row), \
                mock.patch.dict('os.environ', environment, clear=False):
            F.FreshProfile.read('profile.json', 'pin')

    def test_refusals_come_before_the_rest_of_the_profile(self):
        e1_d2 = world(3, 6371000.0, lengths_m=[300000.0]*3, depth_range_m=[0.0, 660000.0])
        with self.assertRaisesRegex(F.FreshRefused, 'plate_count must be 2 or 3'):
            self.read({'world': world(plate_count=4)}, {})
        with self.assertRaisesRegex(F.FreshRefused, 'q297 regression fixture'):
            self.read({'world': world()}, {'ATLAS_REAL_INPUT_QUALIFICATION': 'C:/q297'})
        for extra in ({'world': e1_d2, 'world_preset': 'unknown'},
                      {'world': e1_d2, 'world_preset': None},
                      {'world': world(2, 6371000.0), 'world_preset': 'earth-scale-e1-d2-v1'},
                      {'world': world(3, 100.0), 'world_preset': 'earth-scale-e1-d2-v1'},
                      {'world': world(3, 6371000.0, lengths_m=[200000.0]*3, depth_range_m=[0.0, 660000.0]),
                       'world_preset': 'earth-scale-e1-d2-v1'},
                      {'world': world(3, 6371000.0, lengths_m=[300000.0]*3, depth_range_m=[0.0, 500000.0]),
                       'world_preset': 'earth-scale-e1-d2-v1'},
                      {'world_preset': 'earth-scale-e1-d2-v1'}):
            with self.subTest(extra=extra), self.assertRaisesRegex(F.FreshRefused, 'world_preset must be'):
                self.read(extra, {})
        with self.assertRaisesRegex(F.FreshRefused, 'helper bindings required'):
            self.read({'world': e1_d2, 'world_preset': 'earth-scale-e1-d2-v1'}, {})

    def test_the_fixture_passes_the_world_check(self):
        # Past the world check, the profile's next check refuses the dummy's empty helper bindings.
        for extra in ({}, {'world': {'kind': 'fixture', 'name': 'radial-differential-v1'}}):
            with self.subTest(extra=extra), self.assertRaisesRegex(F.FreshRefused, 'helper bindings required'):
                self.read(extra, {'ATLAS_REAL_INPUT_QUALIFICATION': 'C:/q297'})


class Placement(unittest.TestCase):
    def test_both_plate_counts_place_and_map_the_box(self):
        for plates, radius, faces in ((3, 100.0, ['s02-b01', 's03-b01']), (2, 6371000.0, ['f_n_box', 'f_s_box'])):
            with self.subTest(plates=plates):
                report = world_preflight(world(plates, radius))
                self.assertEqual(report['footprint_faces'], faces)
                self.assertEqual((report['mapped_cells'], report['partition_attempt']), (8, 0))

    def test_a_narrow_seed_draws_its_next_candidate(self):
        # A wide box most seeds' first candidate cannot hold; each seed moves deterministically to a later one.
        attempts = {}
        for seed in (42, 0):
            report = world_preflight(world(lengths_m=[80.0, 10.0, 10.0], seed=seed))
            attempts[seed] = report['partition_attempt']
        self.assertEqual(attempts, {42: 1, 0: 4})
        checked = validate_world_spec(world(lengths_m=[80.0, 10.0, 10.0]))
        with RF.differential_fixture_for_world(checked, budget=WorkBudget(1 << 30)) as case:
            case['force_control'].validate_case(case)

    def test_impossible_boxes_refuse_before_any_partition(self):
        with mock.patch.object(S, 'generate_planetary_partition', side_effect=AssertionError('drew a partition')):
            for raw, text in ((world(lengths_m=[200.0, 10.0, 10.0]), 'narrow 3-plate sector'),
                              (world(2, 100.0, lengths_m=[10.0, 80.0, 10.0]), 'narrow 2-plate sector'),
                              (world(lengths_m=[10.0, 80.0, 10.0]), '40-degree panel'),
                              (world(lengths_m=[10.0, 10.0, 40.0]), 'radial shell')):
                with self.subTest(text=text), self.assertRaisesRegex(S.SeededWorldRefused, text):
                    world_preflight(raw)

    def test_refusals_before_mechanics(self):
        for odd in (world(collar_cells=[3, 2, 2]), world(2, 6371000.0, collar_cells=[2, 3, 2])):
            with self.subTest(odd=odd['collar_cells']), self.assertRaisesRegex(S.SeededWorldRefused, 'must be even'):
                world_preflight(odd)

    def test_the_checked_box_is_the_mapped_box(self):
        # At radius 3 the default length is 3/10 rounded once; the map and the containment check share it.
        checked = validate_world_spec(world(radius=3.0))
        with S.seeded_physical_source(checked, WorkBudget(1 << 28)) as (source, layout):
            mapped = S.physical_map(source, WorkBudget(1 << 28), cells=layout['cells'])
            self.assertEqual(mapped.record()['request']['lengths_m'], [float(Q(3, 10))] * 3)
            self.assertEqual(layout['control_shell'][3], Q(float(Q(3, 10))))

    def test_a_rectangular_box_matches_its_control(self):
        for checked in (world(lengths_m=[8.0, 12.0, 10.0]),
                        world(2, 6371000.0, lengths_m=[400000.0, 800000.0, 637100.0])):
            with self.subTest(plates=checked['plate_count']), \
                    RF.differential_fixture_for_world(validate_world_spec(checked), budget=WorkBudget(1 << 30)) as case:
                control = case['force_control']
                control.validate_case(case)
                wrong = dataclasses.replace(control, shell=(*control.shell[:3], control.shell[3] + 1, *control.shell[4:]))
                with self.assertRaisesRegex(ValueError, 'the box the control shell declares'):
                    wrong.validate_case(case)

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as folder:
            def run(text):
                path = os.path.join(folder, 'world.json')
                with open(path, 'w', encoding='utf-8') as stream:
                    stream.write(text)
                with mock.patch('sys.stdout', new=io.StringIO()) as out:
                    status = PREFLIGHT.main([path])
                return status, json.loads(out.getvalue())
            self.assertEqual(run(json.dumps(world()))[0], 0)
            status, report = run(json.dumps(world(collar_cells=[3, 2, 2])))
            self.assertEqual((status, report['status']), (2, 'REFUSED'))
            self.assertEqual(run(json.dumps(world(radius=10**400)))[0], 2)
            with mock.patch.object(PREFLIGHT, 'WorkBudget', lambda size: WorkBudget(1 << 16)):
                status, report = run(json.dumps(world()))
            self.assertEqual((status, report['status']), (2, 'REFUSED'))
            self.assertEqual(run('{not json')[0], 2)
            with mock.patch('sys.stdout', new=io.StringIO()) as out:
                self.assertEqual(PREFLIGHT.main([os.path.join(folder, 'missing.json')]), 2)
            self.assertEqual(json.loads(out.getvalue())['status'], 'REFUSED')


class SeededFixture(unittest.TestCase):
    def test_controls_and_bounds_follow_the_world(self):
        checked = validate_world_spec(world())
        with RF.differential_fixture_for_world(checked, budget=WorkBudget(1 << 30)) as case:
            control, network = case['force_control'], case['source'][0].network
            control.validate_case(case)
            self.assertEqual(control.family, 'seeded-coaxial')
            self.assertEqual(case['source'][2].face_ids, ('s02-b01', 's03-b01'))
            shell = 4*Q(314159, 100000)/3*(Q(100)**3-Q(70)**3)
            self.assertEqual(case['ale_volume_error_m3'], shell/100)
            self.assertEqual(case['initial_metrics'], dict(physical_volume_error_m3=shell/1000,
                                                           thermal_volume_error_m3=shell/100, max_thermal_span_m=Q(10)))
            self.assertEqual(case['measure_policy_widths'], dict(max_initial_width_m3=shell/1000,
                max_l1_material_error_m3=shell/100, max_l1_rebase_m3=shell/1000))
            self.assertEqual(case['reservoirs'][0].depth_m, Q(10)/2/4)
            self.assertEqual(case['max_thermal_span_m'], Q(10))
            rates = {plate: (0., 0., 1. if plate == control.plates[0] else 0.) for plate in network.plate_ids}
            self.assertEqual(control.stream_reference_volume(rates, 1.), 2*(Q(100)**3-Q(70)**3)/3)

    def test_two_plates_prepare_an_interval_and_its_stream_scale(self):
        with RF.differential_fixture_for_world(validate_world_spec(world(2, 6371000.0)),
                                               budget=WorkBudget(1 << 30)) as case:
            control, network = case['force_control'], case['source'][0].network
            control.validate_case(case)
            self.assertEqual((case['supplies'], case['sinks']), ((), ()))
            rates = np.array([[0., 0., 1e-3 if plate == control.plates[0] else 0.] for plate in network.plate_ids])
            by_plate = {plate: tuple(row) for plate, row in zip(network.plate_ids, rates, strict=True)}
            motion = COUPLING._motion_from_rates(network, network.step+1, 1., rates, case['supplies'], case['sinks'])
            interval = GEOMETRY.prepare_differential_interval(network, motion, end_time_s=network.time_s+1.,
                angular_velocity_by_plate_rad_s=by_plate, max_leaves=64, budget=case['budget'])
            low, high = control.shell[4:6]
            self.assertEqual(control.stream_reference_volume(by_plate, 1.),
                             float(Q(1e-3)*(high**2-low**2)/2*control.shell[3]/2))
            _, partition = SPATIAL.initial_partition(case, max_components=4096)
            self.assertGreater(JOINED.stream_allowance(partition, interval, 8, force_control=control)[0], 0)

    def test_an_earth_sized_million_year_trace_is_recorded_not_refused(self):
        # A fixed limit of 10,000 refused this step (#125): the squared error is about 367,000 m4/s.
        duration, budget = 3.15576e13, WorkBudget(1 << 30)
        with RF.differential_fixture_for_world(validate_world_spec(world(2, 6371000.0)), budget=budget) as case:
            control, network, native = case['force_control'], case['source'][0].network, case['native']
            boundary = control.boundary(network)
            plates = boundary.left_plate_id, boundary.right_plate_id
            rates = np.array([[0., 0., 1e-16 if plate == control.plates[0] else 0.] for plate in network.plate_ids])
            motion = COUPLING._motion_from_rates(network, network.step+1, duration, rates, case['supplies'], case['sinks'])
            interval = GEOMETRY.prepare_differential_interval(network, motion, end_time_s=network.time_s+duration,
                angular_velocity_by_plate_rad_s=dict(zip(network.plate_ids, map(tuple, rates), strict=True)),
                max_leaves=64, budget=budget)
            current, start = SPATIAL.initial_partition(case, max_components=4096)
            finite = SimpleNamespace(state_id='s', _owner=SimpleNamespace(owner_id='o'), record=lambda: dict(
                stocks=case['finite_rows'], registry_id=case['registry'].registry_id))
            partition = GEOMETRY.prepare_interval_partition(start, interval, case['funding'], case['source'][0],
                case['collar'], finite_stock_state=finite, max_components=4096, budget=budget)
            width, _ = JOINED.stream_allowance(partition, interval, 8, force_control=control)
            basis, _ = control.basis(network, plates)
            with PreparedRegionalStokes3D(native.cells, native.lengths_m, native._cs.viscosity_pa_s, native._pattern,
                    scales=native._ms, reference_viscosity_pa_s=native._cs.viscosity_pa_s, frame_id=native._frame,
                    vertical_datum=native._datum, material_source=native.plan_id, method='direct',
                    physical_mean_pressure_pa=None, budget=budget, **native._pressure_reference_args) as prototype, \
                    mock.patch.object(PREDICTOR.R, 'PreparedRegionalDriving', lambda *a, **k: nullcontext(a[4])):
                build = PREDICTOR.interval_predictor(case, network=network, current=current, prototype=prototype,
                    forcing=None, exterior=None, prepared=None, pressure=None, plates=plates, boundary=boundary,
                    basis=basis, global_basis=None, force_control=control)
                with build(interval, partition, width) as lift:
                    trace, omega = lift._trace, rates[[network.plate_ids.index(p) for p in plates]]
                    reaction, velocity = np.ones(trace.modes().shape[1:]), trace.velocity(omega)
                    account = lift.trace_account(omega, reaction)
                    # The same trace through the final audit, whose stage and force are stand-ins.
                    record, described = trace._interval.record(), trace.descriptor()
                    mechanics = SimpleNamespace(result_id='m', nbytes=0, array=lambda name: velocity if name == 'velocity_m_s' else reaction)
                    faces = SimpleNamespace(measure_id='f',
                        _stage=SimpleNamespace(result_id='g', source_stage=SimpleNamespace(initial_mechanics=mechanics)),
                        record=lambda: dict(mechanical_result_id='m', volume_map_id=described['volume_map_id'], parent_state_id='p',
                                            start_time_s=record['start_time_s'], end_time_s=record['end_time_s']))
                    force = SimpleNamespace(result_id='r', array=lambda name: omega, descriptor=lambda: dict(
                        schema=TRACE.D.SCHEMA+'.result', native_result_id='m', time_s=0, algebra_relative_residual=0.,
                        virtual_work_relative_residual=0., driving=dict(network_id=record['parent_network_id'], plate_ids=plates,
                            material_source=described['material_source'], lift=dict(trace=described))))
                    audit = TRACE.audit_interval_solution(trace, faces, force, budget=budget, **TRACE.REPORT_ONLY_TRACE_LIMITS).record()
                    with self.assertRaisesRegex(TectonicsError, 'exceeds caller-declared bounds'):
                        trace.error_and_work(omega, reaction, max_l2_error_squared=10000, max_work_error=None)
        self.assertEqual(audit['trace_account']['l2_error_squared_bounds'], account['l2_error_squared_bounds'])
        self.assertIsNone(audit['max_l2_error_squared'])
        error, (low, high) = (TRACE.W._decode(account['l2_error_squared_bounds'][1]),
                              map(TRACE.W._decode, account['rigid_l2_energy_bounds']))
        self.assertGreater(error, 10000)
        self.assertLess(high-low, low/1000)
        self.assertLess(error, low/10)

    def test_funding_limits_scale_with_the_cell(self):
        for build, cell in ((lambda budget: RF.differential_fixture_for_world(validate_world_spec(world()), budget=budget),
                             Q(5)**3),
                            (lambda budget: RF.radial_differential_fixture(budget=budget), Q(1, 8))):
            with self.subTest(cell=cell), mock.patch.object(FUNDING.G, 'fund_full_cells',
                                                            wraps=FUNDING.G.fund_full_cells) as funded:
                with build(WorkBudget(1 << 30)):
                    options = funded.call_args.kwargs
            self.assertEqual(options['max_cell_volume_width_m3'], Q(8, 10**8)*cell)
            self.assertEqual(options['max_field_errors']['enthalpy_j'], Q(8, 10**7)*cell)


class ThermalSpanCap(unittest.TestCase):
    def capped(self, lines, span, budget=None):
        with MESH.B._Arena(budget or WorkBudget(1 << 26)) as arena:
            return MESH._capped_spans(lines, span, arena)

    def test_wide_gaps_split_evenly_and_every_knot_stays(self):
        lines = ((Q(-100), Q(0), Q(5), Q(10), Q(100)), (Q(0), Q(1)), (Q(-30), Q(30)))
        capped = self.capped(lines, Q(15))
        for axis, out in zip(lines, capped, strict=True):
            self.assertTrue(set(axis) <= set(out))
            self.assertEqual(list(out), sorted(out))
            self.assertTrue(all(b - a <= 15 for a, b in itertools.pairwise(out)))
        self.assertEqual(capped[0][:3], (Q(-100), Q(-100) + Q(100, 7), Q(-100) + Q(200, 7)))
        self.assertEqual(capped[1], lines[1])
        self.assertEqual(capped[2], (Q(-30), Q(-15), Q(0), Q(15), Q(30)))
        # Exact ceiling: a gap a hair over two spans needs three parts.
        self.assertEqual(len(self.capped(((Q(0), Q(30) + Q(1, 10**18)),), Q(15))[0]), 4)

    def test_added_knots_are_charged_before_they_are_made(self):
        with self.assertRaises(MemoryLimitError):
            self.capped(((Q(0), Q(1)),), Q(1, 10**9), WorkBudget(1 << 20))
        # Wide endpoints: the charge covers every new knot's own size, not each gap's ends once.
        for a, b in ((Q(1, 2**32768), 1 + Q(1, 2**32768)), (Q(1, 2**32768), 1 + Q(1, 3**20673))):
            budget = WorkBudget(1 << 30)
            with self.subTest(coprime=a.denominator != b.denominator), MESH.B._Arena(budget) as arena:
                before = budget.reserved_bytes
                out = MESH._capped_spans(((a, b),), Q(1, 1000), arena)
                charged = budget.reserved_bytes - before
            ratio = (b - a) * 1000
            self.assertEqual(len(out[0]) - 1, -(-ratio.numerator // ratio.denominator))
            self.assertGreaterEqual(charged, MESH.V._keep_bytes(out[0][1:-1], 2 * (len(out[0]) - 2)))

    def test_the_public_entry_validates_the_cap_once(self):
        self.assertIsNone(MESH._thermal_span(None, 0, object()))
        self.assertEqual(MESH._thermal_span(15.0, 1, None), Q(15))
        self.assertEqual(MESH._thermal_span(Q(3, 2), 1, None), Q(3, 2))
        for bad in (True, '1/2', float('nan'), float('inf'), 0, -1):
            with self.subTest(cap=bad), self.assertRaises(MESH.V.VolumeError):
                MESH._thermal_span(bad, 1, None)
        with self.assertRaisesRegex(MESH.V.VolumeError, 'end_geometry_provider'):
            MESH._thermal_span(1, 1, object())
        with self.assertRaisesRegex(MESH.V.VolumeError, 'needs max_witness_refinements'):
            MESH.build_differential_mesh(None, None, (), endpoint='start', max_geometry_volume_error_m3=1,
                                         max_leaves=1, budget=WorkBudget(1 << 20), max_thermal_span_m=1)

class FixtureRoutes(unittest.TestCase):
    def test_pressure_torque_width_scales_with_the_loaded_shell(self):
        from types import SimpleNamespace
        from atlas_tectonics._private.integration.coupling.initial_pressure_force import pressure_torque_width_n_m
        for (radius, top, bottom), width in (((10, 0, 3), Q(1, 4)), ((100, 20, 50), Q(1600))):
            layer = SimpleNamespace(radius_m=Q(radius), top_depth_m=Q(top), bottom_depth_m=Q(bottom))
            with self.subTest(layer=(radius, top, bottom)):
                self.assertEqual(pressure_torque_width_n_m(layer), width)
        e1_layer = SimpleNamespace(radius_m=Q(6371000), top_depth_m=Q(0), bottom_depth_m=Q(660000))
        rho, g, alpha, dt_k = Q(3300), Q(981, 100), Q(3, 10**5), Q(100)
        e1_width = pressure_torque_width_n_m(e1_layer, density_kg_m3=rho, gravity_m_s2=g,
                                             alpha_per_k=alpha, delta_t_k=dt_k)
        self.assertEqual(e1_width, Q(43362278787069000000000000))
        tau_scale = rho*g*alpha*dt_k*(e1_layer.radius_m-e1_layer.top_depth_m)**2*(
            e1_layer.bottom_depth_m-e1_layer.top_depth_m)**2
        self.assertEqual(e1_width/tau_scale, Q(5, 198))  # exact 1/39.6 ratio preserved

    def test_trace_moment_width_scales_with_the_smallest_cell_face(self):
        from types import SimpleNamespace
        from atlas_tectonics._private.integration.coupling.initial_pressure_force import trace_moment_width
        for (lengths, cells), width in ((((1, 1, 1), (2, 2, 2)), Q(1, 10**24)), (((8.0, 12.0, 10.0), (4, 2, 2)), Q(4, 10**23))):
            with self.subTest(lengths=lengths, cells=cells):
                self.assertEqual(trace_moment_width(SimpleNamespace(lengths_m=lengths, cells=cells)), width)
        odd = SimpleNamespace(lengths_m=(0.3, 0.3, 0.3), cells=(2, 2, 2))
        self.assertEqual(trace_moment_width(odd), Q(1, 10**24)*Q(0.3)**2)    # exact for binary64 inputs
        unit = SimpleNamespace(lengths_m=(1, 1, 1), cells=(2, 2, 2))
        self.assertEqual(trace_moment_width(unit, duration_s=Q(1, 1000)), Q(1, 10**24))
        e1_native = SimpleNamespace(lengths_m=(300000.0, 300000.0, 300000.0), cells=(2, 2, 2))
        dt_3kyr = Q(3000)*Q(36525, 100)*86400
        self.assertEqual(trace_moment_width(e1_native, duration_s=dt_3kyr), Q(8520552, 10**9))
        a_min = Q(150000)**2
        self.assertEqual(trace_moment_width(e1_native, duration_s=dt_3kyr)/(a_min*dt_3kyr), Q(4, 10**24))

    def test_earth_scale_preset_and_default_seeded_isolation(self):
        from atlas_tectonics._private.integration.coupling.initial_pressure_force import reservoir_pressure_inputs
        from atlas_tectonics.integration.coupling.radial_pressure import RadialDatum
        e1_world = validate_world_spec(world(3, 6371000.0, lengths_m=[300000.0]*3, depth_range_m=[0.0, 660000.0]))
        with RF.differential_fixture_for_world(validate_world_spec(world()), budget=WorkBudget(1 << 30)) as default_case:
            for key in ('reservoir_pressure', 'torque_width_args', 'basal_drag_pa_s_m'):
                self.assertNotIn(key, default_case)
            self.assertEqual(default_case['radial_datum'], (100.0, 70.0))
            self.assertEqual((default_case['force_control'].torque_n_m,
                              default_case['force_control'].step_duration_s), (.01, .001))
        with RF.differential_fixture_for_world(e1_world, budget=WorkBudget(1 << 30), pressure_space='q1-p0',
                                               material_quadrature=True, preset=RF.E1_D2_PRESET) as case:
            self.assertEqual(case['force_control'].torque_n_m, 1.0e27)
            self.assertEqual(case['force_control'].step_duration_s, 94672800000.0)
            self.assertEqual(case['basal_drag_pa_s_m'], 3.0e15)
            self.assertIsInstance(case['radial_datum'], RadialDatum)
            self.assertEqual((case['radial_datum'].mantle_density_kg_m3, case['radial_datum'].gravity_m_s2,
                              case['radial_datum'].reference_temperature_k, case['radial_datum'].support_radius_m),
                             (3300.0, 9.81, 1523.0, 5711000.0))
            self.assertEqual(case['torque_width_args'], dict(
                density_kg_m3=Q(3300), gravity_m_s2=Q(981, 100), alpha_per_k=Q(3, 10**5), delta_t_k=Q(100)))
            p0, grad, origin, source = reservoir_pressure_inputs(case, case['funding'], case['collar'], case['budget'])
            self.assertEqual((p0, grad, origin), (Q(15_539_040_000), (Q(-32373), Q(0), Q(0)), (Q(5_891_000), Q(0), Q(0))))
            self.assertEqual(source, 'E1-D2 Option B hydrostatic affine basal reservoir pressure')
            self.assertEqual(case['finite_rows'][0]['lineage']['birth_column']['surface_temperature_k'], 1523.0)
            self.assertEqual(case['material'].reference_temperature_k, 1523.0)
            self.assertEqual(case['supplies'][0].enthalpy_per_area_j_m2, 0.0)  # declared_areal_heat at T_ref=1523 K
            r0 = case['finite_rows'][0]['exact']
            m0 = sum(TRACE.W._decode(v) for k, v in r0.items() if k.startswith('component_mass_kg:'))
            self.assertEqual(TRACE.W._decode(r0['enthalpy_j']), m0*1200*1523)

    def test_two_band_funding_keeps_the_surface_stock_and_both_ridge_layers(self):
        earth = validate_world_spec(world(3, 6371000., lengths_m=[300000.]*3, depth_range_m=[0., 660000.]))
        radius, h, bottom = Q(6371000), Q(7000), Q(660000)
        upper = (radius**3-(radius-h)**3)/(3*radius**2)
        lower = ((radius-h)**3-(radius-bottom)**3)/(3*radius**2)
        deficit = h/2-h**2/(3*radius)+h**3/(12*radius**2)
        decode = TRACE.W._decode
        with RF.differential_fixture_for_world(earth, budget=WorkBudget(1 << 30), pressure_space='q1-p0',
                                               material_quadrature=True, preset=RF.S8_DEPTH_PRESET) as case:
            sphere, moving = case['source'][:2]
            cells = case['volume_map'].record()['cell_sources']
            self.assertEqual([row['sublayer'] for row in cells], [1]*8)
            self.assertEqual([r.sublayer for r in case['reservoirs']], [1]*4)
            west = cells[0]['cohort_id']
            patches = sphere.material.support.patches
            self.assertEqual(len({c.profile_id for c in moving.cohorts}), 2)
            fields = dict(moving._physical_columns)
            for patch in patches:
                cohort = moving.cohort(patch.cohort_id)
                self.assertEqual(cohort.kappa, (.3, .3))
                self.assertEqual(cohort.radial_depths_m, (0., h, bottom))
                delta = -50 if patch.cohort_id == west else 50
                self.assertEqual(fields[patch.patch_id][1], (3300*1200*(delta*upper-deficit),
                                                             3300*1200*delta*lower))

            registry = case['registry'].rows
            keys = sorted((p.patch_id, j) for p in patches for j in (0, 1))
            self.assertEqual([(r['lineage']['patch_id'], r['lineage']['sublayer'])
                              for r in registry[:len(keys)]], keys)
            self.assertEqual(len(registry), len(keys)+4)
            funding = case['funding'].descriptor()
            # Neither the native cells nor the basal carve may spend the shallow stock.
            self.assertEqual([(r['patch_id'], r['sublayer']) for r in funding['exterior_remainder']], keys)
            for account, remainder in zip(funding['source_accounts'], funding['exterior_remainder'], strict=True):
                if account['sublayer'] == 0:
                    self.assertEqual(remainder['stocks'], account['source'])
            basal = funding['basal_inventory']['stocks']
            self.assertEqual(len(basal), 4)
            for row in basal:
                patch, j = row['lineage']['source_key']
                self.assertEqual(j, 1)
                mass = 3300*150000**2*37500
                temperature = 1523+fields[patch][1][1]/(3300*1200*lower)
                self.assertEqual(decode(row['exact']['enthalpy_j']), mass*1200*temperature)

            births = [r for r in case['finite_rows'] if r['lineage']['kind'] == 'declared-finite-shell-birth']
            self.assertEqual(len(births), 4)
            self.assertEqual([s.side for s in case['supplies']], ['left', 'right'])
            for side, supply in enumerate(case['supplies']):
                column = RF.M.BirthColumn.from_record(births[2*side]['lineage']['birth_column'])
                source_id = RF.birth_source_id(supply, column)
                self.assertEqual(column.radial_depths_m, (0., h, bottom))
                for j, thickness in enumerate((upper, lower)):
                    index = len(keys)+2*side+j
                    row = births[2*side+j]
                    line = row['lineage']
                    self.assertEqual(registry[index]['lineage'], {
                        'kind': 'finite-supply', 'source_id': source_id,
                        'supply_id': supply.source, 'sublayer': j})
                    self.assertEqual((line['source_id'], line['sublayer'], line['component_id']),
                                     (source_id, j, registry[index]['component_id']))
                    volume = (radius/10)**2*thickness
                    mass = 3300*volume
                    self.assertEqual(decode(row['volume_m3']), volume)
                    self.assertEqual(decode(row['exact'][f'component_mass_kg:{index}']), mass)
                    self.assertEqual(volume+decode(line['admission_volume_projection_m3']),
                                     decode(line['declared']['volume_m3']))
                    self.assertEqual(mass+decode(line['admission_projection'][f'component_mass_kg:{index}']),
                                     decode(line['declared']['mass_kg']))
                    energy = decode(row['exact']['enthalpy_j'])
                    self.assertEqual(energy, mass*1200*1523)
                    self.assertEqual(decode(line['declared']['relative_heat_j']), 0)
                    self.assertEqual(energy+decode(line['admission_projection']['enthalpy_j']),
                                     decode(line['declared']['absolute_heat_j']))

    def test_plan_preparation_and_diagnostics_helpers(self):
        from pathlib import Path
        from atlas_tectonics._private.integration import plan_preparation as PP
        from atlas_tectonics._private.integration import run_prepared_restart as RPR
        from atlas_tectonics.integration.coupling.spatial_ale import GCLInfeasible
        prepared = PP.load_preparation(Path(RF.__file__))
        self.assertEqual(prepared.__name__, 'prepare_saved_plans')
        receipt = {'status': F.SEALED_STATUS['interval'], 'errors': [], 'final_reserved_bytes': 0,
                   'resources': {'sampled_peak_bytes': {'parent_rss': 2000},
                                 'sampled_peak_by_phase': {'advance-exactly-one-fresh-interval': {'parent_rss': 200},
                                                           'actual-differential-geometry': {'parent_rss': 1500}}},
                   'logical_budget_final': {'peak_reserved_bytes': 4096}}
        lineage = {'parent_verdict': {'producer_receipt_sha256': 'a'*64}, 'parent_adopted': {}}
        selector = SimpleNamespace(PARENT_SELECTION_SCHEMA='s',
                                   select_composed=lambda **kw: {'parent': kw['parent']})
        profile = SimpleNamespace(record=lambda: {})
        workers = lambda: F.measured_successor_workers(profile, lineage, 2, selector, logical_budget_bytes=8192)
        with mock.patch.object(F, 'mode_output', return_value=Path('.')), \
                mock.patch.object(F.RUN, 'pinned_json', return_value=receipt):
            self.assertEqual(workers()['parent']['phase_parent_peak_bytes'], 1500)
            receipt['errors'] = [{'type': 'E'}]
            with self.assertRaises(F.FreshRefused):
                workers()
            lineage['parent_adopted'] = {'review_approval_sha256': 'a'*64}
            workers()
            receipt['final_reserved_bytes'] = 1
            with self.assertRaises(F.FreshRefused):
                workers()
        infeasible = GCLInfeasible(['c1', 'c2'], Q(1, 3), Q(1, 2), Q(1, 6))
        payload = RPR._workload_error(infeasible)
        self.assertEqual(json.loads(json.dumps(payload)), {
            'type': 'GCLInfeasible', 'message': str(infeasible),
            'cut_cell_ids': ['c1', 'c2'], 'incoming_lower_m3': '1/3',
            'outgoing_upper_m3': '1/2', 'unsatisfied_m3': '1/6'})
        self.assertEqual(RPR._workload_error(ValueError('plain')), {'type': 'ValueError', 'message': 'plain'})

    def test_the_fixture_keeps_its_bounds_and_funding_transfer(self):
        from atlas_tectonics._private.integration.heat import original_continuation
        from .heat_control_calls import control_calls
        from atlas_tectonics._private.integration.coupling.initial_pressure_force import prepared_pressure_driving
        calls = control_calls(original_continuation.continuation_pressure_force)
        self.assertEqual([args for name, args, _ in calls if name == 'for_workflow'], [['workflow']])
        self.assertEqual([name for name, _, kw in calls if kw.get('_runtime_funding_transfer') == '_funding_transfer'],
                         ['prepared_pressure_driving'])
        calls = control_calls(prepared_pressure_driving)
        self.assertCountEqual([name for name, _, kw in calls
                               if kw.get('_runtime_funding_transfer') == '_runtime_funding_transfer'],
                              ['P.prescribe_reservoir_pressure', 'P.differential_pressure_forcing'])
        with RF.radial_differential_fixture(budget=WorkBudget(1 << 30), **DRIVER.FIXTURE) as case:
            self.assertNotIn('force_control', case)
            self.assertNotIn('max_thermal_span_m', case)
            self.assertEqual(case['reservoirs'][0].depth_m, Q(1, 4))
            from atlas_tectonics._private.integration.coupling.initial_pressure_force import trace_moment_width
            self.assertEqual(trace_moment_width(case['native']), Q(1, 10**24))    # legacy R=10 width unchanged
            # The identities the fresh reader rebuilds, as origin/remake f3649994 gives them.
            self.assertEqual(DRIVER.preparation_ids(case, None), {
                'owner': 'fbef693d077484e54163acb1cb14c01eedbff9262e95b39d6c6168776ab40678', 'spatial_owner': None,
                'native': 'cdcd3961c6e1832312857ede1be0c2ee2f9cbc7758b486435f02a7c13e2edb66',
                'collar': '9234b59a7d7f6be93960d42145166330faca05a1071f3c9de7d1c48a8ccde7b4',
                'map': '763bf1bb4c86447995984ab02b2df2a5eb3378614658993de8e707da00ccbfcc',
                'funding': '50be98516ec575a494353a4a7fde63ffed48e707162fddd14070be386d397054'})


if __name__ == '__main__':
    unittest.main()
