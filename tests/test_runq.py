"""Disposable queue/clock/process stubs; no native process or real queue is used."""
import argparse
import ast
import copy
import importlib
import io
import json
import math
import os
import shlex
import sys
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / 'tools' / 'runs' / 'runq.py'
REPO_ROOT = Path(__file__).resolve().parents[1]


def definitions(source=None, names=None):
    tree = ast.parse(source or SOURCE.read_text(encoding='utf8'), filename=str(SOURCE))
    names = names or {
        'BOOKING_FIELDS', 'Mutex', 'booking_values', 'cmd_run', 'go_expired',
        'live_waiters', 'lock_holder', 'main', 'mem_need', 'pending',
        'pending_continuation', 'reservations', 'wait_binding',
    }
    body = []
    for node in tree.body:
        if (isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in names) or (
                isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id in names):
            body.append(node)
    selected = ast.Module(body=body, type_ignores=[])
    namespace = {'argparse': argparse}
    exec(compile(selected, str(SOURCE), 'exec'), namespace)  # noqa: S102 - isolated AST slice for tests
    return namespace


class Clock:
    def __init__(self):
        self.current = 1000.0
        self.sleeps = []

    def time(self):
        return self.current

    def time_ns(self):
        return int(self.current * 1_000_000_000)

    monotonic = time

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.current += seconds

    @staticmethod
    def strftime(unused_format):
        return 'STUB-TIME'


class RunFixture:
    def __init__(self, samples=(7.25,), *, cpu_wait=False, source=None):
        self.ns = definitions(source)
        self.clock = Clock()
        self.pid = 424242
        self.queue = {'tickets': [{'id': 'stub', 'owner': 'test', 'what': 'disposable',
                                   'status': 'queued', 'pos': 1, 'cores': 7, 'gib': 2.5,
                                   'quiet': True, 'exclusive': True}]}
        if cpu_wait:
            self.queue['tickets'][0]['min'] = 35
            self.queue['tickets'][0]['cpu_wait'] = self.ns['wait_binding'](self.queue['tickets'][0])
        self.output = io.StringIO()
        self.process = SimpleNamespace(pid=999, wait=Mock(return_value=0))
        self.popen = Mock(return_value=self.process)
        self.mutex = Mock(side_effect=lambda **unused_kwargs: nullcontext())
        self.ns.update(
            time=self.clock, GIB=2 ** 30, MEM_MARGIN=0.2, FREE_FLOOR_GIB=1.0,
            SMALL_ALLOWANCE_GIB=1.0, CPU_WAIT_MAX_S=600, MAX_WAIT_S=43200, POLL_S=30,
            os=SimpleNamespace(getpid=lambda: self.pid, environ={}), Mutex=self.mutex,
            init_resources=Mock(),
            cmd_key=lambda command: 'stub-command', make_job=Mock(return_value='stub-job'),
            load=lambda: copy.deepcopy(self.queue), save=self.save, reap=Mock(),
            find=lambda queue, tid: next(t for t in queue['tickets'] if t['id'] == tid),
            predict_peak=lambda key, booking: (booking, 'stub booking'), pid_exists=lambda pid: True,
            psutil=SimpleNamespace(
                virtual_memory=lambda: SimpleNamespace(available=10 * 2 ** 30),
                Process=lambda pid: object(), Error=OSError),
            free_cores=Mock(side_effect=samples),
            small_admission_state=Mock(return_value=(0, [])), lock_holder=Mock(return_value=None),
            try_lock=Mock(return_value=True), now=lambda: 'stub-now',
            subprocess=SimpleNamespace(Popen=self.popen, TimeoutExpired=TimeoutError),
            tracked_rss_gib=Mock(return_value=0.25), small_running=Mock(return_value=0),
            unlock=Mock(), record_peak=Mock(), PAUSED_EXIT=75, PHYSICAL=8, math=math,
            fresh_problem=lambda record, *, claimed: None,
            bound_problem=lambda *unused, **kw: None,
            cpu_seconds=Mock(return_value=(14.0, 'job accounting')),
            monitor=SimpleNamespace(free_memory=lambda: self.ns['psutil'].virtual_memory().available),
            gate=SimpleNamespace(start_need=lambda size: size * 1.2 + 2 * 2 ** 30, RESERVE_BYTES=0),
        )

    def save(self, queue):
        self.queue = copy.deepcopy(queue)

    @property
    def ticket(self):
        return self.queue['tickets'][0]

    def run(self, strict=True, cpu_wait=False):
        with redirect_stdout(self.output):
            return self.ns['cmd_run'](self.ticket['id'], ['stub-command'],
                                      strict_admission=strict, strict_cpu_wait=cpu_wait)


class StrictAdmissionTests(unittest.TestCase):
    def assert_refused(self, fixture, reason):
        with self.assertRaisesRegex(SystemExit, reason) as raised:
            fixture.run()
        self.assertNotEqual(raised.exception.code, 0)
        fixture.popen.assert_not_called()
        self.assertEqual(fixture.clock.sleeps, [])
        self.assertEqual(fixture.ticket['status'], 'queued')
        self.assertNotIn('waiting_pid', fixture.ticket)

    def test_strict_pass_uses_one_unrounded_observation(self):
        fixture = RunFixture((7.000001, 5.3))
        self.assertEqual(fixture.run(), 0)
        self.assertEqual(fixture.ns['free_cores'].call_count, 1)
        self.assertEqual(fixture.ticket['free_cores_at_start'], 7.000001)
        self.assertEqual(fixture.ticket['status'], 'done')
        self.assertNotIn('cpu_wait_from', fixture.ticket)
        self.assertNotIn('cpu_note', fixture.ticket)
        fixture.popen.assert_called_once()
        self.assertEqual(fixture.clock.sleeps, [])
        fixture.mutex.assert_any_call(wait=False)

    def test_strict_below_booking_does_not_round_into_admission(self):
        self.assert_refused(RunFixture((6.999999,)), 'observed 6.999999')

    def test_strict_unestablished_nan_cpu_does_not_admit(self):
        self.assert_refused(RunFixture((float('nan'),)), 'observed nan')

    def test_strict_cannot_use_expired_timer_fallback(self):
        fixture = RunFixture((5.3,))
        fixture.ticket['cpu_wait_from'] = -100000.0
        self.assert_refused(fixture, 'free cores')
        self.assertEqual(fixture.ticket['cpu_wait_from'], -100000.0)

    def test_normal_blockers_fail_without_dispatch_wait_or_foreign_cleanup(self):
        for blocker in ('hold', 'busy', 'ahead', 'small-unknown', 'small-active',
                        'memory', 'lock-held', 'lock-race'):
            with self.subTest(blocker=blocker):
                fixture = RunFixture()
                other = {'id': 'other', 'owner': 'other owner', 'status': 'queued', 'pos': 2,
                         'waiting_pid': 12345, 'cpu_wait_from': 12.0}
                fixture.queue['tickets'].append(other)
                if blocker == 'hold':
                    fixture.queue['hold'] = 'retained hold'
                elif blocker == 'busy':
                    other['status'] = 'running'
                elif blocker == 'ahead':
                    other['pos'] = 0
                elif blocker == 'small-unknown':
                    fixture.ns['small_admission_state'].return_value = (0, ['guard visibility unknown'])
                elif blocker == 'small-active':
                    fixture.ns['small_admission_state'].return_value = (1, [])
                elif blocker == 'memory':
                    fixture.ns['psutil'].virtual_memory = lambda: SimpleNamespace(available=2 ** 30)
                elif blocker == 'lock-held':
                    fixture.ns['lock_holder'].return_value = {'what': 'foreign lock'}
                elif blocker == 'lock-race':
                    fixture.ns['try_lock'].return_value = False
                expected_other = copy.deepcopy(other)
                fixture.ticket['waiting_pid'] = fixture.pid
                self.assert_refused(fixture, 'strict admission refused')
                self.assertEqual(fixture.queue['tickets'][1], expected_other)

    def test_existing_foreign_waiter_is_not_overwritten(self):
        fixture = RunFixture()
        fixture.ticket.update(waiting_pid=12345, cpu_wait_from=12.0)
        expected = copy.deepcopy(fixture.queue)
        with self.assertRaisesRegex(SystemExit, 'already has a live waiting runner'):
            fixture.run()
        self.assertEqual(fixture.queue, expected)
        fixture.popen.assert_not_called()
        self.assertEqual(fixture.clock.sleeps, [])

    def test_unqueued_ticket_keeps_status_and_cleans_only_own_wait_claim(self):
        for status in ('held', 'failed'):
            for own in (True, False):
                with self.subTest(status=status, own=own):
                    fixture = RunFixture()
                    fixture.ticket.update(status=status, waiting_pid=fixture.pid if own else 12345)
                    with self.assertRaisesRegex(SystemExit, 'not queued'):
                        fixture.run()
                    self.assertEqual(fixture.ticket['status'], status)
                    self.assertEqual(fixture.ticket.get('waiting_pid'), None if own else 12345)
                    fixture.popen.assert_not_called()
                    self.assertEqual(fixture.clock.sleeps, [])

    def test_guard_exception_remains_visible_and_does_not_dispatch(self):
        fixture = RunFixture()
        fixture.ns['small_admission_state'].side_effect = ValueError('known visibility fault')
        expected = copy.deepcopy(fixture.queue)
        with self.assertRaisesRegex(ValueError, 'known visibility fault'):
            fixture.run()
        self.assertEqual(fixture.queue, expected)
        fixture.popen.assert_not_called()
        self.assertEqual(fixture.clock.sleeps, [])

    def test_strict_mutex_busy_does_not_sleep_or_touch_a_queue(self):
        namespace = definitions()
        clock = Clock()
        mkdir = Mock(side_effect=FileExistsError)
        namespace.update(
            time=clock, os=SimpleNamespace(mkdir=mkdir),
            MUTEX=SimpleNamespace(stat=lambda: SimpleNamespace(st_mtime=clock.current)),
        )
        with (self.assertRaisesRegex(SystemExit, 'strict admission; no wait'),
              namespace['Mutex'](wait=False)):
            self.fail('busy mutex was admitted')
        self.assertEqual(clock.sleeps, [])
        mkdir.assert_called_once()

    def test_default_wait_policy_and_warning_report_actual_samples(self):
        fixture = RunFixture((5.5, 7.2, 5.3))
        self.assertEqual(fixture.run(strict=False), 0)
        self.assertEqual(fixture.clock.sleeps, [30])
        self.assertEqual(fixture.ticket['free_cores_at_start'], 5.3)
        self.assertIn('CPU wait timer age 30.0 s', fixture.ticket['cpu_note'])
        self.assertIn('admission sample 7.200, start sample 5.3', fixture.ticket['cpu_note'])
        self.assertNotIn('after 10 min', fixture.output.getvalue())

    def test_default_expired_timer_still_has_legacy_fallback(self):
        fixture = RunFixture((5.3,))
        fixture.ticket['cpu_wait_from'] = 0.0
        self.assertEqual(fixture.run(strict=False), 0)
        self.assertEqual(fixture.ns['free_cores'].call_count, 1)
        self.assertEqual(fixture.clock.sleeps, [])
        self.assertIn('CPU wait timer age 1000.0 s', fixture.ticket['cpu_note'])
        self.assertIn('admission sample not sampled', fixture.ticket['cpu_note'])
        fixture.popen.assert_called_once()

    def test_actual_cli_parse_and_dispatch_strict_and_legacy(self):
        for option, strict in ((['--strict-admission'], True), ([], False)):
            with self.subTest(strict=strict):
                fixture = RunFixture((7.123456, 7.9))
                argv = ['runq.py', 'run', *option, 'stub', '--', 'stub-command']
                with patch.object(sys, 'argv', argv), redirect_stdout(fixture.output):
                    self.assertEqual(fixture.ns['main'](), 0)
                self.assertEqual(fixture.ns['free_cores'].call_count, 1 if strict else 2)
                self.assertEqual(fixture.ticket['free_cores_at_start'], 7.123456 if strict else 7.9)
                self.assertEqual(fixture.popen.call_args.args[0], ['stub-command'])

    def test_actual_strict_cli_refuses_without_dispatch(self):
        fixture = RunFixture((6.999999,))
        argv = ['runq.py', 'run', '--strict-admission', 'stub', '--', 'stub-command']
        with patch.object(sys, 'argv', argv), self.assertRaisesRegex(SystemExit, 'no command started'):
            fixture.ns['main']()
        fixture.popen.assert_not_called()
        self.assertEqual(fixture.clock.sleeps, [])
        self.assertEqual(fixture.ticket['status'], 'queued')
        self.assertNotIn('waiting_pid', fixture.ticket)

    def test_cpu_wait_cli_low_then_pass_uses_qualifying_sample_once(self):
        fixture = RunFixture((6.9, 7.000001), cpu_wait=True)
        argv = ['runq.py', 'run', '--strict-admission', '--strict-cpu-wait', 'stub', '--', 'stub-command']
        with patch.object(sys, 'argv', argv), redirect_stdout(fixture.output):
            self.assertEqual(fixture.ns['main'](), 0)
        self.assertEqual(fixture.clock.sleeps, [30])
        self.assertEqual(fixture.ticket['free_cores_at_start'], 7.000001)
        fixture.popen.assert_called_once()

    def test_cpu_wait_requires_exact_booking(self):
        exact = (7, 2.5, 35, 1)
        for booking in (exact, (6, 2.5, 35, 1), (7, 4.0, 35, 1), (7, 2.5, 36, 1), (7, 2.5, 35, 2)):
            with self.subTest(booking=booking):
                fixture = RunFixture((7.000001,), cpu_wait=True)
                fixture.ticket.update(zip(('cores', 'gib', 'min', 'pos'), booking, strict=True))
                if booking == exact:
                    self.assertEqual(fixture.run(cpu_wait=True), 0)
                    self.assertEqual(fixture.ticket['free_cores_at_start'], 7.000001)
                    fixture.popen.assert_called_once()
                else:
                    with self.assertRaisesRegex(SystemExit, 'stub booking changed or CPU wait withdrawn'):
                        fixture.run(cpu_wait=True)
                    fixture.ns['free_cores'].assert_not_called()
                    fixture.popen.assert_not_called()
                    self.assertNotIn('waiting_pid', fixture.ticket)
                self.assertEqual(fixture.clock.sleeps, [])

    def test_cpu_wait_persistent_low_stops_after_three_observations(self):
        fixture = RunFixture((6.8, 6.98, 6.999999), cpu_wait=True)
        with self.assertRaisesRegex(SystemExit, 'observed 6.999999'):
            fixture.run(cpu_wait=True)
        self.assertEqual(fixture.clock.sleeps, [30, 30])
        self.assertEqual(fixture.ns['free_cores'].call_count, 3)
        self.assertNotIn('waiting_pid', fixture.ticket)
        fixture.popen.assert_not_called()

    def test_cpu_wait_rechecks_blockers_and_expiry_after_sleep(self):
        for change, reason in (
            (lambda f: f.queue.update(hold='new hold'), 'new hold'),
            (lambda f: f.ticket.update(cores=6), 'booking changed'),
            (lambda f: setattr(f.clock, 'current', 1090), 'expired'),
        ):
            with self.subTest(reason=reason):
                fixture = RunFixture((6.8, 8), cpu_wait=True)
                sleep = fixture.clock.sleep

                def sleep_then_change(seconds, sleep=sleep, change=change, fixture=fixture):
                    sleep(seconds)
                    change(fixture)

                fixture.clock.sleep = sleep_then_change
                with self.assertRaisesRegex(SystemExit, reason):
                    fixture.run(cpu_wait=True)
                self.assertEqual(fixture.clock.sleeps, [30])
                self.assertEqual(fixture.ns['free_cores'].call_count, 1)
                self.assertNotIn('waiting_pid', fixture.ticket)
                fixture.popen.assert_not_called()

    def test_cpu_wait_invalid_sample_stops_without_sleep(self):
        for value in (float('nan'), float('inf'), -1, 9):
            with self.subTest(value=value):
                fixture = RunFixture((value,), cpu_wait=True)
                with self.assertRaisesRegex(SystemExit, 'invalid strict CPU sample'):
                    fixture.run(cpu_wait=True)
                self.assertEqual(fixture.clock.sleeps, [])
                fixture.popen.assert_not_called()

    def test_exit_75_is_paused_not_failed_and_the_same_ticket_resumes(self):
        for code, status in ((75, 'paused'), (1, 'failed')):
            with self.subTest(code=code):
                fixture = RunFixture((7.0, 7.0))
                fixture.process.wait.return_value = code
                self.assertEqual(fixture.run(), code)
                self.assertEqual(fixture.ticket['status'], status)
                fixture.ns['record_peak'].assert_not_called()
                if code == 75:
                    fixture.process.wait.return_value = 0
                    self.assertEqual(fixture.run(), 0)
                    self.assertEqual(fixture.ticket['status'], 'done')
                    self.assertEqual(fixture.ticket['exit'], 0)
                else:
                    with self.assertRaisesRegex(SystemExit, 'not queued'):
                        fixture.run()

    def test_cancel_before_exit_preserves_cancelled_and_skips_peak(self):
        fixture = RunFixture((7.0,))

        def wait(timeout=None):
            fixture.queue['tickets'][0]['status'] = 'cancelled'
            return 0

        fixture.process.wait.side_effect = wait
        self.assertEqual(fixture.run(), 0)
        self.assertEqual(fixture.ticket['status'], 'cancelled')
        fixture.ns['record_peak'].assert_not_called()


class LockHolderTests(unittest.TestCase):
    def holder(self, body, alive, birth_now):
        ns = definitions(names={'lock_holder'})
        with tempfile.TemporaryDirectory() as d:
            lock = Path(d) / 'lock.json'
            lock.write_text(json.dumps(body), encoding='utf8')
            ns.update(json=json, LOCK=lock, pid_exists=lambda pid: alive, small_birth=lambda pid: birth_now)
            return ns['lock_holder']()

    def test_dead_pid_is_stale(self):
        self.assertIsNone(self.holder({'pid': 7, 'birth': 5.0}, False, None))

    def test_reused_pid_with_another_birth_is_stale(self):
        self.assertIsNone(self.holder({'pid': 7, 'birth': 5.0}, True, 9.0))

    def test_same_birth_is_held(self):
        self.assertEqual(self.holder({'pid': 7, 'birth': 5.0}, True, 5.0)['pid'], 7)

    def test_old_lock_without_birth_is_held_while_pid_lives(self):
        self.assertEqual(self.holder({'pid': 7}, True, 9.0)['pid'], 7)

    def test_unreadable_birth_counts_as_alive(self):
        self.assertEqual(self.holder({'pid': 7, 'birth': 5.0}, True, None)['pid'], 7)


class ShellKeyTests(unittest.TestCase):
    def test_bash_c_keys_by_the_inner_script(self):
        ns = definitions(names={'cmd_key'})
        ns.update(os=os, shlex=shlex)
        key = ns['cmd_key'](['bash', '-c', 'cd /no/such/dir && py -B tools/no_such_run.py --quick > out.log'])
        self.assertNotEqual(key, 'bash -c')
        self.assertIn('no_such_run.py', key)
        other = ns['cmd_key'](['bash', '-c', 'py -B tools/other_run.py'])
        self.assertIn('other_run.py', other)
        self.assertNotEqual(key, other)
        self.assertEqual(ns['cmd_key'](['bash', '-c', 'echo "unbalanced']), 'bash -c')

    def test_python_c_commands_keep_stable_keys(self):
        ns = definitions(names={'cmd_key'})
        ns.update(os=os, shlex=shlex)
        k1 = ns['cmd_key'](['python', '-B', '-c', 'import math; print(math.sqrt(4))'])
        k2 = ns['cmd_key'](['python', '-B', '-c', 'import math; print(math.sqrt(4))'])
        k3 = ns['cmd_key'](['python', '-B', '-c', 'import json; print(json.dumps({}))'])
        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, 'python -B -c')
        self.assertNotEqual(k1, k3)
        self.assertEqual(ns['cmd_key'](['python', '-c', 'print("unbalanced quote)']), 'python -c')


class CpuTests(unittest.TestCase):
    def test_mean_and_peak_from_the_accounting_reader(self):
        fixture = RunFixture((7.5,))
        clock = fixture.clock
        waits = iter((TimeoutError, TimeoutError, 0))

        def wait(timeout):
            clock.current += 2
            result = next(waits)
            if result is TimeoutError:
                raise TimeoutError
            return result

        fixture.process.wait.side_effect = wait
        fixture.ns['cpu_seconds'] = Mock(side_effect=[
            (0.0, 'job accounting'), (6.0, 'job accounting'),
            (8.0, 'job accounting'), (12.0, 'job accounting'),
        ])
        self.assertEqual(fixture.run(), 0)
        got = {k: fixture.ticket[k] for k in ('cpu_seconds', 'wall_seconds', 'cpu_cores_mean',
                                               'cpu_cores_peak', 'cpu_basis')}
        self.assertEqual(got, {'cpu_seconds': 12.0, 'wall_seconds': 6.0, 'cpu_cores_mean': 2.0,
                               'cpu_cores_peak': 3.0, 'cpu_basis': 'job accounting'})
        self.assertIn('mean 2.00 cores, peak 3.00, booked 7', fixture.output.getvalue())

    def test_no_job_reads_the_live_tree(self):
        ns = definitions(names={'cpu_seconds'})

        class Gone:
            def cpu_times(self):
                raise RuntimeError('exited')

        child = SimpleNamespace(cpu_times=lambda: SimpleNamespace(user=2.0, system=1.0))
        root = SimpleNamespace(children=lambda recursive: [child, Gone()],
                               cpu_times=lambda: SimpleNamespace(user=1.0, system=0.5))
        ns['psutil'] = SimpleNamespace(Error=RuntimeError)
        self.assertEqual(ns['cpu_seconds'](None, root), (4.5, 'live tree, exited children missed'))


class LoaderTests(unittest.TestCase):
    def load(self, folder, environ, here):
        ns = definitions(names={'machine_modules'})
        ns.update(os=SimpleNamespace(environ=environ), json=json, Path=Path, sys=sys, importlib=importlib,
                  HERE=Path(here))
        return ns['machine_modules'](folder)

    def tree(self, root, files):
        for name, text in files.items():
            path = Path(root) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf8')

    def test_current_layout_first(self):
        with tempfile.TemporaryDirectory() as d:
            self.tree(d, {'atlas_shared/__init__.py': '', 'atlas_shared/machine/__init__.py': '',
                          'atlas_shared/machine/resources_monitor.py': 'X = 1',
                          'atlas_shared/machine/resources_gate.py': 'Y = 2',
                          'machine_resources_monitor.py': 'X = 3', 'resources_gate.py': 'Y = 4'})
            writes = sys.dont_write_bytecode
            sys.dont_write_bytecode = False
            try:
                monitor, gate = self.load(None, {'RUNQ_MACHINE_RESOURCES': d}, d)
                self.assertEqual((monitor.X, gate.Y), (1, 2))
                self.assertFalse(sys.dont_write_bytecode)
                self.assertFalse(list(Path(d).rglob('__pycache__')))
            finally:
                sys.dont_write_bytecode = writes

    def test_provider_switch_does_not_reuse_stale_sys_modules(self):
        with tempfile.TemporaryDirectory() as dir_a, tempfile.TemporaryDirectory() as dir_b:
            self.tree(dir_a, {'atlas_shared/__init__.py': '', 'atlas_shared/machine/__init__.py': '',
                              'atlas_shared/machine/resources_monitor.py': 'X = 1',
                              'atlas_shared/machine/resources_gate.py': 'Y = 2'})
            self.tree(dir_b, {'atlas_shared/__init__.py': '', 'atlas_shared/machine/__init__.py': '',
                              'atlas_shared/machine/resources_monitor.py': 'X = 10',
                              'atlas_shared/machine/resources_gate.py': 'Y = 20'})
            sentinel = SimpleNamespace(TAG='external')
            saved = {k: v for k, v in sys.modules.items()
                     if k == 'atlas_shared' or k.startswith('atlas_shared.')}
            sys.modules['atlas_shared'] = sentinel
            try:
                mon_a, gate_a = self.load(dir_a, {}, dir_a)
                mon_b, gate_b = self.load(dir_b, {}, dir_b)
                self.assertEqual((mon_a.X, gate_a.Y), (1, 2))
                self.assertEqual((mon_b.X, gate_b.Y), (10, 20))
                self.assertIs(sys.modules.get('atlas_shared'), sentinel)
            finally:
                for k in [k for k in sys.modules if k == 'atlas_shared' or k.startswith('atlas_shared.')]:
                    del sys.modules[k]
                sys.modules.update(saved)

    def test_repo_shared_src_and_machine_dir_load_without_pyc(self):
        shared_src = REPO_ROOT / 'shared' / 'src'
        machine_dir = shared_src / 'atlas_shared' / 'machine'
        for folder in (shared_src, machine_dir):
            with self.subTest(folder=folder.name):
                writes, path = sys.dont_write_bytecode, list(sys.path)
                before_pycache = set(shared_src.rglob('__pycache__'))
                try:
                    monitor, gate = self.load(str(folder), {}, str(REPO_ROOT))
                    self.assertTrue(callable(monitor.machine_cores))
                    self.assertTrue(callable(gate.start_need))
                    self.assertEqual(sys.dont_write_bytecode, writes)
                    self.assertEqual(sys.path, path)
                    self.assertEqual(set(shared_src.rglob('__pycache__')), before_pycache)
                finally:
                    sys.dont_write_bytecode, sys.path[:] = writes, path

    def test_old_layout_from_machine_json(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as here:
            self.tree(d, {'machine_resources_monitor.py': 'X = 3', 'resources_gate.py': 'Y = 4'})
            (Path(here) / 'machine.json').write_text(json.dumps({'shared_src': d}), encoding='utf8')
            monitor, gate = self.load(None, {}, here)
            self.assertEqual((monitor.X, gate.Y), (3, 4))

    def test_neither_refuses_naming_both(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SystemExit) as raised:
                self.load(None, {'RUNQ_MACHINE_RESOURCES': d}, d)
            text = str(raised.exception)
            self.assertIn('resources_monitor,resources_gate', text)
            self.assertIn('machine_resources_monitor,resources_gate', text)
            with self.assertRaisesRegex(SystemExit, 'names no shared_src'):
                self.load(None, {}, d)


if __name__ == '__main__':
    unittest.main(verbosity=2)
