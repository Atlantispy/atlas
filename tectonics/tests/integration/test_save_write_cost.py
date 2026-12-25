"""#91: the write cost of each save is the bytes it puts on disk and the seconds it takes."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics.integration import endpoint_checkpoints as EC


class _Log:
    def __init__(self, entries, size):
        self.pending_entries, self.pending_bytes, self.file_bytes = entries, size, 1000

    def flush(self):
        flushed, self.pending_entries = self.pending_entries, 0
        self.file_bytes += self.pending_bytes//10       # a batch is stored compressed
        self.pending_bytes = 0
        return flushed


class WriteCost(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name)

    def test_saved_faces_count_the_bytes_on_disk(self):
        saved = FP._Saved(self.folder, {'record': 'header', 'key': 'k'}).open()
        saved._write({'record': 'face', 'face_id': 'f'}, b'body')
        saved.close()
        self.assertEqual(saved.notes, [])
        self.assertEqual(saved.cost.bytes, (self.folder/'k.faces').stat().st_size)
        self.assertGreaterEqual(saved.cost.seconds, 0)

    def test_checkpoint_batches_count_each_family(self):
        saves = EC.EndpointCheckpoints(self.folder, context={}, budget=WorkBudget(1 << 20))
        saves._query_log, saves._interface_log = _Log(3, 100), _Log(2, 40)
        saves.flush()
        self.assertEqual((saves.written, saves.query_cost.bytes), (3, 10))
        self.assertEqual((saves.interface_written, saves.interface_cost.bytes), (2, 4))
        saves._query_log = _Log(0, 0)
        saves._interface_log = _Log(1, 70)
        saves.flush()                       # no queries waiting: the interfaces alone are counted again
        self.assertEqual((saves.query_cost.bytes, saves.interface_cost.bytes), (10, 11))

    def test_saves_named_log_by_earlier_builds_are_read_and_continued(self):
        runtime = dict(execution_identity='a'*64, execution_runtime=dict(versions={}, binaries={}),
                       interpreter_seed=dict(PYTHONHASHSEED='0', hash_randomization=0))

        def opened():
            return EC.EndpointCheckpoints(self.folder, context=SimpleNamespace(backend='serial'), budget=WorkBudget(64 << 20),
                                          max_store_bytes=1 << 20, max_entries=64)
        with mock.patch.object(EC, 'capture_runtime', return_value=runtime):
            with opened() as saves:
                saves.family_log('walls', 'w.v1', 'cw.v1').put({'row': 0}, b'first')
            for path in self.folder.glob('*.cache'):
                path.rename(path.with_suffix('.log'))
            earlier = {path.name for path in self.folder.glob('*.log')}
            with opened() as saves:
                walls = saves.family_log('walls', 'w.v1', 'cw.v1')
                self.assertEqual(walls.get({'row': 0}, saves.budget), b'first')
                walls.put({'row': 1}, b'second')
            self.assertEqual({path.name for path in self.folder.glob('*.log')}, earlier)    # a checkpoint names them
            self.assertEqual([path.name.split('.', 1)[1] for path in self.folder.glob('*.cache')], ['0002.walls.cache'])
            with opened() as saves:
                walls = saves.family_log('walls', 'w.v1', 'cw.v1')
                self.assertEqual([walls.get({'row': row}, saves.budget) for row in (0, 1)], [b'first', b'second'])

    def test_run_record_includes_the_last_batch_and_blob_outcomes(self):
        from atlas_tectonics._private.integration import run_prepared_restart as RUN
        runtime = dict(execution_identity='a'*64, execution_runtime=dict(versions={}, binaries={}),
                       interpreter_seed=dict(PYTHONHASHSEED='0', hash_randomization=0))
        record, budget = {}, WorkBudget(64 << 20)  # Includes the frame writer's three 16 MiB chunks.
        with mock.patch.object(EC, 'capture_runtime', return_value=runtime), RUN.completed_queries(
                EC.EndpointCheckpoints, self.folder, declared='files', arguments={},
                execution=SimpleNamespace(backend='serial'), budget=budget, cancel=None,
                limits=dict(max_store_bytes=1 << 20, max_entries=64), record=record, save=lambda: None) as owner:
            walls = owner.family_log('walls', 'w.v1', 'cw.v1', hold_entries=10)
            for row in range(2):
                walls.put({'row': row}, b'wall'*500)
            owner.flush()
            on_disk, = (path.stat().st_size for path in self.folder.glob('*.walls.cache'))
            self.assertEqual((walls.cost.bytes, owner._used), (on_disk, on_disk))   # the quota counts what is stored
            walls.put({'row': 2}, b'wall')
            for family in ('pressure', 'transport'):
                owner.blob_before(family, 'b.v1', 'cb.v1', {'row': 1}, budget, lambda m, d: None)
            owner.blob_after('transport', {'m': 1}, b'payload', budget)
        result = record['completed_queries']
        self.assertEqual(set(result['families']), {'walls'})
        self.assertEqual(result['families']['walls']['written'], 3)
        self.assertEqual(result['pressure']['status'], 'miss')
        self.assertEqual(result['transport']['status'], 'saved')
        for cost in (result['families']['walls'], result['transport']):
            self.assertGreater(cost['written_bytes'], 0)
            self.assertGreaterEqual(cost['write_seconds'], 0)


if __name__ == '__main__':
    unittest.main()
