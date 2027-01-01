"""Bounded synchronous generated-world evolution jobs, not a W12 example alias.

SPDX-License-Identifier: AGPL-3.0-only
The original .atlas and prepared material-map inputs are immutable. Resume
reconstructs the closed-form owner from saved inputs; it never rerandomises or
resamples the project, and does not claim generic joined-workflow restart.
A job saved by another build continues under the build now loaded: its request,
prepared input and committed outputs keep the bindings they were written with,
and work written by a build other than the request's carries that build's sources
(``prepared_sources`` in the prefix, ``continued_sources`` on an output). Those are
labels, checked for shape only. A change to the loaded code during a call refuses.
Cancellation is cooperative, without a hard latency guarantee. Trusted local
paths only; callers retain ownership of the single attached worker process.
"""
from __future__ import annotations

if __name__ == '__main__' and not __package__:
    import sys as _script_sys
    from pathlib import Path as _ScriptPath

    _script_sys.path.insert(0, str(_ScriptPath(__file__).resolve().parents[3]))

from concurrent.futures import CancelledError
from contextlib import contextmanager
import ctypes
import hashlib
from itertools import pairwise
import json
import math
import os
from pathlib import Path
import secrets
import stat
import sys
import time

import tectonics.tools.run.tectonics_job as jobs
import tectonics.tools.run.new_world as paths
import tectonics.tools.run.new_world_project as projects
import tectonics.tools.run.new_world_contract as contracts
from tectonics.tools.run.new_world_contract import (ContractError, canonical_bytes, parse_json,
                                                    validate_evolution_binding, validate_hex_map)

SCHEMA = 'atlas.new-world-evolution-job.v1'
REQUEST_SCHEMA = 'atlas.new-world-evolution-job-request.v1'
PREFIX_SCHEMA = 'atlas.new-world-evolution-prefix.v2'
LEGACY_PREFIX_SCHEMA = 'atlas.new-world-evolution-prefix.v1'     # also lists the outputs; read, never rewritten
OUTPUT_SCHEMA = 'atlas.new-world-evolution-output.v1'
PRODUCER = 'atlas-generated-material-map-evolution-v1'
MAX_RECORD = 2 << 20
MAX_REQUEST_BYTES = projects.MAX_PROJECT    # request.json lists every requested time
SMALL_REQUEST = 65536       # read and written without a memory check, whether or not free memory is known
MAX_REQUEST_MARKS = 65536   # '[', '{' and '"' in a larger request: real ones hold a few hundred
MAX_SECONDS = 300.
MAX_ATTEMPTS = 1000
MAX_SOURCES = 16 << 10      # a saved sources record, so a status or prefix that carries one always fits
_OUTPUT_KEYS = frozenset(('schema', 'request_sha256', 'initial_sha256', 'index', 'elapsed_s', 'result'))
STAGED = ('input.atlas', 'request.json', 'status.json')     # a submitted job never becomes visible without them
ACTIVE = {'preparing', 'running'}
STATES = ACTIVE | {'completed', 'partial', 'cancelled', 'failed', 'interrupted'}
MESSAGES = {
    'INVALID_REQUEST': 'Use a bounded generated-world request and declared elapsed-time schedule.',
    'INVALID_STATE': 'The saved job or one of its committed dependencies is inconsistent.',
    'SOURCE_MISMATCH': 'The original execution sources changed; no automatic rebind is allowed.',
    'REQUEST_CONFLICT': 'This job ID already belongs to different frozen inputs or options.',
    'INPUT_CHANGED': 'The frozen original world no longer matches its recorded bytes.',
    'INITIAL_INCOMPLETE': 'No complete prepared input was saved; this job cannot resume without resampling.',
    'RUN_BUSY': 'A worker is already using this job or jobs root.',
    'JOB_LIMIT': 'This root has reached its retained-job limit.',
    'ATTEMPT_LIMIT': 'This job has reached its continuation-attempt limit.',
    'OUTPUT_LIMIT': 'The requested output exceeds its finite storage envelope.',
    'TIME_LIMIT': 'The job reached its cooperative wall-time limit.',
    'CANCELLED': 'The job was cancelled at a cooperative checkpoint.',
    'MISSING_INPUT': 'A required local file or directory is missing.',
    'INVALID_PATH': 'Use regular local files and directories without linked paths.',
    'MEMORY_LIMIT': 'There is not enough free memory for this job.',
    'WORKER_FAILED': 'The worker failed; committed outputs and the original world were retained.',
    'EVOLUTION_REFUSED': 'The supplied world or regional evolution scenario is unsupported.',
    'NATIVE_INPUT_REFUSED': 'The saved world cannot supply the requested bounded native material inputs.',
}

_SOURCE_PATHS = (Path(__file__).resolve(), *(Path(module.__file__).resolve()
                 for module in (jobs, jobs.reader, paths, projects, contracts)))


def _fail(code):
    raise jobs.JobError(code, MESSAGES[code])


def _hex(value):
    return type(value) is str and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def _backend():
    import tectonics.tools.run.new_world_evolution as new_world_evolution
    return new_world_evolution


def _load_project(path):
    return projects.load_project(path)


def _sources(backend):
    return dict(adapters={path.name: _sha(path.read_bytes()) for path in _SOURCE_PATHS},
                evolution=backend.source_binding())


def _encoded(value, maximum=MAX_RECORD):
    return contracts.bounded_json_bytes(value, maximum, max_depth=32, max_nodes=150000,
        on_limit=lambda _: jobs.JobError('OUTPUT_LIMIT', MESSAGES['OUTPUT_LIMIT']),
        on_invalid=lambda _: jobs.JobError('INVALID_STATE', MESSAGES['INVALID_STATE']))


def _canonical_json(value):
    """The bytes ``_encoded`` writes, for a record already checked whose size only memory limits."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')


def _sha(body):
    return hashlib.sha256(body).hexdigest()


def _available_memory_bytes():
    """Free physical memory now, or None where the system doesn't say."""
    if os.name == 'nt':
        class Status(ctypes.Structure):
            _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong) for name in ('total', 'available', 'page_total', 'page_available',
                                                        'virtual_total', 'virtual_available', 'extended')]
        status = Status(length=ctypes.sizeof(Status))
        return status.available if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None
    try:
        with open('/proc/meminfo', encoding='ascii') as lines:
            return next(int(line.split()[1]) << 10 for line in lines if line.startswith('MemAvailable:'))
    except (OSError, StopIteration):
        pass
    try:
        pages, size = os.sysconf('SC_AVPHYS_PAGES'), os.sysconf('SC_PAGE_SIZE')
    except (AttributeError, ValueError, OSError):
        return None
    return pages * size if pages >= 0 and size > 0 else None


def _live_memory(fallback):
    """Free memory for a check inside an operation that found at its start whether the system says (``fallback``: it
    doesn't, and the fixed limits apply). None then; a later reading that fails refuses nothing."""
    available = None if fallback else _available_memory_bytes()
    return math.inf if available is None and not fallback else available


def _check_json_marks(raw, maximum, on_limit):
    """Count the bytes that open a list, object or string, before ``json.loads`` can turn each into an object
    many times its size; more than ``maximum`` calls ``on_limit``, which raises."""
    marks = sum(map(raw.count, (b'[', b'{', b'"')))
    if marks > maximum:
        on_limit()
    return marks


def _estimate_json_ram(raw, marks):
    """An estimate, not a bound, of the memory ``raw`` and its decoded value need together: its bytes, its text
    and one string as long again (four bytes a character if not ASCII), then its list items and containers."""
    return (3 if raw.isascii() else 9) * len(raw) + 80 * raw.count(b',') + 256 * marks


def _external_json(raw, available, code):
    """Decode a request that came from outside, refusing first what free memory can't hold."""
    if len(raw) > SMALL_REQUEST:
        marks = _check_json_marks(raw, MAX_REQUEST_MARKS, lambda: _fail(code))
        if _estimate_json_ram(raw, marks) > available:
            _fail('MEMORY_LIMIT')
    try:
        return _decoded(raw)
    except (ValueError, RecursionError):        # ValueError covers bad UTF-8, bad JSON and duplicate keys
        _fail(code)


def _read(path, maximum, *, on_size=None):
    """``on_size(bytes)`` can refuse the file before any of it is read."""
    path, parents = paths._checked_path(os.fspath(path))
    with paths._Directory(path.parent, parents) as directory:
        info = directory.inspect(path.name)
        if paths._unsafe(info) or not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
            _fail('INVALID_PATH')
        flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        with os.fdopen(directory.open(path.name, flags), 'rb') as stream:
            before = os.fstat(stream.fileno())
            if paths._identity(before) != paths._identity(info):
                _fail('INVALID_PATH')
            if before.st_size != info.st_size:
                _fail('INPUT_CHANGED')
            if on_size is not None:
                on_size(info.st_size)
            body = stream.read(info.st_size + 1)
            after = os.fstat(stream.fileno())
        if len(body) != info.st_size or (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            _fail('INPUT_CHANGED')
        paths._check_parents(parents)
    return body


def _decoded(body):
    return json.loads(body.decode('utf-8'), object_pairs_hook=jobs.reader._pairs,
                      parse_constant=jobs.reader._constant)


def _json(path, maximum=65536):
    body = _read(path, maximum)
    return _decoded(body), body


def validate_saved_sources(sources, *, strict_evolution=False):
    """A saved sources record (a request's, or the label of the build that wrote later work): its shape and size.

    The record names code; it is compared with nothing here and gates nothing. ``strict_evolution`` asks for the
    native evolution shape, as the bundle does; the job takes any non-empty evolution record.
    """
    if type(sources) is not dict or set(sources) != {'adapters', 'evolution'}:
        _fail('INVALID_STATE')
    try:
        _encoded(sources, MAX_SOURCES)
        validate_hex_map(sources['adapters'], 'Saved adapter bindings')
        validate_evolution_binding(sources['evolution'], strict=strict_evolution)
    except (ContractError, jobs.JobError):
        _fail('INVALID_STATE')
    return sources


def _latest_writer(request, prefix, last_output):
    """The sources of the build that wrote the latest committed work: the last output, else the preparation."""
    if last_output is not None:
        return last_output.get('continued_sources', request['sources'])
    return prefix.get('prepared_sources', request['sources'])


def _label(state, request, writer):
    """``continued_sources`` in a status names the latest writer, and only while it is not the request's build.
    It is not a history: each output's own record says which build wrote it."""
    if writer == request['sources']:
        state.pop('continued_sources', None)
    else:
        state['continued_sources'] = writer


def _output_count(directory, count=0):
    """How many outputs are saved, given a number known to be. The files are the record: each is published
    complete, in order and never overwritten."""
    while (directory / f'output-{count:04d}.json').exists():
        count += 1
    return count


def _recount(directory, state):
    """Count the outputs the attempt in ``state`` saved but stopped before counting."""
    state['completed_outputs'] = _output_count(directory, state['completed_outputs'])
    state['computed_outputs'] = state['completed_outputs'] - state['restored_outputs']


def _committed_writer(directory, request, prefix, count):
    """The latest writer by the prefix and at most the last of ``count`` saved outputs."""
    last = _json(directory / f'output-{count - 1:04d}.json', MAX_RECORD)[0] if count else None
    return _latest_writer(request, prefix, last)


def _publish(path, body):
    """Publish only complete immutable bytes, cleaning only our owned temporary."""
    path, parents = paths._checked_path(os.fspath(path))
    with paths._Directory(path.parent, parents) as directory:
        name = '.new-world-' + secrets.token_hex(16) + '.tmp'
        fd = directory.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0))
        identity = paths._identity(os.fstat(fd))
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(body); stream.flush(); os.fsync(stream.fileno())
            info = directory.inspect(name)
            if paths._unsafe(info) or paths._identity(info) != identity:
                _fail('INVALID_PATH')
            directory.publish(name, path.name)
        finally:
            directory.remove_owned(name, identity)


def _control(path, value):
    # Reuse the existing atomic, fsynced mutable-control publication mechanism. It writes these canonical bytes
    # plus one newline, so 65,535 keeps the file within the 65,536-byte read limit below.
    _encoded(value, 65535)
    jobs._atomic(path, value)


def _control_json(path):
    return jobs.reader._read_json(path, 65536)


def _check_schedule(values, code='INVALID_REQUEST'):
    if (type(values) is not list or not values
            or any(type(v) not in (int, float) or not 0 <= v <= sys.float_info.max
                   or type(v) is int and v.bit_length() > 256 for v in values)
            or values[0] != 0 or any(a >= b for a, b in pairwise(values))):
        _fail(code)


def _admit_schedule(values, available):
    """Before a checked schedule is copied and encoded: past SMALL_REQUEST bytes of JSON, both must fit in free
    memory. The caller's own list is already counted there. 80 bytes a time covers a 256-bit integer."""
    size = 1
    for value in values:
        size += len(repr(value)) + 1
        if size > SMALL_REQUEST:
            break
    else:
        return
    if available is None:
        _fail('INVALID_REQUEST')
    if (8 + 2 * 80) * len(values) + (128 << 10) > available:
        _fail('MEMORY_LIMIT')


def _check_options(options, code):
    """Strict small options, including duplicate-key rejection at the CLI boundary."""
    if type(options) is not dict:
        _fail(code)
    try:
        return parse_json(canonical_bytes(options))
    except ContractError:
        _fail(code)


def _path_budget(directory):
    """Refuse on Windows before creating anything when a path this job can create reaches 260 UTF-16 units.

    The longest is the attempt-1000 cancellation temporary '.cancel-1000.json-<32 hex>' (50 characters); the
    publication temporary, every output name and every staged path are shorter.
    """
    names = ('.' + jobs._cancel_path(directory, dict(attempt=MAX_ATTEMPTS)).name + '-' + '0' * 32,
             '.new-world-' + '0' * 32 + '.tmp')
    staging = jobs._staging(directory, '0' * jobs.STAGING_HEX)
    longest = [directory / name for name in names] + [staging / name for name in STAGED]
    if os.name == 'nt' and max(len(str(path).encode('utf-16-le')) // 2 for path in longest) >= 260:
        raise jobs.JobError('INVALID_PATH', 'The jobs directory is too long for the files a job writes on Windows; '
                                            'choose a shorter root.')


def _max_new(value):
    if value is not None and (type(value) is not int or value < 1):
        _fail('INVALID_REQUEST')
    return value


def _prepared_by(initial, prefix, request):
    """The saved initial state names, as its binding, the evolution code of the build the records say prepared
    it: the prefix's ``prepared_sources``, else the request's. A relation between saved records only; the build
    now loaded plays no part."""
    if (type(initial) is not dict
            or initial.get('source_binding') != prefix.get('prepared_sources', request['sources'])['evolution']):
        _fail('INVALID_STATE')


def _request(directory, *, strict=False, fallback=False):
    """``strict`` (here and in _state): validates external archive records (used by new_world_bundle, whose
    ``fallback`` says that free memory is unknown)."""
    if not strict:
        value, body = _json(directory / 'request.json', MAX_REQUEST_BYTES)
        return value, _sha(body)
    available = _live_memory(fallback)

    def admit(size):
        if size > SMALL_REQUEST:
            if available is None:
                _fail('INVALID_STATE')
            if 3 * size > available:
                _fail('MEMORY_LIMIT')
    body = _read(directory / 'request.json', MAX_REQUEST_BYTES, on_size=admit)
    value = _external_json(body, available, 'INVALID_STATE')
    if (type(value) is not dict or set(value) != {'schema', 'producer_id', 'job_id', 'input',
            'options', 'schedule_s', 'max_wall_seconds', 'sources'}
            or value['schema'] != REQUEST_SCHEMA or value['producer_id'] != PRODUCER
            or value['job_id'] != directory.name or type(value['sources']) is not dict):
        _fail('INVALID_STATE')
    _check_options(value['options'], 'INVALID_STATE')
    validate_saved_sources(value['sources'], strict_evolution=strict)
    _check_schedule(value['schedule_s'], 'INVALID_STATE')
    source = value['input']
    if (type(source) is not dict or set(source) != {'sha256', 'size_bytes'}
            or not _hex(source['sha256']) or type(source['size_bytes']) is not int
            or not 0 < source['size_bytes'] <= projects.MAX_PROJECT):
        _fail('INVALID_STATE')
    wall = value['max_wall_seconds']
    if type(wall) not in (int, float) or not 0 < wall <= MAX_SECONDS or not math.isfinite(wall):
        _fail('INVALID_STATE')
    return value, _sha(body)


def _state(directory, *, strict=False):
    state = _control_json(directory / 'status.json')
    if not strict:
        return state
    if (type(state) is not dict or state.get('schema') != SCHEMA
            or state.get('job_id') != directory.name or state.get('state') not in STATES
            or type(state.get('attempt')) is not int or not 1 <= state['attempt'] <= MAX_ATTEMPTS):
        _fail('INVALID_STATE')
    if 'continued_sources' in state:        # nothing has been written for a job that has not begun preparation
        if state.get('phase') == jobs.SUBMITTED:
            _fail('INVALID_STATE')
        validate_saved_sources(state['continued_sources'], strict_evolution=strict)
    return state


def _prefix(directory, request, request_sha, count, *, on_output, output_bytes=None):
    """Check the prefix record and ``count`` outputs of a job from an external bundle, and return the prefix and the
    sources of the build that wrote the latest work. ``on_output(index, output)`` receives each output as it
    is decoded. A v1 prefix also lists outputs, with their digests; a job continued since then has more than it lists.
    ``output_bytes(index)`` supplies an output's bytes and SHA-256 when it isn't in the folder."""
    prefix = _control_json(directory / 'prefix.json')
    legacy = type(prefix) is dict and prefix.get('schema') == LEGACY_PREFIX_SCHEMA
    if (type(prefix) is not dict or prefix.get('schema') not in (PREFIX_SCHEMA, LEGACY_PREFIX_SCHEMA)
            or set(prefix) - {'prepared_sources'} != {'schema', 'job_id', 'request_sha256', 'initial_sha256'}
                | ({'outputs'} if legacy else set())
            or prefix['job_id'] != directory.name or prefix['request_sha256'] != request_sha
            or not _hex(prefix['initial_sha256']) or count > len(request['schedule_s'])
            or legacy and (type(prefix['outputs']) is not list or len(prefix['outputs']) > count)):
        _fail('INVALID_STATE')
    # A label is written only by a build other than the request's, so one equal to the request's is not ours.
    if ('prepared_sources' in prefix and validate_saved_sources(
            prefix['prepared_sources'], strict_evolution=True) == request['sources']):
        _fail('INVALID_STATE')
    listed = prefix.get('outputs', ())
    output = None
    for index in range(count):
        output = body = None                      # release the previous record before decoding the next
        name = f'output-{index:04d}.json'
        body, digest = (_read(directory / name, MAX_RECORD), None) if output_bytes is None else output_bytes(index)
        output = _decoded(body)
        if (type(output) is not dict or set(output) - {'continued_sources'} != _OUTPUT_KEYS
                or output['schema'] != OUTPUT_SCHEMA or output['request_sha256'] != request_sha
                or output['initial_sha256'] != prefix['initial_sha256'] or output['index'] != index
                or output['elapsed_s'] != request['schedule_s'][index] or type(output['result']) is not dict
                or not _hex(output['result'].get('output_id'))
                or ('continued_sources' in output and validate_saved_sources(
                    output['continued_sources'], strict_evolution=True) == request['sources'])
                or index < len(listed) and (listed[index] != dict(index=index, elapsed_s=output['elapsed_s'],
                    file=name, sha256=digest or _sha(body), size_bytes=len(body),
                    output_id=output['result']['output_id'])
                    or type(listed[index]['index']) is not int or type(listed[index]['size_bytes']) is not int)):
            _fail('INVALID_STATE')
        on_output(index, output)
    return prefix, _latest_writer(request, prefix, output)


class _Cancel:
    def __init__(self, directory, state, seconds):
        self.directory, self.state = directory, state
        self.end = time.perf_counter() + seconds
        self.next_check, self.requested, self.timed_out = 0., False, False

    def is_set(self):
        now = time.perf_counter()
        if now >= self.end:
            self.timed_out = True
            return True
        if not self.requested and now >= self.next_check:
            self.requested = jobs._cancelled(self.directory, self.state)
            self.next_check = now + .1
        return self.requested

    def check(self):
        if self.is_set():
            raise CancelledError()


def _public(directory, state, busy=False, *, allow_waiting=True, request=None):
    result = dict(state)
    # Requested schedule, not an assertion that every time has a saved result.
    if request is None:
        request, _ = _request(directory)
    result['requested_elapsed_s'] = request['schedule_s']
    # The root lock distinguishes a live submitter from a process killed before it could record terminal status.
    # A caller that itself holds active.lock passes allow_waiting=False: its own lock is no live submitter.
    waiting = (allow_waiting and result['state'] in ACTIVE and result.get('phase') == jobs.SUBMITTED
               and (busy or jobs._busy(directory.parent, 'active.lock')))
    if (result['state'] in ACTIVE or result['state'] == 'interrupted') and not busy and not waiting:
        result['state'] = 'interrupted'
        # Its worker stopped, perhaps before recording: the saved files say how many outputs there are and who
        # wrote last.
        writer = request['sources']
        if (directory / 'prefix.json').exists():
            _recount(directory, result)
            writer = _committed_writer(directory, request, _control_json(directory / 'prefix.json'),
                                       result['completed_outputs'])
        _label(result, request, writer)
    result.update(worker_active=busy,
        resume_semantics='saved initial material-map owner; not generic joined-workflow restart',
        cancellation='Cooperative native checkpoints; preparation and verification may finish first.')
    return dict(schema=SCHEMA, status='ok', job=result)


def _safe(exc):
    code = getattr(exc, 'code', None)
    if code not in MESSAGES:
        code = ('MISSING_INPUT' if isinstance(exc, FileNotFoundError) else
                'MEMORY_LIMIT' if isinstance(exc, MemoryError) else 'WORKER_FAILED')
    return dict(code=code, message=MESSAGES[code])


def _new_state(job_id, attempt, total):
    timings = dict(prepare_s=0., physics_s=0., store_s=0., restore_s=0., elapsed_s=0.)
    return dict(schema=SCHEMA, producer_id=PRODUCER, job_id=job_id, state='preparing',
                attempt=attempt, completed_outputs=0, total_outputs=total,
                computed_outputs=0, restored_outputs=0, timings=timings, error=None)


def _execute(directory, request, request_sha, backend, *, fresh, sources, max_new_outputs=None,
             resolved_options=None):
    """``sources`` is the build now loaded, as the caller has just read it. It need not be the request's; every
    check during the attempt is that it has not changed."""
    previous = None if fresh else _state(directory)
    # A job whose worker stopped before preparation began (phase SUBMITTED, no initial/prefix) sampled nothing, so
    # resume starts its first preparation from the frozen input; that is not a resample. Any other resume restores.
    first = fresh or (previous.get('phase') == jobs.SUBMITTED and not (directory / 'initial.json').exists()
                      and not (directory / 'prefix.json').exists())
    attempt = 1 if fresh else previous['attempt'] + 1
    if attempt > MAX_ATTEMPTS:
        _fail('ATTEMPT_LIMIT')
    state = _new_state(directory.name, attempt, len(request['schedule_s']))
    if first:
        state['phase'] = jobs.SUBMITTED
        count = 0
    else:
        # Recorded before anything can stop this attempt, so whatever it finds beyond them later is its own work.
        count = _output_count(directory, previous['completed_outputs'])
        state['restored_outputs'] = state['completed_outputs'] = count
        if 'continued_sources' in previous:     # kept until this attempt has read the committed files
            state['continued_sources'] = previous['continued_sources']
    timings = state['timings']
    if not fresh:           # a fresh job's claim has already recorded exactly this record
        _control(directory / 'status.json', state)
    started = time.perf_counter()
    cancel = _Cancel(directory, state, request['max_wall_seconds'])
    @contextmanager
    def timing(name):
        tick = time.perf_counter()
        try:
            yield
        finally:
            timings[name] += time.perf_counter() - tick
    began = False
    try:
        cancel.check()
        if first:
            with timing('prepare_s'):
                saved = _load_project(directory / 'input.atlas')
                cancel.check()
                # Persist the conservative no-resampling boundary before calling the producer. Until this write
                # succeeds, even a hard kill leaves a never-started job; afterwards recovery requires initial/prefix.
                preparing = dict(state)
                preparing.pop('phase')
                _control(directory / 'status.json', preparing)
                began = True
                state.pop('phase')
                initial = backend.prepare(saved, request['options'], cancel=cancel,
                                          _resolved_options=resolved_options)
                initial_body = _encoded(initial)
            cancel.check()
            # A resumed submission may predate admission before staging.
            if resolved_options is None and request['schedule_s'][-1] > initial['max_elapsed_s']:
                _fail('INVALID_REQUEST')
            prefix = dict(schema=PREFIX_SCHEMA, job_id=directory.name, request_sha256=request_sha,
                          initial_sha256=_sha(initial_body))
            if sources != request['sources']:
                prefix['prepared_sources'] = sources
            with timing('store_s'):
                _publish(directory / 'initial.json', initial_body)
                _control(directory / 'prefix.json', prefix)
            writer = sources
        else:
            with timing('restore_s'):
                if not (directory / 'initial.json').exists() or not (directory / 'prefix.json').exists():
                    _fail('INITIAL_INCOMPLETE')
                prefix = _control_json(directory / 'prefix.json')
                writer = _committed_writer(directory, request, prefix, count)
        _label(state, request, writer)
        if count == len(request['schedule_s']):
            owner = None
        else:
            with timing('restore_s'):
                if not first:
                    initial, _ = _json(directory / 'initial.json', MAX_RECORD)
                owner = backend.PreparedEvolution(initial, cancel=cancel)
        @contextmanager
        def ownership():
            if owner is None:
                yield
            else:
                with owner:
                    yield
        with ownership():
            state['state'] = 'running'
            _control(directory / 'status.json', state)
            for index in range(count, len(request['schedule_s'])):
                cancel.check()
                with timing('physics_s'):
                    result = owner.evaluate(request['schedule_s'][index])
                cancel.check()
                record = dict(schema=OUTPUT_SCHEMA, request_sha256=request_sha,
                    initial_sha256=prefix['initial_sha256'], index=index,
                    elapsed_s=request['schedule_s'][index], result=result)
                if sources != request['sources']:
                    record['continued_sources'] = sources
                with timing('store_s'):
                    _publish(directory / f'output-{index:04d}.json', _encoded(record))
                state['completed_outputs'] += 1
                state['computed_outputs'] += 1
                _label(state, request, sources)
                _control(directory / 'status.json', state)
                if max_new_outputs is not None and state['computed_outputs'] >= max_new_outputs:
                    break
        state['state'] = 'completed' if state['completed_outputs'] == len(request['schedule_s']) else 'partial'
    except CancelledError:
        state['state'] = 'cancelled'
        code = 'TIME_LIMIT' if cancel.timed_out else 'CANCELLED'
        state['error'] = dict(code=code, message=MESSAGES[code])
    except BaseException as exc:
        state['state'] = 'interrupted' if isinstance(exc, (KeyboardInterrupt, SystemExit)) else 'failed'
        state['error'] = _safe(exc)
    if first and not began:
        state['phase'] = jobs.SUBMITTED     # stopped before sampling anything: resume starts it (see above)
    _recount(directory, state)
    timings['elapsed_s'] = time.perf_counter() - started
    _control(directory / 'status.json', state)
    return _public(directory, state)


def submit(root, job_id, source, *, options, schedule_s, max_wall_seconds=MAX_SECONDS,
           max_new_outputs=None):
    root, directory = jobs._paths(root, job_id, existing=False)
    _path_budget(directory)
    max_new_outputs = _max_new(max_new_outputs)
    _check_schedule(schedule_s)
    available = _available_memory_bytes()
    _admit_schedule(schedule_s, available)
    schedule_s = list(schedule_s)
    if (type(max_wall_seconds) not in (int, float)
            or not 0 < max_wall_seconds <= MAX_SECONDS or not math.isfinite(max_wall_seconds)):
        _fail('INVALID_REQUEST')
    options = _check_options(options, 'INVALID_REQUEST')
    input_bytes = _read(source, projects.MAX_PROJECT)
    backend = _backend()
    request = dict(schema=REQUEST_SCHEMA, producer_id=PRODUCER, job_id=job_id,
        input=dict(sha256=_sha(input_bytes), size_bytes=len(input_bytes)), options=options,
        schedule_s=schedule_s, max_wall_seconds=max_wall_seconds, sources=_sources(backend))
    # Every field is checked above. The limit keeps what is written within what can be read back.
    request_body = contracts.bounded_json_bytes(request, MAX_REQUEST_BYTES, validate=False,
        on_limit=lambda _: jobs.JobError('OUTPUT_LIMIT', MESSAGES['OUTPUT_LIMIT']))
    if available is None and len(request_body) > SMALL_REQUEST:
        _fail('INVALID_REQUEST')
    state = _new_state(job_id, 1, len(schedule_s))
    staged = dict(state, phase=jobs.SUBMITTED)      # retained until preparation is durably marked as started
    _encoded(staged, 65535)

    with jobs._lock(root / 'active.lock'):
        if directory.exists():
            original, _ = _request(directory)
            if original != request:
                _fail('REQUEST_CONFLICT')
            return _status(directory, allow_waiting=False, request=original)
        import tectonics.tools.run.new_world_native as native
        try:
            resolved = native._options(options)
        except ContractError as exc:
            _fail(exc.code)
        if schedule_s[-1] > resolved['max_elapsed_s']:
            _fail('INVALID_REQUEST')
        if sum(bool(jobs.JOB_ID.fullmatch(p.name)) for p in root.iterdir()) >= jobs.MAX_JOBS:
            _fail('JOB_LIMIT')
        # Published complete by one rename: never a job directory without its frozen input, request and status.
        jobs._stage(directory, tuple(zip(STAGED, (input_bytes, request_body, jobs._encode(staged)), strict=True)))
        with jobs._claim(directory, _control, staged, dict(staged, state='interrupted')):
            return _execute(directory, request, _sha(request_body), backend, fresh=True,
                            sources=request['sources'], max_new_outputs=max_new_outputs,
                            resolved_options=resolved)


def resume(root, job_id, *, max_new_outputs=None):
    max_new_outputs = _max_new(max_new_outputs)
    root, directory = jobs._paths(root, job_id)
    with jobs._lock(root / 'active.lock'), jobs._lock(directory / 'worker.lock'):
        request, request_sha = _request(directory)
        backend = _backend()
        return _execute(directory, request, request_sha, backend, fresh=False,
                        sources=_sources(backend), max_new_outputs=max_new_outputs)


def status(root, job_id):
    return _status(jobs._paths(root, job_id)[1])


def _status(directory, *, allow_waiting=True, request=None):
    if request is None:
        request, _ = _request(directory)
    public = dict(allow_waiting=allow_waiting, request=request)
    try:
        with jobs._lock(directory / 'worker.lock'):
            return _public(directory, _state(directory), **public)
    except jobs.JobError as exc:
        if exc.code != 'RUN_BUSY':
            raise
    return _public(directory, _state(directory), busy=True, **public)


def cancel(root, job_id):
    _, directory = jobs._paths(root, job_id)
    _request(directory)
    state = _state(directory)
    # A job awaiting its claim takes the request without probing its lock; stopped before preparation, it can resume.
    if state['state'] in ACTIVE and (state.get('phase') == jobs.SUBMITTED or jobs._busy(directory)):
        jobs._atomic(jobs._cancel_path(directory, state), dict(job_id=job_id, attempt=state['attempt']))
    return status(root, job_id)


def read_output(root, job_id, index=-1):
    """Verify saved closure even on a cache hit; never call prepare/evaluate."""
    return _saved_output(root, job_id, index)[0]


def _saved_output(root, job_id, index):
    """The saved result and, when the job's latest work was written by another build than its request's, that
    build's sources (the job's latest writer, not necessarily this output's)."""
    _, directory = jobs._paths(root, job_id)
    with jobs._lock(directory / 'worker.lock'):
        request, _ = _request(directory)
        count = _output_count(directory, _state(directory)['completed_outputs'])
        if type(index) is not int or not -count <= index < count:
            _fail('INVALID_REQUEST')
        position = index % count
        output, _ = _json(directory / f'output-{position:04d}.json', MAX_RECORD)
        last = output if position == count - 1 else _json(directory / f'output-{count - 1:04d}.json', MAX_RECORD)[0]
        writer = last.get('continued_sources', request['sources'])
        return output['result'], None if writer == request['sources'] else writer


def _read_request(stdin):
    """The submitted JSON, read in pieces so an oversized one is refused before it is all held."""
    available = _available_memory_bytes()
    maximum = SMALL_REQUEST if available is None else MAX_REQUEST_BYTES
    raw = bytearray()
    while piece := stdin.read(min(1 << 20, maximum + 1 - len(raw))):
        raw += piece
        if len(raw) > maximum:
            _fail('INVALID_REQUEST')
        if len(raw) > SMALL_REQUEST and 3 * len(raw) > available:
            _fail('MEMORY_LIMIT')
    return _external_json(raw, available, 'INVALID_REQUEST')


def response(argv, stdin):
    try:
        if not argv or argv[0] not in {'submit', 'resume', 'status', 'cancel', 'result'}:
            _fail('INVALID_REQUEST')
        action, flags = argv[0], argv[1:]
        if len(flags) % 2:
            _fail('INVALID_REQUEST')
        values = dict(zip(flags[::2], flags[1::2], strict=True))
        expected = {'--root', '--job-id'} | ({'--file'} if action == 'submit' else set())
        extra = {'--max-new-outputs'} if action in {'submit', 'resume'} and '--max-new-outputs' in values else set()
        if action == 'result' and '--index' in values:
            extra.add('--index')
        if len(values) != len(flags)//2 or set(values) != expected | extra:
            _fail('INVALID_REQUEST')
        max_new = _max_new(int(values['--max-new-outputs'])) if '--max-new-outputs' in values else None
        root, job_id = values['--root'], values['--job-id']
        if action == 'submit':
            body = _read_request(stdin)
            if type(body) is not dict or set(body) != {'options', 'schedule_s', 'max_wall_seconds'}:
                _fail('INVALID_REQUEST')
            answer = submit(root, job_id, values['--file'], max_new_outputs=max_new, **body)
        elif action == 'resume':
            answer = resume(root, job_id, max_new_outputs=max_new)
        elif action == 'result':
            result, writer = _saved_output(root, job_id, int(values.get('--index', '-1')))
            answer = dict(schema=SCHEMA, status='ok', result=result)
            if writer is not None:
                answer['continued_sources'] = writer
        else:
            answer = globals()[action](root, job_id)
        return answer, 0 if answer.get('job', {}).get('state') != 'failed' else 2
    except Exception as exc:
        return _refusal(exc)


def _refusal(exc):
    return dict(schema=SCHEMA, status='error', error=_safe(exc)), 2


def _reply(answer, code, refusal):
    """Print one JSON line, encoded before any of it is written so that a failure prints one clean error."""
    try:
        payload = _canonical_json(answer)
    except Exception as exc:
        answer, code = refusal(exc)
        payload = _canonical_json(answer)
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.write(b'\n')
    return code


def main(argv=None):
    return _reply(*response(sys.argv[1:] if argv is None else argv, getattr(sys.stdin, 'buffer', sys.stdin)), _refusal)


if __name__ == '__main__':
    raise SystemExit(main())
