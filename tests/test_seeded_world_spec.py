"""atlas_shared.execution.world_spec: the world block a run profile may carry, and the refusals before any run."""
import unittest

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
        given = validate_world_spec(seeded(lengths_m=[1.0, 2.0, 3.0], depth_range_m=[1.0, 5.0]))
        self.assertEqual((given['lengths_m'], given['depth_range_m']), ([1.0, 2.0, 3.0], [1.0, 5.0]))

    def test_refusals(self):
        for world in (seeded(plate_count=1), seeded(plate_count=4), seeded(kind='seeded-plate-layout'),
                      seeded(kind='other'), seeded(boundary_classification_rule=RULES[2]),
                      {k: v for k, v in seeded().items() if k != 'boundary_classification_rule'},
                      seeded(extra=1), seeded(seed=True), seeded(seed=-1), seeded(seed=2**128),
                      seeded(radius_m=0.0), seeded(radius_m=float('inf')), seeded(radius_m=True),
                      seeded(collar_cells=[2, 2]), seeded(collar_cells=[2, 0, 2]), seeded(collar_cells=[2, 2, True]),
                      seeded(lengths_m=[1.0, -1.0, 1.0]), seeded(depth_range_m=[5.0, 1.0]),
                      seeded(depth_range_m=[0.0, 100.0]), [1, 2]):
            with self.subTest(world=world), self.assertRaises(WorldSpecError):
                validate_world_spec(world)
        self.assertTrue(issubclass(WorldSpecError, ValueError))


if __name__ == '__main__':
    unittest.main()
