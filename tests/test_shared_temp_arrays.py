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
