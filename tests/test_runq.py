"""Disposable queue/clock/process stubs; no native process or real queue is used."""
import argparse
import ast
import copy
import hashlib
import importlib
import io
import json
import math
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / 'tools' / 'runs' / 'runq.py'
REPO_ROOT = Path(__file__).resolve().parents[1]


def definitions(source=None, names=None):
    tree = ast.parse(source or SOURCE.read_text(encoding='utf8'), filename=str(SOURCE))
    names = names or {
        'SMALL_ACTIVE_LIMIT', 'small_registry_state', 'small_rows',
        'BOOKING_FIELDS', 'CI_INCOMPLETE_EXIT', 'CI_MAX_SECONDS', 'Mutex', 'SMALL_ACTIVE_KEY',
        'SMALL_JOB_GONE', 'SMALL_KILL_MARK', 'booking_values', 'ci_binding', 'ci_command',
        'ci_final', 'ci_launcher_config', 'cmd_run', 'go_expired', 'key_script', 'known_ci',
        'live_waiters', 'lock_holder', 'machine_config', 'main', 'mem_need', 'partial_peak',
        'pending', 'pending_continuation', 'pid_alive', 'predict_seconds', 'reservations', 'wait_binding',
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
            Path=Path, hashlib=hashlib, uuid=uuid, sys=sys,
            time=self.clock, GIB=2 ** 30, MEM_MARGIN=0.2, FREE_FLOOR_GIB=1.0,
            SMALL_ALLOWANCE_GIB=1.0, CPU_WAIT_MAX_S=600, MAX_WAIT_S=43200, POLL_S=30,
            os=SimpleNamespace(getpid=lambda: self.pid, environ={}), Mutex=self.mutex,
            init_resources=Mock(),
            cmd_key=lambda command: 'stub-command', make_job=Mock(return_value='stub-job'),
            machine_config=lambda here=None: {}, HERE=Path('unused-runq-dir'),
            load=lambda: copy.deepcopy(self.queue), save=self.save, reap=Mock(),
            find=lambda queue, tid: next(t for t in queue['tickets'] if t['id'] == tid),
            predict_peak=lambda key, booking: (booking, 'stub booking'), pid_exists=lambda pid: True,
            small_birth=lambda pid: 100.0,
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
            gate=SimpleNamespace(start_need=lambda size: size + 2 ** 30),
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

    def test_a_bound_run_records_its_peak_under_its_own_command(self):
        fixture = RunFixture((7.0, 7.0))
        fixture.ticket['launch'] = {}
        fixture.ns['os'].environ.update(RUNQ_DIR='queue', RUNQ_LOCK='lock')
        with redirect_stdout(fixture.output):
            fixture.ns['cmd_run']('stub', ['stub-command'], bound=('digest', {'cwd': '.', 'environment': {}}))
        fixture.ns['record_peak'].assert_called_once_with('stub-command', 0.25, 'stub', 'job')
        self.assertTrue({'RUNQ_DIR', 'RUNQ_LOCK'}.isdisjoint(fixture.popen.call_args.kwargs['env']))

    def test_strict_below_booking_does_not_round_into_admission(self):
        self.assert_refused(RunFixture((6.999999,)), 'observed 6.999999')
        for gib in (5.02, 5.08):                        # to tenths, one start would come early and the other late
            need = math.ceil(gib * 2 ** 30) + 2 ** 30
            for free, starts in ((need, True), (need - 1, False)):
                fixture = RunFixture((7.0, 7.0))
                fixture.ticket['gib'] = gib
                fixture.ns['psutil'].virtual_memory = lambda free=free: SimpleNamespace(available=free)
                with self.subTest(gib=gib, starts=starts):
                    if starts:
                        self.assertEqual(fixture.run(), 0)
                    else:
                        self.assert_refused(fixture, 'waiting for memory')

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
        with tempfile.TemporaryDirectory() as tmp:
            namespace.update(time=clock, os=os, MUTEX=Path(tmp) / '.mutex')
            with (namespace['Mutex'](wait=True),
                  self.assertRaisesRegex(SystemExit, 'strict admission; no wait'),
                  namespace['Mutex'](wait=False)):
                self.fail('busy mutex was admitted')
        self.assertEqual(clock.sleeps, [])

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

    def test_cancel_before_local_ci_timeout_receipt_preserves_cancelled_and_skips_peak(self):
        fixture = RunFixture((7.0,))
        fixture.ticket.update(local_ci=True, min=10)
        binding = {'directory': 'ci-dir', 'launcher': 'launcher.py',
                   'ci': {'attempt': 'uuid-1', 'seconds': 600, 'basis': 'ticket minutes'},
                   'argv': ['stub-command']}
        receipt = {'ci': binding['ci'], 'outcome': 'timed_out', 'timed_out': True,
                   'tree_final': True, 'active_members': 0}
        fixture.ns.update(ci_binding=Mock(return_value=binding), ci_claim=Mock(),
                          ci_command=lambda ci, cmd: cmd, ci_final=Mock(return_value=receipt))

        def wait(timeout=None):
            fixture.queue['tickets'][0]['status'] = 'cancelled'
            return 124

        fixture.process.wait.side_effect = wait
        self.assertEqual(fixture.run(), 124)
        self.assertEqual(fixture.ticket['status'], 'cancelled')
        self.assertEqual(fixture.ticket['ci_disposition'], 'timed_out')
        self.assertIs(fixture.ticket['ci_execution']['timed_out'], True)
        self.assertNotIn('ci_admission', fixture.ticket)
        fixture.ns['unlock'].assert_called_once()
        fixture.ns['record_peak'].assert_not_called()


class LockHolderTests(unittest.TestCase):
    def holder(self, body, alive, birth_now):
        ns = definitions(names={'lock_holder', 'pid_alive'})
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

    def test_ci_admission_stays_held_even_when_pid_died(self):
        held = self.holder({'pid': 7, 'ci_admission': {'directory': 'dir'}}, False, None)
        self.assertEqual(held['pid'], 7)


class ResolveLockTests(unittest.TestCase):
    def resolve(self, here, env=None):
        ns = definitions(names={'machine_config', 'resolve_lock'})
        ns.update(Path=Path, json=json, os=SimpleNamespace(environ=env or {}))
        return ns['resolve_lock'](Path(here))

    def test_default_and_machine_json_and_env_override(self):
        with tempfile.TemporaryDirectory() as d:
            here = Path(d) / 'q'
            here.mkdir()
            self.assertEqual(self.resolve(here), (here / 'heavy-run.lock.json').resolve())
            (here / 'machine.json').write_text(
                json.dumps({'shared_src': str(here), 'lock_path': '../shared/heavy-run.lock.json'}),
                encoding='utf8')
            self.assertEqual(self.resolve(here), (Path(d) / 'shared' / 'heavy-run.lock.json').resolve())
            override = str((Path(d) / 'env.lock.json').resolve())
            self.assertEqual(self.resolve(here, {'RUNQ_LOCK': override}), Path(override).resolve())

    def test_invalid_lock_overrides_refuse(self):
        with tempfile.TemporaryDirectory() as d:
            here = Path(d)
            with self.assertRaisesRegex(SystemExit, 'absolute path'):
                self.resolve(here, {'RUNQ_LOCK': 'relative.lock.json'})
            for bad_value in ('   ', 123, None, ['x']):
                with self.subTest(lock_path=bad_value):
                    (here / 'machine.json').write_text(json.dumps({'lock_path': bad_value}), encoding='utf8')
                    with self.assertRaisesRegex(SystemExit, 'non-empty string'):
                        self.resolve(here)
            for non_object in ('[]', '123', '"text"', 'null'):
                with self.subTest(non_object=non_object):
                    (here / 'machine.json').write_text(non_object, encoding='utf8')
                    with self.assertRaisesRegex(SystemExit, 'JSON object'):
                        self.resolve(here)
            (here / 'machine.json').write_text('{bad json', encoding='utf8')
            with self.assertRaisesRegex(SystemExit, 'cannot read machine config'):
                self.resolve(here)


class ShellKeyTests(unittest.TestCase):
    def test_bash_c_keys_by_the_inner_script(self):
        ns = definitions(names={'cmd_key', 'key_script'})
        ns.update(os=os, shlex=shlex)
        key = ns['cmd_key'](['bash', '-c', 'cd /no/such/dir && py -B tools/no_such_run.py --quick > out.log'])
        self.assertNotEqual(key, 'bash -c')
        self.assertEqual(ns['key_script'](key), 'no_such_run.py')
        other = ns['cmd_key'](['bash', '-c', 'py -B tools/other_run.py'])
        self.assertEqual(ns['key_script'](other), 'other_run.py')
        self.assertNotEqual(ns['key_script'](key), ns['key_script'](other))
        self.assertEqual(ns['cmd_key'](['bash', '-c', 'echo "unbalanced']), 'bash -c')
        self.assertIsNone(ns['key_script']('python -c print(1)'))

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


def adaptive_fixture(samples, *, cores=7, gib=None, source=None):
    """An adaptive ticket as `add` writes it (or with a typed --cores)."""
    fixture = RunFixture(samples, source=source)
    ticket = fixture.ticket
    ticket.update(mode='adaptive', exclusive=False, min=10)
    ticket.pop('gib')
    if gib is not None:
        ticket['gib'] = gib
    if cores is None:
        ticket.pop('cores')
    else:
        ticket['cores'] = cores
    fixture.ns.update(predict_peak=lambda key, fallback, script=None:
                      (0.0, 'none') if fallback is None else (fallback, 'typed'))
    fixture.ns['os'].environ = {'ATLAS_RESOURCES': 'manual,cores=2,memory_gib=2'}
    return fixture


def mutated(old, new):
    text = SOURCE.read_text(encoding='utf8')
    assert text.count(old) == 1, old
    return text.replace(old, new)


class AdaptiveTests(unittest.TestCase):
    def check_adaptive_start(self, fixture, cores, workers):
        self.assertEqual(fixture.run(strict=False), 0)
        env = fixture.popen.call_args.kwargs['env']
        self.assertEqual(fixture.clock.sleeps, [])
        self.assertEqual((fixture.ticket['cores'], fixture.ticket['cores_basis']), (cores, 'free at launch'))
        self.assertEqual((env['RUNQ_TICKET_CORES'], env['RUNQ_WORKERS']), (str(cores), str(workers)))
        self.assertNotIn('ATLAS_RESOURCES', env)
        self.assertNotIn('cpu_note', fixture.ticket)

    def test_adaptive_books_free_cores_at_once(self):
        self.check_adaptive_start(adaptive_fixture((3.4,)), 3, 2)

    def test_adaptive_low_free_books_one_and_starts(self):
        self.check_adaptive_start(adaptive_fixture((0.4,)), 1, 1)

    def test_adaptive_never_books_eight(self):
        self.check_adaptive_start(adaptive_fixture((8.0,), cores=None), 7, 6)

    def test_mutant_core_wait_left_on_is_killed(self):
        source = mutated("not adaptive and t.get('cores', 1) > 1", "t.get('cores', 1) > 1")
        with self.assertRaises(AssertionError):
            self.check_adaptive_start(adaptive_fixture((3.4, 3.4, 3.4, 7.5, 7.5), source=source), 3, 2)

    def test_mutant_atlas_resources_kept_is_killed(self):
        source = mutated("        env.pop('ATLAS_RESOURCES', None)", "        pass")
        with self.assertRaises(AssertionError):
            self.check_adaptive_start(adaptive_fixture((3.4,), source=source), 3, 2)

    def test_manual_waits_for_its_cores_and_exports_its_setting(self):
        fixture = RunFixture((2.0, 7.5, 7.5))
        fixture.ticket.update(mode='manual', resources='manual,cores=7,memory_gib=2', gib=2.0, exclusive=False)
        fixture.ns['os'].environ = {'ATLAS_RESOURCES': 'manual,cores=1,memory_gib=1'}
        self.assertEqual(fixture.run(strict=False), 0)
        env = fixture.popen.call_args.kwargs['env']
        self.assertEqual(fixture.clock.sleeps, [30])
        self.assertEqual(env['ATLAS_RESOURCES'], 'manual,cores=7,memory_gib=2')
        self.assertEqual((env['RUNQ_TICKET_CORES'], env['RUNQ_WORKERS']), ('7', '6'))

    def test_c1_adaptive_without_typed_figure_starts_and_readers_see_the_prediction(self):
        fixture = adaptive_fixture((3.4,), cores=None)
        running = []
        save = fixture.save
        fixture.ns['save'] = lambda q: (save(q), q['tickets'][0]['status'] == 'running'
                                        and running.append(copy.deepcopy(q['tickets'][0])))
        fixture.ns['try_lock'].side_effect = lambda t, ci, job: float(t['gib']) == 0.0
        self.check_adaptive_start(fixture, 3, 2)
        self.assertEqual((fixture.ticket['gib'], fixture.ticket['gib_basis']), (0.0, 'none'))
        ns = definitions(names={'unrealised_gib', 'cmd_status', 'pid_alive'})
        ns.update(_K32=None, psutil=SimpleNamespace(Process=lambda pid: object(), Error=RuntimeError),
                  tree_rss_gib=lambda root: 0.25, ci_launcher_config=lambda: (None, None))
        self.assertEqual(ns['unrealised_gib'](running[0]), 0.0)
        queued = {'id': 'q2', 'status': 'queued', 'owner': 'o', 'what': 'w', 'min': 5, 'pos': 2,
                  'mode': 'adaptive'}
        ns.update(Mutex=fixture.mutex, load=lambda: {'tickets': [running[0], queued]},
                  reap=lambda q: False, save=Mock(), lock_holder=lambda: None,
                  pid_exists=lambda pid: True, small_birth=lambda pid: 100.0, GIB=2 ** 30,
                  monitor=SimpleNamespace(free_memory=lambda: 2 ** 33))
        out = io.StringIO()
        with redirect_stdout(out):
            ns['cmd_status'](True)
        text = out.getvalue()
        self.assertIn('q2    queued', text)
        self.assertIn('  adG  ac ', text)

    def test_retried_launch_repredicts_rather_than_reading_its_own_figure(self):
        fixture = adaptive_fixture((3.4,), cores=None)
        fixture.ticket.update(gib=4.0, gib_basis='none')
        seen = []
        fixture.ns['predict_peak'] = lambda key, fallback, script=None: (
            seen.append(fallback), (0.0, 'none'))[1]
        self.assertEqual(fixture.run(strict=False), 0)
        self.assertEqual(seen, [None])
        self.assertEqual(fixture.ticket['gib'], 0.0)

    def test_setcpu_refuses_cores_change_on_adaptive_ticket(self):
        fixture = RunFixture()
        fixture.ticket.update(mode='adaptive')
        fixture.ticket.pop('cores')
        argv = ['runq.py', 'setcpu', 'stub', '4', '--quiet']
        with patch.object(sys, 'argv', argv), redirect_stdout(fixture.output):
            self.assertEqual(fixture.ns['main'](), 0)
        self.assertNotIn('cores', fixture.ticket)
        self.assertTrue(fixture.ticket['quiet'])
        self.assertIn('cores refused, booked at launch', fixture.output.getvalue())


class AddTests(unittest.TestCase):
    def setUp(self):
        path = REPO_ROOT / 'shared' / 'src' / 'atlas_shared' / 'machine' / 'resources_gate.py'
        gate = SimpleNamespace(__name__='gate')
        source = path.read_text(encoding='utf8').replace('from atlas_shared.errors import AtlasError',
                                                          'AtlasError = Exception')
        namespace = {}
        exec(compile(source, str(path), 'exec'), namespace)
        gate.setting = namespace['setting']
        self.queue = {'tickets': [], 'next_id': 5}
        self.ns = definitions()
        self.ns.update(Mutex=Mock(side_effect=lambda **unused: nullcontext()), load=lambda: self.queue,
                       save=Mock(), now=lambda: 'stub-now', PHYSICAL=8, GIB=2 ** 30, CI_MAX_SECONDS=10,
                       gate=gate, monitor=SimpleNamespace(machine_memory=lambda: 32 * 2 ** 30),
                       init_resources=Mock(), Path=Path)

    def add(self, *extra):
        argv = ['runq.py', 'add', '--owner', 'o', '--what', 'w', '--min', '5', *extra]
        with patch.object(sys, 'argv', argv), redirect_stdout(io.StringIO()):
            return self.ns['main']()

    def test_refusals_add_nothing(self):
        for text in ('manual,cores=9,memory_gib=2', 'adaptive', 'adaptive,cores=2', 'manual,cores=2',
                     'manual,cores=x,memory_gib=2', 'manual,cores=2,memory_gib=40'):
            with self.subTest(text=text):
                with self.assertRaisesRegex(SystemExit, 'nothing added'):
                    self.add('--resources', text)
                self.assertEqual((self.queue['tickets'], self.queue['next_id']), ([], 5))
                self.ns['init_resources'].assert_called()

    def test_manual_and_adaptive_tickets(self):
        self.add('--resources', 'manual,cores=3,memory_gib=4')
        self.add('--gib', '1.5', '--cores', '7')
        self.add()
        manual, typed, bare = self.queue['tickets']
        self.assertEqual((manual['mode'], manual['cores'], manual['gib'], manual['resources']),
                         ('manual', 3, 4.0, 'manual,cores=3,memory_gib=4'))
        self.assertEqual((typed['mode'], typed['gib'], typed['cores']), ('adaptive', 1.5, 7))
        self.assertEqual(bare['mode'], 'adaptive')
        self.assertNotIn('gib', bare)
        self.assertNotIn('cores', bare)

    def test_add_appends_after_the_last_queued_despite_gaps(self):
        self.queue['tickets'] = [
            {'id': 'q1', 'status': 'queued', 'pos': 2},
            {'id': 'q2', 'status': 'queued', 'pos': 5},
        ]
        self.add()
        self.assertEqual([t['pos'] for t in self.queue['tickets']], [2, 5, 6])


class PredictionTests(unittest.TestCase):
    def test_order_same_command_same_script_typed_none(self):
        ns = definitions(names={'predict_peak', 'key_script'})
        ns['load_peaks'] = lambda: {
            'py -B run.py --a': [{'peak': 1.0, 'tracker': 'job'}],
            'py -B run.py --b': [{'peak': 3.0, 'tracker': 'job'}, {'peak': 9.0, 'tracker': 'children'}],
            'py -B run.py --c': [{'peak': 2.0, 'tracker': 'job'}],
        }
        predict = ns['predict_peak']
        self.assertEqual(predict('py -B run.py --a', 5.0, 'run.py')[0], 1.0)
        self.assertEqual(predict('py -B run.py --z', 5.0, 'run.py')[0], 3.0)
        self.assertEqual(predict('py -B other.py', 5.0, 'other.py')[0], 5.0)
        self.assertEqual(predict('py -B other.py', None, 'other.py')[0], 0.0)
        self.assertEqual(predict('py -B run.py --z', 5.0)[0], 5.0)


def time_fixture(history, *, source=None, **ticket):
    """An adaptive local-CI ticket of `stub-command` (10 typed minutes, 3.4 free cores: 3 booked) behind `history`."""
    fixture = adaptive_fixture((3.4,), source=source)
    fixture.ticket.update(local_ci=True, **ticket)
    fixture.queue['tickets'] += [{'id': 'h%d' % i, 'status': 'done', 'cmd_key': 'stub-command', **h}
                                 for i, h in enumerate(history)]
    fixture.ns['ci_binding'] = Mock(return_value=None)
    return fixture


class TimeLimitTests(unittest.TestCase):
    def limit(self, fixture):
        self.assertEqual(fixture.run(strict=False), 0)
        unused_command, unused_attempt, seconds, basis, local_ci = fixture.ns['ci_binding'].call_args.args
        self.assertTrue(local_ci)
        return seconds, basis

    def test_no_history_keeps_ticket_minutes(self):
        self.assertEqual(self.limit(time_fixture([])), (600, 'ticket minutes'))

    def test_finished_runs_give_one_and_a_half_of_the_longest(self):
        seconds, basis = self.limit(time_fixture([{'wall_seconds': 500.0}, {'wall_seconds': 800.0}]))
        self.assertEqual((seconds, basis), (1200, 'measured, 2 finished run(s) of this command'))

    def test_more_cores_used_than_given_scales_the_wall(self):
        ns = definitions(names={'predict_seconds', 'key_script'})
        ns['math'] = math
        q = {'tickets': [{'status': 'done', 'cmd_key': 'k', 'wall_seconds': 100.0, 'cpu_cores_mean': 3.0}]}
        self.assertEqual(ns['predict_seconds'](q, 'k', None, 1)[0], 450)
        self.assertEqual(ns['predict_seconds'](q, 'k', None, 7)[0], 150)
        self.assertEqual(ns['predict_seconds'](q, 'py x.py', 'x.py', 1), (None, None))

    def test_a_cut_longer_than_the_finished_figure_doubles(self):
        cut = {'status': 'incomplete', 'wall_seconds': 2400.0, 'ci_execution': {'timed_out': True}}
        seconds, basis = self.limit(time_fixture([{'wall_seconds': 500.0}, cut]))
        self.assertEqual((seconds, basis), (4800, 'twice the longest cut run of this command (1 cut)'))

    def test_script_runs_when_the_command_has_none(self):
        fixture = time_fixture([])
        fixture.ns['cmd_key'] = lambda command: 'py -B run.py --new'
        fixture.queue['tickets'].append(
            {'id': 'h', 'status': 'done', 'cmd_key': 'py -B run.py --old', 'wall_seconds': 900.0})
        self.assertEqual(self.limit(fixture), (1350, 'measured, 1 finished run(s) of run.py'))

    def test_typed_minutes_above_the_prediction_win(self):
        self.assertEqual(self.limit(time_fixture([{'wall_seconds': 60.0}])), (600, 'ticket minutes'))

    def test_ci_seconds_wins_and_manual_is_untouched(self):
        history = [{'wall_seconds': 5000.0}]
        self.assertEqual(self.limit(time_fixture(history, ci_seconds=300)), (300, 'agreed override'))
        manual = time_fixture(history, mode='manual', cores=1, gib=1.0,
                              resources='manual,cores=1,memory_gib=1')
        manual.ns['free_cores'] = Mock(return_value=7.5)
        self.assertEqual(self.limit(manual), (600, 'ticket minutes'))

    def test_a_prediction_above_the_cap_is_capped_and_said(self):
        fixture = time_fixture([{'wall_seconds': 5000.0}])
        fixture.ns['CI_MAX_SECONDS'] = 1000
        self.assertEqual(self.limit(fixture),
                         (1000, 'measured, 1 finished run(s) of this command, capped at CI_MAX_SECONDS'))
        self.assertIn('limit capped', fixture.output.getvalue())

    def test_mutant_cut_runs_ignored_is_killed(self):
        source = mutated("        if max(cut, default=0) > limit:", "        if False:")
        cut = {'status': 'incomplete', 'wall_seconds': 2400.0, 'ci_execution': {'timed_out': True}}
        with self.assertRaises(AssertionError):
            self.assertEqual(self.limit(time_fixture([{'wall_seconds': 500.0}, cut], source=source))[0], 4800)

    def test_mutant_cap_not_applied_is_killed(self):
        source = mutated("                    if booked > CI_MAX_SECONDS:", "                    if False:")
        fixture = time_fixture([{'wall_seconds': 5000.0}], source=source)
        fixture.ns['CI_MAX_SECONDS'] = 1000
        with self.assertRaises(AssertionError):
            self.assertEqual(self.limit(fixture)[0], 1000)

    def test_cut_run_peak_raises_memory_and_a_lower_one_does_not(self):
        ns = definitions(names={'partial_peak', 'key_script'})
        cut = {'status': 'incomplete', 'tracker': 'job', 'cmd_key': 'py -B run.py --a', 'peak_rss_gib': 2.28}
        q = {'tickets': [cut]}
        self.assertEqual(ns['partial_peak']((0.0, 'none'), q, 'py -B run.py --a', 'run.py'),
                         (2.28, 'partial peak of 1 cut or failed run(s) of this command'))
        self.assertEqual(ns['partial_peak']((0.0, 'none'), q, 'py -B run.py --b', 'run.py')[0], 2.28)
        self.assertEqual(ns['partial_peak']((3.0, 'measured'), q, 'py -B run.py --a', 'run.py'), (3.0, 'measured'))
        self.assertEqual(ns['partial_peak']((0.0, 'none'), q, 'py -B run.py --b'), (0.0, 'none'))


class LocalCiTests(unittest.TestCase):
    def ci_ns(self, here, env=None):
        ns = definitions(names={'CI_MAX_SECONDS', 'machine_config', 'ci_launcher_config',
                                'known_ci', 'ci_binding'})
        ns.update(Path=Path, hashlib=hashlib, json=json, uuid=uuid, sys=sys, HERE=Path(here),
                  os=SimpleNamespace(environ=env or {}, name='nt'))
        return ns

    def test_unset_launcher_disables_local_ci_without_blocking_unittest(self):
        with tempfile.TemporaryDirectory() as d:
            ns = self.ci_ns(d)
            self.assertEqual(ns['ci_launcher_config'](), (None, None))
            self.assertIsNone(ns['ci_binding'](['python', '-m', 'unittest'], None, None, 'b', False))
            with self.assertRaisesRegex(SystemExit, 'local CI is disabled'):
                ns['ci_binding'](['python', '-m', 'unittest'], 'dir', 60, 'b', True)
            ns['os'].environ = {'RUNQ_CI_LAUNCHER': str(REPO_ROOT / 'fake.py')}
            with self.assertRaisesRegex(SystemExit, 'set together'):
                ns['ci_launcher_config']()
            ns['os'].environ = {'RUNQ_CI_LAUNCHER_SHA': 'a' * 64}
            with self.assertRaisesRegex(SystemExit, 'set together'):
                ns['ci_launcher_config']()

    def test_configured_launcher_enforces_sha_pin_and_known_ci(self):
        with tempfile.TemporaryDirectory() as d:
            launcher = Path(d) / 'launcher.py'
            launcher.write_bytes(b'print("ci")\n')
            sha = hashlib.sha256(launcher.read_bytes()).hexdigest()
            ns = self.ci_ns(d, {'RUNQ_CI_LAUNCHER': str(launcher), 'RUNQ_CI_LAUNCHER_SHA': sha})
            with self.assertRaisesRegex(SystemExit, 'explicit local CI booking'):
                ns['ci_binding'](['python', '-m', 'unittest'], None, None, 'b', False)
            attempt = Path(d) / 'attempt'
            binding = ns['ci_binding'](['python', '-m', 'unittest'], str(attempt), 120, 'ticket minutes', True)
            self.assertEqual(binding['launcher'], str(launcher.resolve()))
            self.assertEqual(binding['ci']['seconds'], 120)
            ns['os'].environ['RUNQ_CI_LAUNCHER_SHA'] = '0' * 64
            with self.assertRaisesRegex(SystemExit, 'differs from configured SHA-256'):
                ns['ci_binding'](['python', '-m', 'unittest'], str(attempt), 120, 'ticket minutes', True)

    def test_known_ci_reads_the_atlas_check_form(self):
        with tempfile.TemporaryDirectory() as d:
            known = self.ci_ns(d, {})['known_ci']
            for direct, wrapped in (
                    (['python', 'tectonics/verify.py'], ['python', 'tools/atlas.py', 'check', 'verify']),
                    (['python', 'tools/run_tests_parallel.py', '-j', '4'], ['python', 'tools/atlas.py', 'check', 'tests', '-j', '4']),
                    (['python', 'tools/verify_candidate.py', '--tier', 'none'],
                     ['python', 'tools/atlas.py', 'check', 'candidate', '--tier', 'none']),
                    (['python', 'tools/verify_candidate.py', '--tier=full'],
                     ['python', 'tools/atlas.py', 'check', 'candidate', '--tier=full']),
                    (['python', 'tools/check_public_paths.py'], ['python', 'tools/atlas.py', 'check', 'public-paths']),
                    (['python', 'tools/runs/iv1_chain.py'], ['python', 'tools/atlas.py', 'run', 'chain'])):
                with self.subTest(wrapped=wrapped[2:]):
                    self.assertEqual(known(wrapped), known(direct))

    def test_machine_json_pins_ci_launcher_without_env_and_allows_env_override(self):
        with tempfile.TemporaryDirectory() as d:
            here = Path(d) / 'q'
            here.mkdir()
            launcher_a = here / 'launcher_a.py'
            launcher_b = Path(d) / 'launcher_b.py'
            launcher_a.write_bytes(b'print("a")\n')
            launcher_b.write_bytes(b'print("b")\n')
            sha_a = hashlib.sha256(launcher_a.read_bytes()).hexdigest()
            sha_b = hashlib.sha256(launcher_b.read_bytes()).hexdigest()
            (here / 'machine.json').write_text(
                json.dumps({'ci_launcher': 'launcher_a.py', 'ci_launcher_sha': sha_a}),
                encoding='utf8')
            ns = self.ci_ns(here)
            self.assertEqual(ns['ci_launcher_config'](), (launcher_a.resolve(), sha_a))
            with self.assertRaisesRegex(SystemExit, 'explicit local CI booking'):
                ns['ci_binding'](['python', '-m', 'unittest'], None, None, 'b', False)
            attempt = Path(d) / 'attempt'
            binding = ns['ci_binding'](['python', '-m', 'unittest'], str(attempt), 90, 'ticket minutes', True)
            self.assertEqual(binding['launcher'], str(launcher_a.resolve()))
            ns['os'].environ = {'RUNQ_CI_LAUNCHER': str(launcher_b), 'RUNQ_CI_LAUNCHER_SHA': sha_b}
            self.assertEqual(ns['ci_launcher_config'](), (launcher_b.resolve(), sha_b))
            override = ns['ci_binding'](['python', '-m', 'unittest'], str(attempt), 90, 'ticket minutes', True)
            self.assertEqual(override['launcher'], str(launcher_b.resolve()))
            for partial in (
                {'RUNQ_CI_LAUNCHER': str(launcher_b)},
                {'RUNQ_CI_LAUNCHER_SHA': sha_b},
            ):
                with self.subTest(partial=partial):
                    ns['os'].environ = partial
                    with self.assertRaisesRegex(SystemExit, 'set together'):
                        ns['ci_launcher_config']()

    def test_malformed_or_half_configured_ci_in_machine_json_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            here = Path(d)
            valid_sha = 'a' * 64
            bad_configs = [
                json.dumps({'ci_launcher': 'launcher.py'}),
                json.dumps({'ci_launcher_sha': valid_sha}),
                json.dumps({'ci_launcher': '', 'ci_launcher_sha': valid_sha}),
                json.dumps({'ci_launcher': 123, 'ci_launcher_sha': valid_sha}),
                json.dumps({'ci_launcher': 'launcher.py', 'ci_launcher_sha': 'not-hex'}),
                json.dumps({'ci_launcher': 'launcher.py', 'ci_launcher_sha': None}),
                '[]',
                '{bad json',
            ]
            ns = self.ci_ns(here)
            for raw in bad_configs:
                with self.subTest(config=raw):
                    (here / 'machine.json').write_text(raw, encoding='utf8')
                    with self.assertRaises(SystemExit):
                        ns['ci_launcher_config']()

    def reconcile_fixture(self, processes):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(tmp, ignore_errors=True))
        attempt = tmp / 'attempt'
        binding = {'directory': str(attempt.resolve()), 'ci': {'attempt': 'uuid-1'}, 'argv': ['py', 'run.py'],
                   'outer_run_id': None}
        row = {'id': 'q1', 'status': 'running', 'ci_admission': binding}
        q = {'tickets': [row]}
        lock = tmp / 'lock.json'
        lock.write_text('{}', encoding='utf8')
        ns = definitions(names={'ci_reconcile', 'ci_attempt_processes', '_write_json_atomic'})
        gone = 'recorded small job no longer exists (Windows error 2)'

        class Proc:
            def __init__(self, pid, cmdline):
                self.pid, self.info = pid, {'name': 'python.exe', 'cmdline': cmdline}

        ns.update(Path=Path, json=json, os=os, uuid=uuid, LOCK=lock, SMALL_JOB_GONE=gone, now=lambda: 'T',
                  lock_holder=lambda: {'ci_admission': binding, 'ci_ticket': 'q1', 'pid': 1, 'birth': 1.0,
                                       'ci_job': 'job'},
                  small_rows=lambda q: [], find=lambda q, i: row, small_owner_gone=lambda o: 'owner 1 dead',
                  small_job_members=lambda o: (None, gone), ci_final=lambda b: None, save=Mock(),
                  psutil=SimpleNamespace(Error=OSError,
                                         process_iter=lambda attrs: [Proc(*p) for p in processes]))
        return ns, q, row, attempt, lock

    def test_heavy_job_gone_and_no_process_clears(self):
        ns, q, row, attempt, lock = self.reconcile_fixture([(7, ['py', 'unrelated.py'])])
        ns['ci_reconcile'](q, str(attempt), None)
        self.assertEqual((row['status'], 'ci_admission' in row, lock.exists()), ('incomplete', False, False))
        self.assertIn('no process names the attempt', row['ci_execution']['proof'])
        ns['save'].assert_called_once_with(q)

    def test_heavy_cancelled_ticket_preserves_cancelled_on_reconcile(self):
        ns, q, row, attempt, lock = self.reconcile_fixture([(7, ['py', 'unrelated.py'])])
        row['status'] = 'cancelled'
        ns['ci_reconcile'](q, str(attempt), None)
        self.assertEqual((row['status'], row['ci_disposition'], 'ci_admission' in row, lock.exists()),
                         ('cancelled', 'incomplete', False, False))
        self.assertEqual(row['ci_execution']['outcome'], 'incomplete')
        self.assertIn('ended', row)
        ns['save'].assert_called_once_with(q)

    def test_heavy_job_gone_with_a_survivor_refuses(self):
        for survivor in (['py', 'launcher.py', 'execute-ci', '--attempt', 'uuid-1'], ['C:/x/py.exe', 'run.py'], []):
            ns, q, row, attempt, lock = self.reconcile_fixture([(7, survivor)])
            with self.assertRaisesRegex(SystemExit, 'drain is unconfirmed'):
                ns['ci_reconcile'](q, str(attempt), None)
            self.assertEqual((row['status'], lock.exists()), ('running', True))


class SmallReapingTests(unittest.TestCase):
    def test_small_kill_on_close_reaps_only_when_job_and_owner_gone(self):
        with tempfile.TemporaryDirectory() as d:
            reaped_log = Path(d) / 'small-reaped.jsonl'
            ns = definitions(names={'SMALL_ACTIVE_KEY', 'SMALL_ACTIVE_LIMIT', 'SMALL_JOB_GONE',
                                    'SMALL_KILL_MARK', 'small_rows', 'small_reap',
                                    'small_registry_state', 'small_admission_state'})
            gone_row = {'id': '10:99:k', 'owner_pid': 10, 'owner_birth': 1.0, 'child_pid': 20,
                        'child_birth': 2.0, 'job_name': 'Local\\runq-small-10'}
            live_row = {'id': '11:99:k', 'owner_pid': 11, 'owner_birth': 1.0, 'child_pid': None,
                        'child_birth': None, 'job_name': 'Local\\runq-small-11'}
            q = {'small_commands': [gone_row, live_row]}
            ns.update(json=json, SMALL_REAPED=reaped_log, now=lambda: '2026-12-08T00:00:00Z',
                      scan_small_commands=lambda: (set(), []),
                      pid_exists=lambda pid: pid == 11,
                      small_job_members=lambda row: (None, ns['SMALL_JOB_GONE']),
                      small_owner_gone=lambda row: 'owner 10 dead' if row['owner_pid'] == 10 else None)
            with redirect_stdout(io.StringIO()):
                count, unknown = ns['small_admission_state'](q)
            self.assertEqual(count, 1)
            self.assertEqual(q['small_commands'], [live_row])
            self.assertIn('no committed child identity', unknown[0])
            entries = [json.loads(line) for line in reaped_log.read_text(encoding='utf8').splitlines()]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]['row']['id'], '10:99:k')


class StatusCompatibilityTests(unittest.TestCase):
    def test_status_all_reads_adaptive_manual_ci_and_enrolled_tickets_without_mutating(self):
        if subprocess.run([sys.executable, '-B', '-I', '-c', 'import psutil'],
                          capture_output=True, check=False).returncode != 0:
            self.skipTest('psutil is required to execute runq.py directly under -I')
        with tempfile.TemporaryDirectory() as d:
            state_dir = Path(d)
            (state_dir / 'machine.json').write_text(
                json.dumps({'shared_src': str(REPO_ROOT / 'shared' / 'src'),
                            'lock_path': '../external-heavy.lock.json'}),
                encoding='utf8')
            queue_data = {
                'next_id': 5,
                'hold': None,
                'pause': None,
                'small_commands': [],
                'tickets': [
                    {'id': 'q1', 'status': 'queued', 'owner': 'o', 'what': 'adaptive bare', 'min': 10,
                     'pos': 1, 'mode': 'adaptive', 'quiet': True},
                    {'id': 'q2', 'status': 'done', 'owner': 'o', 'what': 'manual', 'min': 5, 'pos': 2,
                     'mode': 'manual', 'cores': 2, 'gib': 4.0, 'cpu_cores_mean': 1.5,
                     'limit_seconds': 300, 'limit_basis': 'ticket minutes'},
                    {'id': 'q3', 'status': 'held', 'owner': 'o', 'what': 'enrolled', 'min': 5, 'pos': 3,
                     'gib': 2.0, 'cores': 1, 'added': '2026-12-01T00:00:00Z',
                     'ticket_hold': 'review pending',
                     'launch': {'record': str(state_dir / 'rec.json'), 'sha256': 'a' * 64,
                                'callback': str(state_dir / 'cb'), 'predicted_runtime': '5m',
                                'runtime_basis': 'smoke'}},
                ],
            }
            queue_path = state_dir / 'queue.json'
            raw = json.dumps(queue_data, indent=1)
            queue_path.write_bytes(raw.encode('utf8'))
            env = dict(os.environ, RUNQ_DIR=str(state_dir))
            for key in ('RUNQ_LOCK', 'RUNQ_MACHINE_RESOURCES', 'RUNQ_CI_LAUNCHER', 'RUNQ_CI_LAUNCHER_SHA'):
                env.pop(key, None)
            result = subprocess.run(
                [sys.executable, '-B', '-I', str(SOURCE), 'status', '--all'],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('lock: free', result.stdout)
            self.assertNotIn('local CI', result.stdout)
            self.assertIn('q1    queued', result.stdout)
            self.assertIn('  adG  acQ', result.stdout)
            self.assertIn('cpu mean 1.50 of 2 booked; limit 300 s (ticket minutes);', result.stdout)
            self.assertIn('booked 2026-12-01T00:00:00Z', result.stdout)
            self.assertEqual(queue_path.read_bytes(), raw.encode('utf8'))

            (state_dir / 'machine.json').write_text(
                json.dumps({'shared_src': str(REPO_ROOT / 'shared' / 'src'),
                            'lock_path': '../external-heavy.lock.json',
                            'ci_launcher': 'custom_ci_launcher.py',
                            'ci_launcher_sha': 'b' * 64}),
                encoding='utf8')
            enabled = subprocess.run(
                [sys.executable, '-B', '-I', str(SOURCE), 'status'],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(enabled.returncode, 0, enabled.stderr)
            self.assertIn('local CI: enabled (custom_ci_launcher.py)', enabled.stdout)
            self.assertNotIn(str(state_dir), enabled.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
