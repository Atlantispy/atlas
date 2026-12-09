"""atlas_shared.execution.world_spec: the world block a run profile may carry, and the refusals before any run."""
from fractions import Fraction
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from atlas_shared.execution.world_spec import FIXTURE, RULES, WorldSpecError, is_seeded, validate_world_spec


def seeded(**changes):
    world = dict(kind='seeded-planetary-partition', radius_m=100.0, seed=42, plate_count=3, collar_cells=[2, 2, 2],
                 boundary_classification_rule=RULES[3])
    world.update(changes)
    return world


class WorldSpecTest(unittest.TestCase):
    def test_no_block_and_the_fixture_block_select_the_fixture(self):
        self.assertEqual(validate_world_spec(None), FIXTURE)
        self.assertEqual(validate_world_spec(dict(FIXTURE)), FIXTURE)
        self.assertFalse(is_seeded(validate_world_spec(None)))

    def test_seeded_worlds_fill_in_lengths_and_depths(self):
        for plates in (2, 3):
            world = validate_world_spec(seeded(plate_count=plates, boundary_classification_rule=RULES[plates]))
            self.assertTrue(is_seeded(world))
            self.assertEqual(world['lengths_m'], [10.0, 10.0, 10.0])
            self.assertEqual(world['depth_range_m'], [0.0, 30.0])
            self.assertEqual(world['outer_grid_divisions'], 1)
        # Each default is the exact fraction of the radius rounded once, not 0.1 * radius (0.30000000000000004 at 3).
        awkward = validate_world_spec(seeded(radius_m=3.0))
        self.assertEqual(awkward['lengths_m'], [float(Fraction(3, 10))] * 3)
        self.assertEqual(awkward['depth_range_m'], [0.0, float(Fraction(9, 10))])
        given = validate_world_spec(seeded(lengths_m=[1.0, 2.0, 3.0], depth_range_m=[1.0, 5.0]))
        self.assertEqual((given['lengths_m'], given['depth_range_m']), ([1.0, 2.0, 3.0], [1.0, 5.0]))

    def test_refusals(self):
        for world in (seeded(plate_count=1), seeded(plate_count=4), seeded(kind='seeded-plate-layout'),
                      seeded(kind='other'), seeded(boundary_classification_rule=RULES[2]),
                      {k: v for k, v in seeded().items() if k != 'boundary_classification_rule'},
                      seeded(extra=1), seeded(seed=True), seeded(seed=-1), seeded(seed=2**128),
                      seeded(radius_m=0.0), seeded(radius_m=float('inf')), seeded(radius_m=True), seeded(radius_m=10**400),
                      {'kind': 'fixture', 'name': 'other'},
                      seeded(collar_cells=[2, 2]), seeded(collar_cells=[2, 0, 2]), seeded(collar_cells=[2, 2, True]),
                      seeded(lengths_m=[1.0, -1.0, 1.0]), seeded(depth_range_m=[5.0, 1.0]),
                      seeded(depth_range_m=[0.0, 100.0]), seeded(outer_grid_divisions=0),
                      seeded(outer_grid_divisions=17), seeded(outer_grid_divisions=True), [1, 2]):
            with self.subTest(world=world), self.assertRaises(WorldSpecError):
                validate_world_spec(world)
        self.assertTrue(issubclass(WorldSpecError, ValueError))


class PrepareRunTest(unittest.TestCase):
    """tools/runs/save_layout.prepare refuses a bad world before it creates any save folder."""

    def test_refusal_comes_before_the_save(self):
        root = Path(__file__).resolve().parents[1] / 'tools'
        sys.path.insert(0, str(root))
        try:
            from runs import save_layout
        finally:
            sys.path.remove(str(root))
        with tempfile.TemporaryDirectory() as folder:
            profile = Path(folder) / 'profile.json'
            profile.write_text(json.dumps({'world': seeded(plate_count=4)}), encoding='utf-8')
            config = {'profile': {'path': str(profile), 'sha256': None}}
            save = Path(folder) / 'save'
            with mock.patch.object(save_layout.chain, 'load_config', return_value=(config, 'pin')),                     self.assertRaisesRegex(WorldSpecError, 'plate_count must be 2 or 3'):
                save_layout.prepare('config.json', 'pin', save)
            self.assertFalse(save.exists())


if __name__ == '__main__':
    unittest.main()
