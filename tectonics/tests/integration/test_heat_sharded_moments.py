"""Focused unit tests for sharded boundary polygon moment precomputation in functionals_parallel."""
from contextlib import ExitStack
from types import SimpleNamespace
import unittest

from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics.integration.resources import WorkBudget


class _FakeOwnedMoment:
    def __init__(self, value, count):
        self.value = {'moment': value}
        self._workspace = SimpleNamespace(lease=SimpleNamespace(count=count))
        self.closed = False

    def close(self):
        self.closed = True


class HeatShardedMomentsTests(unittest.TestCase):
    def test_moment_shard_deduplicates_reuses_held_and_defers_bad_polygons(self):
        calls = []

        def fake_second_moment(face_record, *, budget, cancel):
            calls.append(face_record['id'])
            if face_record.get('bad'):
                raise ValueError('bad neumann polygon: ' + face_record['id'])
            return _FakeOwnedMoment(('M', face_record['id']), 1024)

        kernel = SimpleNamespace(MOMENT=SimpleNamespace(second_moment=fake_second_moment))
        records = {
            'n0': {'id': 'n0'},
            'n1': {'id': 'n1', 'bad': True},
            'n2': {'id': 'n2'},
        }
        precomputed = {}
        stats, computed = FP._moment_shard(kernel, records, ['n0', 'n1', 'n2'], None, precomputed)

        self.assertEqual(calls, ['n0', 'n1', 'n2'])
        self.assertEqual(stats['second_moment_calls'], 3)
        self.assertEqual(stats['retained_moment_hits'], 0)
        self.assertEqual([fid for fid, _, _ in computed], ['n0', 'n2'])
        self.assertEqual(set(precomputed), {'n0', 'n2'})
        # Bad polygon stays in records so an unreferenced bad polygon raises nothing while a referenced one fails on demand.
        self.assertEqual(list(records), ['n1'])

        # Held-moment reuse on a subsequent call hits retained_moment_hits without calling second_moment.
        with ExitStack() as stack:
            held_budget = WorkBudget(1 << 20)
            held_moments = dict(entries={'n0': ({'id': 'n0'}, ('M', 'n0'), 1024, held_budget)},
                                stack=stack, budget=held_budget)
            records2 = {'n0': {'id': 'n0'}}
            precomputed2 = {}
            calls.clear()
            stats2, computed2 = FP._moment_shard(kernel, records2, ['n0'], held_moments, precomputed2)
            self.assertEqual(calls, [])
            self.assertEqual(stats2['second_moment_calls'], 0)
            self.assertEqual(stats2['retained_moment_hits'], 1)
            self.assertEqual(computed2, [('n0', ('M', 'n0'), 1024)])
            self.assertEqual(records2, {})

    def test_pool_renew_resets_worker_sharding_flag(self):
        pool = FP._Pool(SimpleNamespace(expect_workers=lambda n: None, worker_stopped=lambda *a: None))
        worker = FP._Worker(0)
        worker.sharding = True
        pool.workers.append(worker)
        pool.renew([])
        self.assertFalse(worker.sharding)
        self.assertFalse(worker.ready)
        self.assertIsNone(worker.index)


if __name__ == '__main__':
    unittest.main()
