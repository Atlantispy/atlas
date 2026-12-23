"""Component-count and measurement-store limits removed for larger starting worlds (#141)."""
from fractions import Fraction as Q
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_shared.execution.world_spec import validate_world_spec
from atlas_tectonics._private.codecs import partition_tables as PT
from atlas_tectonics._private.integration import fresh_interval_driver as DRIVER
from atlas_tectonics._private.integration.heat import initial_spatial_owner as SPATIAL
from atlas_tectonics._private.integration.heat import runtime_radial_fixture as RF
from atlas_tectonics.codecs.storage import ArrayStore, Compression, StoreLimits
from atlas_tectonics.integration.coupling.regional_inventory import ComponentRegistry
from atlas_tectonics.integration.geometry import differential_coupling as COUPLING
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.geometry import volume as V

if __package__ == 'integration':
    from fixtures.seeded_world_fixtures import world
else:
    from ..fixtures.seeded_world_fixtures import world


def _map_contacts(contacts, support_map):
    return [
        dict(group, contacts=[
            dict(row, support_id=support_map[row['support_id']])
            for row in group['contacts']
        ])
        for group in contacts
    ]


class PartitionComponentLimitsTest(unittest.TestCase):
    def test_initial_and_interval_partition_limits_parity_and_restore(self):
        budget = WorkBudget(1 << 30)
        with RF.differential_fixture_for_world(validate_world_spec(world(2, 6371000.0)),
                                               budget=budget) as case:
            sphere, collar, funding = case['source'][0], case['collar'], case['funding']
            network = sphere.network
            captured = []
            orig_pps = G.partition_physical_support

            def record_pps(*args, **kwargs):
                out = orig_pps(*args, **kwargs)
                row = out.value if hasattr(out, 'value') else out.record()
                captured.append((len(row['components']), args, kwargs))
                return out

            with mock.patch.object(G, 'partition_physical_support', side_effect=record_pps):
                current, unbounded = SPATIAL.initial_partition(case, max_components=None)
            self.assertEqual(unbounded.record()['max_components'], None)

            count = sum(len(s.record()['components']) for s in unbounded.supports)
            self.assertGreaterEqual(count, 2)
            self.assertTrue(captured)

            # Aggregate refusal path at differential_geometry.py:4126.
            with self.assertRaisesRegex(
                V.VolumeError,
                'complete source partition exceeds explicit component count; nothing omitted',
            ):
                SPATIAL.initial_partition(case, max_components=count - 1)

            # Intermediate Boolean comparison at differential_geometry.py:3009
            # (with a real half-voxel exclusion box so subtract produces an outside piece).
            _, pps_args, pps_kwargs = max(captured, key=lambda item: item[0])
            voxel = pps_args[3]
            mid_x = (voxel.lower_m[0] + voxel.upper_m[0]) / Q(2)
            sub_excl = V.CartesianCell(
                (mid_x, voxel.lower_m[1], voxel.lower_m[2]),
                voxel.upper_m,
                voxel.origin_m,
                voxel.basis,
                budget=budget,
            )
            sub_kwargs = {
                **pps_kwargs,
                'exclusion_cells': (sub_excl,),
                '_owned_result': False,
            }
            sub_ok = G.partition_physical_support(*pps_args, **{**sub_kwargs, 'max_components': None})
            self.assertIsNone(sub_ok.record()['max_components'])
            self.assertGreaterEqual(len(sub_ok.record()['components']), 1)
            with self.assertRaisesRegex(
                V.VolumeError,
                'physical Boolean partition exceeds the declared component work limit; nothing culled',
            ):
                G.partition_physical_support(*pps_args, **{**sub_kwargs, 'max_components': 0})

            _, capped = SPATIAL.initial_partition(case, max_components=4096)
            self.assertNotEqual(capped.partition_id, unbounded.partition_id)
            self.assertEqual(len(capped.supports), len(unbounded.supports))

            support_map = {}
            for old_s, new_s in zip(capped.supports, unbounded.supports, strict=True):
                old_rec, new_rec = old_s.record(), new_s.record()
                self.assertEqual(old_rec.pop('max_components'), 4096)
                self.assertIsNone(new_rec.pop('max_components'))
                self.assertEqual(old_rec, new_rec)
                support_map[old_s.support_id] = new_s.support_id

            old_body, new_body = capped.record(), unbounded.record()
            self.assertEqual(old_body.pop('max_components'), 4096)
            self.assertIsNone(new_body.pop('max_components'))
            self.assertEqual(
                [support_map[sid] for sid in old_body.pop('support_ids')],
                new_body.pop('support_ids'),
            )
            self.assertEqual(
                _map_contacts(old_body.pop('native_contacts'), support_map),
                new_body.pop('native_contacts'),
            )
            self.assertEqual(old_body, new_body)

            for part, expected in ((capped, 4096), (unbounded, None)):
                with self.subTest(max_components=expected):
                    restored = G.DifferentialPartition.restore(
                        part.descriptor(), funding, collar, current, budget=budget)
                    self.assertEqual(restored.partition_id, part.partition_id)
                    self.assertEqual(restored.record()['max_components'], expected)

                    meta, arrays = PT.pack_partition(
                        part.record(),
                        [s.record() for s in part.supports],
                        expected_partition_id=part.partition_id,
                        budget=budget,
                    )
                    view = PT.CompactPartition(
                        meta, arrays, expected_partition_id=part.partition_id, budget=budget)
                    compact = G.DifferentialPartition.from_compact(
                        view, funding, collar, current, budget=budget)
                    self.assertEqual(compact.partition_id, part.partition_id)
                    self.assertEqual(compact.legacy_record().value['max_components'], expected)

            # Interval partition path at differential_geometry.py:4473 with None.
            control = case['force_control']
            duration = 1.0
            rates = np.array([[0.0, 0.0, 1e-3 if plate == control.plates[0] else 0.0]
                              for plate in network.plate_ids])
            motion = COUPLING._motion_from_rates(
                network, network.step + 1, duration, rates, case['supplies'], case['sinks'])
            interval = G.prepare_differential_interval(
                network, motion, end_time_s=network.time_s + duration,
                angular_velocity_by_plate_rad_s=dict(zip(network.plate_ids, map(tuple, rates), strict=True)),
                max_leaves=64, budget=budget)
            finite = SimpleNamespace(
                state_id='s', _owner=SimpleNamespace(owner_id='o'),
                record=lambda: dict(stocks=case['finite_rows'], registry_id=case['registry'].registry_id))
            moved = G.prepare_interval_partition(
                unbounded, interval, funding, sphere, collar,
                finite_stock_state=finite, max_components=None, budget=budget)
            moved_rec = moved.record()
            self.assertIsNone(moved_rec['max_components'])
            self.assertEqual(moved_rec['parent_partition_id'], unbounded.partition_id)

    def test_registry_over_256_and_measurement_store(self):
        budget = WorkBudget(1 << 28)
        rows = [
            dict(
                lineage=dict(kind='initial-patch-layer', source_id='s', patch_id=f'p{i}', sublayer=0),
                plate_id='p0', material_id='m', creep_law_id='c', composition_value=0.0, profile={},
            )
            for i in range(257)
        ]
        registry = ComponentRegistry(rows, budget=budget, max_components=257)
        self.assertEqual((len(registry.rows), registry.max_components), (257, 257))
        restored = ComponentRegistry.from_record(registry.record(), budget=budget)
        self.assertEqual(restored.registry_id, registry.registry_id)
        self.assertEqual(restored.max_components, 257)

        payload = np.array([1.0, 2.5, -3.0], dtype='<f8')
        with tempfile.TemporaryDirectory() as folder, ArrayStore(
            Path(folder) / 'initial-measurements.sqlite',
            StoreLimits(**DRIVER.MEASUREMENT_CACHE),
            Compression(codec=DRIVER.MEASUREMENT_CODEC),
            budget=budget,
        ) as store:
            store.put('m0', {'v': payload}, {'kind': 'limit-check'}, budget=budget)
            got = store.get('m0', budget=budget)
            np.testing.assert_array_equal(got['v'], payload)


if __name__ == '__main__':
    unittest.main()
