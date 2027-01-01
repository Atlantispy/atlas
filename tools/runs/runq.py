"""Heavy-run queue for a configured Atlas installation.

The operator maintains the queue. The `run` command waits
`run`, which waits until (1) the ticket is first in the queue, (2) nothing else from the queue
is running, (3) the cooperative lock is free and (4) free memory covers the ticket's TOTAL
peak + 1 GiB floor + 4 GiB headroom. It then takes the shared cooperative heavy-run lock file,
runs the command and records the outcome. A runner that dies frees its place (its PID is
checked), so a crash can't block the queue.

  python -B -I runq.py status [--all]
  python -B -I runq.py worker TICKET
  python -B -I runq.py worker small [--cores N] [--gib G] [--provider ABSOLUTE_DIR] -- ARGV...
  python -B -I runq.py run [--strict-admission] [--strict-cpu-wait] [--ci-attempt DIR] <ticket> -- <command> [args...]
      (--strict-admission refuses any admission wait or CPU fallback)
  python -B -I runq.py note <ticket> "<one-line result + output path>"   (owner, after done)
  python -B -I runq.py small [--cores N] [--gib G] [--local-ci --ci-attempt DIR --ci-seconds S] -- <command> [args...]
      (unticketed small work: waits while a quiet ticket runs or the cores are taken, then runs at below-normal priority)
  python -B -I runq.py add --owner O --min M --what W [--gib G] [--cores N] [--resources SPEC] [--why ..]
                           [--runtime ..] [--inputs ..] [--outputs ..] [--pos N] [--status queued|external]
  python -B -I runq.py reorder <ticket> <pos> | cancel <ticket> | finish <ticket> <exit>
  python -B -I runq.py hold on|off [--why TEXT]   (no new ticket starts while on; running ones finish)
  python -B -I runq.py reconcile-ci --attempt DIR [--outer-result PATH]
  (add/reorder/cancel/finish/hold/setcpu/reconcile-ci: coordinator only)
  Set RUNQ_DIR to the absolute queue state directory. RUNQ_LOCK defaults to RUNQ_DIR/heavy-run.lock.json
  unless RUNQ_LOCK or RUNQ_DIR/machine.json's lock_path overrides it.
  RUNQ_MACHINE_RESOURCES (or machine.json's shared_src) selects the resource provider directory. Tracked workers
  obtain the provider from the external launch record or the state directory's worker-settings.json.
  Local CI enforcement/execution is disabled unless configured via HERE/machine.json
  (ci_launcher, ci_launcher_sha) or RUNQ_CI_LAUNCHER and RUNQ_CI_LAUNCHER_SHA env overrides.
"""
import argparse
import ctypes
import hashlib
import importlib
import importlib.util
import json
import math
import os
import shlex
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psutil


def machine_config(here=None):
    """Strict HERE/machine.json reader: {} when absent; SystemExit on invalid JSON or non-object."""
    config = (HERE if here is None else here) / 'machine.json'
    try:
        data = json.loads(config.read_text(encoding='utf8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        raise SystemExit(f'{config}: cannot read machine config: {error}') from error
    if type(data) is not dict:
        raise SystemExit(f'{config}: top-level value must be a JSON object')
    return data


def resolve_lock(here):
    """LOCK from RUNQ_LOCK (absolute), else HERE/machine.json's lock_path, else HERE/heavy-run.lock.json."""
    lock_env = os.environ.get('RUNQ_LOCK', '').strip()
    if lock_env:
        lock = Path(lock_env)
        if not lock.is_absolute():
            raise SystemExit('RUNQ_LOCK must be an absolute path')
        return lock.resolve()
    data = machine_config(here)
    if 'lock_path' in data:
        value = data['lock_path']
        if type(value) is not str or not value.strip():
            raise SystemExit(f"{here / 'machine.json'}: lock_path must be a non-empty string")
        return (here / value.strip()).resolve()
    return (here / 'heavy-run.lock.json').resolve()


SCRIPT = Path(__file__).resolve()
HERE = Path(os.environ.get('RUNQ_DIR', '').strip())
if not HERE.is_absolute():
    raise SystemExit('set RUNQ_DIR to an absolute queue state directory')
HERE = HERE.resolve()
QUEUE = HERE / 'queue.json'
MUTEX = HERE / '.mutex'
LOCK = resolve_lock(HERE)
if LOCK in (HERE, QUEUE, MUTEX, HERE / 'peaks.json', HERE / 'small-reaped.jsonl',
            HERE / 'worker-settings.json', HERE / 'machine.json'):
    raise SystemExit('RUNQ_LOCK must name a separate heavy-lock file')
POLL_S = int(os.environ.get("RUNQ_POLL", 30))
MAX_WAIT_S = 12 * 3600
GIB = 2 ** 30


def machine_modules(folder=None):
    """The monitor and gate from folder / RUNQ_MACHINE_RESOURCES, else HERE/machine.json's shared_src.
    Current layout first (atlas_shared/machine, imported as a package, no bytecode written), else the legacy
    two files, compiled from their bytes so that no bytecode is written into that tree."""
    if folder is None:
        folder = os.environ.get('RUNQ_MACHINE_RESOURCES', '').strip()
        if not folder:
            try:
                value = json.loads((HERE / 'machine.json').read_text(encoding='utf8'))['shared_src']
                folder = value.strip() if isinstance(value, str) else ''
            except (OSError, ValueError, KeyError, TypeError):
                folder = ''
    else:
        folder = str(folder).strip()
    if not folder:
        raise SystemExit(f"RUNQ_MACHINE_RESOURCES is not set and {HERE / 'machine.json'} names no shared_src")
    base = Path(folder)
    abs_base = base.absolute()
    current = base / 'atlas_shared' / 'machine'
    import_root = None
    if all((current / f'{name}.py').is_file() for name in ('resources_monitor', 'resources_gate')):
        import_root = base
    elif (abs_base.name == 'machine' and abs_base.parent.name == 'atlas_shared'
          and all((base / f'{name}.py').is_file() for name in ('resources_monitor', 'resources_gate'))):
        import_root = abs_base.parent.parent
    if import_root is not None:
        prev_dont_write = sys.dont_write_bytecode
        before = list(sys.path)
        saved_modules = {k: v for k, v in sys.modules.items()
                         if k == 'atlas_shared' or k.startswith('atlas_shared.')}
        sys.dont_write_bytecode = True
        sys.path.insert(0, str(import_root))
        for k in saved_modules:
            del sys.modules[k]
        try:
            return [importlib.import_module('atlas_shared.machine.' + name)
                    for name in ('resources_monitor', 'resources_gate')]
        finally:
            for k in [k for k in sys.modules if k == 'atlas_shared' or k.startswith('atlas_shared.')]:
                del sys.modules[k]
            sys.modules.update(saved_modules)
            sys.path[:] = before
            sys.dont_write_bytecode = prev_dont_write
    if not all((base / f'{name}.py').is_file() for name in ('machine_resources_monitor', 'resources_gate')):
        raise SystemExit(
            f'machine resources: neither {current}/{{resources_monitor,resources_gate}}.py nor '
            f'{base}/{{machine_resources_monitor,resources_gate}}.py')
    loaded = []
    for name in ('machine_resources_monitor', 'resources_gate'):
        path = base / f'{name}.py'
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader('runq_' + name, None, origin=str(path)))
        module.__file__ = str(path)
        exec(compile(path.read_bytes(), str(path), 'exec'), module.__dict__)
        loaded.append(module)
    return loaded


def init_resources(folder=None):
    global monitor, gate, PHYSICAL, FREE_FLOOR_GIB
    monitor, gate = machine_modules(folder)
    PHYSICAL = monitor.machine_cores()
    FREE_FLOOR_GIB = gate.FLOOR_BYTES / GIB


if __name__ != '__main__':
    init_resources()  # existing read-only runpy users
RESERVE_CORES = 2          # desktop app, chats, system
CPU_WAIT_MAX_S = 600       # a ticket waits at most 10 min for free cores, then starts and logs it
# Memory start gate by need (Michael, 16 Oct ~14:05), replacing the blanket TOTAL + 5 GiB. The in-run guards still
# stop a run cleanly; the start gate only avoids starting runs that would hit them. The need is the package
# gate's start_need: the predicted peak and the free floor.
PAUSED_EXIT = 75  # a chain's deliberate pause (driver r31), not a failure
# Pause (Michael, 16 Oct ~14:45, gaming): tickets are paused one by one with hold-ticket (old runners obey a
# status change); new small jobs above this many cores wait, because a worker-count smoke on a loaded machine can
# silently run serial and have to be redone.
PAUSE_SMALL_CORES = 2
CI_MAX_SECONDS = 4_294_966
CI_INCOMPLETE_EXIT = 125


def ci_launcher_config():
    """Return (resolved Path, sha256) from atomic env overrides or HERE/machine.json, else (None, None)."""
    launcher_env = os.environ.get('RUNQ_CI_LAUNCHER', '').strip()
    sha_env = os.environ.get('RUNQ_CI_LAUNCHER_SHA', '').strip().lower()
    if bool(launcher_env) != bool(sha_env):
        raise SystemExit('RUNQ_CI_LAUNCHER and RUNQ_CI_LAUNCHER_SHA must be set together')
    data = machine_config()
    config = HERE / 'machine.json'
    if ('ci_launcher' in data) != ('ci_launcher_sha' in data):
        raise SystemExit(f'{config}: ci_launcher and ci_launcher_sha must be configured together')
    cfg_launcher = cfg_sha = None
    if 'ci_launcher' in data:
        for key in ('ci_launcher', 'ci_launcher_sha'):
            if type(data[key]) is not str or not data[key].strip():
                raise SystemExit(f'{config}: {key} must be a non-empty string')
        cfg_launcher = (HERE / data['ci_launcher'].strip()).resolve()
        cfg_sha = data['ci_launcher_sha'].strip().lower()
        if len(cfg_sha) != 64 or any(c not in '0123456789abcdef' for c in cfg_sha):
            raise SystemExit(f'{config}: ci_launcher_sha must be a valid SHA-256')
    if launcher_env:
        path = Path(launcher_env)
        if not path.is_absolute():
            raise SystemExit('RUNQ_CI_LAUNCHER must be an absolute path')
        if len(sha_env) != 64 or any(c not in '0123456789abcdef' for c in sha_env):
            raise SystemExit('RUNQ_CI_LAUNCHER_SHA must be a valid SHA-256')
        return path.resolve(), sha_env
    return cfg_launcher, cfg_sha


def known_ci(argv):
    program = Path(argv[0]).stem.lower()
    args = iter(argv[1:])
    if program.startswith('python') or program == 'py':
        for selected in args:
            if selected == '-c':
                return False
            if selected == '-m':
                return next(args, None) == 'unittest'
            if selected in ('-W', '-X'):
                next(args, None)
            elif selected == '--':
                program = Path(next(args, '')).stem.lower()
                break
            elif not selected.startswith('-'):
                program = Path(selected).stem.lower()
                break
    if program == 'atlas':  # tools/atlas.py check <target> runs the same tools
        words = list(args)
        if words[:1] == ['check'] and len(words) > 1:
            program = {'verify': 'verify', 'tests': 'run_tests_parallel', 'candidate': 'verify_candidate'}.get(words[1], '')
            args = iter(words[2:])
    if program in ('run_tests_parallel', 'verify'):
        return True
    if program == 'verify_candidate':
        tier = 'quick'
        for arg in args:
            option, equals, value = arg.partition('=')
            if option in ('--t', '--ti', '--tie', '--tier'):
                tier = value if equals else next(args, None)
        return tier != 'none'
    return False


def ci_binding(argv, directory, seconds, basis, local_ci):
    launcher, expected_sha = ci_launcher_config()
    if launcher is not None and known_ci(argv) and not local_ci:
        raise SystemExit('known CI workload requires an explicit local CI booking')
    if not local_ci:
        if directory is not None or seconds is not None:
            raise SystemExit('CI options require a local CI booking')
        return None
    if launcher is None:
        raise SystemExit('local CI is disabled: set RUNQ_CI_LAUNCHER and RUNQ_CI_LAUNCHER_SHA')
    if type(seconds) is not int or not 0 < seconds <= CI_MAX_SECONDS:
        raise SystemExit('local CI requires a positive booked whole-tree execution budget')
    if not directory or not launcher.is_file() or os.name != 'nt':
        raise SystemExit('local CI requires the configured Windows launcher and a fresh attempt path')
    if hashlib.sha256(launcher.read_bytes()).hexdigest() != expected_sha:
        raise SystemExit('local CI launcher differs from configured SHA-256')
    path = Path(directory).resolve()
    if path.exists() or not path.parent.is_dir():
        raise SystemExit('CI attempt path must be fresh under an existing directory')
    outer_id = os.environ.get('RUNQ_TRACKED_CI_RUN_ID')
    if outer_id is not None:
        outer_id = str(uuid.UUID(outer_id))
    return {'directory': str(path), 'launcher': str(launcher), 'outer_run_id': outer_id,
            'ci': {'attempt': str(uuid.uuid4()), 'seconds': seconds, 'basis': basis},
            'argv': argv, 'cwd': str(Path.cwd()),
            'queue_argv': [str(Path(sys.executable).resolve()), *sys.orig_argv[1:]]}


def ci_claim(binding):
    path = Path(binding['directory'])
    path.mkdir()
    with (path / 'admission.json').open('x', encoding='utf-8') as handle:
        json.dump(binding, handle)
        handle.flush()
        os.fsync(handle.fileno())


def ci_command(binding, argv, *, small=False):
    if binding is None:
        return argv
    return [sys.executable, '-B', binding['launcher'], 'execute-ci', '--directory', binding['directory'],
            '--attempt', binding['ci']['attempt'], *(['--below-normal'] if small else [])]


def ci_final(binding):
    try:
        receipt = json.loads((Path(binding['directory']) / 'execution.json').read_bytes())
        if (receipt['ci'] == binding['ci'] and receipt['tree_final'] is True
                and receipt['active_members'] == 0 and receipt['outcome'] != 'tree_finality_unconfirmed'):
            return receipt
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def ci_attempt_processes(binding):
    """Live processes naming the attempt (launcher) or running its workload; a Python process whose command line
    cannot be read counts, so an unreadable survivor never clears the lock."""
    attempt, workload = binding['ci']['attempt'], binding['argv'][1:]
    found = []
    for proc in psutil.process_iter(['name', 'cmdline']):
        try:
            command = proc.info.get('cmdline') or []
            name = (proc.info.get('name') or '').casefold()
        except psutil.Error:
            continue
        if proc.pid == os.getpid():
            continue
        if (not command and name.startswith('python')) or attempt in command or (
                workload and command[-len(workload):] == workload):
            found.append(proc.pid)
    return found


def ci_reconcile(q, directory, outer_result):
    directory = str(Path(directory).resolve())
    held = lock_holder()
    locked_ci = (held or {}).get('ci_admission', {})
    heavy = locked_ci.get('directory') == directory
    small = [r for r in small_rows(q) if r.get('ci_admission', {}).get('directory') == directory]
    if int(heavy) + len(small) != 1:
        raise SystemExit('exactly one active CI admission must bind this directory')
    row = find(q, held['ci_ticket']) if heavy else small[0]
    binding = locked_ci if heavy else row['ci_admission']
    owner = dict(owner_pid=held['pid'], owner_birth=held['birth'], job_name=held['ci_job']) if heavy else row
    if not small_owner_gone(owner):
        raise SystemExit('do not reconcile a live CI owner')
    if heavy:
        recorded = row.get('ci_admission')
        committed = row.get('ci_execution', {})
        if recorded is None and committed.get('ci') == binding['ci'] and committed.get('tree_final') is True:
            LOCK.unlink()
            return
        if recorded is not None and recorded != binding:
            raise SystemExit('CI lock does not match the booked attempt')
    receipt = ci_final(binding)
    if receipt is not None:
        proof = 'bound execution receipt'
    elif outer_result:
        result_path = Path(outer_result).resolve(strict=True)
        outer = json.loads(result_path.read_bytes())
        request = json.loads(result_path.with_name('request.json').read_bytes())
        process = outer['process']
        if (not binding.get('outer_run_id') or outer['run_id'] != binding['outer_run_id']
                or request['run_id'] != binding['outer_run_id'] or request.get('ci_attempt') != directory
                or [str(Path(request['argv'][0]).resolve()), *request['argv'][1:]] != binding['queue_argv']
                or request['cwd'] != binding['cwd']
                or process['tree_final'] is not True or process['active_members'] != 0):
            raise SystemExit('outer result does not prove drain for this CI attempt')
        proof = str(result_path)
    else:
        members, problem = small_job_members(owner)
        if members == set():
            proof = 'recorded named job drained and owner gone'
        elif problem == SMALL_JOB_GONE and not heavy:
            proof = 'recorded named job drained and owner gone'
        elif problem == SMALL_JOB_GONE and not ci_attempt_processes(binding):
            # A heavy job's name goes with its last handle, so also prove no process of the attempt is left.
            proof = 'recorded named job gone, owner gone, no process names the attempt'
        else:
            raise SystemExit('named CI job drain is unconfirmed')
    disposition = {'ci': binding['ci'], 'outcome': 'incomplete', 'tree_final': True,
                   'reason': 'CI queue owner lost before committing outcome', 'proof': proof,
                   'reconciled_at': now(), 'execution': receipt}
    path = Path(directory) / 'reconciled.json'
    path.parent.mkdir(exist_ok=True)
    if path.exists():
        prior = json.loads(path.read_bytes())
        if prior.get('ci') != binding['ci'] or prior.get('tree_final') is not True:
            raise SystemExit('unrecognised reconciliation record')
        disposition = prior
    else:
        _write_json_atomic(path, disposition, indent=None)
    if heavy:
        status = 'cancelled' if row.get('status') == 'cancelled' else 'incomplete'
        row.update(status=status, ci_disposition='incomplete', ci_execution=disposition, ended=now())
        row.pop('ci_admission', None)
    else:
        q[SMALL_ACTIVE_KEY] = [item for item in small_rows(q) if item['id'] != row['id']]
    save(q)
    if heavy:
        LOCK.unlink()


def mem_need(gib):
    return gate.start_need(math.ceil(gib * GIB)) / GIB


# Peak prediction (Michael, 16 Oct ~14:08: "Have the gate predict peak usage to decide each threshold").
# Every successful run (ticket or small job) records its measured tree peak under a command key. The gate
# predicts a job's peak as the largest recorded peak for the same key, and falls back to the booking (from the
# owner's smoke) when the command has never run. After each run the measured peak is printed next to the
# prediction so bookings can come down with evidence.
PEAKS = HERE / 'peaks.json'
PEAK_HISTORY = 10


def cmd_key(command, shell=False):
    """Script, flags and existing inputs. A path that doesn't exist yet (a new output folder) is dropped, so a
    rerun of the same job on the same inputs shares the key. Call it before the job runs."""
    def norm(a):
        s = a.replace('\\', '/')
        if '/' in s or s.endswith(('.py', '.sh', '.json')):
            keep = os.path.exists(a) or (shell and s.endswith(('.py', '.sh')))  # a -c string may cd first
            return s.rstrip('/').rsplit('/', 1)[-1] if keep else None
        return s
    out = []
    for i, a in enumerate(command):
        if i and command[i - 1] == '-c' and ' ' in a:
            # A shell's -c string is the real command; key by its words, not '-c' alone.
            try:
                out.append(cmd_key(shlex.split(a), shell=True))
            except ValueError:
                pass
        elif a.startswith('-') and '=' in a:
            k, v = a.split('=', 1)
            v = norm(v)
            out.append(k if v is None else f'{k}={v}')
        else:
            v = norm(a)
            if v is not None:
                out.append(v)
    return ' '.join(out)[:400]


def load_peaks():
    try:
        return json.loads(PEAKS.read_text(encoding='utf8'))
    except (FileNotFoundError, ValueError):
        return {}


def key_script(key):
    """The first .py or .sh item of a command key, or None."""
    return next((w for w in key.split() if w.endswith(('.py', '.sh'))), None)


def partial_peak(prediction, q, key, script=None):
    """T3: a prediction raised (never lowered) by the partial peak of a cut or failed run of the same command,
    then script; a partial peak is a lower bound."""
    pred, basis = prediction
    tickets = [t for t in q['tickets'] if t['status'] in ('incomplete', 'failed')
               and t.get('tracker') == 'job' and 'peak_rss_gib' in t]
    for name, same in (('this command', lambda k: k == key), (script, lambda k: key_script(k) == script)):
        part = [t['peak_rss_gib'] for t in tickets if name and same(t.get('cmd_key') or '')]
        if part:
            if max(part) > pred:
                return max(part), 'partial peak of %d cut or failed run(s) of %s' % (len(part), name)
            break
    return pred, basis


def predict_peak(key, fallback, script=None):
    """Same command; then, given a script (adaptive tickets), the largest of any run of that script; then the
    typed figure; then none (0: the gate's reserve alone)."""
    # Only peaks measured through the job object count (16 Oct ~15:45). Earlier ones followed the parent chain
    # only and missed children a shell had detached (Git Bash `cmd &`, `timeout`): 0.01 GiB seen for 0.22.
    peaks = load_peaks()
    hist = [h for h in (peaks.get(key) or []) if h.get('tracker') == 'job']
    if hist:
        return max(h['peak'] for h in hist), 'max of %d earlier job-tracked run(s) of this command' % len(hist)
    if script:
        hist = [h for k, v in peaks.items() if key_script(k) == script for h in v if h.get('tracker') == 'job']
        if hist:
            return max(h['peak'] for h in hist), 'max of %d earlier job-tracked run(s) of %s' % (len(hist), script)
    if fallback is None:
        return 0.0, 'none: no earlier run, no typed figure (gate reserve alone)'
    return float(fallback), 'booking (no earlier job-tracked run of this command)'


def predict_seconds(q, key, script, cores):
    """T1: the local-CI limit from this queue's finished and cut runs of the command, then of its script.
    Finished: wall raised by mean cores over `cores` when above one, times the protocol's 1.5 overrun margin.
    A cut run longer than that: twice the longest cut (each cut doubles the next try). No history: None."""
    cores = max(1, cores)
    for name, same in (('this command', lambda k: k == key), (script, lambda k: key_script(k) == script)):
        runs = [t for t in q['tickets'] if name and 'wall_seconds' in t and same(t.get('cmd_key') or '')]
        done = [t['wall_seconds'] * max(1.0, t.get('cpu_cores_mean', 0) / cores)
                for t in runs if t['status'] == 'done']
        cut = [t['wall_seconds'] for t in runs if (t.get('ci_execution') or {}).get('timed_out')]
        if not done and not cut:
            continue
        limit = 1.5 * max(done, default=0)
        if max(cut, default=0) > limit:
            return math.ceil(2 * max(cut)), 'twice the longest cut run of %s (%d cut)' % (name, len(cut))
        return math.ceil(limit), 'measured, %d finished run(s) of %s' % (len(done), name)
    return None, None


def record_peak(key, peak, who, tracker):
    """Caller holds the Mutex."""
    peaks = load_peaks()
    peaks[key] = (peaks.get(key) or [])[-(PEAK_HISTORY - 1):] + [dict(peak=round(peak, 2), who=who, when=now(),
                                                                       tracker=tracker)]
    _write_json_atomic(PEAKS, peaks)


def tree_rss_gib(proc):
    try:
        return sum(p.memory_info().rss for p in [proc] + proc.children(recursive=True) if p.is_running()) / GIB
    except psutil.Error:
        return 0.0


# Windows job object tracking (16 Oct ~15:45, after Exact kernels found the blind spot). The runq process puts
# itself in a named job before starting the command, so every descendant inherits membership even when a shell
# detaches it from the parent chain. Peaks sum the job's processes (and the parent chain, as before) minus runq.
_K32 = ctypes.WinDLL('kernel32', use_last_error=True) if os.name == 'nt' else None
if _K32 is not None:
    from ctypes import wintypes
    _K32.CreateJobObjectW.restype = wintypes.HANDLE
    _K32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _K32.OpenJobObjectW.restype = wintypes.HANDLE
    _K32.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _K32.GetCurrentProcess.restype = wintypes.HANDLE
    _K32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _K32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                               ctypes.c_void_p]
    _K32.CloseHandle.argtypes = [wintypes.HANDLE]
    _K32.OpenProcess.restype = wintypes.HANDLE
    _K32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _K32.GetProcessTimes.restype = wintypes.BOOL
    _K32.GetProcessTimes.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(ctypes.c_uint64)] * 4)]

    class _JobPids(ctypes.Structure):
        _fields_ = [('assigned', wintypes.DWORD), ('listed', wintypes.DWORD), ('ids', ctypes.c_size_t * 4096)]

    class _JobLimits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION (basic limits, IO counters, four sizes)
        _fields_ = [('per_process_user_time', ctypes.c_int64), ('per_job_user_time', ctypes.c_int64),
                    ('limit_flags', wintypes.DWORD), ('minimum_working_set', ctypes.c_size_t),
                    ('maximum_working_set', ctypes.c_size_t), ('active_process_limit', wintypes.DWORD),
                    ('affinity', ctypes.c_size_t), ('priority_class', wintypes.DWORD),
                    ('scheduling_class', wintypes.DWORD), ('io_counters', ctypes.c_uint64 * 6),
                    ('process_memory_limit', ctypes.c_size_t), ('job_memory_limit', ctypes.c_size_t),
                    ('peak_process_memory_used', ctypes.c_size_t), ('peak_job_memory_used', ctypes.c_size_t)]
    _K32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]

    class _JobAccounting(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION, times in 100 ns
        _fields_ = [('user', ctypes.c_int64), ('kernel', ctypes.c_int64), ('period_user', ctypes.c_int64),
                    ('period_kernel', ctypes.c_int64), ('page_faults', wintypes.DWORD),
                    ('processes', wintypes.DWORD), ('active', wintypes.DWORD), ('terminated', wintypes.DWORD)]
    _K32.SetInformationJobObject.restype = wintypes.BOOL


def pid_exists(pid):
    """Treat a Windows access-denied probe as possibly alive, never as a stale owner.

    Restricted callers can receive False from psutil for an elevated live process.
    Confirm a negative using limited-query access; only INVALID_PARAMETER proves
    an absent Windows PID. Unexpected probe failures stop admission explicitly.
    """
    if psutil.pid_exists(pid):
        return True
    if _K32 is None or pid <= 0 or pid > 0xffffffff:
        return False
    handle = _K32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if handle:
        _K32.CloseHandle(handle)
        return True
    error = ctypes.get_last_error()
    if error == 5:  # ERROR_ACCESS_DENIED: existence cannot safely be ruled out
        return True
    if error == 87:  # ERROR_INVALID_PARAMETER: no such PID
        return False
    raise ctypes.WinError(error)


def make_job(name, kill_on_close=False):
    """Create the named job and put this process in it; None (parent-chain tracking only) if that fails.

    kill_on_close (small commands only, decision 962): Windows ends every process in the job when its last handle
    closes, which the owner's exit or death is. If the limit cannot be set, None."""
    if _K32 is None:
        return None
    h = _K32.CreateJobObjectW(None, name)
    if not h:
        return None
    if kill_on_close:
        limits = _JobLimits(limit_flags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not _K32.SetInformationJobObject(h, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            _K32.CloseHandle(h)
            return None
    if not _K32.AssignProcessToJobObject(h, _K32.GetCurrentProcess()):
        _K32.CloseHandle(h)
        return None
    return h


def job_pids(h):
    if not h:
        return set()
    buf = _JobPids()
    if not _K32.QueryInformationJobObject(h, 3, ctypes.byref(buf), ctypes.sizeof(buf), None):
        return set()
    return {int(buf.ids[i]) for i in range(buf.listed)}


def tracked_rss_gib(job, root, exclude=()):
    """RSS of the job's processes plus root's parent-chain tree, without the runq process(es) in `exclude`."""
    pids = set(job_pids(job))
    try:
        if root is not None:
            pids |= {root.pid} | {c.pid for c in root.children(recursive=True)}
    except psutil.Error:
        pass
    total = 0
    for pid in pids - set(exclude):
        try:
            total += psutil.Process(pid).memory_info().rss
        except psutil.Error:
            pass
    return total / GIB


def cpu_seconds(job, root):
    """(seconds, basis): user and kernel CPU of the run. With a job, every process ever in it, exited ones
    included, less this runq process; else the live tree under root."""
    if job:
        acc = _JobAccounting()
        if _K32.QueryInformationJobObject(job, 1, ctypes.byref(acc), ctypes.sizeof(acc), None):
            own = psutil.Process().cpu_times()
            return (acc.user + acc.kernel) / 1e7 - own.user - own.system, 'job accounting'
    total = 0.0
    try:
        procs = [root, *root.children(recursive=True)]
    except psutil.Error:
        procs = []
    for proc in procs:
        try:
            times = proc.cpu_times()
            total += times.user + times.system
        except psutil.Error:
            pass
    return total, 'live tree, exited children missed'


def free_cores():
    return PHYSICAL * (1 - psutil.cpu_percent(interval=2) / 100)


def now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')


class Mutex:
    """Exclusive OS file lock on ``MUTEX``; unlocked and closed on exit, never deleted."""

    def __init__(self, *, wait=True):
        self.wait = wait
        self._file = None

    def __enter__(self):
        import errno
        if os.path.isdir(MUTEX):
            raise SystemExit(f'Legacy queue mutex directory at {MUTEX}. Check for an active legacy writer before removal.')
        self._file = open(MUTEX, 'a+b', buffering=0)
        busy = (errno.EACCES, errno.EDEADLOCK, errno.EAGAIN, errno.EWOULDBLOCK)
        try:
            for _ in range(600 if self.wait else 1):
                try:
                    if os.name == 'nt':
                        import msvcrt
                        self._file.seek(0)
                        msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(self._file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return self
                except OSError as exc:
                    if exc.errno not in busy:
                        raise
                    if not self.wait:
                        raise SystemExit('queue mutex busy (strict admission; no wait)') from None
                    time.sleep(0.2)
            raise SystemExit('queue mutex busy for 2 min')
        except BaseException:
            self._close()
            raise

    def _close(self):
        if self._file is not None:
            self._file.close()
            self._file = None

    def __exit__(self, *exc):
        if self._file is not None:
            try:
                if os.name == 'nt':
                    import msvcrt
                    self._file.seek(0)
                    msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
            finally:
                self._close()


def load():
    if not QUEUE.exists():
        return {'next_id': 1, 'tickets': []}
    return json.loads(QUEUE.read_text(encoding='utf8'))


def _write_json_atomic(path, payload, *, indent=1):
    """Replace path with flushed JSON from a temporary file of this call's own. On Windows a PermissionError from
    os.replace is retried up to four times at 10 ms intervals; other replacement failures propagate immediately."""
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp')
    stream = tmp.open('x', encoding='utf8')    # a name collision raises here: that file is not ours to remove
    try:
        with stream:
            stream.write(json.dumps(payload, indent=indent))
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if os.name != 'nt' or attempt == 4:
                    raise
                time.sleep(0.01)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def save(q):
    _write_json_atomic(QUEUE, q)


def find(q, tid):
    for t in q['tickets']:
        if t['id'] == tid:
            return t
    raise SystemExit('no ticket %s' % tid)


def pending(reserved, exclude=None):
    return [row for row in reserved if row['status'] == 'queued' and row is not exclude]


def reap(q):
    """Mark tickets whose runner died as 'died' so they can't block the queue."""
    changed = False
    for t in q['tickets']:
        if (t['status'] == 'running' and t.get('runner_pid') and not pid_exists(t['runner_pid'])
                and not t.get('ci_admission')):
            t['status'] = 'died'
            t['ended'] = now()
            changed = True
    return changed


def pid_alive(pid, birth=None):
    """Treat a live PID as the same process unless its birth proves reuse."""
    return pid_exists(pid) and (birth is None or small_birth(pid) in (None, birth))


def lock_holder():
    try:
        held = json.loads(LOCK.read_text(encoding='utf8'))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {'unreadable': True}
    if held.get('ci_admission'):
        return held
    return held if pid_alive(int(held.get('pid', -1)), held.get('birth')) else None


def try_lock(t, ci=None, ci_job=None):
    body = json.dumps(dict(owner=t['owner'], pid=t['waiting_pid'], msys_pid=t['waiting_pid'],
                           expected_peak_gib=float(t['gib']), started=now(), birth=t['waiting_birth'],
                           what='queue %s: %s (TOTAL)' % (t['id'], t['what']),
                           **({'ci_admission': ci, 'ci_exclusive': bool(t.get('exclusive')),
                               'ci_job': ci_job, 'ci_ticket': t['id']} if ci else {})))
    for _ in range(2):
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if lock_holder() is not None:
                return False
            try:
                LOCK.unlink()  # stale: holder's PID is dead
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(fd, 'w', encoding='utf8') as f:
            f.write(body)
        return True
    return False


def unlock():
    try:
        held = json.loads(LOCK.read_text(encoding='utf8'))
    except (OSError, ValueError):
        return
    if int(held.get('pid', -1)) == os.getpid():
        LOCK.unlink()


# Plan09: one bounded active-small set in the existing queue file, under Mutex.
SMALL_ACTIVE_KEY = 'small_commands'
SMALL_ACTIVE_LIMIT = 256
SMALL_JOB_GONE = 'recorded small job no longer exists (Windows error 2)'
SMALL_REAPED = HERE / 'small-reaped.jsonl'
SMALL_KILL_MARK = ':k'  # the third part of a row id: its job was made kill-on-close (decision 962)


def small_birth(pid):
    try:
        return psutil.Process(pid).create_time()
    except psutil.Error:
        return None


def small_rows(q):
    rows = q.get(SMALL_ACTIVE_KEY, [])
    if type(rows) is not list or len(rows) > SMALL_ACTIVE_LIMIT:
        raise SystemExit('active small command registry is invalid or exceeds its bound')
    ids = set()
    for row in rows:
        if (type(row) is not dict or set(row) - {'ci_admission', 'gib'} != {'id', 'owner_pid', 'owner_birth', 'child_pid',
                                                'child_birth', 'job_name'} or
                type(row['id']) is not str or not row['id'] or len(row['id']) > 120 or row['id'] in ids):
            raise SystemExit('active small command row is invalid or duplicated')
        if 'ci_admission' in row and (type(row['ci_admission']) is not dict
                                      or type(row['ci_admission'].get('directory')) is not str):
            raise SystemExit('active small command CI admission is invalid')
        ids.add(row['id'])
        for field in ('owner_pid', 'child_pid'):
            if field == 'child_pid' and row[field] is None:
                continue
            if type(row[field]) is not int or not 0 < row[field] <= 0xffffffff:
                raise SystemExit('active small command PID is invalid')
        for field in ('owner_birth', 'child_birth'):
            if row[field] is not None and (type(row[field]) not in (int, float) or not 0 < row[field] < 1e12):
                raise SystemExit('active small command birth time is invalid')
        if row['job_name'] not in (None, 'Local\\runq-small-%d' % row['owner_pid']):
            raise SystemExit('active small command job identity is invalid')
    return rows


def small_job_members(row):
    """Query the existing named job strictly: unavailable is unknown, never empty. A name that no longer exists
    (Windows error 2) returns SMALL_JOB_GONE, which clears only a kill-on-close row whose owner is dead (decision 962)."""
    if _K32 is None or not row['job_name']:
        return None, 'no job identity available'
    handle = _K32.OpenJobObjectW(0x0004, False, row['job_name'])
    if not handle:
        error = ctypes.get_last_error()
        if error == 2:
            return None, SMALL_JOB_GONE
        return None, 'cannot open recorded small job (Windows error %d)' % error
    try:
        buf = _JobPids()
        if not _K32.QueryInformationJobObject(handle, 3, ctypes.byref(buf), ctypes.sizeof(buf), None):
            return None, 'cannot query recorded small job (Windows error %d)' % ctypes.get_last_error()
        if buf.assigned > buf.listed or buf.listed > len(buf.ids):
            return None, 'recorded small job membership exceeds query capacity'
        members = {int(buf.ids[index]) for index in range(buf.listed)}
        if row['owner_pid'] in members:
            born = small_birth(row['owner_pid'])
            if born is None or row['owner_birth'] is None or born != row['owner_birth']:
                return None, 'recorded small owner birth is unavailable or differs'
            members.remove(row['owner_pid'])
        return {pid for pid in members if pid_exists(pid)}, None
    finally:
        _K32.CloseHandle(handle)


def small_process_names():
    """One bounded native snapshot for psutil's unnamed protected processes."""
    if _K32 is None:
        return {}, 'native process names unavailable'
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD),
                    ('th32ProcessID', wintypes.DWORD), ('th32DefaultHeapID', ctypes.c_size_t),
                    ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                    ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', wintypes.LONG),
                    ('dwFlags', wintypes.DWORD), ('szExeFile', wintypes.WCHAR * 260)]

    _K32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _K32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    for api in (_K32.Process32FirstW, _K32.Process32NextW):
        api.restype = wintypes.BOOL
        api.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    handle = _K32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if handle in (None, ctypes.c_void_p(-1).value):
        return {}, 'native process snapshot failed (Windows error %d)' % ctypes.get_last_error()
    names = {}
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(entry)
        more = _K32.Process32FirstW(handle, ctypes.byref(entry))
        for _ in range(65536):
            if not more:
                error = ctypes.get_last_error()
                return names, None if error == 18 else 'native process enumeration failed (Windows error %d)' % error
            names[int(entry.th32ProcessID)] = entry.szExeFile
            more = _K32.Process32NextW(handle, ctypes.byref(entry))
        return names, 'native process enumeration exceeded its bound'
    finally:
        _K32.CloseHandle(handle)


def scan_small_commands():
    """Legacy discovery plus conservative visibility for Python queue wrappers."""
    def queue_command(command):
        names = ('runq.py', Path(__file__).name.casefold())
        return 'small' in command and any(Path(item).name.casefold() in names for item in command)

    owners, unknown = set(), []
    native_names, native_problem = None, None

    def identify(pid, name):
        nonlocal native_names, native_problem
        if name:
            return name.casefold()
        if native_names is None:
            native_names, native_problem = small_process_names()
        return (native_names.get(pid) or '').casefold()

    for proc in psutil.process_iter(['name', 'cmdline']):
        name, identified_queue = '', False
        try:
            info = proc.info
            command = info.get('cmdline')
            name = identify(proc.pid, info.get('name') or '')
            if not command:
                if name.startswith('python'):
                    unknown.append('PID %d has unavailable Python command line' % proc.pid)
                elif not name:
                    unknown.append('PID %d cannot be identified: %s' % (proc.pid, native_problem or 'empty native name'))
                continue
            if not queue_command(command):
                continue
            identified_queue = True
            for child in proc.children():
                try:
                    if not queue_command(child.cmdline() or []):
                        owners.add(proc.pid)
                        break
                except psutil.NoSuchProcess:
                    continue
                except psutil.Error:
                    unknown.append('small owner %d has an unreadable child' % proc.pid)
                    break
        except psutil.NoSuchProcess:
            continue
        except psutil.Error:
            name = identify(proc.pid, name)
            if identified_queue or not name or name.startswith('python'):
                unknown.append('PID %d has unresolved process visibility' % proc.pid)
    return owners, unknown


def small_owner_gone(row):
    """Decision 962: the owner is dead, or its pid now has another birth; an unreadable birth counts as alive."""
    owner = row['owner_pid']
    if not pid_exists(owner):
        return 'owner %d dead' % owner
    born = small_birth(owner)
    if born is None or row['owner_birth'] is None or born == row['owner_birth']:
        return None
    return 'owner pid %d reused' % owner


def small_reap(row, *, job_problem=None):
    """Caller holds Mutex. A kill-on-close row whose job is gone and whose owner is dead: append its line, then it
    may be left out. Returns (cleared, problem); a failed append keeps the row with an unknown line."""
    if not row['id'].endswith(SMALL_KILL_MARK):
        return False, None
    if job_problem is None:
        job_problem = small_job_members(row)[1]
    if job_problem != SMALL_JOB_GONE:
        return False, None
    fact = small_owner_gone(row)
    if fact is None:
        return False, None
    text = json.dumps({'time': now(), 'row': row, 'job': SMALL_JOB_GONE, 'owner': fact}, sort_keys=True)
    try:
        with SMALL_REAPED.open('a', encoding='utf8') as log:
            log.write(text + '\n')
    except OSError as error:
        return False, 'small admission %s: reap line not written (%s)' % (row['id'], error)
    print('small: reaped row ' + text, flush=True)
    return True, None


def small_registry_state(q, *, visibility=False):
    """Under Mutex, reap once and charge surviving kill-on-close bookings in full."""
    rows = small_rows(q)
    retained, owners, unknown = [], set(), []
    booked_gib = 0.0
    for row in rows:
        child = row['child_pid']
        if row.get('ci_admission'):
            if visibility and small_owner_gone(row):
                unknown.append('local CI admission %s requires finality reconciliation' % row['id'])
        elif child is None:
            cleared, problem = small_reap(row)
            if cleared:
                continue
            if visibility:
                unknown.append(problem or 'small admission %s has no committed child identity' % row['id'])
        elif pid_exists(child):
            if visibility:
                born = small_birth(child)
                if born is None or row['child_birth'] is None or born != row['child_birth']:
                    unknown.append('small child %d birth is unavailable or differs' % child)
        else:
            members, problem = small_job_members(row)
            if problem == SMALL_JOB_GONE:
                cleared, audit_error = small_reap(row, job_problem=problem)
                if cleared:
                    continue
                problem = audit_error or problem
            elif members is not None and not members:
                continue  # Dead child and a proved empty job.
            if visibility and members is None:
                unknown.append('small admission %s: %s' % (row['id'], problem))
        retained.append(row)
        if visibility:
            owners.add(row['owner_pid'])
        if row['id'].endswith(SMALL_KILL_MARK):
            booked_gib += row.get('gib', 0.0)
    changed = len(retained) != len(rows)
    if changed:
        q[SMALL_ACTIVE_KEY] = retained
    return retained, owners, unknown, booked_gib, changed


def small_admission_state(q):
    """Exclusive admission also needs process visibility beyond the registry."""
    owners, unknown = scan_small_commands()
    _, recorded, problems, _, _ = small_registry_state(q, visibility=True)
    owners.update(recorded)
    unknown.extend(problems)
    return len(owners), unknown


def small_exclusive_head(q):
    """Only an unheld, live ready head reserves exclusive admission."""
    if q.get('hold'):
        return False
    ready = live_waiters(q)
    return bool(ready and ready[0].get('exclusive'))


def finish_small_admission(row, code, receipt=None):
    """Own completion can retire its row; live job descendants retain the fence."""
    if code is None:
        return
    with Mutex():
        q = load()
        rows = small_rows(q)
        current = next((item for item in rows if item['id'] == row['id']), None)
        if current is None:
            return
        if current.get('ci_admission') and receipt is None:
            print('small: local CI admission remains unresolved', flush=True)
            return
        members, problem = small_job_members(current)
        if members is None or members:
            print('small: retaining admission %s: %s' % (
                row['id'], problem if members is None else '%d job descendant(s) still active' % len(members)), flush=True)
            return  # Descendants or unresolved visibility still block exclusive admission.
        q[SMALL_ACTIVE_KEY] = [item for item in rows if item['id'] != row['id']]
        save(q)



BOOKING_FIELDS = ('cores', 'gib', 'min', 'pos')


def booking_values(row):
    return {key: row.get(key, 1 if key == 'cores' else None) for key in BOOKING_FIELDS}


def isolation(row):
    return {key: bool(row.get(key)) for key in ('quiet', 'exclusive')}


def wait_binding(row):
    return {'booking': booking_values(row), 'mode': 'strict',
            'sha256': row.get('launch', {}).get('sha256')}


def live_waiters(q, own=None):
    rows = []
    for row in q['tickets']:
        launch = row.get('launch')
        if row['status'] != 'queued' and not pending_continuation(row):
            continue
        if launch and (row.get('ticket_hold') or row.get('waiting_digest') != launch['sha256']
                       or launch.get('position_changed') or launch.get('go_consumed')
                       or not launch.get('go_at') or not launch.get('ready_at')
                       or not launch.get('authority') or go_expired(launch) or q.get('pause')):
            continue
        if row is own or (row.get('waiting_pid') and pid_alive(row['waiting_pid'], row.get('waiting_birth'))):
            rows.append(row)
    return sorted(rows, key=lambda row: row['pos'])


def absolute_path(value):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise SystemExit('launch record requires absolute paths')
    return Path(os.path.abspath(value))


def read_launch(path, sha):
    path = absolute_path(path)
    if not isinstance(sha, str) or len(sha) != 64 or any(char not in '0123456789abcdef' for char in sha):
        raise SystemExit('expected a lower-case SHA-256')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise SystemExit('launch descriptor digest mismatch')
    return json.loads(raw)


def validate_launch(record):
    booking = record['booking']
    if (any(type(booking[key]) is not int or booking[key] < 1 for key in ('cores', 'min', 'pos'))
            or type(booking['gib']) not in (int, float) or not math.isfinite(booking['gib'])
            or booking['gib'] <= 0 or booking['mode'] not in ('adaptive', 'fixed')
            or booking['mode'] == 'adaptive' and booking['cores'] != 1):
        raise SystemExit('invalid launch booking')
    if not isinstance(record['owner'], str) or not record['owner'].strip():
        raise SystemExit('launch record requires an owner label')
    for key in ('scope', 'predicted_runtime', 'runtime_basis'):
        if not isinstance(record[key], str) or not record[key].strip():
            raise SystemExit('launch record requires ' + key)
    if not isinstance(record['payload'], list) or not record['payload'] or any(
            not isinstance(arg, str) for arg in record['payload']):
        raise SystemExit('launch record requires an argument list')
    for key in ('cwd', 'queue_python', 'queue_runner'):
        absolute_path(record[key])
    if absolute_path(record['queue_runner']) != SCRIPT:
        raise SystemExit('launch record selects a different queue runner')
    provider = record['environment']['RUNQ_MACHINE_RESOURCES']
    absolute_path(provider)
    if any(not isinstance(k, str) or not isinstance(v, str) for k, v in record['environment'].items()):
        raise SystemExit('launch environment must be a string map')
    callback = record['callback']
    for key in ('directory', 'launcher', 'launcher_python', 'codex'):
        absolute_path(callback[key])
    if not isinstance(callback['owner'], str) or callback['failure_notifications'] not in ('all', 'coordinator'):
        raise SystemExit('invalid callback selection')
    if callback['failure_notifications'] == 'coordinator' and not callback.get('coordinator'):
        raise SystemExit('coordinator-only failure delivery needs a coordinator')
    if not isinstance(record['fresh_targets'], list):
        raise SystemExit('launch record requires fresh targets')
    fresh = [absolute_path(target) for target in record['fresh_targets']]
    if len(fresh) != len(set(fresh)) or absolute_path(callback['directory']) not in fresh:
        raise SystemExit('fresh targets must be distinct and include the callback')
    for target in record.get('reopen_targets', []):
        path_to_reopen = absolute_path(target)
        if any(target == path_to_reopen or target in path_to_reopen.parents for target in fresh):
            raise SystemExit('a fresh target covers a retained path')


def fresh_problem(record, *, claimed):
    directory = absolute_path(record['callback']['directory'])
    for target in record['fresh_targets']:
        target = absolute_path(target)
        if (not claimed or target != directory) and os.path.lexists(target):
            return 'occupied fresh target: ' + str(target)
    return None


def go_expired(launch):
    expires = launch.get('go_expires')
    return bool(expires and datetime.fromisoformat(expires) <= datetime.now(timezone.utc))


def pending_continuation(row):
    launch = row.get('launch', {})
    return row['status'] == 'paused' and bool(launch.get('resume_from')) and not launch.get('go_consumed')


def bound_problem(q, row, bound, *, claimed):
    sha, record = bound
    launch = row.get('launch', {})
    if launch.get('sha256') != sha or ('ticket' in record and record['ticket'] != row['id']):
        return 'launch binding changed'
    if (launch.get('position_changed') or booking_values(row) != booking_values(record['booking'])
            or isolation(row) != isolation(record['booking'])):
        return 'booking changed; bind an explicit successor'
    if row.get('ticket_hold') or q.get('hold') or q.get('pause') or row['status'] not in ('queued', 'paused'):
        return 'queue or ticket is held, paused, or unavailable'
    if launch.get('go_consumed'):
        return 'GO has already been consumed'
    if row['status'] == 'paused' and (not record.get('predecessor') or row.get('exit') != PAUSED_EXIT):
        return 'paused ticket requires a bound successor'
    if not launch.get('ready_at') or not launch.get('authority') or not launch.get('go_at'):
        return 'review, launch authority or GO is outstanding'
    if go_expired(launch):
        return 'GO expired'
    if not claimed:
        return fresh_problem(record, claimed=False)
    return None


def internal_argv(row, record):
    return [record['queue_python'], '-B', '-I', record['queue_runner'],
            '_bound', row['id'], row['launch']['sha256']]


def verify_tracked_ancestry(row, record):
    callback = record['callback']
    directory = absolute_path(callback['directory'])
    request = json.loads((directory / 'request.json').read_bytes())
    supervisor = json.loads((directory / 'supervisor.json').read_bytes())
    expected = {
        'argv': internal_argv(row, record), 'owner': callback['owner'],
        'coordinator': callback.get('coordinator'), 'failure_notifications': callback['failure_notifications'],
    }
    if (any(request.get(key) != value for key, value in expected.items())
            or absolute_path(request['cwd']) != absolute_path(record['cwd'])
            or absolute_path(request['codex']) != absolute_path(callback['codex'])
            or absolute_path(request['launcher']) != absolute_path(callback['launcher'])):
        raise SystemExit('tracked request does not match the launch binding')
    # Windows launcher shims can appear between the queue runner, bootstrap and supervisor.
    # Compare the creation identity written before release, without depending on child.json.
    seen_bootstrap = False
    for ancestor in psutil.Process().parents():
        command = ancestor.cmdline()
        if len(command) >= 3 and command[-2] == '_bootstrap':
            seen_bootstrap = (absolute_path(command[-1]) == directory / 'process'
                              and absolute_path(command[-3]) == absolute_path(callback['launcher']))
        if (seen_bootstrap and ancestor.pid == supervisor.get('pid') and len(command) >= 3
                and command[-2] == '_supervise' and absolute_path(command[-1]) == directory
                and absolute_path(command[-3]) == absolute_path(callback['launcher'])):
            # psutil exposes Unix seconds as a float; compare FILETIME instead.
            handle = _K32.OpenProcess(0x1000, False, ancestor.pid) if _K32 is not None else None
            if handle:
                try:
                    times = [ctypes.c_uint64() for _ in range(4)]
                    if (_K32.GetProcessTimes(handle, *(ctypes.byref(value) for value in times))
                            and times[0].value == supervisor.get('creation_time')):
                        return
                finally:
                    _K32.CloseHandle(handle)
            break
    raise SystemExit('internal bound command requires the selected tracked supervisor and bootstrap')


def selected_environment(record):
    env = dict(os.environ)
    env.update(record['environment'])
    for key in list(env):
        if key.upper() in {'RUNQ_DIR', 'RUNQ_LOCK', 'RUNQ_SMALL_CORES', 'RUNQ_TICKET_CORES', 'RUNQ_TICKET_GIB',
                           'RUNQ_PRED_PEAK_GIB', 'RUNQ_MEM_NEED_GIB'}:
            del env[key]
    env.update(RUNQ_DIR=str(HERE), RUNQ_LOCK=str(LOCK))
    return env


def worker_ticket(tid):
    q = load()
    row = find(q, tid)
    launch = row.get('launch')
    if not launch:
        raise SystemExit('ticket has no reviewed launch binding')
    sha = launch['sha256']
    record = read_launch(launch['record'], sha)
    if problem := bound_problem(q, row, (sha, record), claimed=False):
        raise SystemExit(problem)
    # The worker refuses a broken provider before a callback is claimed. Only the actual
    # queue interpreter loads those modules, and it verifies the selection again.
    provider = absolute_path(record['environment']['RUNQ_MACHINE_RESOURCES'])
    current = provider / 'atlas_shared' / 'machine'
    has_current = all((current / f'{name}.py').is_file() for name in ('resources_monitor', 'resources_gate'))
    has_direct = (provider.name == 'machine' and provider.parent.name == 'atlas_shared'
                  and all((provider / f'{name}.py').is_file() for name in ('resources_monitor', 'resources_gate')))
    has_legacy = all((provider / f'{name}.py').is_file() for name in ('machine_resources_monitor', 'resources_gate'))
    if not (has_current or has_direct or has_legacy):
        raise SystemExit(f'selected provider is missing monitor/gate modules under {provider}')
    callback = record['callback']
    argv = [callback['launcher_python'], '-B', '-I', callback['launcher'], 'start',
            '--run-dir', callback['directory'], '--owner', callback['owner'],
            '--failure-notifications', callback['failure_notifications'], '--cwd', record['cwd'],
            '--codex', callback['codex']]
    if callback.get('coordinator'):
        argv.extend(['--coordinator', callback['coordinator']])
    return subprocess.run([*argv, '--', *internal_argv(row, record)],
                          env=selected_environment(record), check=False).returncode


def worker_small(args, argv):
    provider = args.provider
    if provider is None:
        provider = json.loads((HERE / 'worker-settings.json').read_bytes())['small_provider']
    provider = str(absolute_path(provider))
    os.environ['RUNQ_MACHINE_RESOURCES'] = provider
    for key in ('RUNQ_DIR', 'RUNQ_LOCK', 'RUNQ_TICKET_CORES', 'RUNQ_TICKET_GIB'):
        os.environ.pop(key, None)
    init_resources(provider)
    return cmd_small(args.cores, argv, args.gib)


def worker_bound(tid, sha):
    row = find(load(), tid)
    launch = row.get('launch')
    if not launch or launch.get('sha256') != sha:
        raise SystemExit('launch binding changed')
    record = read_launch(launch['record'], sha)
    verify_tracked_ancestry(row, record)
    init_resources(record['environment']['RUNQ_MACHINE_RESOURCES'])
    return cmd_run(tid, record['payload'], strict_admission=True,
                   strict_cpu_wait=bool(row.get('cpu_wait')), bound=(sha, record))


def cmd_run(tid, command, *, strict_admission=False, strict_cpu_wait=False, bound=None, ci_attempt=None):
    if strict_cpu_wait and not strict_admission:
        raise SystemExit('--strict-cpu-wait requires --strict-admission and an authorised booking')
    if not command:
        raise SystemExit('give the command after --')
    start = time.time()
    said = None
    key = cmd_key(command)  # before the run, while new output folders don't exist yet
    my_pid = os.getpid()
    my_birth = small_birth(my_pid)
    job_nm = 'Local\\runq-run-%s-%d' % (tid, my_pid)
    job = make_job(job_nm)
    tracker = 'job' if job else 'children'
    cpu_wait_deadline = time.monotonic() + 90 if strict_cpu_wait else None
    cpu_observations = 0
    ci = None
    while True:
        with Mutex(wait=not strict_admission):
            q = load()
            reap(q)
            t = find(q, tid)
            if bound is None and t.get('launch'):
                raise SystemExit('enrolled ticket requires the worker command')
            binding_problem = bound_problem(q, t, bound, claimed=True) if bound is not None else None
            if binding_problem:
                if t.get('waiting_pid') == my_pid:
                    t.pop('waiting_pid')
                    t.pop('waiting_birth', None)
                    t.pop('waiting_digest', None)
                    save(q)
                raise SystemExit('strict admission refused (no command started): ' + binding_problem)
            adaptive = t.get('mode') == 'adaptive'
            if adaptive:  # a figure written at an earlier launch attempt (gib_basis) is not a typed one
                pred, basis = partial_peak(predict_peak(key, None if 'gib_basis' in t else t.get('gib'),
                                                        key_script(key)), q, key, key_script(key))
            else:
                pred, basis = partial_peak(predict_peak(key, t['gib']), q, key)
            need = mem_need(pred)
            saved_ticket = dict(t)
            if bound is None and t['status'] == 'paused':  # legacy exit-75 continuation
                others = reservations(q, exclude=tid)
                if any(row.get('launch') for row in others) and any(row['pos'] == t['pos'] for row in others):
                    insertion_position(others, t['pos'])
                t['status'] = 'queued'
                t.pop('ended', None); t.pop('exit', None)
            if t['status'] != 'queued' and bound is None:
                if strict_admission and t.get('waiting_pid') == my_pid:
                    t.pop('waiting_pid')
                    t.pop('waiting_birth', None)
                save(q)
                raise SystemExit('ticket %s is %s, not queued' % (tid, t['status']))
            if (strict_admission and t.get('waiting_pid') not in (None, my_pid)
                    and pid_alive(t['waiting_pid'], t.get('waiting_birth'))):
                raise SystemExit('strict admission refused: ticket already has a live waiting runner')
            t['waiting_pid'] = my_pid
            t['waiting_birth'] = my_birth
            if bound is not None:
                t['waiting_digest'] = bound[0]
            busy = [x['id'] for x in q['tickets'] if x['status'] == 'running']
            # Order applies among tickets whose runner is actually waiting, so a ticket that
            # hasn't been launched yet can't block the ones behind it.
            ready = live_waiters(q, t)
            head = ready[0]['id'] if ready else None
            free = monitor.free_memory() / GIB
            small_before = len(q[SMALL_ACTIVE_KEY]) if type(q.get(SMALL_ACTIVE_KEY)) is list else None
            why = None
            cpu_gate_sample = None
            retry_cpu = False
            if strict_cpu_wait and t.get('cpu_wait') != wait_binding(t):
                why = '%s booking changed or CPU wait withdrawn' % tid
            elif strict_cpu_wait and time.monotonic() >= cpu_wait_deadline:
                why = 'strict CPU wait expired'
            elif strict_cpu_wait and q.get('pause'):
                why = 'queue paused: %s' % q['pause']
            elif q.get('hold'):
                why = 'queue on hold: %s' % q['hold']
            elif busy:
                why = 'waiting for %s' % ','.join(busy)
            elif bound is not None and go_expired(t['launch']):
                why = 'GO expired'
            elif head != tid:
                why = 'waiting: %s is ahead' % head
            elif t.get('exclusive') and (small_state := small_admission_state(q))[1]:
                why = 'waiting for unresolved small visibility: ' + '; '.join(small_state[1][:3])
            elif t.get('exclusive') and small_state[0]:
                why = 'waiting for %d active small command(s) to drain' % small_state[0]
            elif (spare := free - (0.0 if t.get('exclusive') else small_registry_state(q)[3])) < need:
                why = 'waiting for memory: %.2f GiB spare, need %.2f (predicted peak %.2f GiB from %s)' % (
                    spare, need, pred, basis)
            if small_before is not None and len(q[SMALL_ACTIVE_KEY]) != small_before:
                # Persist reaps before lock or CPU probes can fail, without committing tentative edits.
                pending_ticket = dict(t)
                t.clear()
                t.update(saved_ticket)
                save(q)
                t.clear()
                t.update(pending_ticket)
            if why is None and (holder := lock_holder()):
                why = 'waiting for the lock: %s' % holder.get('what', '?')
            elif why is None and strict_admission:
                # The qualifying unrounded observation both admits and records the start.
                cpu_gate_sample = free_cores()
                cpu_observations += 1
                if strict_cpu_wait and time.monotonic() >= cpu_wait_deadline:
                    why = 'strict CPU wait expired'
                elif strict_cpu_wait and not 0 <= cpu_gate_sample <= PHYSICAL:
                    why = 'invalid strict CPU sample (observed %.9g)' % cpu_gate_sample
                elif not cpu_gate_sample >= t.get('cores', 1):
                    why = 'waiting for %d free cores (observed %.9g)' % (t.get('cores', 1), cpu_gate_sample)
                    retry_cpu = (strict_cpu_wait and cpu_observations < 3
                                 and time.monotonic() + 30 < cpu_wait_deadline)
            elif (why is None and not adaptive and t.get('cores', 1) > 1
                  and time.time() - t.setdefault('cpu_wait_from', time.time()) < CPU_WAIT_MAX_S
                  and (cpu_gate_sample := free_cores()) < t['cores']):
                why = 'waiting for %d free cores (quiet machine)' % t['cores']
            if bound is not None and (why is None or retry_cpu):
                late_problem = fresh_problem(bound[1], claimed=True)
                if late_problem or go_expired(t['launch']):
                    why = late_problem or 'GO expired'
                    retry_cpu = False
            fc = None
            if why is None:
                if bound is not None and (t.get('local_ci') or ci_attempt is not None):
                    raise SystemExit('enrolled ticket cannot combine with local CI')
                if adaptive and ('gib' not in t or 'gib_basis' in t):  # C-1: every gib reader sees the prediction
                    t.update(gib=round(pred, 2), gib_basis=basis)
                local_ci = bool(t.get('local_ci', False))
                booked = t.get('ci_seconds', t['min'] * 60) if local_ci else None
                budget_basis = 'agreed override' if 'ci_seconds' in t else 'ticket minutes'
                if local_ci and adaptive and 'ci_seconds' not in t:  # T2: never shorter than typed
                    fc = cpu_gate_sample if strict_admission else round(free_cores(), 1)
                    secs, secs_basis = predict_seconds(q, key, key_script(key),
                                                       max(1, min(PHYSICAL - 1, math.floor(fc))))
                    if secs is not None and secs > booked:
                        booked, budget_basis = secs, secs_basis
                    if booked > CI_MAX_SECONDS:
                        booked, budget_basis = CI_MAX_SECONDS, budget_basis + ', capped at CI_MAX_SECONDS'
                        print('%s %s limit capped at CI_MAX_SECONDS' % (time.strftime('%H:%M:%S'), tid), flush=True)
                ci = ci_binding(command, ci_attempt, booked, budget_basis, local_ci)
                if ci and not job:
                    raise SystemExit('local CI queue job tracking unavailable; no command started')
                if not try_lock(t, ci, job_nm):
                    why = 'waiting for the lock: %s' % (lock_holder() or {}).get('what', '?')
                elif bound is not None and go_expired(t['launch']):
                    unlock()
                    why = 'GO expired'
            if strict_admission and why is not None and not retry_cpu:
                if t.get('waiting_pid') == my_pid:
                    t.pop('waiting_pid')
                    t.pop('waiting_birth', None)
                    t.pop('waiting_digest', None)
                save(q)
                raise SystemExit('strict admission refused (no command started): ' + why)
            if why is None:
                if ci:
                    try:
                        ci_claim(ci)
                    except OSError as error:
                        unlock()
                        if t.get('waiting_pid') == my_pid:
                            t.pop('waiting_pid')
                            t.pop('waiting_birth', None)
                        save(q)
                        raise SystemExit(f'cannot claim the local CI attempt: {error}') from error
                if fc is None:
                    fc = cpu_gate_sample if strict_admission else round(free_cores(), 1)
                t.update(status='running', started=now(), runner_pid=my_pid, free_cores_at_start=fc,
                         free_gib_at_start=round(free, 1), mem_need_gib=need,
                         pred_peak_gib=round(pred, 2), pred_basis=basis, cmd_key=key,
                         job_name=job_nm if job else None, tracker=tracker)
                t.pop('waiting_pid', None)
                t.pop('waiting_birth', None)
                t.pop('waiting_digest', None)
                if ci:
                    t.update(ci_admission=ci, limit_seconds=booked, limit_basis=budget_basis)
                if bound is not None:
                    t['launch']['admitted_at'] = t['started']
                    t['launch']['go_consumed'] = True
                    t.pop('ended', None)
                    t.pop('exit', None)
                    t.pop('runner_outcome', None)
                if adaptive:  # never waits for cores: books what is free now, at most seven (book seven, not eight)
                    t.update(cores=max(1, min(PHYSICAL - 1, math.floor(fc))), cores_basis='free at launch')
                elif fc < t.get('cores', 1):
                    age = max(0, time.time() - t.get('cpu_wait_from', start))
                    sample = 'not sampled' if cpu_gate_sample is None else '%.3f' % cpu_gate_sample
                    t['cpu_note'] = ('started with %.1f free cores (wanted %d); CPU wait timer age %.1f s; '
                                     'admission sample %s, start sample %.1f') % (fc, t['cores'], age, sample, fc)
                    print('%s %s WARNING %s' % (time.strftime('%H:%M:%S'), tid, t['cpu_note']), flush=True)
                save(q)
                break
            save(q)
        if strict_cpu_wait:
            print('%s %s CPU observation %d/3: %s' %
                  (time.strftime('%H:%M:%S'), tid, cpu_observations, why), flush=True)
            time.sleep(30)
            continue
        if (why or '').split(':')[0] != (said or '').split(':')[0]:
            print('%s %s %s' % (time.strftime('%H:%M:%S'), tid, why), flush=True)
            said = why
        if time.time() - start > MAX_WAIT_S:
            raise SystemExit('gave up after 12 h waiting')
        time.sleep(POLL_S)
    print('%s %s started (%s GiB TOTAL declared)' % (time.strftime('%H:%M:%S'), tid, t['gib']), flush=True)
    env = dict(os.environ)
    if bound is not None:
        for name in ('RUNQ_DIR', 'RUNQ_LOCK'):
            env.pop(name, None)
    for k, v in (('PYTHONHASHSEED', '0'), ('PYTHONDONTWRITEBYTECODE', '1'), ('OMP_NUM_THREADS', '1'),
                 ('OPENBLAS_NUM_THREADS', '1'), ('MKL_NUM_THREADS', '1')):
        env.setdefault(k, v)
    # Harnesses size their own per-arm start gates from the ticket's booking (Michael, 16 Oct ~14:05).
    env['RUNQ_TICKET_GIB'] = str(t['gib'])
    if t.get('mode') or t.get('cores', 1) > 1:  # W-1 (d): a stated booking sizes the pools; unstated, measured
        env['RUNQ_TICKET_CORES'] = str(t.get('cores', 1))
    elif bound is not None:
        env.pop('RUNQ_TICKET_CORES', None)
    if t.get('mode'):
        env['RUNQ_WORKERS'] = str(max(1, t.get('cores', 1) - 1))
    if t.get('mode') == 'adaptive':
        env.pop('ATLAS_RESOURCES', None)  # a stray export cannot make an adaptive ticket manual
    elif t.get('mode') == 'manual':
        env['ATLAS_RESOURCES'] = t['resources']
    env['RUNQ_PRED_PEAK_GIB'] = str(round(pred, 2))
    env['RUNQ_MEM_NEED_GIB'] = str(need)
    peak = 0.0
    code = None
    small_max, last_scan = 0, 0.0
    cpu, cpu_peak, cpu_basis, me = 0.0, 0.0, None, None
    began = last_at = time.time()
    receipt = None
    try:
        proc = subprocess.Popen(ci_command(ci, command), env=env)
        me = psutil.Process(proc.pid)
        while code is None:
            if cpu_basis is not None:  # rate since the last pass of this loop, about 2 s
                seconds, cpu_basis = cpu_seconds(job, me)
                at = time.time()
                if at > last_at:
                    cpu_peak = max(cpu_peak, (seconds - cpu) / (at - last_at))
                cpu, last_at = max(cpu, seconds), at
            else:
                cpu, cpu_basis = cpu_seconds(job, me)
            peak = max(peak, tracked_rss_gib(job, me, exclude={my_pid}))
            if time.time() - last_scan > 30:
                last_scan = time.time()
                small_max = max(small_max, small_running())
            try:
                code = proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
    finally:
        if me is not None:  # job accounting keeps exited processes; the live tree has only the last sample
            seconds, cpu_basis = cpu_seconds(job, me)
            cpu = max(cpu, seconds)
        wall = time.time() - began
        cpu_fields = {'cpu_seconds': round(cpu, 1), 'wall_seconds': round(wall, 1),
                      'cpu_cores_mean': round(cpu / wall, 2) if wall > 0 else 0.0,
                      'cpu_cores_peak': round(cpu_peak, 2), 'cpu_basis': cpu_basis}
        receipt = ci_final(ci) if ci else None
        if ci is None:
            unlock()
        with Mutex():
            q = load()
            t = find(q, tid)
            status = None
            if ci and receipt is None:
                t['ci_disposition'] = 'unresolved'
                code = CI_INCOMPLETE_EXIT
            else:
                cancelled = t.get('status') == 'cancelled' or bool(
                    ci and receipt['outcome'] in ('cancelled', 'cancelled_before_launch'))
                if cancelled:
                    status = 'cancelled'
                elif ci and receipt['timed_out']:
                    status = 'incomplete'
                elif code == 0:
                    status = 'done'
                elif not ci and code == PAUSED_EXIT:
                    status = 'paused'
                else:
                    status = 'failed'
                if ci:
                    t.update(ci_disposition=receipt['outcome'], ci_execution=receipt)
                    t.pop('ci_admission', None)
                t.update(status=status, exit=code, ended=now(),
                         peak_rss_gib=round(peak, 2), small_jobs_max=small_max, **cpu_fields)
                if bound is not None and code is not None:
                    t['runner_outcome'] = 'payload_exit'
            save(q)
            if ci and receipt is not None:
                unlock()
            if status == 'done':  # failed, paused, timed-out, or cancelled peaks may be partial
                record_peak(key, peak, tid, tracker)
    print(f"{time.strftime('%H:%M:%S')} {tid} exit {code}, tree peak RSS {peak:.2f} GiB "
          f"(predicted {pred:.2f}, declared {t['gib']}; tracked by {tracker})", flush=True)
    print(f"{time.strftime('%H:%M:%S')} {tid} CPU {cpu_fields['cpu_seconds']:.1f} s over "
          f"{cpu_fields['wall_seconds']:.1f} s: mean {cpu_fields['cpu_cores_mean']:.2f} cores, "
          f"peak {cpu_fields['cpu_cores_peak']:.2f}, booked {t.get('cores', 1)} ({cpu_basis})", flush=True)
    if ci and receipt is not None and receipt['timed_out'] and t.get('mode') == 'adaptive':  # T4
        secs, secs_basis = predict_seconds(q, key, key_script(key), t.get('cores', 1))
        print(f"{time.strftime('%H:%M:%S')} {tid} cut: next limit for this command {secs} s ({secs_basis})",
              flush=True)
    if peak > pred:
        print(f"{time.strftime('%H:%M:%S')} {tid} WARNING: peak exceeded the prediction; "
              'book from this peak next time', flush=True)
    return code or 0


def small_running():
    owners, unknown = scan_small_commands()
    return len(owners) + len(unknown)


def unrealised_gib(t):
    """Memory a running ticket is predicted to need but has not yet used: its predicted peak (the booking if
    it started before prediction existed) minus its tree's current RSS."""
    job = _K32.OpenJobObjectW(0x0004, False, t['job_name']) if _K32 is not None and t.get('job_name') else None
    try:
        root = psutil.Process(t['runner_pid'])
        rss = tracked_rss_gib(job, root) if job else tree_rss_gib(root)
    except (psutil.Error, KeyError):
        rss = 0.0
    finally:
        if job:
            _K32.CloseHandle(job)
    return max(0.0, t.get('pred_peak_gib', t['gib']) - rss)


def cmd_small(cores, command, gib=None, *, local_ci=False, ci_attempt=None, ci_seconds=None):
    """Existing small policy, with admission and child creation serialised under Mutex."""
    if not command:
        raise SystemExit('give the command after --')
    if gib is not None and not (math.isfinite(gib) and gib >= 0):
        raise SystemExit('small: --gib must be a finite non-negative number')
    ci = ci_binding(command, ci_attempt, ci_seconds, 'small booking', local_ci)
    start, said = time.time(), None
    key = 'small: ' + cmd_key(command)
    if gib is None:
        gib, basis = predict_peak(key, 1.0)
    else:
        basis = '--gib'
    while True:
        with Mutex():
            q = load()
            if reap(q):
                save(q)
            running = [t for t in q['tickets'] if t['status'] == 'running']
            held = lock_holder()
            why = None
            if q.get('pause') and cores > PAUSE_SMALL_CORES:
                why = 'queue paused (%s): small jobs above %d cores wait for resume' % (q['pause'], PAUSE_SMALL_CORES)
            elif held and held.get('ci_admission') and (held.get('ci_exclusive') or not running):
                why = 'exclusive or unresolved local CI heavy admission'
            elif any(t.get('exclusive') for t in running):
                why = 'exclusive worker-route ticket running: %s' % ','.join(t['id'] for t in running)
            elif not running and small_exclusive_head(q):
                why = 'exclusive ready ticket waiting for small commands to drain'
            elif not running and any(t.get('exclusive') and t.get('cpu_wait_from') and t['status'] == 'queued'
                                     and time.time() - t['cpu_wait_from'] < CPU_WAIT_MAX_S for t in q['tickets']):
                why = 'exclusive ticket waiting for free cores'
            else:
                rows, _, _, booked_gib, small_changed = small_registry_state(q)
                if small_changed:
                    save(q)
                spare = monitor.free_memory() / GIB - sum(unrealised_gib(t) for t in running) - booked_gib
                if spare < gib + FREE_FLOOR_GIB:
                    why = 'waiting for memory: %.1f GiB spare after active jobs, need %.1f (%s)' % (
                        spare, gib + FREE_FLOOR_GIB, basis)
            if why is None:
                if len(rows) >= SMALL_ACTIVE_LIMIT:
                    raise SystemExit('active small command registry is full; resolve retained admissions')
                owner = os.getpid()
                job_name = 'Local\\runq-small-%d' % owner
                job = make_job(job_name, kill_on_close=True)
                if os.name == 'nt' and not job:
                    raise SystemExit('small: Windows job tracking unavailable; no command started')
                tracker = 'job' if job else 'children'
                row = dict(id='%d:%d%s' % (owner, time.time_ns(), SMALL_KILL_MARK if job else ''), owner_pid=owner,
                           owner_birth=small_birth(owner), child_pid=None, child_birth=None,
                           job_name=job_name if job else None, gib=float(gib))
                if ci:
                    try:
                        ci_claim(ci)
                    except OSError as error:
                        raise SystemExit(f'cannot claim the local CI attempt: {error}') from error
                    row['ci_admission'] = ci
                q[SMALL_ACTIVE_KEY] = [*rows, row]
                save(q)  # A crash during Popen remains a visible unresolved admission.
                env = dict(os.environ)
                env['RUNQ_PRED_PEAK_GIB'] = str(round(gib, 2))
                env['RUNQ_MEM_NEED_GIB'] = str(round(gib + FREE_FLOOR_GIB, 2))
                env['RUNQ_SMALL_CORES'] = str(cores)
                proc = None
                try:
                    proc = subprocess.Popen(ci_command(ci, command, small=True), env=env)
                    row.update(child_pid=proc.pid, child_birth=small_birth(proc.pid))
                    save(q)
                except BaseException:
                    if proc is None and ci is None:
                        members, problem = small_job_members(row)
                        if members is not None and not members:
                            q[SMALL_ACTIVE_KEY] = [item for item in q[SMALL_ACTIVE_KEY] if item['id'] != row['id']]
                            save(q)
                        else:
                            print('small: retaining incomplete creation %s: %s' % (
                                row['id'], problem if members is None else 'job has a possible partial child'), flush=True)
                    raise
                break
        if (why or '').split(':')[0] != (said or '').split(':')[0]:
            print('%s small: %s' % (time.strftime('%H:%M:%S'), why), flush=True)
            said = why
        if time.time() - start > 4 * 3600:
            raise SystemExit('small: gave up after 4 h')
        time.sleep(POLL_S)
    try:
        me = psutil.Process(proc.pid)
        me.nice(getattr(psutil, 'BELOW_NORMAL_PRIORITY_CLASS', 10))
    except psutil.Error:
        me = None
    peak, code = 0.0, None
    receipt = None
    try:
        while code is None:
            peak = max(peak, tracked_rss_gib(job, me, exclude={os.getpid()}))
            try:
                code = proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        receipt = ci_final(ci) if ci else None
        if code == 0 and peak > 0 and (not ci or receipt and receipt['outcome'] == 'succeeded'):
            with Mutex():
                record_peak(key, peak, 'small', tracker)
    finally:
        if ci and receipt is None:
            code = CI_INCOMPLETE_EXIT
        finish_small_admission(row, code, receipt)
    print('%s small: exit %s, tree peak RSS %.2f GiB (predicted %.2f from %s; tracked by %s)'
          % (time.strftime('%H:%M:%S'), code, peak, gib, basis, tracker), flush=True)
    return code


def cmd_status(show_all):
    with Mutex():
        q = load()
        if reap(q):
            save(q)
    held = lock_holder()
    ci_launcher, _ = ci_launcher_config()
    print('lock:', held.get('what', held) if held else 'free',
          '| free RAM %.1f GiB' % (monitor.free_memory() / GIB),
          '| QUEUE ON HOLD: %s' % q['hold'] if q.get('hold') else '',
          '| PAUSED: %s' % q['pause'] if q.get('pause') else '')
    if ci_launcher is not None:
        print('local CI: enabled (%s)' % ci_launcher.name)
    order = {'running': 0, 'external': 0, 'queued': 1, 'held': 1, 'paused': 1}
    rows = [t for t in q['tickets'] if show_all or t['status'] in order]
    rows.sort(key=lambda t: (order.get(t['status'], 2), t.get('pos', 0)))
    for t in rows:
        extra = t.get('note') or t.get('why', '')
        if t['status'] == 'queued':
            wp = t.get('waiting_pid')
            extra = ('[launched] ' if wp and pid_alive(wp, t.get('waiting_birth')) else '[not launched] ') + extra
        elif t['status'] == 'held' and t.get('ticket_hold'):
            extra = '[HELD: %s] ' % t['ticket_hold'] + extra
        if 'limit_basis' in t:
            extra = 'limit %s s (%s); ' % (t['limit_seconds'], t['limit_basis']) + extra
        if show_all and 'cpu_cores_mean' in t:
            extra = f"cpu mean {t['cpu_cores_mean']:.2f} of {t.get('cores', 1)} booked; " + extra
        print('%-5s %-9s %-36s %4sG %2sc%s ~%3smin  %s | %s' % (
            t['id'], t['status'], t['owner'][:36], '%.1f' % t['gib'] if 'gib' in t else 'ad',
            t.get('cores', 'a' if t.get('mode') == 'adaptive' else 1),
            'X' if t.get('exclusive') else ('Q' if t.get('quiet') else ' '),
            t['min'], t['what'], extra))
        if t.get('launch'):
            print_launch_status(t)



def reservations(q, exclude=None):
    return sorted((row for row in q['tickets'] if row['id'] != exclude
                   and (row['status'] in ('queued', 'held') or pending_continuation(row))),
                  key=lambda row: row['pos'])


def withdraw_go(row):
    launch = row.get('launch')
    if launch and not launch.get('go_consumed'):
        launch.pop('go_at', None)
        launch.pop('go_expires', None)


def move_position(row, position):
    if row['pos'] != position:
        row['pos'] = position
        if row.get('launch'):
            row['launch']['position_changed'] = True
            withdraw_go(row)
            row.pop('cpu_wait', None)


def insertion_position(rows, position):
    if position is not None and position < 1:
        raise SystemExit('position must be positive')
    # Insert ahead of ties, preserving relative order and repairing old collisions.
    next_free = 1
    for row in rows:
        next_free = max(next_free, row['pos'])
        if next_free == position:
            next_free += 1
        move_position(row, next_free)
        next_free += 1
    return next_free if position is None else position


def attempt_reference(launch):
    return {key: launch[key] for key in ('record', 'sha256', 'callback')}


def confirm_predecessor(previous, expected_exit=None):
    callback = absolute_path(previous['callback'])
    if not os.path.lexists(callback):
        if expected_exit is not None:
            raise SystemExit('predecessor callback is missing')
        return
    try:
        result = json.loads((callback / 'result.json').read_bytes())
        request = json.loads((callback / 'request.json').read_bytes())
        tree = result['process']
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit('reconcile predecessor callback before rebinding: ' + str(error)) from error
    if (result['run_id'] != request['run_id'] or not tree.get('tree_final') or tree.get('active_members') != 0
            or expected_exit is not None and tree.get('exit_code') != expected_exit):
        raise SystemExit('predecessor callback is not terminal at the required exit')


def enroll(q, args):
    record = read_launch(args.record, args.sha256)
    existing = next((row for row in q['tickets'] if row.get('launch', {}).get('sha256') == args.sha256), None)
    if existing is not None:
        if args.ticket and args.ticket != existing['id']:
            raise SystemExit('exact record already booked on another ticket')
        return existing, False
    validate_launch(record)
    booking = booking_values(record['booking'])
    if args.ticket:
        row = find(q, args.ticket)
    else:
        row = None
    if row is None:
        if record.get('ticket') or record.get('predecessor'):
            raise SystemExit('an already numbered record or continuation needs an existing ticket')
        ticket = 'q%02d' % q['next_id']
    else:
        ticket = row['id']
    if record.get('ticket', ticket) != ticket:
        raise SystemExit('record names a different ticket')
    if problem := fresh_problem(record, claimed=False):
        raise SystemExit(problem)
    launch = {
        'record': str(absolute_path(args.record)), 'sha256': args.sha256,
        'callback': str(absolute_path(record['callback']['directory'])),
        'predicted_runtime': record['predicted_runtime'], 'runtime_basis': record['runtime_basis'],
        'authority_pending': record.get('authority_owner', 'Test Control'),
    }
    if row is None:
        position = insertion_position(reservations(q), booking['pos'])
        row = dict(booking, id=ticket, pos=position, status='held', added=now(), owner=record['owner'],
                   what=record['scope'], ticket_hold='exact review and authority pending', launch=launch,
                   **isolation(record['booking']))
        q['next_id'] += 1
        q['tickets'].append(row)
    else:
        if row.get('waiting_pid') and pid_alive(row['waiting_pid'], row.get('waiting_birth')):
            raise SystemExit('ticket has a live waiting runner')
        previous = row.get('launch')
        if previous and args.replaces != previous['sha256']:
            raise SystemExit('an explicit predecessor descriptor digest is required')
        if not previous and args.replaces:
            raise SystemExit('ticket has no enrolled attempt to replace')
        if row['status'] == 'paused':
            if not previous or row.get('exit') != PAUSED_EXIT:
                raise SystemExit('paused continuation requires a previously executed attempt')
            expected = record.get('predecessor', {})
            source = previous if previous.get('go_consumed') else previous.get('resume_from', {})
            if (expected.get('sha256') != source.get('sha256')
                    or absolute_path(expected.get('callback')) != absolute_path(source.get('callback'))):
                raise SystemExit('paused continuation must identify the last executed attempt')
            checkpoint = absolute_path(record.get('checkpoint'))
            if (not checkpoint.exists() or checkpoint not in
                    [absolute_path(path) for path in record.get('reopen_targets', [])]
                    or source.get('checkpoint', str(checkpoint)) != str(checkpoint)):
                raise SystemExit('paused continuation requires the existing retained checkpoint')
            if previous.get('go_consumed'):
                confirm_predecessor(source, PAUSED_EXIT)
            launch['resume_from'] = dict(attempt_reference(source), checkpoint=str(checkpoint),
                                         exit=row['exit'], ended=row['ended'],
                                         admitted_at=source['admitted_at'])
            insertion_position(reservations(q, exclude=ticket), booking['pos'])
            row.update(booking, **isolation(record['booking']))
        else:
            if row['status'] not in ('queued', 'held') or row.get('started'):
                raise SystemExit('only an unstarted reservation can take this descriptor')
            if (row['pos'] != booking['pos'] or not previous
                    and (booking_values(row) != booking or isolation(row) != isolation(record['booking']))):
                raise SystemExit('descriptor booking does not match the reservation')
            if record.get('predecessor'):
                raise SystemExit('predecessor continuation requires a paused ticket')
            insertion_position(reservations(q, exclude=ticket), booking['pos'])
            row.update(booking, status='held', **isolation(record['booking']))
        if previous and not previous.get('go_consumed'):
            confirm_predecessor(previous)
            launch['replaced_attempts'] = [*previous.get('replaced_attempts', []), attempt_reference(previous)]
        row['launch'] = launch
        row['ticket_hold'] = 'exact review and authority pending'
        row.pop('waiting_pid', None)
        row.pop('waiting_birth', None)
        row.pop('waiting_digest', None)
        row.pop('cpu_wait', None)
    if args.bounded_cpu_wait:
        row['cpu_wait'] = wait_binding(row)
    return row, True


def launch_update(q, args):
    row = find(q, args.ticket)
    launch = row.get('launch')
    if not launch or launch['sha256'] != args.sha256 or launch.get('position_changed'):
        raise SystemExit('attempt binding changed')
    if row['status'] not in ('held', 'queued', 'paused') or launch.get('go_consumed'):
        raise SystemExit('attempt is no longer eligible for launch updates')
    action = args.action
    if action in ('review', 'authority', 'pending') and not args.ref:
        raise SystemExit('this decision needs a source or authority owner')
    if action == 'review':
        if launch.get('review') and launch['review'] != args.ref:
            raise SystemExit('exact attempt already has a review verdict')
        launch.setdefault('review', args.ref)
        launch.setdefault('ready_at', now())
    elif action == 'authority':
        launch.setdefault('authority', args.ref)
        launch.pop('authority_pending', None)
    elif action == 'pending':
        launch['authority_pending'] = args.ref
        launch.pop('authority', None)
        withdraw_go(row)
    elif action == 'withdraw':
        withdraw_go(row)
    elif action == 'go':
        if (not launch.get('ready_at') or not launch.get('authority') or q.get('hold') or q.get('pause')
                or row.get('ticket_hold') or row['status'] not in ('queued', 'paused')):
            raise SystemExit('release the hold and record review and authority before GO')
        if args.expires:
            expiry = datetime.fromisoformat(args.expires)
            if expiry.tzinfo is None or expiry <= datetime.now(timezone.utc):
                raise SystemExit('GO expiry must be a future timestamp with a time zone')
        if launch.get('go_at') and launch.get('go_expires') != args.expires:
            raise SystemExit('withdraw the previous GO before changing its expiry')
        if not launch.get('go_at') and os.path.lexists(launch['callback']):
            raise SystemExit('claimed callback requires reconciliation and a fresh successor')
        launch.setdefault('go_at', now())
        if args.expires:
            launch.setdefault('go_expires', args.expires)


def set_cpu_wait(q, args):
    row = find(q, args.ticket)
    launch = row.get('launch')
    if (launch or args.sha256) and (not launch or args.sha256 != launch['sha256']
                                   or launch.get('position_changed') or launch.get('go_consumed')):
        raise SystemExit('CPU wait selection requires the current descriptor digest')
    if row['status'] not in ('queued', 'held', 'paused'):
        raise SystemExit('CPU wait selection requires an unstarted booking')
    if args.state == 'on':
        row['cpu_wait'] = wait_binding(row)
    else:
        row.pop('cpu_wait', None)


def print_launch_status(row):
    launch = row['launch']
    readiness = launch.get('ready_at', 'pending exact review')
    authority = launch.get('authority', 'pending ' + launch.get('authority_pending', 'Test Control'))
    started = launch.get('admitted_at')
    outcome = 'payload start unknown'
    callback = Path(launch['callback'])
    if started and type(row.get('exit')) is int and row.get('runner_outcome') == 'payload_exit':
        outcome = 'payload exited %s' % row['exit']
    elif not started and (callback / 'result.json').exists():
        try:
            result = json.loads((callback / 'result.json').read_bytes())['process']
            if result.get('tree_final') and result.get('active_members') == 0:
                outcome = 'ended before payload admission'
        except (OSError, ValueError, KeyError, TypeError):
            pass
    elapsed = ''
    if started and launch.get('ready_at'):
        seconds = (datetime.fromisoformat(started) - datetime.fromisoformat(launch['ready_at'])).total_seconds()
        elapsed = ' | ready to admission %.0fs' % seconds
    go = launch.get('go_at', 'pending')
    if launch.get('position_changed'):
        go = 'successor required'
    elif not launch.get('go_consumed') and go_expired(launch):
        go = 'expired'
    print('      booked %s | ready %s | authority %s | GO %s | admitted %s | %s | predicted %s (%s)%s'
          % (row['added'], readiness, authority, go, started or 'pending', outcome,
             launch['predicted_runtime'], launch['runtime_basis'], elapsed))


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('status'); s.add_argument('--all', action='store_true')
    worker = sub.add_parser('worker')
    worker.add_argument('target')
    worker.add_argument('args', nargs=argparse.REMAINDER)
    bound = sub.add_parser('_bound')
    bound.add_argument('ticket')
    bound.add_argument('sha256')
    decision = sub.add_parser('launch-decision')
    decision.add_argument('ticket')
    decision.add_argument('sha256')
    decision.add_argument('action', choices=('review', 'authority', 'pending', 'go', 'withdraw'))
    decision.add_argument('--ref')
    decision.add_argument('--expires')
    cpu = sub.add_parser('cpu-wait')
    cpu.add_argument('ticket')
    cpu.add_argument('state', choices=('on', 'off'))
    cpu.add_argument('--sha256')
    r = sub.add_parser('run'); r.add_argument('--strict-admission', action='store_true')
    r.add_argument('--strict-cpu-wait', action='store_true')
    r.add_argument('--ci-attempt')
    r.add_argument('ticket'); r.add_argument('command', nargs=argparse.REMAINDER)
    m = sub.add_parser('small'); m.add_argument('--cores', type=int, default=1)
    m.add_argument('--gib', type=float, default=None)
    m.add_argument('--local-ci', action='store_true')
    m.add_argument('--ci-attempt')
    m.add_argument('--ci-seconds', type=int)
    m.add_argument('command', nargs=argparse.REMAINDER)
    h = sub.add_parser('hold'); h.add_argument('state', choices=['on', 'off']); h.add_argument('--why', default='wind-down')
    ht = sub.add_parser('hold-ticket'); ht.add_argument('ticket'); ht.add_argument('state', choices=['on', 'off'])
    ht.add_argument('--why', default='review pending')
    pz = sub.add_parser('pause'); pz.add_argument('state', choices=['on', 'off']); pz.add_argument('--why', default='paused')
    k = sub.add_parser('setcpu'); k.add_argument('ticket'); k.add_argument('cores', type=int)
    k.add_argument('--quiet', action='store_true'); k.add_argument('--exclusive', action='store_true')
    n = sub.add_parser('note'); n.add_argument('ticket'); n.add_argument('text')
    a = sub.add_parser('add')
    for k in ('owner', 'what'):
        a.add_argument('--' + k)
    a.add_argument('--gib', type=float); a.add_argument('--min', type=int)
    a.add_argument('--resources', help='manual,cores=N,memory_gib=N[,stage=N]; absent: adaptive')
    a.add_argument('--record'); a.add_argument('--sha256')
    a.add_argument('--ticket'); a.add_argument('--replaces')
    a.add_argument('--bounded-cpu-wait', action='store_true')
    for k in ('why', 'runtime', 'inputs', 'outputs'):
        a.add_argument('--' + k, default='')
    a.add_argument('--pos', type=int); a.add_argument('--status', default='queued', choices=['queued', 'external'])
    a.add_argument('--cores', type=int); a.add_argument('--quiet', action='store_true')
    a.add_argument('--local-ci', action='store_true')
    a.add_argument('--ci-seconds', type=int)
    o = sub.add_parser('reorder'); o.add_argument('ticket'); o.add_argument('pos', type=int)
    c = sub.add_parser('cancel'); c.add_argument('ticket')
    f = sub.add_parser('finish'); f.add_argument('ticket'); f.add_argument('exit')
    cr = sub.add_parser('reconcile-ci'); cr.add_argument('--attempt', required=True); cr.add_argument('--outer-result')
    args = p.parse_args()
    if args.cmd == 'worker':
        if args.target == 'small':
            small = argparse.ArgumentParser(prog='runq.py worker small')
            small.add_argument('--provider')
            small.add_argument('--cores', type=int, default=1)
            small.add_argument('--gib', type=float)
            small.add_argument('command', nargs=argparse.REMAINDER)
            options = small.parse_args(args.args)
            argv = options.command
            return worker_small(options, argv[1:] if argv[:1] == ['--'] else argv)
        if args.args:
            p.error('worker TICKET accepts no payload or policy overrides')
        return worker_ticket(args.target)
    if args.cmd == '_bound':
        return worker_bound(args.ticket, args.sha256)
    if args.cmd in ('status', 'run', 'small') or (
            args.cmd == 'add' and not args.record and args.resources is not None):
        init_resources()
    if args.cmd == 'status':
        return cmd_status(args.all)
    if args.cmd == 'run':
        cmd = args.command[1:] if args.command[:1] == ['--'] else args.command
        return cmd_run(args.ticket, cmd, strict_admission=args.strict_admission,
                       strict_cpu_wait=args.strict_cpu_wait, ci_attempt=args.ci_attempt)
    if args.cmd == 'small':
        cmd = args.command[1:] if args.command[:1] == ['--'] else args.command
        return cmd_small(args.cores, cmd, args.gib, local_ci=args.local_ci,
                         ci_attempt=args.ci_attempt, ci_seconds=args.ci_seconds)
    with Mutex():
        q = load()
        if args.cmd == 'reconcile-ci':
            ci_reconcile(q, args.attempt, args.outer_result)
            return 0
        if args.cmd == 'add':
            if args.record:
                if not args.sha256:
                    p.error('--record requires --sha256')
                if args.resources is not None or args.local_ci or args.ci_seconds is not None:
                    p.error('--record cannot be combined with --resources or local CI options')
                t, changed = enroll(q, args)
                if changed:
                    save(q)
                print('booked', t['id'], 'at position', t['pos'], t['status'])
                return 0
            if args.sha256 or args.ticket or args.replaces or not all(
                    value is not None for value in (args.owner, args.what, args.min)):
                p.error('free-form add requires --owner, --what, --min (and --resources or adaptive defaults)')
            seconds = args.ci_seconds if args.ci_seconds is not None else args.min * 60
            if (args.ci_seconds is not None and not args.local_ci
                    or args.local_ci and not 0 < seconds <= CI_MAX_SECONDS):
                raise SystemExit('invalid local CI execution booking')
            booking = dict(mode='adaptive', **({} if args.gib is None else {'gib': args.gib}),
                           **({} if args.cores is None else {'cores': args.cores}))
            if args.resources is not None:
                try:
                    chosen = gate.setting({'physical_cores': PHYSICAL, 'total_bytes': monitor.machine_memory()},
                                          {'ATLAS_RESOURCES': args.resources})
                except ValueError as error:
                    raise SystemExit('add: %s; nothing added' % error) from error
                if chosen['mode'] != 'manual':
                    raise SystemExit('add: --resources takes a manual setting; omit it for adaptive; nothing added')
                booking = dict(mode='manual', resources=args.resources, cores=chosen['cores'],
                               gib=chosen['memory_bytes'] / GIB)
            tid = 'q%02d' % q['next_id']; q['next_id'] += 1
            reserved = reservations(q) if args.status != 'external' else []
            if args.status == 'external':
                pos = 0 if args.pos is None else args.pos
            elif any(t.get('launch') for t in reserved):
                pos = insertion_position(reserved, args.pos)
            else:
                live = pending(reserved)
                # After the last queued ticket: positions can have gaps, so len(live) + 1 would jump older tickets.
                pos = max((t['pos'] for t in live), default=0) + 1 if args.pos is None else args.pos
                for t in live:
                    if t['pos'] >= pos:
                        move_position(t, t['pos'] + 1)
            t = dict(id=tid, owner=args.owner, min=args.min, what=args.what,
                     why=args.why, runtime=args.runtime, inputs=args.inputs, outputs=args.outputs,
                     pos=pos, status=args.status, added=now(), quiet=args.quiet, **booking)
            if args.local_ci:
                t['local_ci'] = True
                if args.ci_seconds is not None:
                    t['ci_seconds'] = args.ci_seconds
            if args.bounded_cpu_wait:
                t['cpu_wait'] = wait_binding(t)
            q['tickets'].append(t)
            print('added', tid, 'at position', pos)
        elif args.cmd == 'launch-decision':
            launch_update(q, args)
        elif args.cmd == 'cpu-wait':
            set_cpu_wait(q, args)
        elif args.cmd == 'reorder':
            t = find(q, args.ticket)
            reserved = reservations(q)
            if t not in reserved or args.pos < 1:
                raise SystemExit('reorder requires a reserved ticket and positive position')
            if any(row.get('launch') for row in reserved):
                old = t['pos']
                for row in reserved:
                    if row is t:
                        continue
                    pos = row['pos']
                    if args.pos <= pos < old:
                        move_position(row, pos + 1)
                    elif old < pos <= args.pos:
                        move_position(row, pos - 1)
                move_position(t, args.pos)
                live = sorted(reserved, key=lambda row: row['pos'])
            else:
                live = pending(reserved, t)
                live.insert(args.pos - 1, t)
                for i, row in enumerate(live, 1):
                    move_position(row, i)
            print('order:', ' '.join(row['id'] for row in live))
        elif args.cmd == 'hold':
            # Waiting runners (old code included) exit on their next poll once their ticket is no longer
            # 'queued'; running tickets are untouched and finish. 'hold off' re-queues; owners relaunch.
            q['hold'] = args.why if args.state == 'on' else None
            for t in q['tickets']:
                if args.state == 'on':
                    withdraw_go(t)
                if args.state == 'on' and t['status'] == 'queued':
                    t['status'] = 'held'
                elif args.state == 'off' and t['status'] == 'held' and not t.get('ticket_hold'):
                    t['status'] = 'queued'
                    t.pop('waiting_pid', None)
                    t.pop('waiting_birth', None)
            print('hold', args.state, args.why if args.state == 'on' else '')
        elif args.cmd == 'pause':
            q['pause'] = args.why if args.state == 'on' else None
            if q['pause']:
                for row in q['tickets']:
                    withdraw_go(row)
            print('pause', args.state, args.why if args.state == 'on' else '')
        elif args.cmd == 'hold-ticket':
            # One ticket only (e.g. its review is still running): its waiting runner exits on the next poll and it
            # stops blocking the tickets behind it. 'off' re-queues it unless the whole queue is on hold; the owner
            # relaunches. A global 'hold off' leaves ticket holds in place.
            t = find(q, args.ticket)
            if args.state == 'on':
                if t['status'] not in ('queued', 'held') and not (t['status'] == 'paused' and t.get('launch')):
                    raise SystemExit('ticket %s is %s; no hold can be added' % (t['id'], t['status']))
                if t['status'] != 'paused':
                    t['status'] = 'held'
                t['ticket_hold'] = args.why
                withdraw_go(t)
            else:
                t.pop('ticket_hold', None)
                if t['status'] == 'held' and not q.get('hold'):
                    t['status'] = 'queued'
                    t.pop('waiting_pid', None)
                    t.pop('waiting_birth', None)
            print('ticket', t['id'], t['status'], t.get('ticket_hold', ''))
        elif args.cmd == 'setcpu':
            t = find(q, args.ticket)
            if t.get('launch'):
                raise SystemExit('enrolled CPU or isolation changes require an explicit successor')
            if t.get('mode') == 'adaptive':  # its cores are booked at launch
                t.update(quiet=args.quiet, exclusive=args.exclusive)
                print('setcpu: %s is adaptive; cores refused, booked at launch' % args.ticket)
            else:
                t.update(cores=args.cores, quiet=args.quiet, exclusive=args.exclusive)
                print('set', args.ticket, args.cores, 'cores', 'quiet' if args.quiet else '', 'exclusive' if args.exclusive else '')
        elif args.cmd == 'cancel':
            t = find(q, args.ticket)
            if t.get('ci_admission'):
                path = Path(t['ci_admission']['directory']) / 'cancel.json'
                path.touch(exist_ok=True)
                print('requested cancellation; local CI remains admitted until confirmed drain', args.ticket)
            elif t.get('ci_execution'):
                raise SystemExit('cannot overwrite a committed local CI outcome')
            else:
                t.update(status='cancelled', ended=now()); print('cancelled', args.ticket)
        elif args.cmd == 'finish':
            t = find(q, args.ticket)
            if t.get('ci_admission') or t.get('ci_execution'):
                raise SystemExit('cannot overwrite a local CI outcome')
            t.update(status='done', exit=args.exit, ended=now()); print('finished', args.ticket)
        elif args.cmd == 'note':
            find(q, args.ticket)['note'] = args.text; print('noted', args.ticket)
        save(q)
    return 0


if __name__ == '__main__':
    sys.exit(main())
