"""Seeded worlds before mechanics (design seeded-world-iv-chain-r3): profile admission, placement and refusals,
the seeded fixture's controls and bounds, and the fixture routes that must not move."""
from fractions import Fraction as Q
import unittest
from unittest import mock

from atlas_shared.execution.budgets import WorkBudget
from atlas_shared.execution.world_spec import RULES, validate_world_spec
from atlas_tectonics._private.integration import run_fresh_interval as F
from atlas_tectonics._private.integration.heat import runtime_radial_fixture as RF
from atlas_tectonics._private.integration.world_preflight import world_preflight
from atlas_tectonics._private.regional import runtime_regional_source as S


def world(plates=3, radius=100.0, **changes):
    raw = dict(kind='seeded-planetary-partition', radius_m=radius, seed=42, plate_count=plates,
               collar_cells=[2, 2, 2], boundary_classification_rule=RULES[plates])
    raw.update(changes)
    return raw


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
        with self.assertRaisesRegex(F.FreshRefused, 'plate_count must be 2 or 3'):
            self.read({'world': world(plate_count=4)}, {})
        with self.assertRaisesRegex(F.FreshRefused, 'q297 regression fixture'):
            self.read({'world': world()}, {'ATLAS_REAL_INPUT_QUALIFICATION': 'C:/q297'})

    def test_the_fixture_passes_the_world_check(self):
        # Past the world check the dummy profile fails on its first real field instead.
        for extra in ({}, {'world': {'kind': 'fixture', 'name': 'radial-differential-v1'}}):
            with self.subTest(extra=extra), self.assertRaises(Exception) as caught:
                self.read(extra, {'ATLAS_REAL_INPUT_QUALIFICATION': 'C:/q297'})
            self.assertNotIn('world', str(caught.exception))


class Placement(unittest.TestCase):
    def test_both_plate_counts_place_and_map_the_box(self):
        for plates, radius, faces in ((3, 100.0, ['s02-b01', 's03-b01']), (2, 6371000.0, ['f_n_box', 'f_s_box'])):
            with self.subTest(plates=plates):
                report = world_preflight(world(plates, radius))
                self.assertEqual(report['footprint_faces'], faces)
                self.assertEqual(report['mapped_cells'], 8)

    def test_refusals_before_mechanics(self):
        with self.assertRaisesRegex(S.SeededWorldRefused, 'narrow 3-plate sector'):
            world_preflight(world(lengths_m=[200.0, 10.0, 10.0]))
        with self.assertRaisesRegex(S.SeededWorldRefused, 'radial shell'):
            world_preflight(world(lengths_m=[10.0, 10.0, 40.0]))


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
                                                           thermal_volume_error_m3=shell/100))
            self.assertEqual(case['measure_policy_widths'], dict(max_initial_width_m3=shell/1000,
                max_l1_material_error_m3=shell/100, max_l1_rebase_m3=shell/1000))
            self.assertEqual(case['reservoirs'][0].depth_m, Q(10)/2/4)
            rates = {plate: (0., 0., 1. if plate == control.plates[0] else 0.) for plate in network.plate_ids}
            self.assertEqual(control.stream_reference_volume(rates, 1.), 2*(Q(100)**3-Q(70)**3)/3)

    def test_two_plates_have_no_ridge_or_trench_stocks(self):
        with RF.differential_fixture_for_world(validate_world_spec(world(2, 6371000.0)),
                                               budget=WorkBudget(1 << 30)) as case:
            case['force_control'].validate_case(case)
            self.assertEqual((case['supplies'], case['sinks']), ((), ()))


class FixtureRoutes(unittest.TestCase):
    def test_the_fixture_keeps_its_bounds_and_derived_sources(self):
        from atlas_tectonics._private.integration import plan_preparation
        from atlas_tectonics._private.integration.heat import original_continuation  # derives at import
        self.assertTrue(callable(plan_preparation.load_preparation(RF.__file__)))
        self.assertTrue(hasattr(original_continuation, 'continuation_pressure_force'))
        with RF.radial_differential_fixture(budget=WorkBudget(1 << 30)) as case:
            self.assertNotIn('force_control', case)
            self.assertEqual(case['reservoirs'][0].depth_m, Q(1, 4))


if __name__ == '__main__':
    unittest.main()
