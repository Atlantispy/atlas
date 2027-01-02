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
import os
import secrets
import shutil
import stat
import sys
import zipfile

import tectonics.tools.run.new_world as paths
from tectonics.tools.run.new_world_contract import ContractError, _hex, parse_json, zip_end_record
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
MESSAGES = {
    'INPUT_TOO_LARGE': 'JSON input exceeds size or structure limits.',
    'INVALID_BUNDLE': 'The combined project is damaged, inconsistent or unsupported.',
    'BUNDLE_LIMIT': 'The combined project exceeds its file, record or total size limit.',
    'BUNDLE_WORLD_MISMATCH': 'A saved run belongs to a different original world.',
    'UNSTABLE_JOB': 'Finish, pause or recover the active run before saving its checkpoint.',
    'INITIAL_INCOMPLETE': 'The run has no complete prepared checkpoint to save.',
    'FILE_EXISTS': 'The destination already exists; nothing was replaced.',
    'RUN_BUSY': 'A selected run is busy; no run was cancelled or changed.',
    'INVALID_REQUEST': 'Use a supported bundle command and distinct saved run IDs.',
    'INVALID_PATH': 'Use an existing safe local parent and a new destination.',
    'UNSAFE_PATH': 'Linked or changed paths are not supported.',
    'ENVIRONMENT_ERROR': 'Safe local staging or a required native dependency is unavailable; keep the current world.',
    'MEMORY_LIMIT': 'There is not enough free memory for this bundle.',
    'BUNDLE_FAILED': 'The local combined project operation failed; keep the current world.',
}


def _fail(code='INVALID_BUNDLE'):
    raise ContractError(code, MESSAGES[code])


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
        if paths._unsafe(info) or not stat.S_ISREG(info.st_mode):
            _fail('INVALID_PATH')
        flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        with os.fdopen(directory.open(path.name, flags), 'rb') as source:
            opened = os.fstat(source.fileno())
            if paths._identity(opened) != paths._identity(info):
                _fail('UNSAFE_PATH')
            if opened.st_size <= 0 or (maximum is not None and opened.st_size > maximum):
                _fail('INVALID_PATH')
            yield source
        paths._check_parents(parents)


def _record_limit(name, fallback):
    """The most bytes one of a job's own files may hold."""
    return (job.MAX_REQUEST_BYTES if name == 'request.json' and not fallback else
            job.MAX_RECORD if name == 'initial.json' or name.startswith('output-') else 65536)


def _transfer(source, target, maximum, *, digest=True):
    """Bounded streaming, never whole-history RAM; skips SHA-256 when ``digest`` is False."""
    hasher, total = hashlib.sha256() if digest else None, 0
    while chunk := source.read(65536):
        total += len(chunk)
        if total > maximum:
            _fail('BUNDLE_LIMIT')
        if hasher is not None:
            hasher.update(chunk)
        target.write(chunk)
    return dict(size_bytes=total, sha256=hasher.hexdigest()) if hasher is not None else total


def _copy(handle, destination, maximum):
    with destination.open('xb') as target:
        return _transfer(handle, target, maximum)


def _publish_copy(source, destination):
    path, parents = paths._checked_path(os.fspath(destination))
    with paths._Directory(path.parent, parents) as directory:
        name = '.world-import-' + secrets.token_hex(16) + '.tmp'
        fd = directory.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0))
        identity = paths._identity(os.fstat(fd))
        try:
            with os.fdopen(fd, 'wb') as output, source.open('rb') as handle:
                shutil.copyfileobj(handle, output, 65536)
                output.flush(); os.fsync(output.fileno())
            if paths._identity(directory.inspect(name)) != identity:
                _fail('UNSAFE_PATH')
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
        return job._decoded(raw)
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
def _received_records():
    """A received record this reader can't use makes a damaged bundle, whichever layer found it."""
    try:
        yield
    except ContractError as exc:
        if exc.code != 'INVALID_CONTRACT':
            raise
        _fail()
    except job.jobs.JobError as exc:
        if exc.code != 'INVALID_STATE':
            raise
        _fail()
    except (AttributeError, IndexError, KeyError, TypeError):
        _fail()


def _job_summary(directory, request, state, count, *, select_index=None, selected_out=None,
                 output_bytes=None, check=None):
    """The public summary of a job with ``count`` outputs. ``output_bytes(index)`` supplies an output that isn't in
    the folder; ``selected_out['result']`` receives output ``select_index`` (-1 for the last). When ``check`` is
    ``(request_sha, initial_sha, initial, initial_id, backend)``, received format/linkage and retained summary
    bounds are enforced."""
    prefix = _json((directory / 'prefix.json').read_bytes())
    if check is not None:
        request_sha, initial_sha, initial, initial_id, backend = check
        if (type(prefix) is not dict
                or prefix.get('schema') not in (job.PREFIX_SCHEMA, job.LEGACY_PREFIX_SCHEMA)
                or prefix.get('request_sha256') != request_sha
                or prefix.get('initial_sha256') != initial_sha):
            _fail()
    output = result = None
    output_ids = []
    for index in range(count):
        output = result = None  # release the previous record and its result before decoding the next
        output = _json((directory / f'output-{index:04d}.json').read_bytes() if output_bytes is None
                       else output_bytes(index))
        result = output['result']
        if check is not None:
            if (type(output) is not dict or type(result) is not dict
                    or output.get('schema') != job.OUTPUT_SCHEMA
                    or result.get('schema') != backend.OUTPUT_SCHEMA
                    or result.get('method') != backend.METHOD
                    or output.get('request_sha256') != request_sha
                    or output.get('initial_sha256') != initial_sha
                    or type(output.get('index')) is not int or output['index'] != index
                    or type(output.get('elapsed_s')) not in (int, float)
                    or output['elapsed_s'] != request['schedule_s'][index]
                    or result.get('initial_id') != initial_id
                    or result.get('project_id') != initial['project_id']
                    or type(result.get('elapsed_s')) not in (int, float)
                    or result['elapsed_s'] != output['elapsed_s']):
                _fail()
            _hex(result.get('output_id'), 64, 'Output identity')
        output_ids.append(result['output_id'])
        if selected_out is not None and index == (count - 1 if select_index == -1 else select_index):
            selected_out['result'] = result
    error = state.get('error')
    if check is not None and error is not None:
        if (type(error) is not dict or set(error) != {'code', 'message'}
                or type(error['code']) is not str or type(error['message']) is not str
                or len(error['code']) > 64 or len(error['message']) > 512):
            _fail()
    answer = dict(job_id=directory.name, producer_id=job.PRODUCER, state=state['state'],
        attempt=state['attempt'], completed_outputs=count, total_outputs=len(request['schedule_s']),
        requested_elapsed_s=request['schedule_s'], output_ids=output_ids,
        continuation_compatible=True, continuation_refusal=None,
        attempts_remaining=job.MAX_ATTEMPTS - state['attempt'], error=error)
    job._label(answer, request, job._latest_writer(request, prefix, output))
    if check is not None and 'continued_sources' in answer:
        writer = answer['continued_sources']
        if type(writer) is not dict or len(job._canonical_json(writer)) > job.MAX_SOURCES:
            _fail()
    return answer


def _summary(manifest, world, states, sources=None):
    """``sources`` is the build reading the bundle, given once when it holds jobs."""
    answer = dict(kind='combined' if manifest else 'initial-only',
        bundle_id=None if manifest is None else manifest['bundle_id'],
        project_id=world['project_id'], title=world['title'],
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
    destination, _ = paths._checked_path(os.fspath(raw_path))
    if destination.exists() or destination.is_symlink():
        _fail('FILE_EXISTS')
    ids = _job_ids(job_ids)
    if ids and jobs_root is None:
        _fail('INVALID_REQUEST')
    fallback = _fallback()
    with projects._temporary_directory('atlas-bundle-') as staged:
        with _open(world_path, projects.MAX_PROJECT) as handle:
            world_id = _copy(handle, staged/'world.atlas', projects.MAX_PROJECT)
        world_entry = dict(file='world.atlas', **world_id)
        with (staged/'world.atlas').open('rb') as handle:
            world = projects._read_archive(handle)
        sources = None
        if ids:
            projects._native()
            sources = job._sources(job._backend())
        records, states = [], []
        total, members = world_entry['size_bytes'], 2       # bundle.json and the world
        for ident in ids:
            _, source = job.jobs._paths(jobs_root, ident)
            target = staged / 'jobs' / ident
            target.mkdir(parents=True)
            with job.jobs._lock(source/'worker.lock'):
                if not (source/'initial.json').exists() or not (source/'prefix.json').exists():
                    _fail('INITIAL_INCOMPLETE')
                state = job._state(source)
                count = job._output_count(source, state['completed_outputs'])
                if state['state'] in job.ACTIVE or state['completed_outputs'] != count:
                    _fail('UNSTABLE_JOB')
                members += len(FIXED) + count
                if fallback and members > MAX_MEMBERS:
                    _fail('BUNDLE_LIMIT')
                _check_memory(ENTRY_BYTES * (len(FIXED) + count), fallback)
                request = job._read_admitted_request(source, fallback,
                                                     on_fallback=lambda: _fail('BUNDLE_LIMIT'))
                if request['input'] != world_id:
                    _fail('BUNDLE_WORLD_MISMATCH')
                entries = []
                for name in chain(FIXED, (f'output-{i:04d}.json' for i in range(count))):
                    with (source/name).open('rb') as handle:
                        info = _copy(handle, target/name, _record_limit(name, fallback))
                    total += info['size_bytes']
                    if fallback and total > MAX_DATA:
                        _fail('BUNDLE_LIMIT')
                    entries.append(dict(file=f'jobs/{ident}/{name}', **info))
                states.append(_job_summary(target, request, state, count))
            records.append(dict(job_id=ident, files=entries))
        manifest = dict(schema=SCHEMA, status='WORKING NON-CANON', project_id=world['project_id'],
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
    files = ['world.atlas']
    with _received_records():
        if (manifest['schema'] != SCHEMA or manifest['world']['file'] != 'world.atlas'
                or not {'bundle_id', 'project_id'} <= manifest.keys()):
            _fail()
        _hex(manifest['bundle_id'], 64, 'Bundle identity')
        _hex(manifest['project_id'], 64, 'Project identity')
        _job_ids([item['job_id'] for item in manifest['jobs']])
        for item in manifest['jobs']:
            names = chain(FIXED, (f'output-{i:04d}.json' for i in range(len(item['files']) - len(FIXED))))
            expected = [f"jobs/{item['job_id']}/{name}" for name in names]
            if [entry['file'] for entry in item['files']] != expected:
                _fail()
            files += expected
    return manifest, files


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
        with _archive_errors():
            return archive.read(files[len(FIXED) + index]['file'])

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
                manifest, files = None, None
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
                manifest, files = _manifest(archive, len(infos) - 1, fallback)
                if names != {'bundle.json', *files}:
                    _fail()
                # The ZIP's own sizes: what the sender's list says is never used.
                sizes = {info.filename: info.file_size for info in infos if info.filename != 'bundle.json'}
                if (any(size > _record_limit(name.split('/')[-1], fallback)
                        for name, size in sizes.items() if name != 'world.atlas')
                        or fallback and sum(sizes.values()) > MAX_DATA):
                    _fail('BUNDLE_LIMIT')
                world_id = None
                for name in files:
                    if not unpack and '/output-' in name:
                        continue
                    target = staged/name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(name) as source, target.open('xb') as output:
                        if name == 'world.atlas' and manifest['jobs']:
                            world_id = _transfer(source, output, projects.MAX_PROJECT)
                        else:
                            shutil.copyfileobj(source, output, 65536)
        if manifest is None:
            if os.fstat(handle.fileno()).st_size > projects.MAX_PROJECT:
                _fail('BUNDLE_LIMIT')
            handle.seek(0)
            with (staged/'world.atlas').open('xb') as output:
                _transfer(handle, output, projects.MAX_PROJECT, digest=False)
        if unpack:
            opened.close()
        with (staged/'world.atlas').open('rb') as container:
            world = projects._read_archive(container)
        states, sources = [], None
        if manifest is not None:
            if world['project_id'] != manifest['project_id']:
                _fail('BUNDLE_WORLD_MISMATCH')
        if manifest is not None and manifest['jobs']:
            projects._native()
            backend = job._backend()
            sources = job._sources(backend)
            for item in manifest['jobs']:
                directory = staged/'jobs'/item['job_id']
                wanted = (dict(select_index=select[1], selected_out=selected_out)
                          if select is not None and item['job_id'] == select[0] else {})
                count = len(item['files']) - len(FIXED)
                with _received_records():
                    request, request_sha = job._received_request(directory, fallback)
                    initial_body = (directory/'initial.json').read_bytes()
                    initial = _json(initial_body)
                    initial_sha = job._sha(initial_body)
                    del initial_body
                    if (type(initial) is not dict or initial.get('schema') != backend.SCHEMA
                            or initial.get('method') != backend.METHOD):
                        _fail()
                    initial_id = _hex(initial.get('initial_id'), 64, 'initial state id')
                    support = initial['support']
                    if (type(support) is not dict or support.get('method') != 'dry-local-Airy-change-v1'
                            or type(support.get('elastic_rigidity_nm')) not in (int, float)
                            or support['elastic_rigidity_nm'] != 0.
                            or type(support.get('fill_density_kg_m3')) not in (int, float)
                            or support['fill_density_kg_m3'] != 0.):
                        _fail()
                    if (request['input'] != world_id
                            or any(initial.get(k) != world.get(k) or initial.get(k) is None
                                   for k in ('project_id', 'atlas_id', 'structure_id', 'motion_id'))
                            or initial.get('plan_id') != world['plan']['plan_id']):
                        _fail('BUNDLE_WORLD_MISMATCH')
                    horizon = initial['max_elapsed_s']
                    native_input = initial['native_input']
                    work = native_input['max_work_bytes']
                    if (type(horizon) not in (int, float) or not 0 < horizon <= sys.float_info.max
                            or type(native_input['max_elapsed_s']) not in (int, float)
                            or native_input['max_elapsed_s'] != horizon
                            or request['schedule_s'][-1] > horizon
                            or type(work) is not int or not (1 << 20) <= work <= (8 << 30)):
                        _fail()
                    state = _json((directory/'status.json').read_bytes())
                    if type(state) is not dict or state.get('schema') != job.SCHEMA:
                        _fail()
                    if state['state'] in job.ACTIVE:
                        _fail('UNSTABLE_JOB')
                    total = len(request['schedule_s'])
                    if (state['state'] not in job.STATES
                            or state.get('job_id') != item['job_id']
                            or type(state['attempt']) is not int or not 1 <= state['attempt'] <= job.MAX_ATTEMPTS
                            or count > total
                            or type(state['completed_outputs']) is not int or state['completed_outputs'] != count
                            or type(state['total_outputs']) is not int or state['total_outputs'] != total
                            or (state['state'] == 'completed' and count != total)
                            or type(state['restored_outputs']) is not int or not 0 <= state['restored_outputs'] <= count
                            or type(state['computed_outputs']) is not int
                            or state['computed_outputs'] + state['restored_outputs'] != count):
                        _fail()
                    if 'continued_sources' in state:
                        carried = state['continued_sources']
                        if type(carried) is not dict or len(job._canonical_json(carried)) > job.MAX_SOURCES:
                            _fail()
                    states.append(_job_summary(directory, request, state, count,
                        output_bytes=None if unpack else partial(output_bytes, item['files']),
                        check=(request_sha, initial_sha, initial, initial_id, backend), **wanted))
        return manifest, world, states, sources


def inspect_bundle(raw_path):
    with projects._temporary_directory('atlas-bundle-read-') as staged:
        return _summary(*_read_into(raw_path, staged, _fallback()))


def read_bundle_output(raw_path, job_id, index=-1):
    """Return a saved result from a checked bundle, whichever build saved it. This is inspection only."""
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
        def publish(source, destination):
            # Publication is exclusive and fsynced. A single source archive is
            # copied into each job's native frozen-input slot on restoration.
            _publish_copy(source, destination)
            info = destination.lstat()
            owned_files.append((destination, (paths._identity(info), info.st_size, info.st_mtime_ns)))
        try:
            paths._check_parents(parents)
            folder(target)
            folder(target/'jobs')
            publish(staged/'world.atlas', target/'world.atlas')
            if manifest:
                for item in manifest['jobs']:
                    destination = target/'jobs'/item['job_id']
                    folder(destination)
                    for entry in item['files']:
                        publish(staged/entry['file'], target/entry['file'])
                    publish(staged/'world.atlas', destination/'input.atlas')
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
