"""Kept-worker monitoring in the parallel dispatch: the process survey and the completion signal (speed plan R-3)."""
import io
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import psutil

from atlas_tectonics.integration.parallel import dispatch
from atlas_tectonics.integration.parallel.dispatch import _Child


class _Fake:
    """A scripted psutil.Process: live, dead, or a reused PID whose create time moved."""

    def __init__(self, pid, created, *, running=True, now=None, parent=None, kids=()):
        self.pid, self.created, self.running = pid, created, running
        self.now = created if now is None else now
        self._parent, self.kids = parent, list(kids)

    def is_running(self):
        return self.running

    def create_time(self):
        if not self.running:
            raise psutil.NoSuchProcess(self.pid)
        return self.now

    def status(self):
        return psutil.STATUS_RUNNING

    def children(self, recursive=False):
        if not self.running:
            raise psutil.NoSuchProcess(self.pid)
        return self.kids

    def parent(self):
        return self._parent


class DiscoverTest(unittest.TestCase):
    def test_live_dead_and_reused_entries(self):
        # T-R3a: owned live root with a new descendant, a foreign process under it, a dead and a reused entry.
        root = _Fake(10, 1.0)
        child = _Fake(11, 2.0, parent=root)
        grandchild = _Fake(14, 2.5, parent=child)
        foreign = _Fake(13, 3.0, parent=_Fake(99, 0.5))
        root.kids = [child, grandchild, foreign]
        dead = _Fake(20, 4.0, running=False)
        reused = _Fake(12, 5.0, now=9.0)
        with tempfile.TemporaryDirectory() as folder:
            owner = _Child(Path(folder), 60, 1 << 30)
            owner._owned = {(10, 1.0): root, (20, 4.0): dead, (12, 5.0): reused}
            live = owner._discover()
            self.assertEqual(live, [((10, 1.0), root), ((11, 2.0), child), ((14, 2.5), grandchild)])
            # A second call with nothing changed returns the same list.
            self.assertEqual(owner._discover(), live)
            # A live entry that has since died is dropped by the next call.
            child.running = grandchild.running = False
            self.assertEqual(owner._discover(), [((10, 1.0), root)])


class SurveyTest(unittest.TestCase):
    """A surveyed worker, its launcher still running: real processes, one shared read of the parent links."""
    SPAWN = ('import subprocess, sys\nsys.stdin.readline()\n'
             'late = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)\n'
             'print(late.pid, flush=True)\nsys.stdin.readline()\nlate.communicate()\n')
    ANSWER = 'import pathlib, sys\n(pathlib.Path(sys.stdin.readline().strip())/"done").write_bytes(b"")\nsys.stdin.read()\n'

    def setUp(self):
        dispatch._PARENTS = None

    def surveyed(self, code, **options):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        process = subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(process.communicate)      # end of input ends it
        worker = _Child(Path(folder.name), 60, 1 << 40, interval=dispatch.SURVEY, **options)
        worker.process = process
        deadline = time.monotonic()+30
        while not worker._survey(process)[1] or not worker._worker_known():
            self.assertLess(time.monotonic(), deadline)
        return worker, process

    @staticmethod
    def late(process):
        process.stdin.write(b'\n')
        process.stdin.flush()
        return int(process.stdout.readline())

    def next_survey(self, worker, process):
        time.sleep(max(0.0, worker._surveyed+2*dispatch.SURVEY-time.monotonic()))
        live, whole = worker._survey(process)
        self.assertTrue(whole)
        return {identity[0] for identity, _ in live}

    def test_child_started_after_another_workers_read_is_found(self):
        worker, process = self.surveyed(self.SPAWN)
        read, _ = dispatch._parents_since(time.monotonic(), dispatch.SURVEY)     # another worker's, before the child
        worker._surveyed = read-dispatch.SURVEY/2       # due after that read, however long this thread was held up
        late = self.late(process)
        time.sleep(max(0.0, worker._surveyed+dispatch.SURVEY-time.monotonic()))
        live, whole = worker._survey(process)
        while not whole:        # the clock may still read just under the due time
            live, whole = worker._survey(process)
        self.assertIn(late, {identity[0] for identity, _ in live})

    def test_two_workers_find_their_own_children(self):
        pairs = [self.surveyed(self.SPAWN) for _ in range(2)]
        late = [self.late(process) for _, process in pairs]
        found = [self.next_survey(*pair) for pair in pairs]
        for own, other, pids in ((*late, found[0]), (*late[::-1], found[1])):
            self.assertIn(own, pids)
            self.assertNotIn(other, pids)

    def test_lost_signal_still_finishes(self):
        worker, _ = self.surveyed(self.ANSWER, kept=True)
        batch = worker.directory/'batch-0'
        batch.mkdir()
        (batch/'binding.json').write_bytes(b'{}')
        (batch/'result.json').write_bytes(b'{"answer": 1}')
        self.assertEqual(worker.serve(batch, b'{}'), b'{"answer": 1}')


class _Pipe(io.BytesIO):
    def __init__(self, on_write):
        super().__init__()
        self.on_write = on_write

    def write(self, data):
        self.on_write(data)
        return len(data)


class _Launched:
    def __init__(self, on_write):
        self.stdin, self.pid, self.returncode = _Pipe(on_write), 1, None

    def poll(self):
        return None


class SignalTest(unittest.TestCase):
    def serve(self, *, make_done, deadline, owned=None):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home, batch = Path(folder.name)/'worker', Path(folder.name)/'batch-0'
        home.mkdir()
        batch.mkdir()
        (batch/'binding.json').write_bytes(b'{}')
        (batch/'result.json').write_bytes(b'{"answer": 1}')
        worker = _Child(home, deadline, 1 << 40, interval=dispatch.SURVEY, kept=True)
        worker._worker_identity, worker.exited = (2, 1.0), True    # stop() returns at once

        def written(line):
            # The worker's completion line, with or without its done file.
            if make_done:
                (batch/'done').write_bytes(b'')
            worker._signals[line.rstrip(b'\n').decode('utf8')].set()
        worker.process = _Launched(written)
        if owned is not None:
            worker._worker_verified = owned.pid, owned.create_time()
            worker._owned[worker._worker_verified] = owned
        worker._measure = lambda process: ([((2, 1.0), None)], False)
        return worker.serve(batch, b'{}'), worker

    def test_signal_with_done_finishes(self):
        result, worker = self.serve(make_done=True, deadline=60)
        self.assertEqual(result, b'{"answer": 1}')
        self.assertEqual(worker._signals, {})

    def test_lost_report_reads_the_live_worker(self):
        # No resource.json: the verified worker is measured directly, and the report's other figures stay unknown.
        _, worker = self.serve(make_done=True, deadline=60, owned=psutil.Process())
        self.assertGreater(worker.rss, 0)
        self.assertIsNone(worker.body_seconds)

    def test_lost_report_without_a_live_verified_worker_stays_unknown(self):
        # The batch still completes: a reused PID, an unreadable worker or an unverified one only supplies no figure.
        def refused():
            raise psutil.AccessDenied()
        reused, unreadable = psutil.Process(), psutil.Process()
        reused.is_running = lambda: False
        unreadable.memory_info = refused
        for owned in (reused, unreadable, None):
            with self.subTest(owned=owned):
                result, worker = self.serve(make_done=True, deadline=60, owned=owned)
                self.assertEqual(result, b'{"answer": 1}')
                self.assertIsNone(worker.rss)

    def test_signal_without_done_does_not_finish(self):
        # T-R3b: the signal alone never completes a batch; the deadline guard is reached instead.
        with self.assertRaisesRegex(RuntimeError, 'resource guard reached'):
            self.serve(make_done=False, deadline=0.3)

    def test_reader_sets_only_the_named_batch(self):
        worker = _Child(Path('.'), 60, 1 << 30, kept=True)
        named, other = threading.Event(), threading.Event()
        worker._signals = {'/b/batch-1': named, '/b/batch-2': other}
        worker._read_signals(io.BytesIO(b'numba says hello\n/b/batch-1\r\n'))
        self.assertTrue(named.is_set())
        self.assertFalse(other.is_set())


if __name__ == '__main__':
    unittest.main()
