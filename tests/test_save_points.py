"""Focused unit tests for shared atomic writes and replace retries (#98 98-8)."""
from concurrent.futures import ThreadPoolExecutor
import os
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

    def test_retained_count_keeps_a_torn_tail_and_refuses_a_damaged_header(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'x.log'
            log = SP.FramedLog(path, **self.MARKS).open()
            for n in range(3):
                log.append(b'{"q":%d}' % n, b'{"v":2}')
            log.flush()
            log.close()
            raw = path.read_bytes()
            self.assertEqual(SP.FramedLog.count_retained(path, **self.MARKS), 3)
            path.write_bytes(raw + raw[:SP.FRAME.size + 3])                      # an unfinished final write
            self.assertEqual(SP.FramedLog.count_retained(path, **self.MARKS), 3)
            at = SP.FRAME.size + 2                                               # inside the first frame's body
            path.write_bytes(raw[:at] + b'X' + raw[at+1:])
            self.assertEqual(SP.FramedLog.count_retained(path, **self.MARKS), 3)  # bodies are not read here
            with self.assertRaises(SP.SavePointCorrupt):
                SP.FramedLog.scan_entries(path, **self.MARKS)
            path.write_bytes(b'X' + raw[1:])
            with self.assertRaises(SP.SavePointCorrupt):
                SP.FramedLog.count_retained(path, **self.MARKS)

        # #126, a save that carries its package (its workspace is the save) continued on a package elsewhere: the
        # profile takes that package's workspace; what lies in the save is named where the save is. No file access.
        old, new = os.path.abspath('was'), os.path.abspath('now')
        for tail in ('native', 'pkg'):
            row = {'workspace': old, 'native_root': tail, 'import_roots': [tail], 'completed_query_directory': 'queries',
                   'advance_driver': {'path': tail + '/a/driver.py'}, 'modules': {'m': tail + '/a/m.py'},
                   'historical_inputs': {'path': 'ac/inputs.json', 'sha256': '0' * 64},
                   'output_directory': os.path.join(old, 'attempt'), 'store_directory': os.path.join(old, 'store')}
            checkout, site = os.path.abspath('co'), os.path.abspath('site')
            for package, workspace, named in ((os.path.join(checkout, 'tectonics', 'src'), checkout, 'tectonics/src'),
                                              (os.path.join(site, tail), site, tail), (os.path.join(site, 'other'), site, 'other')):
                got = SP.relocate_profile(row, old, new, package)
                self.assertEqual((got['workspace'], got['native_root'], got['import_roots'], got['modules'],
                                  got['advance_driver'], got['completed_query_directory'], got['historical_inputs']['path'],
                                  got['store_directory']),
                                 (workspace, named, [named], {'m': named + '/a/m.py'}, {'path': named + '/a/driver.py'},
                                  os.path.join(new, 'queries'), os.path.join(new, 'ac', 'inputs.json'), os.path.join(new, 'store')))
            # still carried where the save now is, or no package named: as before
            for package in (os.path.join(new, tail), None):
                self.assertEqual(SP.relocate_profile(row, old, new, package),
                                 dict(SP.relocate(row, old, new), workspace=new))
            # a workspace that is not the save (outside it, or a folder inside it) and a tail leaving the save: no rewrite
            for change in ({'workspace': os.path.abspath('elsewhere')}, {'workspace': os.path.join(old, 'sub')},
                           {'native_root': '../outside'}):
                other = dict(row, **change)
                got = SP.relocate_profile(other, old, new, os.path.join(checkout, 'tectonics', 'src'))
                self.assertEqual((got['native_root'], got['import_roots'], got['modules']),
                                 (other['native_root'], [tail], row['modules']))


if __name__ == '__main__':
    unittest.main()
