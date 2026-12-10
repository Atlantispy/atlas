"""Optional checkpoint saves refused before any write are skipped, not run failures (aiv342 IV2)."""
from concurrent.futures import CancelledError
from types import SimpleNamespace
import tempfile
import unittest

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration import endpoint_checkpoints as EC

BIG = b'x'*(EC.MAX_PAYLOAD+1)


def _saves(directory, **limits):
    return EC.EndpointCheckpoints(directory, context={}, budget=WorkBudget(64 << 20), **limits)


class OptionalCheckpointSaves(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.directory = held.name

    def _untouched(self, saves):
        self.assertEqual((saves._entries, saves._used, saves._held_work), (0, 0, 0))
        self.assertIsNone(saves._interface_log)
        self.assertIsNone(saves._query_log)

    def test_interface_save_skips_when_unholdable(self):
        for label, payload, limits in (('over the payload bound', BIG, {}),
                                       ('over the entry quota', b'{}', dict(max_entries=1))):
            with self.subTest(label):
                saves = _saves(self.directory, **limits)
                saves._entries = limits.get('max_entries', 0)
                saves._interface_pending = (b'b', 'k', False, b'd')
                saves.interface_after(SimpleNamespace(_json=payload), 7, saves.budget)
                self.assertIsNone(saves._interface_pending)
                self.assertIsNone(saves.last_interface_completed)
                self.assertIsNone(saves._interface_log)

    def test_query_save_skips_when_unholdable(self):
        for met, incomplete in ((True, 0), (None, 0), (False, 1)):
            with self.subTest(met=met):
                saves = _saves(self.directory)
                saves._pending = (b'b', 'k', False, b'd')
                saves.after(SimpleNamespace(_json=BIG, _met=met, _work_units=7), saves.budget)
                self.assertIsNone(saves._pending)
                self.assertEqual((saves._last_completed, saves.incomplete), (('k', False), incomplete))
                self._untouched(saves)

    def test_query_save_skips_without_room(self):
        for label, limits, budget in (('over the entry quota', dict(max_entries=1), None),
                                      ('scratch refused', {}, WorkBudget(1))):
            with self.subTest(label):
                saves = _saves(self.directory, **limits)
                saves._entries = limits.get('max_entries', 0)
                saves._pending = (b'b', 'k', False, b'd')
                saves.after(SimpleNamespace(_json=b'{}', _met=True, _work_units=7), budget or saves.budget)
                self.assertEqual((saves._pending, saves._last_completed, saves.incomplete), (None, ('k', False), 0))
                self.assertIsNone(saves._query_log)

    def test_invalid_data_and_cancellation_still_fail(self):
        saves = _saves(self.directory)
        saves._interface_pending = (b'b', 'k', False, b'd')
        with self.assertRaises(EC.CheckpointRefused):
            saves.interface_after(SimpleNamespace(_json=b'{}'), -1, saves.budget)
        for result in (SimpleNamespace(_json=bytearray(BIG), _met=True, _work_units=7),
                       SimpleNamespace(_json=BIG, _met=True, _work_units=-1)):
            saves._pending = (b'b', 'k', False, b'd')
            with self.assertRaises(EC.CheckpointRefused):
                saves.after(result, saves.budget)
        with self.assertRaises(TypeError):    # after() with no lookup made
            saves.after(SimpleNamespace(_json=b'{}'), saves.budget)
        cancelled = EC.EndpointCheckpoints(self.directory, context={}, budget=WorkBudget(1 << 20), cancel=lambda: True)
        cancelled._interface_pending = (b'b', 'k', False, b'd')
        with self.assertRaises(CancelledError):
            cancelled.interface_after(SimpleNamespace(_json=BIG), 7, cancelled.budget)


if __name__ == '__main__':
    unittest.main()
