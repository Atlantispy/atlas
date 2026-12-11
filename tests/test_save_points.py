"""Focused unit tests for shared atomic writes and replace retries (#98 98-8)."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

from atlas_shared.execution import save_points as SP


class ReplaceWithRetryTests(unittest.TestCase):
    def test_exhausts_at_exactly_50_attempts_and_recovers_on_50th(self):
        attempts, sleeps = [], []

        def fail_then_succeed(fail_count):
            attempts.clear()
            sleeps.clear()

            def fake_replace(src, dst):
                attempts.append((src, dst))
                if len(attempts) <= fail_count:
                    raise PermissionError(13, 'Access is denied')

            with mock.patch.object(SP.os, 'replace', side_effect=fake_replace), \
                    mock.patch.object(SP.time, 'sleep', side_effect=sleeps.append):
                SP.replace_with_retry('a.tmp', 'a.json')

        with self.assertRaises(PermissionError):
            fail_then_succeed(50)
        self.assertEqual(len(attempts), 50)
        self.assertEqual(sleeps, [0.02] * 49)

        fail_then_succeed(49)
        self.assertEqual(len(attempts), 50)
        self.assertEqual(sleeps, [0.02] * 49)


class AtomicWriteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_concurrent_default_writes_use_distinct_sibling_temps(self):
        target = self.root / 'shared.json'
        barrier = threading.Barrier(4)
        open_temps = []
        lock = threading.Lock()

        def write_worker(index):
            def writer(stream):
                with lock:
                    open_temps.append(Path(stream.name))
                barrier.wait(timeout=5)
                json.dump({'worker': index, 'items': list(range(20))}, stream)
                stream.write('\n')

            SP.atomic_write(target, writer, attempts=50, delay=0.001, fsync=False)

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(write_worker, range(4)))

        self.assertEqual(len(open_temps), 4)
        self.assertEqual(len(set(open_temps)), 4)
        self.assertTrue(all(p.parent == self.root for p in open_temps))
        self.assertEqual([p.name for p in self.root.iterdir()], ['shared.json'])
        loaded = json.loads(target.read_text(encoding='utf-8'))
        self.assertIn(loaded['worker'], range(4))
        self.assertEqual(loaded['items'], list(range(20)))

    def test_exception_cleans_only_own_temp_and_preserves_target_and_siblings(self):
        target = self.root / 'data.txt'
        target.write_bytes(b'original')
        unrelated = self.root / 'unrelated.tmp'
        unrelated.write_bytes(b'keep-me')

        def failing_writer(stream):
            stream.write('partial')
            raise RuntimeError('writer failed')

        with self.assertRaisesRegex(RuntimeError, 'writer failed'):
            SP.atomic_write(target, failing_writer)
        self.assertEqual(target.read_bytes(), b'original')
        self.assertEqual(unrelated.read_bytes(), b'keep-me')
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['data.txt', 'unrelated.tmp'])

        with mock.patch.object(SP.os, 'replace', side_effect=PermissionError('locked')), \
                self.assertRaises(PermissionError):
            SP.atomic_write(target, b'replacement', attempts=1)
        self.assertEqual(target.read_bytes(), b'original')
        self.assertEqual(unrelated.read_bytes(), b'keep-me')
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['data.txt', 'unrelated.tmp'])



class TrustedReadTests(unittest.TestCase):
    """#91 Slice 4: a read on the open handle that checked a frame need not hash it again."""
    MARKS = dict(magic=b'ATTEST1\n', commit_magic=b'ATTCMT1\n', max_binding=1024, max_payload=1024)

    def test_trusted_read_equals_verified_and_still_compares(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'x.log'
            log = SP.FramedLog(path, **self.MARKS).open()
            log.append(b'{"q":1}', b'{"v":2}')
            log.flush()
            log.close()
            log = SP.FramedLog(path, **self.MARKS).open()      # a reopen scans, and so checks, every frame
            key = SP.hashlib.sha256(b'{"q":1}').digest()
            with mock.patch.object(SP.hashlib, 'sha256', side_effect=AssertionError('hashed again')):
                self.assertEqual(log.read(b'{"q":1}', key, verify=False), b'{"v":2}')
                with self.assertRaises(SP.SavePointCorrupt):              # another binding under the key
                    log.read(b'{"q":9}', key, verify=False)
            self.assertEqual(log.read(b'{"q":1}', key), b'{"v":2}')
            log.close()


if __name__ == '__main__':
    unittest.main()
