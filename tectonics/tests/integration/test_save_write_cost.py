"""#91: the write cost of each save is the bytes it puts on disk and the seconds it takes."""
from pathlib import Path
import tempfile
import unittest

from atlas_shared.execution import save_points as SP
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics.integration import endpoint_checkpoints as EC


class _Log:
    def __init__(self, entries, size):
        self.pending_entries, self.pending_bytes, self.flushed = entries, size, 0

    def flush(self):
        self.flushed, self.pending_entries, self.pending_bytes = self.pending_entries, 0, 0
        return self.flushed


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
        self.assertEqual(saved.written_bytes, (self.folder/'k.faces').stat().st_size)
        self.assertGreaterEqual(saved.write_seconds, 0)

    def test_checkpoint_batches_count_each_family(self):
        saves = EC.EndpointCheckpoints(self.folder, context={}, budget=WorkBudget(1 << 20))
        saves._query_log, saves._interface_log = _Log(3, 100), _Log(2, 40)
        saves.flush()
        self.assertEqual((saves.written, saves.written_bytes), (3, 100+SP.COMMIT.size))
        self.assertEqual((saves.interface_written, saves.interface_written_bytes), (2, 40+SP.COMMIT.size))
        saves._query_log = _Log(0, 0)
        saves._interface_log = _Log(1, 7)
        saves.flush()                       # no queries waiting: the interfaces alone are counted again
        self.assertEqual((saves.written_bytes, saves.interface_written_bytes), (100+SP.COMMIT.size, 47+2*SP.COMMIT.size))


if __name__ == '__main__':
    unittest.main()
