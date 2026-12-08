"""One assembly decodes its rays once (wave 5-6 unit T-1).

The assembly's first `_unpack` stores (rays, base) in its list; later calls clear the history tables and reset them
to base. A foreign entry added between calls is gone, every ray's history entry is the same object, and a digest
computed before the reset survives it (the base holds the same digest list).

SPDX-License-Identifier: AGPL-3.0-only
"""
from fractions import Fraction as Q
from pathlib import Path
import types
import unittest

from atlas_tectonics.integration.geometry import differential_geometry as DG
from atlas_tectonics.integration.geometry import wall_measures as W
from atlas_tectonics.integration.resources import WorkBudget


def _rows(n, shift=0):
    return DG._history_record(tuple(((Q(1+i+shift, 7), Q(-2, 9+i), Q(3, 11)), Q(5+i, 3)) for i in range(n)))


def _geometry(budget):
    geometry = object.__new__(DG.CurrentGeometry)
    object.__setattr__(geometry, '_resource', budget)
    vec = _rows(1)[0]['angular_velocity_rad_s']
    record = dict(plate_ids=[1, 2], ownership_fans=[dict(plate_id=1, ray_ids=['a', 'b'])],
                  rays={key: dict(direction=vec, angular_velocity_rad_s=vec, prior_rotations=_rows(n, n))
                        for key, n in (('a', 2), ('b', 3))})
    return geometry, record


class UnpackRayReset(unittest.TestCase):
    def setUp(self):
        DG._history_rows.clear(); W._history_digests.clear()

    def check(self, unpack):
        budget = WorkBudget(1 << 30)
        geometry, record = _geometry(budget)
        pair = []
        _, _, rays, fans = unpack(geometry, 1, budget, _record=record, _rays=pair)
        self.assertIs(pair[0], rays)
        self.assertEqual(fans, (('a', 'b'),))
        history = rays['a'][2]
        digest = W._history_digest(history)
        entry = W._history_digests[id(history)]
        foreign = DG._history(_rows(4, 9))
        self.assertIn(id(foreign), W._history_digests)
        _, _, again, _ = unpack(geometry, 2, budget, _record=record, _rays=pair)
        self.assertIs(again, rays)
        self.assertNotIn(id(foreign), W._history_digests)
        for key, row in record['rays'].items():
            self.assertIs(DG._history(row['prior_rotations']), rays[key][2])
        self.assertIs(W._history_digests[id(history)], entry)
        self.assertIs(entry[2], W._history_digests[id(history)][2])
        self.assertIs(W._history_digest(history), digest)

    def test_reset_to_base(self):
        self.check(DG._unpack)

    def test_no_clear_before_reset_mutant_is_killed(self):
        source = Path(DG.__file__).read_text(encoding='utf-8')
        old = '        _history_rows.clear()\n        W._history_digests.clear()\n        if _rays:'
        self.assertEqual(source.count(old), 1)
        mutant = types.ModuleType('differential_geometry_mutant')
        mutant.__dict__.update(__file__=DG.__file__, __package__=DG.__package__)
        exec(compile(source.replace(old, '        if _rays:'), DG.__file__, 'exec'), mutant.__dict__)
        mutant._history_rows, mutant.CurrentGeometry = DG._history_rows, DG.CurrentGeometry
        with self.assertRaisesRegex(AssertionError, "unexpectedly found"):  # the foreign entry survives
            self.check(mutant._unpack)

    def test_unpack_predecoded_plate_matches_direct_and_skips_fan_scan(self):
        budget = WorkBudget(1 << 30)
        geometry, record = _geometry(budget)
        direct_budget = WorkBudget(1 << 30)
        pair_a, pair_b = [], []
        got_direct = DG._unpack(geometry, 1, direct_budget, _record=record, _rays=pair_a)
        pre_plate = (got_direct[1], got_direct[3])
        no_fans = dict(record, ownership_fans=[])  # proves ownership_fans is not re-scanned when _plate is supplied
        got_pre = DG._unpack(geometry, 1, budget, _record=no_fans, _rays=pair_b, _plate=pre_plate)
        self.assertEqual((got_pre[1], got_pre[3]), (got_direct[1], got_direct[3]))
        self.assertEqual(got_pre[2], got_direct[2])

    def test_component_ids_guard_only_applies_to_owned_result(self):
        from atlas_tectonics.integration.geometry import volume as V

        budget = WorkBudget(1 << 30)
        geometry = object.__new__(DG.CurrentGeometry)
        object.__setattr__(geometry, '_resource', budget)
        object.__setattr__(geometry, '_json', b'{}')
        vec = lambda *v: DG._store_vec(tuple(Q(x) for x in v))
        omega = vec(0, 0, 0)
        record = dict(
            radius_m=DG._qtext(Q(2)),
            start_time_s=DG._qtext(Q(0)),
            end_time_s=DG._qtext(Q(0)),
            duration_s=DG._qtext(Q(0)),
            network_id='0' * 64,
            plate_ids=[1],
            ownership_fans=[dict(plate_id=1, ray_ids=['a', 'b', 'c'])],
            rays={
                'a': dict(direction=vec(1, 0, 0), angular_velocity_rad_s=omega, prior_rotations=[]),
                'b': dict(direction=vec(0, 1, 0), angular_velocity_rad_s=omega, prior_rotations=[]),
                'c': dict(direction=vec(0, 0, 1), angular_velocity_rad_s=omega, prior_rotations=[]),
            },
        )
        layer = V.RadialLayer(2, 0, 2, budget=budget)
        voxel = V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget)
        common = dict(source_key=['patch', 0], kind='inherited', max_components=16,
                      budget=budget, _interval_record=record)
        # Non-owned caller must always receive real hashed logical_cell_id even when _component_ids=False.
        want = DG.partition_physical_support(geometry, 1, layer, voxel, _component_ids=True, **common)
        got = DG.partition_physical_support(geometry, 1, layer, voxel, _component_ids=False, **common)
        self.assertEqual(got.support_id, want.support_id)
        self.assertEqual(got._json, want._json)
        self.assertNotEqual(got.record()['components'][0]['logical_cell_id'], '0' * 64)
        # Owned caller with _component_ids=False emits the 64-hex placeholder with identical booked size.
        owned_true = DG.partition_physical_support(geometry, 1, layer, voxel, _owned_result=True,
                                                   _component_ids=True, **common)
        owned_false = DG.partition_physical_support(geometry, 1, layer, voxel, _owned_result=True,
                                                    _component_ids=False, **common)
        self.assertEqual(owned_false.value['components'][0]['logical_cell_id'], '0' * 64)
        self.assertEqual(owned_false._owner.size, owned_true._owner.size)


if __name__ == '__main__':
    unittest.main()
