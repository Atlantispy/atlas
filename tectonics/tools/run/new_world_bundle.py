"""Portable initial world plus committed regional jobs, without changing producers.

SPDX-License-Identifier: AGPL-3.0-only
Trusted local CLI paths; archive contents are untrusted. No extractall, simulation,
source repinning, destination replacement, automatic resume or process-state copy.
"""
from __future__ import annotations

if __name__ == '__main__' and not __package__:
    import sys as _script_sys
    from pathlib import Path as _ScriptPath

    _script_sys.path.insert(0, str(_ScriptPath(__file__).resolve().parents[3]))

from contextlib import ExitStack, contextmanager
from functools import partial
import hashlib
from itertools import chain
import json
import os
from pathlib import Path
import secrets
import stat
import sys
import zipfile

import tectonics.tools.run.new_world as paths
from tectonics.tools.run.new_world_contract import ContractError, check_source_digest, parse_json, zip_end_record
import tectonics.tools.run.new_world_project as projects
import tectonics.tools.run.new_world_job as job

SCHEMA = 'atlas.world-bundle.v1'
RESPONSE_SCHEMA = 'atlas.world-bundle-response.v1'
# Limits where the system doesn't report free memory. Elsewhere each step is sized against what is free.
MAX_DATA = 256 << 20
MAX_MANIFEST = 2 << 20
MAX_ARCHIVE = MAX_DATA + (4 << 20)
MAX_MEMBERS = 2 + 32 * (4 + 256)
MAX_DIRECTORY = 4 << 20
ENTRY_BYTES = 712           # an estimate of one file's manifest entry while saving
FIXED = ('request.json', 'initial.json', 'prefix.json', 'status.json')
_SELF = Path(__file__).resolve()
_SELF_HASH = hashlib.sha256(_SELF.read_bytes()).hexdigest()
MESSAGES = {
    'INPUT_TOO_LARGE': 'JSON input exceeds size or structure limits.',
    'INVALID_BUNDLE': 'The combined project is damaged, inconsistent or unsupported.',
    'BUNDLE_LIMIT': 'The combined project exceeds its file, record or total size limit.',
    'BUNDLE_WORLD_MISMATCH': 'A saved run belongs to a different original world.',
    'UNSTABLE_JOB': 'Finish, pause or recover the active run before saving its checkpoint.',
    'INITIAL_INCOMPLETE': 'The run has no complete prepared checkpoint to save.',
    'FILE_EXISTS': 'The destination already exists; nothing was replaced.',
    'SOURCE_MISMATCH': 'The saved code or runtime does not match; no sources were rebound.',
    'RUN_BUSY': 'A selected run is busy; no run was cancelled or changed.',
    'INVALID_REQUEST': 'Use a supported bundle command and distinct saved run IDs.',
    'INVALID_PATH': 'Use an existing safe local parent and a new destination.',
    'UNSAFE_PATH': 'Linked or changed paths are not supported.',
    'INPUT_CHANGED': 'An input changed during the operation; it was not accepted.',
    'ENVIRONMENT_ERROR': 'Safe local staging or a required native dependency is unavailable; keep the current world.',
    'MEMORY_LIMIT': 'There is not enough free memory for this bundle.',
    'BUNDLE_FAILED': 'The local combined project operation failed; keep the current world.',
}


def _fail(code='INVALID_BUNDLE'):
    raise ContractError(code, MESSAGES[code])


def _guard():
    check_source_digest(_SELF, _SELF_HASH, MESSAGES['SOURCE_MISMATCH'])


def _entry(name, body):
    return dict(file=name, size_bytes=len(body), sha256=hashlib.sha256(body).hexdigest())


def _fallback():
    """Whether this operation uses the fixed limits; asked once, so that it can't change part-way."""
    return job._available_memory_bytes() is None


def _check_memory(estimate, fallback):
    if not fallback and estimate > job._live_memory(False):
        _fail('MEMORY_LIMIT')


@contextmanager
def _open(raw_path, maximum):
    """``maximum`` None admits a regular file of any size."""
    path, parents = paths._checked_path(os.fspath(raw_path))
    with paths._Directory(path.parent, parents) as directory:
        info = directory.inspect(path.name)
        if (paths._unsafe(info) or not stat.S_ISREG(info.st_mode) or info.st_size <= 0
                or maximum is not None and info.st_size > maximum):
            _fail('INVALID_PATH')
        flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        with os.fdopen(directory.open(path.name, flags), 'rb') as source:
            opened = os.fstat(source.fileno())
            if paths._identity(opened) != paths._identity(info):
                _fail('INPUT_CHANGED')
            yield source
            after = os.fstat(source.fileno())
            current = directory.inspect(path.name)
            if (paths._unsafe(current) or paths._identity(current) != paths._identity(opened)
                    or (after.st_size, after.st_mtime_ns) != (opened.st_size, opened.st_mtime_ns)):
                _fail('INPUT_CHANGED')
        paths._check_parents(parents)


def _record_limit(name, fallback):
    """The most bytes one of a job's own files may hold."""
    return (job.MAX_REQUEST_BYTES if name == 'request.json' and not fallback else
            job.MAX_RECORD if name == 'initial.json' or name.startswith('output-') else 65536)


def _transfer(source, target, maximum):
    """Bounded streaming, hashing the exact transferred bytes, never whole-history RAM."""
    hasher, total = hashlib.sha256(), 0
    while chunk := source.read(65536):
        total += len(chunk)
        if total > maximum:
            _fail('BUNDLE_LIMIT')
        hasher.update(chunk)
        if target is not None:
            target.write(chunk)
    return dict(size_bytes=total, sha256=hasher.hexdigest())


def _copy(source, destination, maximum):
    with _open(source, maximum) as handle, destination.open('xb') as target:
        return _transfer(handle, target, maximum)


def _publish_copy(source, destination, maximum):
    path, parents = paths._checked_path(os.fspath(destination))
    with paths._Directory(path.parent, parents) as directory:
        name = '.world-import-' + secrets.token_hex(16) + '.tmp'
        fd = directory.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0))
        identity = paths._identity(os.fstat(fd))
        try:
            with os.fdopen(fd, 'wb') as output, _open(source, maximum) as handle:
                _transfer(handle, output, maximum)
                output.flush(); os.fsync(output.fileno())
            if paths._identity(directory.inspect(name)) != identity:
                _fail('UNSAFE_PATH')
            _guard()
            directory.publish(name, path.name)
        finally:
            directory.remove_owned(name, identity)


def _job_ids(values):
    if (type(values) not in (list, tuple) or len(values) > job.jobs.MAX_JOBS
            or any(type(v) is not str or not job.jobs.JOB_ID.fullmatch(v) for v in values)
            or len(set(values)) != len(values)):
        _fail('INVALID_REQUEST')
    return sorted(values)


def _json(raw):
    try:
        value = job._decoded(raw)
        if job._canonical_json(value) == raw:
            return value
    except (ValueError, RecursionError):
        pass
    _fail()


def _manifest_bounds(entries):
    """The most bytes, and '[', '{' and '"' marks, that bundle.json can hold when it lists ``entries`` files."""
    listed = min(job.jobs.MAX_JOBS, (entries - 1) // len(FIXED))
    return 256 + 64 * listed + 200 * entries, 22 + 8 * listed + 11 * entries


def _manifest_bytes(manifest, fallback):
    return job._encoded(manifest, MAX_MANIFEST) if fallback else job._canonical_json(manifest)


@contextmanager
def _saved_records():
    """A job record this bundle cannot take as saved is a damaged bundle, whichever layer found it."""
    try:
        yield
    except job.jobs.JobError as exc:
        if exc.code != 'INVALID_STATE':
            raise
        _fail()


def _validate_job(directory, world, world_entry, count, fallback, *, select_index=None, selected_out=None,
                  output_bytes=None):
    """Lock-free validator for an owned snapshot of ``count`` outputs; never prepare or evaluate.

    A job made by other code or another runtime is admitted with its original
    bindings and can be continued by the build now loaded; saving, loading and inspecting it
    never rebind it. Every saved sources record must have the native evolution shape: the job's own readers
    check that here (``strict``), once each. Each output is decoded once, by the prefix check: its
    scientific check runs there and its verdict is held until the initial record has been checked, as before.
    ``selected_out['result']`` receives output ``select_index`` (-1 for the last) when a caller asks for one.
    ``output_bytes`` is for ``job._prefix``.
    """
    with _saved_records():
        request, request_sha = job._request(directory, strict=True, fallback=fallback)
    if request['input'] != {k: world_entry[k] for k in ('size_bytes', 'sha256')}:
        _fail('BUNDLE_WORLD_MISMATCH')
    initial, initial_bytes = job._json(directory / 'initial.json', job.MAX_RECORD)
    backend = job._backend()
    failed = []          # the first output whose scientific check fails (None) or raises (the exception)
    output_ids = []

    def inspect(position, output):
        result = output['result']
        output_ids.append(result['output_id'])
        if not failed:
            try:
                scientific = {k:v for k,v in result.items() if k not in ('output_id', 'accounted_workspace_peak_bytes')}
                if (backend._digest(scientific) != result['output_id']
                        or result.get('schema') != backend.OUTPUT_SCHEMA or result.get('method') != backend.METHOD
                        or result.get('initial_id') != initial['initial_id']
                        or result.get('project_id') != initial['project_id']
                        or result.get('elapsed_s') != output['elapsed_s']
                        or result.get('time_s') != initial['native_input']['epoch_time_s'] + output['elapsed_s']
                        or any(result.get(k) != initial['native_input'][k]
                               for k in ('frame_id','epoch_id','datum_id'))):
                    failed.append(None)
            except (MemoryError, RecursionError):
                raise
            except Exception as exc:
                failed.append(exc.with_traceback(None))     # no frames kept: they would hold this record
        if selected_out is not None and position == (count - 1 if select_index == -1 else select_index):
            selected_out['result'] = result
    with _saved_records():
        prefix, writer = job._prefix(directory, request, request_sha, count, on_output=inspect,
                                     output_bytes=output_bytes)
    if (hashlib.sha256(initial_bytes).hexdigest() != prefix['initial_sha256']
            or request['schedule_s'][-1] > initial['max_elapsed_s']):
        _fail()
    for key in ('project_id', 'atlas_id', 'structure_id', 'motion_id'):
        if initial.get(key) != world.manifest.get(key) or initial.get(key) is None:
            _fail('BUNDLE_WORLD_MISMATCH')
    if initial.get('plan_id') != world.manifest['plan']['plan_id']:
        _fail('BUNDLE_WORLD_MISMATCH')
    # The stored definition is checked as saved and no physics owner is constructed. Its binding is the
    # evolution part of the build the records say prepared it. Its identity, schema, horizon and support law are
    # the evolution adapter's own check, run once; a definition that check refuses is a damaged bundle.
    with _saved_records():
        job._prepared_by(initial, prefix, request)
    if type(initial.get('native_input')) is not dict or type(initial.get('support')) is not dict:
        _fail()
    try:
        backend.check_initial(initial)
    except ContractError as exc:
        if exc.code != 'EVOLUTION_REFUSED':
            raise
        _fail()
    if failed:
        if failed[0] is not None:
            raise failed[0]
        _fail()
    with _saved_records():
        state = job._state(directory, strict=True)
    if state['state'] in job.ACTIVE:
        _fail('UNSTABLE_JOB')
    if (state.get('producer_id') != job.PRODUCER
            or type(state.get('completed_outputs')) is not int or type(state.get('total_outputs')) is not int
            or state.get('completed_outputs') != count
            or state.get('total_outputs') != len(request['schedule_s'])
            or (state['state'] == 'completed' and count != len(request['schedule_s']))):
        _fail()
    for key in ('computed_outputs', 'restored_outputs'):
        if type(state.get(key)) is not int or not 0 <= state[key] <= count:
            _fail()
    if state['computed_outputs'] + state['restored_outputs'] != count:
        _fail('UNSTABLE_JOB')
    if (type(state.get('timings')) is not dict or set(state['timings']) !=
            {'prepare_s','physics_s','store_s','restore_s','elapsed_s'}
            or any(type(v) not in (int, float) or not 0 <= v <= sys.float_info.max
                   for v in state['timings'].values())):
        _fail()
    error = state.get('error')
    if error is not None and (type(error) is not dict or set(error) != {'code','message'}
            or error['code'] not in job.MESSAGES or error['message'] != job.MESSAGES[error['code']]):
        _fail()
    answer = dict(job_id=directory.name, producer_id=job.PRODUCER, state=state['state'],
        attempt=state['attempt'], completed_outputs=count, total_outputs=len(request['schedule_s']),
        requested_elapsed_s=request['schedule_s'], output_ids=output_ids,
        continuation_compatible=True, continuation_refusal=None,
        attempts_remaining=job.MAX_ATTEMPTS-state['attempt'], error=error)
    # The latest writer by the committed files, as in the job's own status: present only when it is not the
    # request's build. Each output's own record says which build wrote it.
    job._label(answer, request, writer)
    return answer


def _summary(manifest, world, states, sources=None):
    """``sources`` is the build reading the bundle, given once when it holds jobs."""
    answer = dict(kind='combined' if manifest else 'initial-only',
        bundle_id=None if manifest is None else manifest['bundle_id'],
        project_id=world.manifest['project_id'], title=world.manifest['title'],
        status='WORKING NON-CANON', jobs=states, generated_on_open=False,
        world_file='world.atlas', jobs_directory='jobs')
    if sources is not None:
        answer['current_sources'] = sources
    return answer


def _ready_ram(states):
    """An estimate of the memory needed to encode ready.json, which repeats every job's requested times and output
    IDs: 80 and 72 bytes each, plus each job's other fields and sources, held once as text and once as bytes."""
    return 2 * (80 * sum(len(state['requested_elapsed_s']) for state in states)
                + 72 * sum(len(state['output_ids']) for state in states)
                + (job.MAX_SOURCES + 4096) * (len(states) + 1))


def _new_archive(raw_path, staged, manifest, fallback):
    path, parents = paths._checked_path(os.fspath(raw_path))
    with paths._Directory(path.parent, parents) as directory:
        name = '.world-bundle-' + secrets.token_hex(16) + '.tmp'
        fd = directory.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0))
        identity = paths._identity(os.fstat(fd))
        try:
            with os.fdopen(fd, 'w+b') as handle:
                with zipfile.ZipFile(handle, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                    archive.writestr('bundle.json', _manifest_bytes(manifest, fallback))
                    for entry in chain([manifest['world']], *(item['files'] for item in manifest['jobs'])):
                        archive.write(staged / entry['file'], entry['file'])
                size = handle.tell()
                if fallback and size > MAX_ARCHIVE:
                    _fail('BUNDLE_LIMIT')
                handle.flush(); os.fsync(handle.fileno())
            _guard()
            if paths._identity(directory.inspect(name)) != identity:
                _fail('UNSAFE_PATH')
            try:
                directory.publish(name, path.name)
            except FileExistsError:
                _fail('FILE_EXISTS')
        finally:
            directory.remove_owned(name, identity)
    return size


def save_bundle(raw_path, world_path, *, jobs_root=None, job_ids=()):
    _guard()
    destination, _ = paths._checked_path(os.fspath(raw_path))
    if destination.exists() or destination.is_symlink():
        _fail('FILE_EXISTS')
    ids = _job_ids(job_ids)
    if ids and jobs_root is None:
        _fail('INVALID_REQUEST')
    fallback = _fallback()
    with projects._temporary_directory('atlas-bundle-') as staged:
        world_entry = dict(file='world.atlas', **_copy(world_path, staged/'world.atlas', projects.MAX_PROJECT))
        world = projects.load_project(staged/'world.atlas')
        sources = job._sources(job._backend()) if ids else None
        records, states = [], []
        total, members = world_entry['size_bytes'], 2       # bundle.json and the world
        for ident in ids:
            _, source = job.jobs._paths(jobs_root, ident)
            target = staged / 'jobs' / ident
            target.mkdir(parents=True)
            with job.jobs._lock(source/'worker.lock'):
                if not (source/'initial.json').exists() or not (source/'prefix.json').exists():
                    _fail('INITIAL_INCOMPLETE')
                count = job._output_count(source, job._state(source)['completed_outputs'])
                members += len(FIXED) + count
                if fallback and members > MAX_MEMBERS:
                    _fail('BUNDLE_LIMIT')
                _check_memory(ENTRY_BYTES * (len(FIXED) + count), fallback)
                with _open(source/'input.atlas', projects.MAX_PROJECT) as handle:
                    if _transfer(handle, None, projects.MAX_PROJECT) != {k:world_entry[k] for k in ('size_bytes','sha256')}:
                        _fail('BUNDLE_WORLD_MISMATCH')
                entries = []
                for name in chain(FIXED, (f'output-{i:04d}.json' for i in range(count))):
                    info = _copy(source/name, target/name, _record_limit(name, fallback))
                    total += info['size_bytes']
                    if fallback and total > MAX_DATA:
                        _fail('BUNDLE_LIMIT')
                    entries.append(dict(file=f'jobs/{ident}/{name}', **info))
                states.append(_validate_job(target, world, world_entry, count, fallback))
            records.append(dict(job_id=ident, files=entries))
        if ids and job._sources(job._backend()) != sources:
            _fail('SOURCE_MISMATCH')
        manifest = dict(schema=SCHEMA, status='WORKING NON-CANON', project_id=world.manifest['project_id'],
                        world=world_entry, jobs=records)
        # bundle.json as text and as bytes, once for its own ID and once in the archive, which also lists its members.
        encoded = 2 * _manifest_bounds(members - 1)[0]
        _check_memory(encoded, fallback)
        manifest['bundle_id'] = hashlib.sha256(_manifest_bytes(manifest, fallback)).hexdigest()
        answer = _summary(manifest, world, states, sources)
        _check_memory(encoded + 512 * members, fallback)
        size = _new_archive(raw_path, staged, manifest, fallback)
        return dict(answer, archive_bytes=size,
            stored_world_copies=1, avoided_frozen_world_copies=len(ids))


def _manifest(archive, entry_count, fallback):
    _check_memory(archive.getinfo('bundle.json').file_size, fallback)
    raw = archive.read('bundle.json')
    marks = job._check_json_marks(raw, _manifest_bounds(entry_count)[1], _fail)
    _check_memory(job._estimate_json_ram(raw, marks), fallback)
    manifest = _json(raw)
    if (type(manifest) is not dict or set(manifest) != {'schema','status','project_id','world','jobs','bundle_id'}
            or manifest['schema'] != SCHEMA or manifest['status'] != 'WORKING NON-CANON'
            or not job._hex(manifest['project_id']) or not job._hex(manifest['bundle_id'])
            or manifest['bundle_id'] != hashlib.sha256(job._canonical_json(
                {k:v for k,v in manifest.items() if k != 'bundle_id'})).hexdigest()
            or type(manifest['world']) is not dict or manifest['world'].get('file') != 'world.atlas'
            or type(manifest['jobs']) is not list):
        _fail()
    ids = _job_ids([j.get('job_id') if type(j) is dict else None for j in manifest['jobs']])
    if ids != [j['job_id'] for j in manifest['jobs']]:
        _fail()
    entries, total = [manifest['world']], 0
    for item in manifest['jobs']:
        if set(item) != {'job_id','files'} or type(item['files']) is not list or len(item['files']) < 4:
            _fail()
        names = [*FIXED, *(f'output-{i:04d}.json' for i in range(len(item['files'])-4))]
        if [e.get('file') if type(e) is dict else None for e in item['files']] != [f"jobs/{item['job_id']}/{n}" for n in names]:
            _fail()
        entries.extend(item['files'])
    for entry in entries:
        if type(entry) is not dict or set(entry) != {'file','size_bytes','sha256'}:
            _fail()
        name = entry['file'].split('/')[-1]
        maximum = projects.MAX_PROJECT if entry['file'] == 'world.atlas' else _record_limit(name, fallback)
        if (not job._hex(entry['sha256']) or type(entry['size_bytes']) is not int
                or not 0 < entry['size_bytes'] <= maximum):
            _fail('BUNDLE_LIMIT')
        total += entry['size_bytes']
    if fallback and total > MAX_DATA:
        _fail('BUNDLE_LIMIT')
    return manifest, entries


@contextmanager
def _archive_errors():
    """Translate container-parser failures, not filesystem or environment failures."""
    try:
        yield
    except (zipfile.BadZipFile, EOFError, NotImplementedError, UnicodeDecodeError):
        _fail('INVALID_BUNDLE')


def _read_into(raw_path, staged, fallback, *, unpack=False, select=None, selected_out=None):
    """``select`` is ``(job_id, index)``: that job's output lands in ``selected_out['result']``. The last value
    returned is the reading build's sources, or None for a bundle without jobs. Unless ``unpack``, outputs are not
    written to ``staged``: each is read and checked from the archive, one at a time, which stays open meanwhile."""
    def output_bytes(files, index):
        entry = files[len(FIXED) + index]
        with _archive_errors():
            body = archive.read(entry['file'])      # its size already matches the list
        digest = hashlib.sha256(body).hexdigest()
        if digest != entry['sha256']:
            _fail()
        return body, digest

    _guard()
    with ExitStack() as opened:
        handle = opened.enter_context(_open(raw_path, MAX_ARCHIVE if fallback else None))
        with _archive_errors():
            # Check the declared central-directory byte span and disk numbers before ZipFile parses directory entries;
            # infolist() below remains the member-list check. The declared entry count can be false, so memory is
            # sized by the span alone: parsed entries measured at most 10.7 times its bytes.
            end = zip_end_record(handle)
            if (end is None or end.disk_number != 0 or end.disk_start != 0
                    or fallback and (end.entries_total > MAX_MEMBERS or end.directory_size > MAX_DIRECTORY)):
                _fail('BUNDLE_LIMIT')
            _check_memory(12 * end.directory_size, fallback)
            handle.seek(0)
            archive = opened.enter_context(zipfile.ZipFile(handle))
            infos = archive.infolist()
            names = {i.filename for i in infos}
            if len(names) != len(infos) or fallback and len(infos) > MAX_MEMBERS:
                _fail()
            if names == {'project.json','arrays.sqlite'}:
                manifest, entries = None, None
            else:
                if 'bundle.json' not in names:
                    _fail()
                manifest_limit = MAX_MANIFEST if fallback else _manifest_bounds(len(infos) - 1)[0]
                for info in infos:
                    mode = stat.S_IFMT(info.external_attr >> 16)
                    if (info.compress_type != zipfile.ZIP_STORED or info.flag_bits & 1 or info.is_dir()
                            or mode not in (0,stat.S_IFREG) or info.file_size != info.compress_size
                            or not 0 < info.file_size <= (manifest_limit if info.filename == 'bundle.json' else projects.MAX_PROJECT)):
                        _fail()
                manifest, entries = _manifest(archive, len(infos) - 1, fallback)
                if names != {'bundle.json', *(e['file'] for e in entries)}:
                    _fail()
                for entry in entries:
                    info = archive.getinfo(entry['file'])
                    if info.file_size != entry['size_bytes']:
                        _fail()
                    if not unpack and '/output-' in entry['file']:
                        continue
                    target = staged/entry['file']
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info) as source, target.open('xb') as output:
                        found = _transfer(source, output, entry['size_bytes'])
                    if found != {k:entry[k] for k in ('size_bytes','sha256')}:
                        _fail()
        if manifest is None:
            handle.seek(0)
            with (staged/'world.atlas').open('xb') as output:
                found = _transfer(handle, output, projects.MAX_PROJECT)
            world_entry = dict(file='world.atlas', **found)
        else:
            world_entry = manifest['world']
        if unpack:
            opened.close()
        world = projects.load_project(staged/'world.atlas')
        if manifest is not None and world.manifest['project_id'] != manifest['project_id']:
            _fail('BUNDLE_WORLD_MISMATCH')
        states, sources = [], None
        if manifest is not None and manifest['jobs']:
            sources = job._sources(job._backend())
            for item in manifest['jobs']:
                directory = staged/'jobs'/item['job_id']
                wanted = (dict(select_index=select[1], selected_out=selected_out)
                          if select is not None and item['job_id'] == select[0] else {})
                states.append(_validate_job(directory, world, world_entry, len(item['files']) - 4, fallback,
                    output_bytes=None if unpack else partial(output_bytes, item['files']), **wanted))
            if job._sources(job._backend()) != sources:
                _fail('SOURCE_MISMATCH')
        _guard()
        return manifest, world, states, sources


def inspect_bundle(raw_path):
    with projects._temporary_directory('atlas-bundle-read-') as staged:
        return _summary(*_read_into(raw_path, staged, _fallback()))


def read_bundle_output(raw_path, job_id, index=-1):
    """Return an integrity-checked saved result, whichever build saved it. This is inspection only."""
    _job_ids([job_id])
    if type(index) is not int or index < -1:
        _fail('INVALID_REQUEST')
    with projects._temporary_directory('atlas-bundle-read-') as staged:
        captured = {}
        _, _, states, _ = _read_into(raw_path, staged, _fallback(), select=(job_id, index), selected_out=captured)
        state = next((s for s in states if s['job_id'] == job_id), None)
        if state is None or not state['completed_outputs'] or index >= state['completed_outputs']:
            _fail('INVALID_REQUEST')
        selected = state['completed_outputs'] - 1 if index == -1 else index
        return dict(job=state, index=selected, result=captured['result'], generated_on_open=False)


def load_bundle(raw_path, new_directory):
    """Validate first; publish into an exclusively created managed directory.

    ready.json is last. Callers adopt the new world only after successful return.
    Failed publication removes only our unchanged owned files/empty directories;
    it never recursively deletes an arbitrary destination or changes old worlds.
    """
    target, parents = paths._checked_path(os.fspath(new_directory))
    if target.exists() or target.is_symlink():
        _fail('FILE_EXISTS')
    with projects._temporary_directory('atlas-bundle-read-') as staged:
        fallback = _fallback()
        manifest, world, states, sources = _read_into(raw_path, staged, fallback, unpack=True)
        answer = _summary(manifest, world, states, sources)
        _check_memory(_ready_ram(states), fallback)
        ready = job._canonical_json(answer)
        # What undoing a failed load needs to remember: each file and folder, and each job's copy of the world.
        if manifest:
            _check_memory(400 * (3 + sum(len(item['files']) + 2 for item in manifest['jobs'])), fallback)
        owned_files, owned_dirs = [], []
        def folder(path):
            path.mkdir()
            owned_dirs.append((path, paths._identity(path.lstat())))
        def publish(source, destination, limit):
            # Publication is exclusive and fsynced. A single source archive is
            # copied into each job's native frozen-input slot on restoration.
            _publish_copy(source, destination, limit)
            info = destination.lstat()
            owned_files.append((destination, (paths._identity(info), info.st_size, info.st_mtime_ns)))
        try:
            paths._check_parents(parents)
            folder(target)
            folder(target/'jobs')
            publish(staged/'world.atlas', target/'world.atlas', projects.MAX_PROJECT)
            if manifest:
                for item in manifest['jobs']:
                    destination = target/'jobs'/item['job_id']
                    folder(destination)
                    for entry in item['files']:
                        publish(staged/entry['file'], target/entry['file'], entry['size_bytes'])
                    publish(staged/'world.atlas', destination/'input.atlas', projects.MAX_PROJECT)
            _guard()
            job._publish(target/'ready.json', ready)
        except BaseException:
            for path, expected in reversed(owned_files):
                try:
                    paths._check_parents(parents)
                    # Do not follow a replaced ancestor during rollback.
                    for folder_path, folder_identity in owned_dirs:
                        folder_info = folder_path.lstat()
                        if (paths._unsafe(folder_info) or not stat.S_ISDIR(folder_info.st_mode)
                                or paths._identity(folder_info) != folder_identity):
                            _fail('UNSAFE_PATH')
                    info = path.lstat()
                    if not paths._unsafe(info) and (paths._identity(info),info.st_size,info.st_mtime_ns) == expected:
                        path.unlink()
                except (OSError, ContractError):
                    pass
            for path, identity in reversed(owned_dirs):
                try:
                    paths._check_parents(parents)
                    # _checked_path rejects a substituted symlink/reparse parent.
                    paths._checked_path(os.fspath(path))
                    info = path.lstat()
                    if not paths._unsafe(info) and paths._identity(info) == identity:
                        path.rmdir()  # Refuses unexpected contents; never recursive.
                except (OSError, ContractError):
                    pass
            raise
    return answer


def _refusal(exc):
    code = getattr(exc, 'code', None)
    if code not in MESSAGES:
        code = ('FILE_EXISTS' if isinstance(exc, FileExistsError) else
                'MEMORY_LIMIT' if isinstance(exc, MemoryError) else 'BUNDLE_FAILED')
    return dict(schema=RESPONSE_SCHEMA,status='error',error=dict(code=code,message=MESSAGES[code])), 2


def response(argv, stdin):
    try:
        if not argv or len(argv[1:]) % 2:
            _fail('INVALID_REQUEST')
        action, flags = argv[0], argv[1:]
        values = dict(zip(flags[::2],flags[1::2], strict=True))
        if len(values)*2 != len(flags):
            _fail('INVALID_REQUEST')
        if action == 'save' and set(values) in ({'--file','--world'}, {'--file','--world','--root'}):
            body = parse_json(stdin.read(65537))
            if type(body) is not dict or set(body) != {'job_ids'}:
                _fail('INVALID_REQUEST')
            result = save_bundle(values['--file'], values['--world'], jobs_root=values.get('--root'), job_ids=body['job_ids'])
        elif action == 'load' and set(values) == {'--file','--directory'}:
            result = load_bundle(values['--file'], values['--directory'])
        elif action == 'inspect' and set(values) == {'--file'}:
            result = inspect_bundle(values['--file'])
        elif action == 'result' and set(values) in ({'--file', '--job'}, {'--file', '--job', '--index'}):
            try:
                index = int(values.get('--index', '-1'))
            except ValueError:
                _fail('INVALID_REQUEST')
            result = read_bundle_output(values['--file'], values['--job'], index)
        else:
            _fail('INVALID_REQUEST')
        return dict(schema=RESPONSE_SCHEMA, status='ok', data=result), 0
    except Exception as exc:
        return _refusal(exc)


def main(argv=None):
    return job._reply(*response(sys.argv[1:] if argv is None else argv, sys.stdin.buffer), _refusal)


if __name__ == '__main__':
    raise SystemExit(main())
