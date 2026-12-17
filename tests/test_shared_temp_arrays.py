"""Scratch allocation and mapped-view lifetime."""
from concurrent.futures import CancelledError
from contextlib import ExitStack, contextmanager, nullcontext
from tempfile import TemporaryFile
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/src"))
from atlas_shared.execution import temp_arrays as tmp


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
