"""Focused unit tests for shared durable writes, retries, and ordinary-file renames."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
from types import SimpleNamespace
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

    def test_rejects_invalid_attempts_and_delay(self):
        with mock.patch.object(SP.os, 'replace') as replace:
            for bad in (0, -1, True, 1.5):
                with self.subTest(attempts=bad), self.assertRaises(SP.SavePointRefused):
                    SP.replace_with_retry('a.tmp', 'a.json', attempts=bad)
            for bad in (-0.1, float('nan'), float('inf'), False, '1'):
                with self.subTest(delay=bad), self.assertRaises(SP.SavePointRefused):
                    SP.replace_with_retry('a.tmp', 'a.json', delay=bad)
        replace.assert_not_called()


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
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['data.txt', 'unrelated.tmp'])

        busy_temp = self.root / 'busy.tmp'
        busy_temp.write_bytes(b'other-owner')
        with mock.patch.object(Path, 'open', side_effect=PermissionError('busy')), \
                self.assertRaises(PermissionError):
            SP.atomic_write(target, b'x', temp_path=busy_temp)
        self.assertEqual(busy_temp.read_bytes(), b'other-owner')

    def test_streaming_text_lf_binary_mode_and_fsync_contracts(self):
        text_target = self.root / 'stream.txt'
        events = []
        real_fsync, real_replace = SP.os.fsync, SP.os.replace

        def spy_fsync(fd):
            events.append(('fsync', [p.read_bytes() for p in self.root.iterdir()]))
            return real_fsync(fd)

        def spy_replace(src, dst):
            events.append(('replace', Path(src).read_bytes()))
            return real_replace(src, dst)

        with mock.patch.object(SP.os, 'fsync', side_effect=spy_fsync), \
                mock.patch.object(SP.os, 'replace', side_effect=spy_replace):
            SP.atomic_write(text_target, lambda s: s.write('line1\nline2\n'))

        self.assertEqual([e[0] for e in events], ['fsync', 'replace'])
        self.assertEqual(events[0][1], [b'line1\nline2\n'])
        self.assertEqual(events[1][1], b'line1\nline2\n')
        self.assertEqual(text_target.read_bytes(), b'line1\nline2\n')

        bin_target = self.root / 'stream.bin'
        SP.atomic_write(bin_target, lambda s: s.write(b'\x00\x01\r\n'), encoding=None, fsync=False)
        self.assertEqual(bin_target.read_bytes(), b'\x00\x01\r\n')

        with mock.patch.object(SP.os, 'fsync', side_effect=OSError('no sync')):
            with self.assertRaises(OSError):
                SP.atomic_write(bin_target, b'strict')
            self.assertEqual(bin_target.read_bytes(), b'\x00\x01\r\n')

            SP.atomic_write(bin_target, b'best-effort', best_effort_fsync=True)
            self.assertEqual(bin_target.read_bytes(), b'best-effort')

        with mock.patch.object(SP.os, 'fsync') as fsync_mock:
            SP.atomic_write(bin_target, b'no-fsync', fsync=False)
        fsync_mock.assert_not_called()
        self.assertEqual(bin_target.read_bytes(), b'no-fsync')


class DurableFileHelpersTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_durable_move_replace_and_flush_file(self):
        src = self.root / 'src.bin'
        dst = self.root / 'dst.bin'
        other = self.root / 'other.bin'
        with src.open('wb') as stream:
            stream.write(b'first')
            SP.flush_file(stream)

        SP.durable_move(src, dst)
        self.assertFalse(src.exists())
        self.assertEqual(dst.read_bytes(), b'first')

        other.write_bytes(b'second')
        with self.assertRaises(FileExistsError):
            SP.durable_move(other, dst)
        SP.durable_replace(other, dst)
        self.assertFalse(other.exists())
        self.assertEqual(dst.read_bytes(), b'second')

        folder = self.root / 'dir'
        folder.mkdir()
        with self.assertRaises(SP.SavePointRefused):
            SP.durable_replace(folder, dst)
        moved_dir = self.root / 'dir-moved'
        SP.durable_move(folder, moved_dir)
        self.assertTrue(moved_dir.is_dir())

    def test_ordinary_path_refuses_hard_links_symlinks_and_reparse_points(self):
        file = self.root / 'plain.txt'
        file.write_bytes(b'data')
        hardlink = self.root / 'hard.txt'
        os.link(file, hardlink)
        with self.assertRaises(SP.SavePointRefused):
            SP.ordinary_path(hardlink, existing=True)

        fake_symlink = SimpleNamespace(st_mode=stat.S_IFLNK | 0o777, st_nlink=1, st_file_attributes=0)
        fake_reparse = SimpleNamespace(st_mode=stat.S_IFREG | 0o644, st_nlink=1, st_file_attributes=0x400)
        for info in (fake_symlink, fake_reparse):
            with mock.patch.object(Path, 'lstat', return_value=info), \
                    self.assertRaises(SP.SavePointRefused):
                SP.ordinary_path(self.root / 'target.txt', existing=True)


if __name__ == '__main__':
    unittest.main()
