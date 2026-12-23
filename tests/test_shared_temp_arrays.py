"""Scratch allocation and mapped-view lifetime."""
from concurrent.futures import CancelledError
from contextlib import ExitStack, contextmanager, nullcontext
from tempfile import TemporaryFile
from pathlib import Path
from io import BytesIO
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/src"))
from atlas_shared.execution import temp_arrays as tmp
from atlas_shared.execution.budgets import WorkBudget, _workspace, _drop_preserved_workspaces
from atlas_shared.machine import resources_gate, resources_monitor


class TempArrays(unittest.TestCase):
    def test_in_memory_and_invalid(self):
        with ExitStack() as stack, patch.object(tmp, 'TemporaryFile', side_effect=AssertionError):
            for shape in (np.int64(7), (2,0)):
                self.assertIs(type(tmp.temp_array(stack, shape, threshold_bytes=64)), np.ndarray)
            for dtype in (object, [('nested', [('bad', object)])]):
                for n in (1, 128):
                    with self.assertRaises(TypeError):
                        tmp.temp_array(stack, n, dtype, threshold_bytes=64)
            for shape in (True, (1,np.bool_(True)), -1, (), (3, 1.5)):
                with self.assertRaises((TypeError,ValueError)):
                    tmp.temp_array(stack, shape)
            for threshold in (True, -1, 0, 2.5):
                with self.assertRaises((TypeError,ValueError)):
                    tmp.temp_array(stack, 1, threshold_bytes=threshold)

    def test_mapping_lifetime(self):
        for shape in ((4,2),(4,3)):
            for failure in (None, CancelledError, OSError):
                with self.subTest(shape=shape,failure=failure):
                    events = []
                    @contextmanager
                    def opening():
                        with TemporaryFile() as handle:
                            try:
                                yield handle
                            finally:
                                events.append((array._mmap.closed and not handle.closed, handle))
                    with patch.object(tmp,'TemporaryFile',opening):
                        with (self.assertRaises(failure) if failure else nullcontext()):
                            with ExitStack() as stack:
                                array = tmp.temp_array(stack,shape,threshold_bytes=64)
                                self.assertIsInstance(array,np.memmap)
                                array[:] = 7.
                                if failure:
                                    raise failure()
                    self.assertEqual(len(events),1)
                    self.assertTrue(events[0][0])
                    self.assertTrue(events[0][1].closed)

    def test_no_fixed_width_size_wrap(self):
        with ExitStack() as stack, patch.object(tmp,'TemporaryFile',side_effect=OSError('spill')):
            with self.assertRaisesRegex(OSError,'spill'):
                tmp.temp_array(stack,(np.int64(1 << 61),8))

    def test_window_ownership(self):
        budget = WorkBudget(1 << 20)
        with ExitStack() as stack:
            a = tmp.BoundedMappedArray(stack, 20000, threshold_bytes=1, window_bytes=4096, budget=budget)
            values = np.arange(1200, dtype=float)
            a.write_slice(8191, values)
            with self.assertRaises(ValueError):
                a.read_slice(8191, 9391)
            copy = a.read_slice(8191, 9391, max_copy_bytes=values.nbytes)
            np.testing.assert_array_equal(copy, values)
            self.assertFalse(copy.flags.writeable)
            for borrow in (lambda x:x, lambda x:x[::2], memoryview):
                with a.open_window(8191, 8703) as win:
                    alias = borrow(win.array)
                self.assertGreaterEqual(budget.reserved_bytes, 4096)
                self.assertLess(budget.reserved_bytes, 4096+tmp.mmap.ALLOCATIONGRANULARITY)
                with self.assertRaises(RuntimeError):
                    a.open_window(0, 1)
                del alias
                self.assertEqual(a.map_window(8191, 8194, np.sum), 3.)
                self.assertEqual(budget.reserved_bytes, 0)
            with patch.object(tmp.mmap, 'mmap', side_effect=AssertionError):
                self.assertEqual(a.map_window(1, 1, len), 0)
            with a.open_window(0, 1) as win:
                view = win.array
            handle = a._handle
        self.assertFalse(handle.closed)
        del view
        self.assertTrue(a.close())
        self.assertTrue(handle.closed)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_window_failure(self):
        budget = WorkBudget(1 << 20)
        def fail(array):
            raise CancelledError()
        try:
            with _workspace(budget, 1, 'work') as stack:
                a = tmp.BoundedMappedArray(stack, 8, budget=budget, threshold_bytes=1)
                a.map_window(0, 8, fail)
        except CancelledError as error:
            self.assertEqual(budget.reserved_bytes, 65)
            self.assertFalse(a._handle.closed)
            _drop_preserved_workspaces(error)
        else:
            self.fail('lost cancellation')
        self.assertTrue(a._handle.closed)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_transfer_coherence(self):
        for source in (None, BytesIO(bytes(8192)), TemporaryFile(), TemporaryFile(mode='a+b')):
            with ExitStack() as stack:
                if source is None:
                    a = tmp.BoundedMappedArray(stack, 8192, np.uint8, threshold_bytes=1)
                else:
                    if not isinstance(source, BytesIO):
                        source.write(bytes(8192))
                    a = tmp.BoundedMappedArray.from_stream(stack, source, 8192, np.uint8, threshold_bytes=1)
                direct = source is None or isinstance(source, BytesIO)
                data = np.full(100, 7, dtype=np.uint8)
                a.read_slice(4096, 4896)
                with a.open_window(5000, 5100, write=True) as win:
                    win.array[:] = 4
                    with self.assertRaises(RuntimeError):
                        a.write_slice(0, data)
                    a.write_slice(0, data[:0])
                with patch.object(tmp.mmap, 'mmap', side_effect=AssertionError) if direct else nullcontext():
                    np.testing.assert_array_equal(a.read_slice(5000, 5100), 4)
                    a.write_slice(5000, data)
                with a.open_window(5000, 5100) as win:
                    np.testing.assert_array_equal(win.array, data)
            self.assertIsNone(a._raw)

    def test_transfer_limits_and_fallback(self):
        with ExitStack() as stack:
            for threshold in (1, 100):
                a = tmp.BoundedMappedArray(stack, (2, 3), threshold_bytes=threshold, window_bytes=16)
                a.write_slice(0, np.empty((0, 3)))
                with self.assertRaises(ValueError):
                    a.write_slice(0, np.zeros((1, 3)))
            for dtype in (float, 'datetime64[D]'):
                a = tmp.BoundedMappedArray(stack, 8, dtype, threshold_bytes=1)
                data = np.arange(16).astype(dtype)
                with patch.object(a, 'open_window', wraps=a.open_window) as opened:
                    a.write_slice(0, data[::2])
                    self.assertTrue(opened.called)
                    opened.reset_mock()
                    np.testing.assert_array_equal(a.read_slice(0, 8), data[::2])
                    self.assertEqual(opened.called, dtype != float)
            ro = tmp.BoundedMappedArray(stack, (2, 0), readonly=True)
            with self.assertRaises(ValueError):
                ro.write_slice(0, np.empty((0, 0)))
            self.assertEqual(ro.read_slice(0, 2).shape, (2, 0))

    def test_short_transfers(self):
        class Partial(BytesIO):
            def write(self, data):
                return super().write(data[:3])

            def readinto(self, dest):
                return super().readinto(dest[:2])

        with ExitStack() as stack:
            raw = Partial()
            with patch.object(tmp, 'TemporaryFile', return_value=raw):
                a = tmp.BoundedMappedArray.from_stream(stack, BytesIO(b'abcdefg'), 7, np.uint8, threshold_bytes=1)
            self.assertEqual(raw.getvalue(), b'abcdefg')
            a._raw = raw
            self.assertEqual(a.read_slice(0, 7).tobytes(), b'abcdefg')
            raw.truncate(6)
            with self.assertRaises(EOFError):
                a.read_slice(0, 7)
            with patch.object(raw, 'write', return_value=0), self.assertRaises(OSError):
                a.write_slice(0, np.ones(1, dtype=np.uint8))

    def test_real_room_lowers_the_threshold(self):
        gib, mib = 1 << 30, 1 << 20
        root = WorkBudget(33*gib, rss_cap_bytes=8*gib)
        child = WorkBudget(32*gib, parent=root)
        small = WorkBudget(128*mib, rss_cap_bytes=8*gib)
        reserve = resources_gate.RESERVE_BYTES
        for label, budget, free, tree, room, threshold in (
                ('the cap, inherited', child, 40*gib, (gib, 6*gib), 2*gib, gib//2),
                ('the machine, below 16 MiB', root, reserve+4*mib, (gib, gib), 4*mib, mib),
                ('past the cap', root, 40*gib, (gib, 9*gib), -gib, 1),
                ('the ledger is smaller', small, 40*gib, (gib, 6*gib), 2*gib, 32*mib),
                ('unreadable tree', root, 40*gib, None, 0, 1),
                ('unreadable machine', root, OSError(), (gib, gib), 0, 1)):
            with (self.subTest(label), patch.object(resources_monitor, 'free_memory', side_effect=[free]*2),
                  patch.object(resources_monitor, 'process_rss', return_value=tree)):
                self.assertEqual((tmp.real_room_bytes(budget), tmp.effective_threshold(budget)), (room, threshold))
        with patch.object(resources_monitor, 'free_memory', side_effect=AssertionError):
            self.assertEqual(tmp.effective_threshold(WorkBudget(128*mib)), 32*mib)
            self.assertEqual(tmp.effective_threshold(small, room_bytes=None), 32*mib)
            self.assertEqual(tmp.effective_threshold(small, threshold_bytes=5), 5)

    def test_promotion(self):
        data = np.arange(8, dtype=float)
        budget = WorkBudget(120)
        with ExitStack() as stack, patch.object(tmp, 'TemporaryFile', side_effect=AssertionError):
            with self.assertRaises(TypeError):
                tmp.BoundedMappedArray(stack, 99, object, threshold_bytes=1)
        for ram in (True, False):
            stream = BytesIO(data.tobytes())
            with ExitStack() as stack:
                with budget.reserve(0 if ram else data.nbytes):
                    with patch.object(tmp.mmap, 'mmap', side_effect=AssertionError):
                        a = tmp.BoundedMappedArray.from_stream(stack, stream, (4,2), budget=budget,
                                                               threshold_bytes=64, readonly=True)
                self.assertTrue(stream.closed)
                self.assertEqual(a.is_ram, ram)
                self.assertEqual(budget.available_bytes, 56 if ram else 120)
                np.testing.assert_array_equal(a.read_slice(0,4),data.reshape(4,2))
                with self.assertRaises(ValueError):
                    a.open_window(0, 1, write=True)
            self.assertEqual(budget.reserved_bytes, 0)
        with ExitStack() as stack:
            a = tmp.BoundedMappedArray(stack, 2, threshold_bytes=1)
            a.write_slice(0, data[:2])
            np.testing.assert_array_equal(a.read_slice(0,2), data[:2])
