"""Portable native world projects; no simulation on reopening.

SPDX-License-Identifier: AGPL-3.0-only

The ZIP container is uncompressed: native ArrayStore already compresses arrays.
Only two fixed members are read; no archive paths are extracted. This is a
trusted-local-file adapter, not a hostile concurrent-filesystem sandbox.
Layout-only saves retain the original v1 manifest. A v2 manifest adds exactly
structure_id and stores the initial structure beside the atlas in arrays.sqlite.
Legacy v1 projects never acquire invented crust or thermal fields on reopening.
Version 3 adds motion_id only when native structure and motion are both present;
its complete layout report is a bounded, content-addressed native-store receipt.
Existing v3 inline reports remain readable. All versions retain the same bounded
archive/store format; no scientific report fields are truncated.
"""
from __future__ import annotations

if __name__ == '__main__' and not __package__:
    import sys as _script_sys
    from pathlib import Path as _ScriptPath

    _script_sys.path.insert(0, str(_ScriptPath(__file__).resolve().parents[3]))

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import stat
import sys
import tempfile
import zipfile

from tectonics.tools.run.new_world import _checked_path, _Directory, _identity, _unsafe, _check_parents
from tectonics.tools.run.new_world_contract import (ContractError, bounded_json_bytes, canonical_bytes, _hex, parse_json,
                                                   zip_end_record)

SCHEMA = 'atlas.new-world-project.v1'
STRUCTURE_SCHEMA = 'atlas.new-world-project.v2'
MOTION_SCHEMA = 'atlas.new-world-project.v3'
REPORT_SCHEMA = 'atlas.layout-candidate-report-reference.v1'
MAX_STORE = 64 << 20
MAX_JSON = 64 << 10
MAX_REPORT = 1 << 20
MAX_NATIVE_METADATA = 2 << 20
MAX_PROJECT = MAX_STORE + MAX_JSON + 4096
MAX_DIRECTORY = 4096  # ZIP central directory; a saved project's two records use 117 bytes.


@dataclass(frozen=True, slots=True)
class SavedProject:
    manifest: dict
    atlas: object
    structure: object | None = None
    motion: object | None = None


def _fail(message):
    raise ContractError('INVALID_PROJECT', message)


def _digest(record):
    return hashlib.sha256(canonical_bytes(record)).hexdigest()


def _file_digest(path):
    with open(path, 'rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


_LOADED_HASH = _file_digest(__file__)      # labels the loaded build; never compared with the file again


@contextmanager
def _temporary_directory(prefix):
    """Resolve only the trusted system staging root, never caller paths."""
    try:
        root = Path(tempfile.gettempdir()).resolve(strict=True)
        _, parents = _checked_path(os.fspath(root / 'atlas-staging'))
        temporary = tempfile.TemporaryDirectory(prefix=prefix, dir=root)
    except (OSError, ContractError) as exc:
        raise ContractError('ENVIRONMENT_ERROR', 'A safe local staging directory is unavailable.') from exc
    with temporary as name:
        try:
            _check_parents(parents)
            _checked_path(os.fspath(Path(name) / 'atlas-staging'))
        except (OSError, ContractError) as exc:
            raise ContractError('ENVIRONMENT_ERROR', 'The local staging directory changed.') from exc
        yield Path(name)


@contextmanager
def _native_store(Store, database, limits):
    try:
        store = Store(database, limits)
    except Exception as exc:
        if isinstance(exc, (OSError, ImportError)) or isinstance(exc.__cause__, ImportError):
            raise ContractError('ENVIRONMENT_ERROR', 'The local native store is unavailable.') from exc
        raise
    with store:
        yield store


def _native():
    # The existing configuration CLI remains stdlib-only.
    source = str(Path(__file__).resolve().parents[2] / 'src')
    if source not in sys.path:
        sys.path.insert(0, source)
    try:
        from atlas_tectonics import save_spherical_atlas, load_spherical_atlas
        from atlas_tectonics.codecs.storage import ArrayStore, StoreLimits
    except ImportError as exc:
        raise ContractError('ENVIRONMENT_ERROR', 'The native world reader is unavailable.') from exc
    # Native topology descriptors have a separate bounded metadata envelope;
    # this does not enlarge project.json or the total retained store.
    limits = StoreLimits(65536, 16 << 20, MAX_STORE, max_manifest_bytes=MAX_NATIVE_METADATA)
    return ArrayStore, limits, save_spherical_atlas, load_spherical_atlas


def _report_bytes(report):
    """Finite plain JSON with an independent receipt bound, not the S1 limit."""
    def invalid(message):
        return ContractError('INVALID_PROJECT', message)

    return bounded_json_bytes(report, MAX_REPORT, validate=False,
        on_limit=invalid, on_invalid=invalid, messages={'limit': 'The layout report exceeds 1 MiB.'})


def _save_report(body, store):
    import numpy as np
    reference = dict(schema=REPORT_SCHEMA, report_id=hashlib.sha256(body).hexdigest(),
                     size_bytes=len(body))
    store.put(reference['report_id'], {'receipt': np.frombuffer(body, dtype='u1')}, reference)
    return reference


def _check_links(manifest, atlas, structure, motion):
    """The parts of a received file belong together, by their saved IDs and inputs. Nothing is recomputed."""
    plan = manifest['plan']
    work = plan['request']['resources']['max_work_bytes']
    if type(work) is not int or not (1 << 20) <= work <= (8 << 30):
        _fail('The saved project work-memory limit is outside the supported range.')
    linked = (atlas.geometry_id == manifest['geometry_id']
              and atlas.descriptor()['source_bindings']['new_world_layout']['scientific_id'] == plan['scientific_id'])
    if structure is not None:
        from tectonics.tools.run.new_world_structure import _inputs
        linked = (linked and structure.report['inputs'] == _inputs(plan)
                  and structure.state.state_id == structure.report['state_id'])
    if motion is not None:
        record = motion.descriptor()
        linked = linked and ((record['plan_id'], record['atlas_id'], record['structure_id'])
                             == (plan['plan_id'], manifest['atlas_id'], manifest['structure_id']))
    if not linked:
        _fail('The saved plan, world, structure and motion do not belong together.')


def _check_title(title, message='Use a nonempty project title of at most 160 characters.'):
    """The one title rule; reopening applies it to untrusted archive bytes too."""
    if (type(title) is not str or not title.strip() or len(title) > 160
            or any(ord(char) < 32 for char in title)):
        _fail(message)


def save_project(raw_path, plan, candidate, *, title='Untitled world', structure=None, motion=None):
    """Save existing geometry atomically without replacing another project."""
    report, report_body = candidate.report, None
    if structure is not None:
        from tectonics.tools.run.new_world_structure import save_structure
    if motion is not None:
        from tectonics.tools.run.new_world_motion import save_motion
        report_body = _report_bytes(report)
    path, parents = _checked_path(os.fspath(raw_path))
    with _Directory(path.parent, parents) as directory:
        try:
            directory.inspect(path.name)
        except FileNotFoundError:
            pass
        else:
            raise ContractError('FILE_EXISTS', 'The destination already exists; nothing was replaced.')
        Store, limits, save, _ = _native()
        with _temporary_directory('atlas-project-') as temporary:
            database = temporary / 'arrays.sqlite'
            with _native_store(Store, database, limits) as store:
                save(candidate.atlas, store)
                structure_id = None if structure is None else save_structure(structure, store)
                motion_id = None if motion is None else save_motion(motion, store)
                if motion is not None:
                    report = _save_report(report_body, store)
            if database.stat().st_size > MAX_STORE:
                _fail('The project store exceeds 64 MiB.')
            schema = MOTION_SCHEMA if motion is not None else (SCHEMA if structure is None else STRUCTURE_SCHEMA)
            manifest = dict(schema=schema,
                title=title, status='WORKING NON-CANON',
                plan=plan, report=report, atlas_id=candidate.atlas.atlas_id,
                geometry_id=candidate.atlas.geometry_id, store_sha256=_file_digest(database))
            if structure is not None:
                manifest['structure_id'] = structure_id
            if motion is not None:
                manifest['motion_id'] = motion_id
            manifest['project_id'] = _digest(manifest)
            body = canonical_bytes(manifest)
            name = '.atlas-project-' + secrets.token_hex(16) + '.tmp'
            fd = directory.open(name, os.O_RDWR | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0))
            identity = _identity(os.fstat(fd))
            try:
                with os.fdopen(fd, 'w+b') as handle:
                    with zipfile.ZipFile(handle, 'w', compression=zipfile.ZIP_STORED) as archive:
                        archive.writestr('project.json', body)
                        archive.write(database, 'arrays.sqlite')
                    handle.flush()
                    os.fsync(handle.fileno())
                info = directory.inspect(name)
                if _unsafe(info) or _identity(info) != identity:
                    _fail('Temporary project ownership changed.')
                directory.publish(name, path.name)
            finally:
                directory.remove_owned(name, identity)
    return manifest


def _read_archive(handle, database=None):
    try:
        # Check the declared central-directory entry count, byte span and disk
        # numbers before ZipFile parses directory entries, as the bundle does for
        # its outer archive; infolist() below checks the actual members. OSError
        # and None map to BadZipFile as ZipFile maps them.
        try:
            end = zip_end_record(handle)
        except OSError as exc:
            raise zipfile.BadZipFile('Unreadable end of central directory.') from exc
        if end is None:
            raise zipfile.BadZipFile('No end of central directory record.')
        if (end.entries_total != 2 or end.directory_size > MAX_DIRECTORY
                or end.disk_number != 0 or end.disk_start != 0):
            _fail('A project must contain exactly project.json and arrays.sqlite.')
        handle.seek(0)
        with zipfile.ZipFile(handle, 'r') as archive:
            entries = archive.infolist()
            if len(entries) != 2 or {e.filename for e in entries} != {'project.json', 'arrays.sqlite'}:
                _fail('A project must contain exactly project.json and arrays.sqlite.')
            for entry in entries:
                bound = MAX_JSON if entry.filename == 'project.json' else MAX_STORE
                if (entry.compress_type != zipfile.ZIP_STORED or entry.flag_bits & 1
                        or not 0 < entry.file_size <= bound
                        or entry.compress_size != entry.file_size):
                    _fail('Unsupported or oversized project member.')
            manifest = parse_json(archive.read('project.json'))
            if database is not None:
                with archive.open('arrays.sqlite') as source, database.open('xb') as target:
                    shutil.copyfileobj(source, target, length=65536)
    except (zipfile.BadZipFile, EOFError, NotImplementedError, UnicodeDecodeError) as exc:
        # zipfile also refuses an unsupported extract version or flag bit 5/6 with
        # NotImplementedError, and an invalid UTF-8 member name with UnicodeDecodeError
        # (parse_json maps its own decoding errors), so these are damaged containers too.
        raise ContractError('INVALID_PROJECT', 'Damaged project container.') from exc
    if (type(manifest) is not dict
            or manifest.get('schema') not in (SCHEMA, STRUCTURE_SCHEMA, MOTION_SCHEMA)
            or manifest.get('status') != 'WORKING NON-CANON'):
        _fail('Unsupported project version.')
    if (not {'title', 'status', 'plan', 'atlas_id', 'geometry_id', 'project_id'} <= manifest.keys()
            or any(type(manifest[k]) is not str for k in ('atlas_id', 'geometry_id', 'project_id'))):
        _fail('The project record is incomplete.')
    try:
        _hex(manifest['project_id'], 64, 'Project identity')
    except ContractError:
        _fail('The project identity is invalid.')
    _check_title(manifest['title'], 'The saved project title is invalid.')
    return manifest


def load_project(raw_path):
    """Restore native geometry from a temporary store without changing the source file."""
    path, parents = _checked_path(os.fspath(raw_path))
    with _Directory(path.parent, parents) as directory:
        info = directory.inspect(path.name)
        if _unsafe(info) or not stat.S_ISREG(info.st_mode):
            _fail('Use a regular local project file, not a link.')
        flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
        flags |= getattr(os, 'O_NONBLOCK', 0)
        fd = directory.open(path.name, flags)
        with os.fdopen(fd, 'rb') as handle, _temporary_directory('atlas-project-open-') as tmp:
            opened = os.fstat(handle.fileno())
            if (_unsafe(opened) or not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(info)
                    or not 0 < opened.st_size <= MAX_PROJECT):
                _fail('Project file changed while opening or exceeds its storage limit.')
            database = tmp / 'arrays.sqlite'
            manifest = _read_archive(handle, database)
            Store, limits, _, load = _native()
            with _native_store(Store, database, limits) as store:
                structure = motion = None
                try:
                    atlas = load(store, manifest['atlas_id'])
                    if manifest['schema'] in (STRUCTURE_SCHEMA, MOTION_SCHEMA):
                        if type(manifest['structure_id']) is not str:
                            _fail('The project records are incomplete.')
                        from tectonics.tools.run.new_world_structure import load_structure
                        structure = load_structure(store, manifest['structure_id'])
                    if manifest['schema'] == MOTION_SCHEMA:
                        if type(manifest['motion_id']) is not str:
                            _fail('The project records are incomplete.')
                        from tectonics.tools.run.new_world_motion import load_motion
                        motion = load_motion(store, manifest['motion_id'])
                    _check_links(manifest, atlas, structure, motion)
                except ContractError:
                    raise
                except (AttributeError, KeyError, TypeError, ValueError,
                        UnicodeError, RecursionError) as exc:
                    raise ContractError('INVALID_PROJECT', 'The project records are incomplete.') from exc
        _check_parents(parents)
    return SavedProject(manifest, atlas, structure, motion)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        if len(args) != 3 or args[:2] != ['inspect', '--file']:
            raise ContractError('INVALID_ARGUMENTS', 'Use inspect --file PATH.')
        project = load_project(args[2])
        manifest = project.manifest
        result = dict(status='ok', title=manifest['title'], project_id=manifest['project_id'],
            seed=manifest['plan']['request']['seed'], atlas_id=project.atlas.atlas_id,
            plates=len(project.atlas.plate_ids), configuration_compatible=True,
            saved_layout=True, generated_on_open=False, native_restart=False)
    except Exception as exc:
        result = dict(status='error', code=getattr(exc, 'code', 'PROJECT_READ_FAILED'))
        print(canonical_bytes(result).decode())
        return 2
    print(canonical_bytes(result).decode())
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
