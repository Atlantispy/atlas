"""Interval catalog, cooperative CAS lock and durable local replacement.

The catalog is the only accepted-state index. Orphan candidates and temporary
catalogs are deliberately preserved. Windows publication requests MoveFileExW
WRITE_THROUGH after explicit FlushFileBuffers. This does not establish a measured
power-loss or atomic-filesystem guarantee for a particular device/filesystem.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid

from atlas_shared.execution.save_points import SavePointRefused, durable_replace, flush_file, ordinary_info
from atlas_tectonics._private.codecs.compact_contracts import ContractError, SegmentRef, _sha, _uint
from atlas_tectonics.integration.resources import canonical_json as canonical

CATALOG_SCHEMA = 'atlas.interval-catalog.v1'      # each entry lists every (interval, seal) it depends on
RANGE_SCHEMA = 'atlas.interval-catalog.v2'        # each entry lists inclusive interval ranges; new runs
# Peak memory / catalog bytes. Measured: read 4-5x, or 12x with a gap after every referenced interval, and rewrite
# 2-4x. A file of nothing but single-interval ranges ("[100,100],", about 176 bytes parsed) would need 19x.
CATALOG_TRANSIENT_FACTOR = 20
_BASENAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,199}\.sqlite\Z')
_RESERVED = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}


def catalog_transient_charge(size):
    return CATALOG_TRANSIENT_FACTOR * size + 65536


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def tagged(tag, value):
    return digest(tag.encode('ascii') + b'\0' + canonical(value))


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise InterruptedError('interval operation cancelled')


def _checked_path(path, *, existing=False):
    """Reject links/reparse points and hard-linked regular targets, not just '..'."""
    try:
        checked, target_info = ordinary_info(path, existing=existing)
    except FileNotFoundError:
        raise ContractError('required interval file is missing') from None
    except SavePointRefused as exc:
        raise ContractError(str(exc)) from exc
    if existing and (target_info is None or not stat.S_ISREG(target_info.st_mode)):
        raise ContractError('required path is not a regular file')
    return checked, target_info


def safe_path(path, *, existing=False):
    return _checked_path(path, existing=existing)[0]


def _safe_basename(name):
    if type(name) is not str or not _BASENAME.fullmatch(name):
        raise ContractError('catalog filename must be a safe SQLite basename')
    if name.partition('.')[0].upper() in _RESERVED:
        raise ContractError('reserved Windows filename')


def relative_file(root, filename, *, existing=False):
    return _checked_path(Path(root) / filename, existing=existing)[0]


def file_token(path, *, reject_sidecars=False):
    path, info = _checked_path(path, existing=True)
    if reject_sidecars:
        # The three siblings share the already checked ancestor chain. Their own
        # lstat detects even dangling links/reparse entries without following them.
        for suffix in ('-journal', '-wal', '-shm'):
            sidecar = Path(str(path) + suffix)
            try:
                sidecar.lstat()
            except FileNotFoundError:
                continue
            raise ContractError('sealed interval has a journal/WAL sidecar')
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
            info.st_ctime_ns, info.st_mode, getattr(info, 'st_file_attributes', 0))


class References:
    """The (interval, seal) pairs of one entry, held as inclusive ranges over the catalog's one seal list."""
    __slots__ = ('ranges', 'seals')

    def __init__(self, ranges, seals):
        self.ranges, self.seals = ranges, seals

    def intervals(self):
        return (i for first, last in self.ranges for i in range(first, last + 1))

    def __iter__(self):
        return ((i, self.seals[i]) for i in self.intervals())


def _ranges(intervals):
    ranges = []
    for i in intervals:
        if ranges and ranges[-1][1] == i - 1:
            ranges[-1][1] = i
        else:
            ranges.append([i, i])
    return ranges


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    interval: int
    filename: str
    file_sha256: str
    logical_seal: str
    parent_interval: int | None
    parent_seal: str | None
    head: SegmentRef
    producer_identity: str
    runtime_identity: str
    references: tuple[tuple[int, str], ...] | References

    def __post_init__(self):
        _uint(self.interval, 'interval')
        _safe_basename(self.filename)
        for field in ('file_sha256', 'logical_seal', 'producer_identity', 'runtime_identity'):
            _sha(getattr(self, field), field)
        if self.interval == 0:
            if self.parent_interval is not None or self.parent_seal is not None:
                raise ContractError('migration root cannot have a parent')
        else:
            if type(self.parent_interval) is not int or self.parent_interval != self.interval - 1:
                raise ContractError('parent must be the previous interval')
            _sha(self.parent_seal, 'parent seal')
        if type(self.head) is not SegmentRef or self.head.root_key.interval > self.interval:
            raise ContractError('invalid head reference')
        if type(self.references) is References:
            previous = -1
            for first, last in self.references.ranges:
                if not previous < first <= last < self.interval:
                    raise ContractError('reference ranges must be ordered earlier intervals')
                previous = last
            return
        if type(self.references) is not tuple:
            raise ContractError('references must be an immutable tuple')
        previous = -1
        for pair in self.references:
            if type(pair) is not tuple or len(pair) != 2:
                raise ContractError('malformed reference edge')
            interval, seal = pair
            _uint(interval, 'reference interval')
            _sha(seal, 'reference seal')
            if not previous < interval < self.interval:
                raise ContractError('references must be sorted unique earlier intervals')
            previous = interval

    def reference_intervals(self):
        if type(self.references) is References:
            return self.references.intervals()
        return (i for i, _ in self.references)

    def reference_ranges(self):
        return (self.references.ranges if type(self.references) is References
                else _ranges(i for i, _ in self.references))

    def to_wire(self, schema=CATALOG_SCHEMA):
        """Full pairs, as run records and older catalogs hold them; ranges only inside a range catalog."""
        if schema == RANGE_SCHEMA:
            references = {'reference_ranges': self.reference_ranges()}
        else:
            references = {'references': [list(p) for p in self.references]}
        return {name: getattr(self, name) for name in (
            'interval', 'filename', 'file_sha256', 'logical_seal',
            'parent_interval', 'parent_seal', 'producer_identity', 'runtime_identity')} | {
                'head': self.head.to_wire()} | references

    @classmethod
    def from_wire(cls, value, seals=None):
        """``seals`` is the seal list of a range catalog; None reads full pairs."""
        key = 'references' if seals is None else 'reference_ranges'
        fields = {'interval', 'filename', 'file_sha256', 'logical_seal', 'parent_interval',
                  'parent_seal', 'head', 'producer_identity', 'runtime_identity', key}
        if type(value) is not dict or set(value) != fields or type(value[key]) is not list:
            raise ContractError('unknown catalog entry fields')
        if any(type(p) is not list or len(p) != 2 for p in value[key]):
            raise ContractError('invalid catalog reference')
        if seals is None:
            references = tuple(tuple(p) for p in value[key])
        else:
            for bound in (i for r in value[key] for i in r):
                _uint(bound, 'reference interval')
            references = References(value[key], seals)
        return cls(**({k: v for k, v in value.items() if k != key} |
                      {'head': SegmentRef.from_wire(value['head']), 'references': references}))


@dataclass(frozen=True, slots=True)
class Catalog:
    workflow_id: str
    generation: int
    entries: tuple[CatalogEntry, ...]
    schema: str

    def __post_init__(self):
        if self.schema not in (CATALOG_SCHEMA, RANGE_SCHEMA):
            raise ContractError('unknown catalog schema')
        if type(self.entries) is not tuple or not self.entries or self.generation != len(self.entries):
            raise ContractError('catalog generation/entry count mismatch')

    def to_bytes(self):
        return canonical({'schema': self.schema, 'workflow_id': self.workflow_id, 'generation': self.generation,
                          'entries': [e.to_wire(self.schema) for e in self.entries]})

    @classmethod
    def from_bytes(cls, raw):
        value = json.loads(raw)
        seals = [e['logical_seal'] for e in value['entries']] if value['schema'] == RANGE_SCHEMA else None
        return cls(value['workflow_id'], value['generation'],
                   tuple(CatalogEntry.from_wire(e, seals) for e in value['entries']), value['schema'])


def extended(workflow_id, schema, entries, entry):
    """The catalog of ``entries`` plus the next ``entry``, in the run's own format."""
    if schema == RANGE_SCHEMA:
        # Shared by every entry. A refused candidate's seal is overwritten here by the next one, and no
        # entry refers to its own position or a later one.
        seals = entries[-1].references.seals if entries else []
        seals[entry.interval:] = [entry.logical_seal]
        entry = replace(entry, references=References(entry.reference_ranges(), seals))
    return Catalog(workflow_id, entry.interval + 1, (*entries, entry), schema)


def _read_catalog_image(path, *, expected_size=None):
    path = Path(path).absolute()
    before = file_token(path)
    if expected_size is not None and before[2] != expected_size:
        raise ContractError('catalog changed while reading')
    # Read the stat size plus one byte (no preallocation); a file that
    # grew is caught by the length and token checks below.
    with path.open('rb') as source:
        raw = source.read(before[2] + 1)
    if file_token(path) != before or len(raw) != before[2]:
        raise ContractError('catalog changed while reading')
    return raw, digest(raw)


def read_catalog(path, *, expected_size=None):
    raw, pin = _read_catalog_image(path, expected_size=expected_size)
    return Catalog.from_bytes(raw), pin


@contextmanager
def publication_lock(catalog_path):
    path = safe_path(str(catalog_path) + '.lock')
    # One persistent non-authoritative lock file; a crashed process releases the OS lock.
    with path.open('a+b') as lock:
        if lock.tell() == 0:
            lock.write(b'\0')
            lock.flush()
        lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ContractError('another catalog publisher holds the lock') from exc
        try:
            yield
        finally:
            lock.seek(0)
            if os.name == 'nt':
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def _publish_checked_image(path, raw, *, cancel=None, crash_hook=None, precondition=None):
    """Publish a verified image while the caller holds its publication lock."""
    temporary = safe_path(path.with_name(path.name + '.tmp-' + uuid.uuid4().hex))
    with temporary.open('xb') as out:
        out.write(raw)
        flush_file(out)
    if crash_hook:
        crash_hook('catalog_flushed')
    check_cancel(cancel)
    if precondition is not None:
        try:
            precondition()
        except BaseException:
            try:
                temporary.unlink()
            except OSError:
                pass
            raise
    durable_replace(temporary, path)
    if crash_hook:
        crash_hook('catalog_replaced')


def publish_catalog(path, catalog, *, expected_digest, cancel=None, crash_hook=None,
                    precondition=None):
    """CAS under a process lock. A post-replace exception has uncertain outcome.

    Callers must reopen the catalog after such an exception; never retry blindly.
    ``precondition`` (optional, no arguments) runs under the same lock
    immediately before the durable replace; if it raises, nothing is replaced.
    """
    path = safe_path(path)
    raw = catalog.to_bytes()
    check_cancel(cancel)
    with publication_lock(path):
        current = _read_catalog_image(path)[1] if path.exists() else None
        if current != expected_digest:
            raise ContractError('catalog compare-and-swap conflict')
        _publish_checked_image(path, raw, cancel=cancel, crash_hook=crash_hook, precondition=precondition)
    return digest(raw)
