"""Focused unit tests for shared atomic writes and replace retries (#98 98-8)."""
from concurrent.futures import ThreadPoolExecutor
import os
import json
import random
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


class PackedLogTests(unittest.TestCase):
    """#147: a flush is written as compressed groups; logs written before that still read and grow."""
    MARKS = dict(magic=b'ATTEST1\n', commit_magic=b'ATTCMT1\n', max_binding=1024, max_payload=1 << 20)

    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.path = Path(held.name) / 'x.log'

    @staticmethod
    def rows(first, last):
        return {b'{"q":%d}' % n: (b'{"value":%d}' % n)*600 for n in range(first, last)}

    def write(self, *batches):
        log = SP.FramedLog(self.path, **self.MARKS).open()
        for rows in batches:
            for binding, payload in rows.items():
                log.append(binding, payload)
            log.flush()
        self.assertEqual(log.file_bytes, self.path.stat().st_size)
        log.close()

    def test_a_flush_never_takes_more_than_was_held_and_one_read_never_expands_a_large_neighbour(self):
        noise = random.Random(147).randbytes
        for sizes in ([1], [1 << 20], [200, 1 << 20, 200], [1023]*64, [40000, 40000]):
            with self.subTest(sizes=sizes[:3]):
                self.path.unlink(missing_ok=True)
                rows = {b'%d' % n: noise(size) for n, size in enumerate(sizes)}     # does not compress at all
                log = SP.FramedLog(self.path, **self.MARKS).open()
                for binding, payload in rows.items():
                    log.append(binding, payload)
                held = log.pending_bytes
                log.flush()
                self.assertLessEqual(log.file_bytes, held)
                for binding, payload in rows.items():
                    with mock.patch.object(SP.zlib, 'decompress', wraps=SP.zlib.decompress) as expand:
                        self.assertEqual(log.read(binding, SP.hashlib.sha256(binding).digest()), payload)
                    self.assertLessEqual(expand.call_args.kwargs['bufsize'], max(SP.PACK_BYTES, len(payload)+100))
                log.close()

    def test_a_log_cut_short_after_it_was_checked_is_corrupt(self):
        self.write(self.rows(0, 3))
        found = {}
        SP.FramedLog.scan_entries(self.path, on_entry=lambda key, *place: found.update({key: place}), **self.MARKS)
        self.path.write_bytes(self.path.read_bytes()[:20])
        (key, place), *_ = found.items()
        with self.assertRaises(SP.SavePointCorrupt):
            SP.FramedLog.read_entry(self.path, *place, b'{"q":0}', key, verify=False, **self.MARKS)

    def earlier(self, rows, commit=True):
        """The bytes an earlier build wrote: plain frames, then one commit record."""
        frames, digests = b'', b''
        for binding, payload in rows.items():
            key, mark = SP.hashlib.sha256(binding).digest(), SP.hashlib.sha256(payload).digest()
            frames += SP.FRAME.pack(self.MARKS['magic'], len(binding), len(payload), key, mark)+binding+payload
            digests += key+mark
        head = SP.struct.pack('<QQI', 0, len(frames), len(rows))
        mark = SP.hashlib.sha256(b'commit\0'+head+digests).digest()
        return frames+(SP.COMMIT.pack(self.MARKS['commit_magic'], 0, len(frames), len(rows), mark) if commit else b'')

    def assert_holds(self, rows):
        found = {}
        SP.FramedLog.scan_entries(self.path, on_entry=lambda key, *place: found.update({key: place}), **self.MARKS)
        self.assertEqual(len(found), len(rows))
        self.assertEqual(SP.FramedLog.count_retained(self.path, **self.MARKS), len(rows))
        log = SP.FramedLog(self.path, **self.MARKS).open()
        self.addCleanup(log.close)
        for binding, payload in rows.items():
            key = SP.hashlib.sha256(binding).digest()
            for verify in (True, False):
                self.assertEqual(log.read(binding, key, verify=verify), payload)
                self.assertEqual(SP.FramedLog.read_entry(self.path, *found[key], binding, key, verify=verify, **self.MARKS),
                                 payload)
        self.assertGreaterEqual(log.size_of(key), len(binding)+len(payload))
        log.close()

    def test_batches_are_compressed_in_groups_and_every_result_reads_back(self):
        first, second = self.rows(0, 40), self.rows(40, 45)
        self.write(first, second)
        raw = self.path.read_bytes()
        self.assertLess(len(raw), sum(map(len, first.values()))//10)
        self.assertGreater(raw.count(raw[:8]), 3)            # 40 results are more than one group
        self.assert_holds(first | second)

    def test_a_log_of_an_earlier_build_reads_and_grows(self):
        old, new = self.rows(0, 5), self.rows(5, 9)
        for commit in (True, False):                         # False: stopped before its commit record
            with self.subTest(commit=commit):
                self.path.write_bytes(self.earlier(old, commit))
                self.assert_holds(old)
                self.write(new)
                self.assertEqual(self.path.read_bytes()[:len(self.earlier(old))], self.earlier(old))
                self.assert_holds(old | new)

    def test_an_unfinished_final_write_is_cut_and_the_groups_before_it_stay(self):
        first, second = self.rows(0, 3), self.rows(3, 6)
        self.write(first)
        start = self.path.stat().st_size
        self.write(second)
        whole = self.path.read_bytes()
        for end in (start+3, start+SP.PACK.size, start+SP.PACK.size+9, len(whole)-1):
            with self.subTest(end=end-start):
                self.path.write_bytes(whole[:end])
                self.assert_holds(first)                     # opening it cut the rest
                self.assertEqual(self.path.stat().st_size, start)
                self.write(second)
                self.assertEqual(self.path.read_bytes(), whole)

    def test_damage_is_refused_and_nothing_is_repaired(self):
        self.write(self.rows(0, 3))
        start = self.path.stat().st_size
        self.write(self.rows(3, 6))
        whole = self.path.read_bytes()
        for at in (0, 9, 13, 17, 21, 30, SP.PACK.size+4, start-1, start+9, start+13, start+SP.PACK.size+4, len(whole)-1):
            with self.subTest(at=at):
                self.path.write_bytes(whole[:at]+bytes([whole[at] ^ 1])+whole[at+1:])
                changed = self.path.read_bytes()
                with self.assertRaises(SP.SavePointCorrupt):
                    SP.FramedLog.scan_entries(self.path, **self.MARKS)
                with self.assertRaises(SP.SavePointCorrupt):
                    SP.FramedLog(self.path, **self.MARKS).open()
                self.assertEqual(self.path.read_bytes(), changed)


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
