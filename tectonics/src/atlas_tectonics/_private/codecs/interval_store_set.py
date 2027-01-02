"""Read-only sealed native-v1 interval files and unlisted transactional candidates.

A writer may briefly read sealed stores to update its optional saved ID index.
It closes temporary readers before opening the writer database. Native schema, typed
content hashing, codec labels and local-string chunk arrays remain unchanged.
External chunk owners belong exclusively in versioned caller metadata.
"""
from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import CancelledError
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, replace
import errno
import hashlib
import logging
import mmap
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import struct
import sys
import tempfile
import threading
import time
import uuid
from functools import wraps
from typing import cast

import numpy as np

from atlas_tectonics.codecs import storage as native
from atlas_shared.execution.budgets import MemoryLimitError, _drop_preserved_workspaces, _workspace
from atlas_tectonics._private.codecs.compact_contracts import (ContractError, MAX_OPEN_FILES, NATIVE_CHUNK_BYTES,
                               SEGMENT_MANIFEST_BYTES,
                               SnapshotLocator, _sha)
from atlas_tectonics._private.codecs.content_cache import OWNER_BYTES, ChargeSpec
from atlas_shared.execution.save_points import (SavePointRefused, durable_move, durable_replace, flush_file,
                                                ordinary_info, ordinary_leaf)
from atlas_tectonics._private.integration.interval_admission import admitted
from atlas_tectonics._private.codecs.interval_catalog import (RANGE_SCHEMA, CatalogEntry, References, _ranges, canonical,
                              catalog_transient_charge, check_cancel,
                              digest, extended, file_token, publication_lock,
                              publish_catalog, read_catalog, relative_file, safe_path, seal_list, tagged)
from atlas_tectonics._private.integration import sealed_guard_set


LIMITS = native.StoreLimits(chunk_bytes=65536, max_array_bytes=512 << 20,
                           max_store_bytes=4 << 30, max_manifest_bytes=1 << 20,
                           max_staging_bytes=1 << 30, decoded_cache_bytes=0)
# Measured (W1): sqlite3_memory_used per read-only handle after a full
# seal scan is the 2 MiB page cache plus about 132-153 KB of fixed connection
# state (lookaside, schema, statements). 192 KiB covers it (review M6/S4W-2).
HANDLE_CHARGE = LIMITS.sqlite_cache_bytes + (192 << 10)
# Writer candidate owner: unchanged booking (measured 2,077,496 B held).
WRITER_CHARGE = LIMITS.sqlite_cache_bytes + 65536 + (1 << 20)
SEAL_SCHEMA = 'atlas.interval-seal.v2'         # its references are ranges; v1 lists each interval with its seal
QUARANTINE_SCHEMA = 'atlas.interval-quarantine.v1'
# Step 9(a): identity of a read-only view of the accepted catalog plus one
# pending sealed file (open_pending). It is never a catalog file's digest, so
# sealed-read caches keyed by catalog identity never mix the two.
PENDING_VIEW_SCHEMA = 'atlas.pending-interval-view.v1'
# S1 verified-manifest memo of one open sealed handle (bound to that handle's
# authenticated file token; cleared on any identity mismatch). Optional and
# paid: retained-scope slabs of MEMO_SLAB_BYTES (plus their owner carrier) are
# reserved as the memo grows and released as it shrinks, so the booking stays
# within one slab of what the memo holds. Per held body the memo is charged
# len(body) + MEMO_ENTRY_BYTES (bytes header, 64-hex key string, OrderedDict
# slot; measured below 300 B, see test_s1_sealed_read). The per-handle ceiling
# bounds the worst case at MAX_OPEN_FILES x (ceiling + one slab) inside the
# 256 MiB retained scope; WP11 (Step 12) sizes it with the page cache.
MEMO_SLAB_BYTES = 128 << 10
MEMO_ENTRY_BYTES = 384
MANIFEST_MEMO_BYTES = 4 << 20
# G8 (R2 refuter #3): order-independent binding of every local chunk id to the
# stored checksum written with it. A term is SHA-256 over a domain tag, the
# chunk id and its stored checksum, read as a 256-bit integer; the binding is
# the count of terms and their sum modulo 2**256. A recomputation over the
# candidate's (id, stored_sha) rows differs from the writer's accumulator when
# an id was paired with other stored content after its put, with no decode.
# Each row's stored checksum must still be checked against its own bytes
# (read-and-hash). This is a defect check, not a defence against a forger who
# chooses many rows.
CHUNK_BINDING_SCHEMA = 'atlas.chunk-binding-sum.v1'
_CHUNK_BINDING_STAT = 'chunk_binding'
_CHUNK_BINDING_MASK = (1 << 256) - 1
_SIDECAR_SUFFIXES = ('-journal', '-wal', '-shm')
_LOG = logging.getLogger('atlas.interval_store_set')


def _deep_size(value, skip):
    """sys.getsizeof closure of value (shared objects counted once), leaving out the object skip."""
    seen, stack, total = {id(skip)}, [value], 0
    while stack:
        item = stack.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        total += sys.getsizeof(item)
        if isinstance(item, (str, bytes, int, float, bool)) or item is None:
            continue
        if isinstance(item, (tuple, list, set, frozenset)):
            stack.extend(item)
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        else:
            for cls in type(item).__mro__:
                for slot in getattr(cls, '__slots__', ()):
                    if hasattr(item, slot):
                        stack.append(getattr(item, slot))
    return total


def catalog_retained_charge(catalog):
    """Retained booking for a decoded catalog.

    Allocator rounding and the identity string are covered by 1.25x the
    getsizeof closure plus 16 KiB. Sized one entry at a time: a walk of the
    whole catalog would hold an id for every object in it, unbooked.
    """
    if catalog is None:
        return 16384
    entries = catalog.entries
    seals = getattr(entries[-1].references, 'seals', None)    # one list for all entries; its strings are theirs
    size = (_deep_size(catalog, entries) + sys.getsizeof(entries) + sys.getsizeof(seals)
            + sum(_deep_size(entry, seals) for entry in entries))
    return (size * 5) // 4 + 16384


def entry_retained_charge(catalog):
    """What the last entry adds to ``catalog_retained_charge``, with its pointers in the lists of entries and seals."""
    entry = catalog.entries[-1]
    return (_deep_size(entry, getattr(entry.references, 'seals', None)) + 16) * 5 // 4


def _publication_boundary():
    # B13: source verification immediately before a seal or catalog publication
    # (strict: the entered contexts).
    from atlas_tectonics.integration.reuse import publication_boundary
    publication_boundary()


def seal_key(workflow_id, interval):
    return tagged('atlas.interval-seal-key.v1',
                  {'workflow_id': workflow_id, 'interval': interval})


def _hash_pairs(h, pairs):
    """Feed ``canonical`` of (interval, seal) pairs to ``h``, one at a time: a long run has many."""
    mark = b'['
    for interval, seal in pairs:
        h.update(mark + b'[%d,"%s"]' % (interval, seal.encode('ascii')))
        mark = b','
    h.update(b'[]' if mark == b'[' else b']')


def pending_view_digest(accepted_catalog_digest, entry):
    """Identity of a pending-interval view (Step 9(a)): the accepted catalog's
    digest plus the whole pending catalog entry (file SHA-256, logical seal,
    head, producer and runtime identities, references).

    ``tagged`` of the entry with its full pairs."""
    head, end = canonical({'accepted_catalog_digest': accepted_catalog_digest,
                           'entry': replace(entry, references=()).to_wire()}).split(b'"references":[]')
    h = hashlib.sha256(PENDING_VIEW_SCHEMA.encode('ascii') + b'\0' + head + b'"references":')
    _hash_pairs(h, entry.references)
    h.update(end)
    return h.hexdigest()


def typed_descriptor(raw):
    value = native._parse(raw)
    dt = native._dtype(value['dtype'])
    return value, dt


def chunk_id(descriptor, raw):
    return native.ArrayStore._blob_id(None, descriptor, raw)


def chunk_binding_term(key, stored_sha):
    """One (chunk id, stored checksum) term of the G8 binding sum."""
    _sha(key, 'chunk identity')
    _sha(stored_sha, 'stored chunk checksum')
    raw = hashlib.sha256(b'atlas.chunk-binding.v1\0' + key.encode('ascii') + b'\0' +
                         stored_sha.encode('ascii')).digest()
    return int.from_bytes(raw, 'big')


def chunk_binding_digest(count, total):
    """Text of a G8 binding: schema, term count and sum modulo 2**256."""
    return f'{CHUNK_BINDING_SCHEMA}:{count}:{total & _CHUNK_BINDING_MASK:064x}'


def _owned(scope, count, producer, *, cancel=None, dependencies=()):
    check_cancel(cancel)
    with scope.reserve(ChargeSpec('interval-owned', count),
                       required=True, cancel=cancel) as reservation:
        value = producer()
        check_cancel(cancel)
        return reservation.commit(value, dependencies=dependencies)


def _closing_check_after_failure(check, error):
    """The closing identity check of a batched read whose body failed.

    S1 skips per-call identity checks inside a batch, so a failed body must
    still get the batch's closing check: callers read some failures (a
    KeyError) as answers ('absent'). A file that changed, vanished or gained
    a sidecar during the batch refuses with ContractError chained from the
    body's error. A file whose identity cannot be read (an OSError from the
    stat) refuses the same way, worded as unverified rather than changed. An
    unchanged file returns, and the caller re-raises the body's own error.
    """
    try:
        check()
    except ContractError as changed:
        raise ContractError(*changed.args) from error
    except OSError as unreadable:
        raise ContractError('could not verify immutable interval file identity '
                            f'({type(unreadable).__name__})') from error


# Fix 3 (S1 refuter): read_batch per-thread bookkeeping refusals.
_NESTED_OUTLIVED = ('inconsistent read batch bookkeeping: a nested read batch ended after its '
                    'outer batch (a batch spanned a yield)')


def _serial(method):
    @wraps(method)
    def locked(self, *args, **kwargs):
        with self._lock:
            try:
                return method(self, *args, **kwargs)
            except (InterruptedError, sqlite3.Error):
                if hasattr(self, '_failed'):
                    self._failed = True
                raise
    return locked


def _sidecars_absent(path):
    file_token(path, reject_sidecars=True)


def _rename_no_replace(source, target):
    """Atomic same-directory rename that never replaces an existing target."""
    durable_move(source, target)


def _immutable(path):
    info = path.stat()
    if os.name == 'nt':
        return bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_READONLY)
    return not info.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)


_TEMPORARY_CATALOG = re.compile(r'(.+)\.tmp-[0-9a-f]{32}')
_INTERVAL_FAMILY = re.compile(r'interval-[0-9]{4,}\.sqlite(?:-journal|-wal|-shm)?(?:\.quarantined-.+)?')
# Canonical catalog JSON (sorted keys) always starts with these bytes.
_CATALOG_PREFIX = b'{"entries":['


def _foreign_catalog_file(catalog_path, cancel):
    """Name of a file in the catalog directory that belongs to another catalog.

    Another catalog's publication lock, quarantine log or publish temporary,
    or any other catalog-shaped file (canonical catalog JSON prefix), proves
    the directory is shared. Unreadable candidates count as foreign.
    """
    # Names compare under the platform's case rule, so a catalog opened through
    # a differently cased path still recognises its own files.
    own = os.path.normcase(catalog_path.name)
    allowed = {own, own + '.lock', own + '.quarantine.jsonl'}
    with os.scandir(catalog_path.parent) as entries:
        for count, entry in enumerate(entries):
            if count % 256 == 0:
                check_cancel(cancel)
            name = entry.name
            key = os.path.normcase(name)
            if key in allowed or _INTERVAL_FAMILY.fullmatch(name):
                continue
            if key.endswith(('.lock', '.quarantine.jsonl')):
                return name
            temporary = _TEMPORARY_CATALOG.fullmatch(name)
            if temporary is not None:
                if os.path.normcase(temporary.group(1)) != own:
                    return name
                continue
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                with open(entry.path, 'rb') as stream:
                    prefix = stream.read(len(_CATALOG_PREFIX))
            except OSError:
                return name
            if prefix == _CATALOG_PREFIX:
                return name
    return None


# A live interval file or sidecar (quarantined names never match).
_INTERVAL_FILE = re.compile(r'interval-[0-9]{4,}\.sqlite(?:-journal|-wal|-shm)?')


def _other_unlisted_interval_file(directory, listed, pending, cancel):
    """First live interval file or sidecar that is neither listed nor the one
    pending file (normcase names); None when the pending file is the only one."""
    with os.scandir(directory) as entries:
        for count, item in enumerate(entries):
            if count % 256 == 0:
                check_cancel(cancel)
            key = os.path.normcase(item.name)
            if _INTERVAL_FILE.fullmatch(key) is None or key == pending or key in listed:
                continue
            return item.name
    return None


class ReadOnlyNative:
    """Genuine mode=ro SQLite reader; constructor performs no writable operation."""

    _guards = None

    def __init__(self, path, *, scope, require_immutable=True):
        self.path = safe_path(path, existing=True)
        self.scope, self.limits = scope, LIMITS
        self._closed = False
        # S1 verified-manifest memo (see MANIFEST_MEMO_BYTES); counters are
        # diagnostics only.
        self._memo, self._memo_lock = OrderedDict(), threading.RLock()
        self._memo_used = self._memo_funded = 0
        self._memo_slabs = []
        self.memo_hits = self.memo_misses = self.memo_invalidations = 0
        # S1 Stage A: a sealed file's held guard set answers each identity check
        # (sealed_guard_set); without one, every check walks the path as before.
        self._guards = sealed_guard_set.acquire(self.path) if require_immutable else None
        try:
            self._open_checked(require_immutable)
        except BaseException:
            self._release_guards()
            raise

    def _open_checked(self, require_immutable):
        self.token = file_token(self.path, reject_sidecars=True)
        self._db = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True,
                                   isolation_level=None, timeout=0, check_same_thread=False)
        try:
            self._db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, native._MAX_SQL)
            ticks = [0]
            def bounded():
                ticks[0] += 1
                return ticks[0] > native._OPEN_TICKS
            self._db.set_progress_handler(bounded, native._TICK_OPS)
            self._db.execute('PRAGMA query_only=ON')
            self._db.execute('PRAGMA trusted_schema=OFF')
            self._db.execute(f'PRAGMA cache_size=-{self.limits.sqlite_cache_bytes // 1024}')
            self._db.set_progress_handler(None, 0)
            self._check_identity()
        except BaseException:
            self._db.close()
            raise

    def _check_identity(self):
        try:
            unchanged = self._current_token() == self.token
        except (ContractError, OSError):
            # Missing file, sidecar, link or unreadable path: also a mismatch.
            self._invalidate_memo()
            raise
        if not unchanged:
            self._invalidate_memo()
            raise ContractError('immutable interval file identity changed')

    def _current_token(self):
        guards = self._guards
        if guards is None:
            return file_token(self.path, reject_sidecars=True)
        return guards.token()

    def _release_guards(self):
        guards, self._guards = self._guards, None
        if guards is not None:
            guards.close()

    def _release_memo(self):
        with self._memo_lock:
            self._memo.clear()
            self._memo_used = self._memo_funded = 0
            slabs, self._memo_slabs = self._memo_slabs, []
        for slab in slabs:
            slab.close()

    def _invalidate_memo(self):
        # S1: any identity mismatch drops every memoised body of this handle.
        self.memo_invalidations += 1
        self._release_memo()

    def _memo_get(self, key):
        with self._memo_lock:
            body = self._memo.get(key)
            if body is None:
                self.memo_misses += 1
                return None
            self._memo.move_to_end(key)
            self.memo_hits += 1
            return body

    def _memo_put(self, key, body):
        """Remember one verified body; optional, paid, LRU within the ceiling."""
        cost = len(body) + MEMO_ENTRY_BYTES
        if cost > MANIFEST_MEMO_BYTES:
            return
        released = []
        with self._memo_lock:
            if self._closed or key in self._memo:
                return
            while self._memo and self._memo_used + cost > MANIFEST_MEMO_BYTES:
                _, old = self._memo.popitem(last=False)
                self._memo_used -= len(old) + MEMO_ENTRY_BYTES
            funded = True
            while self._memo_used + cost > self._memo_funded:
                reservation = self.scope.reserve(ChargeSpec('interval-manifest-memo', MEMO_SLAB_BYTES),
                                                 required=False, cancel=None)
                if reservation is None:
                    # Retained-scope pressure: this body is not memoised.
                    funded = False
                    break
                self._memo_slabs.append(reservation.commit(None))
                self._memo_funded += MEMO_SLAB_BYTES
            if funded:
                self._memo[key] = body
                self._memo_used += cost
            # Keep at most one unused slab funded (also after a decline).
            while self._memo_slabs and self._memo_funded - self._memo_used >= MEMO_SLAB_BYTES:
                released.append(self._memo_slabs.pop())
                self._memo_funded -= MEMO_SLAB_BYTES
        for slab in released:
            slab.close()

    def manifest(self, key, *, batched=False, memo=True):
        """One verified canonical manifest body.

        Unbatched, this call is its own atomic read: file identity is checked
        before and after it (unchanged). ``batched=True`` is passed only by
        IntervalStoreSet while the calling thread is inside its read_batch,
        which checks every observed file's identity before and after the
        whole batch; this call then checks only that the handle is open (S1).
        A not-found answer (KeyError) is different: callers read it as
        'absent', so the file identity is always checked before it is
        raised, batched or not (S1 refuter); missing manifests are off the
        hot read path.
        Every body read from SQLite is validated by the native validator and
        canonical re-encoding before it is returned or memoised; a memo hit
        returns a body validated earlier from the same file token.
        """
        if not batched:
            self._check_identity()
        _sha(key, 'manifest identity')
        body = self._memo_get(key) if memo else None
        if body is not None:  # K6: the memo reads no file; the check above covers the hit
            return body
        # Native validator performs bounded lengths/types, schema and array checks.
        with _workspace(self.scope.run_budget, 8 * LIMITS.max_manifest_bytes,
                        'interval-manifest-verify'):
            validated = native.ArrayStore._manifest(self, key, _return_body=True)
            if validated is None:
                self._check_identity()
                raise KeyError(key)
            _, body = validated
            del validated
            if not batched:
                self._check_identity()
        if memo:
            self._memo_put(key, body)
        return body

    def contains(self, table, key):
        return self._db.execute(f'SELECT 1 FROM {table} WHERE id=?', (key,)).fetchone() is not None

    def chunk(self, key, descriptor, *, batched=False, typed=None):
        """One authenticated payload chunk (stored checksum and typed content
        hash verified on every read). Identity checks as in manifest()."""
        if not batched:
            self._check_identity()
        meta, dt = typed_descriptor(descriptor) if typed is None else typed
        _sha(key, 'chunk identity')
        bounds = ("typeof(descriptor)='blob' AND typeof(payload)='blob' AND "
                  "typeof(codec)='text' AND typeof(stored_sha)='text' AND "
                  'length(descriptor)<=256 AND length(payload)<=:payload_limit AND '
                  'length(codec)<=128 AND length(stored_sha)=64')
        row = self._db.execute(
            'SELECT length(descriptor),length(payload),length(codec),length(stored_sha),'
            'typeof(descriptor),typeof(payload),typeof(codec),typeof(stored_sha),'
            f'CASE WHEN {bounds} THEN descriptor END,CASE WHEN {bounds} THEN codec END,'
            f'CASE WHEN {bounds} THEN stored_sha END,CASE WHEN {bounds} THEN payload END '
            'FROM chunks WHERE id=:key',
            {'key': key, 'payload_limit': NATIVE_CHUNK_BYTES + 4096}).fetchone()
        if row is None:
            raise ContractError('missing referenced chunk')
        if row[4:8] != ('blob', 'blob', 'text', 'text') or row[0] > 256 or row[1] > NATIVE_CHUNK_BYTES + 4096 or row[2] > 128 or row[3] != 64:
            raise ContractError('invalid bounded native chunk record')
        desc, codec, stored, payload = row[8:]
        if desc != descriptor:
            raise ContractError('stored chunk/descriptor checksum mismatch')
        stored_hash = hashlib.sha256(desc)
        stored_hash.update(b'\0' + codec.encode() + b'\0')
        stored_hash.update(payload)
        if stored_hash.hexdigest() != stored:
            raise ContractError('stored chunk/descriptor checksum mismatch')
        raw = native.ArrayStore._decode(self, codec, payload, dt, meta['count'])
        if chunk_id(desc, raw) != key:
            raise ContractError('typed decoded chunk checksum mismatch')
        if not batched:
            self._check_identity()
        return raw

    def close(self):
        if not self._closed:
            self._db.close()
            self._closed = True
        self._release_memo()
        self._release_guards()


def _seal_digest(reader, *, workflow_id, interval, parent_seal, references, cancel=None):
    """Stream sorted native inventories; never materialise the whole history.

    S1: the inventory is one bounded read batch, so its closing identity
    check also runs when the scan fails (S1 refuter): a file that changed
    during the scan refuses with ContractError, never an escaped KeyError.
    """
    try:
        result = _seal_inventory_digest(reader, workflow_id=workflow_id, interval=interval,
                                        parent_seal=parent_seal, references=references,
                                        cancel=cancel)
    except Exception as error:
        _closing_check_after_failure(reader._check_identity, error)
        raise
    reader._check_identity()
    return result


def _seal_inventory_digest(reader, *, workflow_id, interval, parent_seal, references, cancel=None):
    key = seal_key(workflow_id, interval)
    h = hashlib.sha256(b'atlas.interval-seal.v1\0')
    h.update(b'{"chunks":[')
    first = True
    rows = reader._db.execute(  # K5: one bounded query; an invalid descriptor is never loaded
        "SELECT id,length(descriptor),typeof(descriptor),"
        "CASE WHEN typeof(descriptor)='blob' AND length(descriptor)<=256 THEN descriptor END "
        'FROM chunks ORDER BY id')
    for cid, _, _, descriptor in rows:
        check_cancel(cancel)
        _sha(cid, 'local chunk identity')
        meta, _ = typed_descriptor(descriptor)
        if not first:
            h.update(b',')
        first = False
        h.update(canonical([cid, tagged('atlas.chunk-descriptor.v1', meta)]))
    h.update(b'],"interval":' + canonical(interval) + b',"manifests":[')
    first = True
    for mid, in reader._db.execute('SELECT id FROM snapshots ORDER BY id'):
        check_cancel(cancel)
        _sha(mid, 'manifest identity')
        if mid == key:
            continue
        # S1: the inventory is one bounded read batch. Identity was checked
        # when the reader opened and is checked once after the scan
        # (_seal_digest), also when the scan fails.
        body = reader.manifest(mid, batched=True, memo=False)
        if not first:
            h.update(b',')
        first = False
        h.update(canonical([mid, digest(body)]))
    h.update(b'],"parent_seal":' + canonical(parent_seal))
    h.update(b',"references":')
    _hash_pairs(h, references)
    h.update(b',"workflow_id":' + canonical(workflow_id) + b'}')
    return h.hexdigest()


def _seal_metadata(entry, workflow_id):
    return {'schema': SEAL_SCHEMA, 'workflow_id': workflow_id,
            'interval': entry.interval, 'logical_seal': entry.logical_seal,
            'parent_seal': entry.parent_seal,
            'references': entry.reference_ranges()}


def _manifest_bytes(key, metadata, arrays=None):
    if arrays is None:
        arrays = {'_carrier': {'dtype': '|u1', 'shape': [0], 'chunks': []}}
    return native._json({'schema': native._SCHEMA, 'invocation': key,
                         'arrays': arrays, 'metadata': metadata})


@dataclass(frozen=True, slots=True)
class SealedCandidate:
    entry: CatalogEntry
    expected_catalog_digest: str | None
    _owner: object


def _admitted_open(open_store):
    @wraps(open_store)
    def open_with_access(cls, catalog_path, *args, **kwargs):
        path = Path(catalog_path).absolute()
        with admitted((path.parent,)) as held:
            access, = held.values()
            return open_store(cls, access.store/path.name, *args, _access=access, **kwargs)
    return open_with_access


class IntervalStoreSet:
    """One workflow, one shared retained scope, at most eight pinned native handles."""

    def __init__(self, catalog_path, *, scope, workflow_id, catalog, catalog_digest, owner, access,
                 schema=RANGE_SCHEMA):
        self.catalog_path = catalog_path
        self._home_access = access.retain()
        self.scope, self.workflow_id = scope, workflow_id
        self._catalog, self.catalog_digest, self._owner = catalog, catalog_digest, owner
        self._schema = catalog.schema if catalog else schema        # a run keeps the format it started with
        self._handles = OrderedDict()

        self._candidate = None
        self._closed = False
        self._lock = threading.RLock()
        # S1: per-thread read-batch depth and outer-batch token (see read_batch).
        self._batch_state = threading.local()
        self.crash_hook = None
        self.opened_intervals = []
        # Step 9(a): set only on a read-only view from open_pending.
        self.pending_entry = None
        self._accepted_digest = None

    @classmethod
    @_admitted_open
    def create_migration(cls, catalog_path, *, workflow_id, scope, _access, cancel=None, schema=RANGE_SCHEMA):
        _sha(workflow_id, 'workflow identity')
        path = safe_path(catalog_path)
        owner = _owned(scope, catalog_retained_charge(None), lambda: None, cancel=cancel)
        return cls(path, scope=scope, workflow_id=workflow_id, catalog=None,
                   catalog_digest=None, owner=owner, access=_access, schema=schema)

    @classmethod
    @_admitted_open
    def open_catalog(cls, catalog_path, *, scope, _access, cancel=None):
        check_cancel(cancel)
        size = file_token(catalog_path)[2]
        # Read/decode transient on the run budget, scaled to the actual file
        # (L16); the read refuses a file that changed size since this stat.
        with _workspace(scope.run_budget, catalog_transient_charge(size), 'catalog-read'):
            decoded = read_catalog(catalog_path, expected_size=size)
            owner = _owned(scope, catalog_retained_charge(decoded[0]), lambda: decoded,
                           cancel=cancel)
        catalog, identity = owner.value
        result = cls(catalog_path, scope=scope, workflow_id=catalog.workflow_id,
                     catalog=catalog, catalog_digest=identity, owner=owner, access=_access)
        try:
            result._handle(catalog.entries[-1].interval, cancel=cancel)
            return result
        except BaseException:
            # The failure traceback still holds catalog/owner/result. Close native
            # resources, but keep the catalog allocation charged until that frame
            # and its decoded metadata become unreachable together.
            for handle in result._handles.values():
                handle.value.close()
                handle.close()
            result._handles.clear()
            result._closed = True
            result._home_access.close()
            raise

    @classmethod
    def open_pending(cls, catalog_path, *, scope, workflow_id, expected_catalog_digest,
                     expected_sha256, expected_logical_seal, head, producer_identity,
                     runtime_identity, cancel=None):
        """Read-only view of the accepted catalog plus one pending sealed file.

        Checks crash-completion state on the pending file (only unlisted file
        for the next interval, no sidecars, read-only seal, seal row present,
        and head/binding-index manifests present). Carried ``expected_sha256``,
        ``expected_logical_seal``, ``head`` and identities are accepted as
        issued by the runner's durable record without re-hashing the sealed
        file or re-walking its seal inventory. ``expected_catalog_digest`` None
        means no catalog yet (a pending interval 0).
        """
        _sha(workflow_id, 'workflow identity')
        if expected_catalog_digest is None:
            result = cls.create_migration(catalog_path, workflow_id=workflow_id, scope=scope, cancel=cancel)
        else:
            _sha(expected_catalog_digest, 'expected catalog digest')
            result = cls.open_catalog(catalog_path, scope=scope, cancel=cancel)
        try:
            if expected_catalog_digest is None:
                if os.path.lexists(result.catalog_path):
                    raise ContractError('pending root requires an absent catalog')
            elif result.catalog_digest != expected_catalog_digest:
                raise ContractError('stale expected catalog digest')
            if result.workflow_id != workflow_id:
                raise ContractError('pending view of a foreign workflow')
            entry = result._verify_pending(
                expected_sha256=expected_sha256, expected_logical_seal=expected_logical_seal,
                head=head, producer_identity=producer_identity, runtime_identity=runtime_identity,
                cancel=cancel)
            catalog = extended(workflow_id, result._schema, result._entries(), entry)
            view = pending_view_digest(expected_catalog_digest, entry)
            owner = _owned(scope, catalog_retained_charge(catalog), lambda: (catalog, view), cancel=cancel)
            previous, result._owner = result._owner, owner
            previous.close()
            result._catalog, result.catalog_digest = catalog, view
            result.pending_entry, result._accepted_digest = entry, expected_catalog_digest
            result._handle(entry.interval, cancel=cancel)
            return result
        except BaseException:
            # As open_catalog: close native resources, keep the catalog charge
            # until the failed frame becomes unreachable.
            for handle in result._handles.values():
                handle.value.close()
                handle.close()
            result._handles.clear()
            result._closed = True
            result._home_access.close()
            raise

    @property
    def head(self):
        return self._catalog.entries[-1] if self._catalog else None

    @property
    def accepted_catalog_digest(self):
        """Digest of the accepted catalog file this store set reads (Step 9(a))."""
        return self._accepted_digest if self.pending_entry is not None else self.catalog_digest

    def _entries(self):
        return self._catalog.entries if self._catalog else ()

    def _entry(self, interval):
        return self._entries()[interval]

    def _seals(self):
        """Every listed interval's seal, for the ranges of the next entry."""
        return seal_list(self._schema, self._entries())

    def _handle(self, interval, *, cancel=None, validate=True):
        check_cancel(cancel)
        with self._lock:
            if interval in self._handles:
                result = self._handles[interval]
                if validate:
                    result.value._check_identity()
                self._handles.move_to_end(interval)
                return result
            entry = self._entry(interval)
            candidate_open = self._candidate is not None and self._candidate._state == 'WRITING' and not self._candidate._closed
            if len(self._handles) >= MAX_OPEN_FILES - int(candidate_open):
                for old_interval, old in list(self._handles.items()):
                    # Pin preflight and native close happen under the same owner lock.
                    reader = old.value
                    try:
                        old.assert_unborrowed()
                    except (ValueError, RuntimeError):
                        continue
                    reader.close()
                    old.close()
                    del self._handles[old_interval]
                    break
                else:
                    raise ContractError('all eight native handles are pinned')
            path = relative_file(self.catalog_path.parent, entry.filename)
            with self.scope.reserve(ChargeSpec('interval-handle', HANDLE_CHARGE),
                                    required=True, cancel=cancel) as reservation:
                reader = None
                try:
                    reader = ReadOnlyNative(path, scope=self.scope)
                    check_cancel(cancel)
                    owner = reservation.commit(reader)
                except BaseException:
                    try:
                        if reader is not None:
                            reader.close()
                    finally:
                        reservation.close()
                    raise
            self._handles[interval] = owner
            self.opened_intervals.append(interval)
            # Bounded diagnostic tail, never an unbounded per-read history.
            if len(self.opened_intervals) > MAX_OPEN_FILES:
                del self.opened_intervals[:-MAX_OPEN_FILES]
            return owner

    @_serial
    def assert_cached_read_safe(self, *, cancel=None):
        """Fresh identity/path/sidecar checks for open handles."""
        check_cancel(cancel)
        for handle in self._handles.values():
            check_cancel(cancel)
            handle.value._check_identity()
        check_cancel(cancel)

    def _batched(self):
        return getattr(self._batch_state, 'depth', 0) > 0

    @contextmanager
    def read_batch(self, *, cancel=None):
        """One bounded sealed read batch on the calling thread (S1).

        The identity (path, links, sidecars, file token) of open sealed handles
        is checked when the batch starts (assert_cached_read_safe), and on
        body failure (_closing_check_after_failure, chaining ContractError if a
        file changed before re-raising); manifest and chunk reads on this thread
        inside the batch skip per-call identity checks. A file first opened
        inside the batch is checked by its own open. Payload checks are
        unchanged: every chunk's stored checksum and typed content hash are
        verified on every read, and manifests are validated (or served from the
        handle's memo). Cancellation is still checked on every call. Nested
        batches join the outer batch without extending its exit check. The batch
        must not span a yield to code outside it (the verified_read rule): each
        outer batch carries its own token and resets the thread's batch depth on
        exit, and a nested batch that outlives its outer batch refuses
        (ContractError).
        """
        state = self._batch_state
        depth = getattr(state, 'depth', 0)
        if depth:
            token = getattr(state, 'token', None)
            state.depth = depth + 1
            try:
                yield
            finally:
                if getattr(state, 'token', None) is token and state.depth > 1:
                    state.depth -= 1
                else:
                    # Its outer batch already ended: the thread's state belongs
                    # to no batch or to a later one, so it is left untouched.
                    raise ContractError(_NESTED_OUTLIVED)
            return
        self.assert_cached_read_safe(cancel=cancel)
        token = object()
        state.depth, state.token = 1, token
        try:
            yield
        except Exception as error:
            self._end_batch(state)
            _closing_check_after_failure(self.assert_cached_read_safe, error)
            raise
        except BaseException:
            self._end_batch(state)
            raise
        self._end_batch(state)

    @staticmethod
    def _end_batch(state):
        """Close this thread's outer batch."""
        state.depth, state.token = 0, None

    @_serial
    def held_manifest(self, snapshot_key, *, cancel=None):
        """The head's or a referenced interval's manifest, held; None when none has it. A miss takes no lease."""
        head = self.head
        if head is None:
            return None
        for interval in head.newest_first():
            handle = self._handle(interval, cancel=cancel, validate=False)
            if handle.value.contains('snapshots', snapshot_key):
                body = handle.value.manifest(snapshot_key, batched=self._batched())
                return _owned(self.scope, LIMITS.max_manifest_bytes, lambda: body, cancel=cancel,
                              dependencies=(handle,))
        return None

    @_serial
    def resolve_manifest(self, locator, *, cancel=None):
        handle = self._handle(locator.interval, cancel=cancel, validate=False)
        # Outside a read batch the call is exactly the former atomic read.
        if self._batched():
            load = lambda: handle.value.manifest(locator.snapshot_key, batched=True)
        else:
            load = lambda: handle.value.manifest(locator.snapshot_key)
        return _owned(self.scope, LIMITS.max_manifest_bytes, load, cancel=cancel,
                      dependencies=(handle,))

    @_serial
    def resolve_chunk(self, owner_interval, chunk_id, descriptor, *, cancel=None):
        typed = typed_descriptor(descriptor)
        handle = self._handle(owner_interval, cancel=cancel, validate=False)
        if self._batched():
            load = lambda: handle.value.chunk(chunk_id, descriptor, batched=True, typed=typed)
        else:
            load = lambda: handle.value.chunk(chunk_id, descriptor, typed=typed)
        with _workspace(self.scope.run_budget, LIMITS.codec_workspace_bytes + 8 * NATIVE_CHUNK_BYTES,
                        'interval-chunk-decode'):
            return _owned(self.scope, NATIVE_CHUNK_BYTES, load, cancel=cancel,
                          dependencies=(handle,))

    @_serial
    def begin_interval(self, parent, *, producer_identity, runtime_identity, cancel=None, query_quota_bytes=None,
                       saved_ids=None):
        check_cancel(cancel)
        if len(self._handles) == MAX_OPEN_FILES:
            for interval, owner in list(self._handles.items()):
                try:
                    owner.assert_unborrowed()
                except (ValueError, RuntimeError):
                    continue
                owner.value.close()
                owner.close()
                del self._handles[interval]
                break
            else:
                raise ContractError('all eight native handles are pinned')
        candidate = UnlistedCandidate(self, producer_identity, runtime_identity, cancel=cancel,
                                      query_quota_bytes=query_quota_bytes, saved_ids=saved_ids)
        self._candidate = candidate
        return candidate

    @_serial
    def quarantine_orphan(self, *, reason, cancel=None):
        """Logged quarantine of an orphaned candidate for the next interval (M5).

        Under the catalog publication lock, refuses if the directory holds
        another catalog or if a sealed orphan has no seal row. The orphan and
        every SQLite sidecar (-journal, -wal, -shm) are renamed, never deleted,
        to one unique diagnostic name; sidecars move first and, if any rename
        fails, every moved file is renamed back. Time, reason, sizes and
        SHA-256 are appended to '<catalog>.quarantine.jsonl' and logged.
        Returns the record, or None when there is nothing to quarantine.
        """
        check_cancel(cancel)
        interval = len(self._entries())
        main = relative_file(self.catalog_path.parent, f'interval-{interval:04d}.sqlite')
        paths = [Path(str(main) + suffix) for suffix in _SIDECAR_SUFFIXES] + [main]
        with publication_lock(self.catalog_path):
            check_cancel(cancel)
            present = []
            for path in paths:
                try:
                    path.lstat()
                except FileNotFoundError:
                    continue
                present.append(path)
            if not present:
                return None
            # A3: one catalog per directory. Refuse unless the directory is
            # provably dedicated to this catalog, and unless a sealed orphan
            # carries this workflow's seal for this interval and parent.
            foreign = _foreign_catalog_file(self.catalog_path, cancel)
            if foreign is not None:
                raise ContractError('refusing to quarantine: directory is not dedicated to this catalog '
                                    f'({foreign!r} belongs to another catalog)')
            if main in present:
                # A sidecar-only orphan has no seal to check; the dedicated-
                # directory scan above still guards it.
                self._check_orphan_seal(main, interval, cancel)
            check_cancel(cancel)
            stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
            suffix = f'.quarantined-{stamp}-{uuid.uuid4().hex}'
            moved, failure = [], None
            for path in present:
                target = path.with_name(path.name + suffix)
                try:
                    _rename_no_replace(path, target)
                except OSError as exc:
                    failure = exc
                    break
                moved.append((path, target))
            if failure is not None:
                # A4: the orphan and its sidecars move as one unit. Rename
                # every already moved file back (never replacing) so a failed
                # quarantine leaves nothing half-moved; anything that cannot
                # be put back stays listed in the logged record.
                for original, target in reversed(list(moved)):
                    try:
                        _rename_no_replace(target, original)
                    except OSError:
                        continue
                    moved.remove((original, target))
            files, unhashed = [], False
            for original, target in moved:
                # The record is always written once files have moved: a moved
                # file that cannot be read (for example another process's
                # handle without read sharing) is logged without a hash.
                row = {'original': original.name, 'quarantined': target.name, 'bytes': None, 'sha256': None}
                try:
                    h = hashlib.sha256()
                    with target.open('rb') as stream:
                        while True:
                            block = stream.read(NATIVE_CHUNK_BYTES)
                            if not block:
                                break
                            h.update(block)
                    row['bytes'], row['sha256'] = target.stat().st_size, h.hexdigest()
                except OSError as exc:
                    row['error'] = type(exc).__name__
                    unhashed = True
                files.append(row)
            record = {'schema': QUARANTINE_SCHEMA, 'time_utc': stamp, 'reason': reason,
                      'workflow_id': self.workflow_id, 'catalog_digest': self.catalog_digest,
                      'interval': interval, 'complete': failure is None, 'files': files}
            line = canonical(record)
            log_path = safe_path(str(self.catalog_path) + '.quarantine.jsonl')
            with log_path.open('ab') as log:
                log.write(line + b'\n')
                flush_file(log)
            _LOG.warning('interval candidate quarantined: %s', line.decode('ascii'))
            if failure is not None:
                if moved:
                    raise ContractError('orphan quarantine incomplete; files that could not be '
                                        'renamed back are logged') from failure
                raise ContractError('orphan quarantine refused: a file could not be renamed; '
                                    'every moved file was renamed back') from failure
            if unhashed:
                raise ContractError('orphan quarantine complete but some moved files could not be '
                                    'hashed; see the quarantine log')
            return record

    def _check_orphan_seal(self, main, interval, cancel):
        """A sealed (read-only) orphan must carry this catalog's own seal."""
        if not _immutable(main):
            return
        refusal = 'refusing to quarantine a sealed file that is not this catalog\'s candidate'
        with _workspace(self.scope.run_budget, HANDLE_CHARGE + 8 * LIMITS.max_manifest_bytes,
                        'quarantine-seal-check'):
            try:
                reader = ReadOnlyNative(main, scope=self.scope)
            except ContractError as exc:
                raise ContractError(refusal) from exc
            try:
                try:
                    body = reader.manifest(seal_key(self.workflow_id, interval), memo=False)
                except KeyError:
                    raise ContractError(refusal) from None
                check_cancel(cancel)
                del body
            finally:
                reader.close()

    @_serial
    def promote(self, sealed, *, expected_catalog_digest, cancel=None):
        if expected_catalog_digest != self.catalog_digest or expected_catalog_digest != sealed.expected_catalog_digest:
            raise ContractError('stale expected catalog digest')
        entry = sealed.entry
        candidate = cast('UnlistedCandidate', self._candidate)
        self._publish(entry, candidate.path, 'sealed candidate changed before promotion', cancel)
        candidate._state = 'CATALOG_PROMOTED'
        candidate.close()
        return entry

    def _publish(self, entry, path, refusal, cancel):
        """Add the sealed file at ``path`` to the catalog on disk, then use that catalog."""
        catalog = extended(self.workflow_id, self._schema, self._entries(), entry)
        # L16: rewrite transient scaled to the new catalog's size bound (old
        # file + the new entry's wire + generation digits); the retained owner
        # for the new catalog is reserved before publication, so a refusal
        # cannot follow an accepted catalog replacement.
        old_size = file_token(self.catalog_path)[2] if self._catalog is not None else 128
        new_size = old_size + len(canonical(catalog.entries[-1].to_wire(self._schema))) + 64

        def still_sealed():
            # Another process can move the file. Under the publication lock just before durable replace:
            # refuse if missing or sidecars appear.
            try:
                file_token(path, reject_sidecars=True)
            except (OSError, ContractError) as exc:
                raise ContractError(refusal) from exc

        _publication_boundary()
        booked = self._owner.charged_bytes - OWNER_BYTES + entry_retained_charge(catalog)
        with self.scope.reserve(ChargeSpec('interval-owned', booked), required=True, cancel=cancel) as reservation:
            with _workspace(self.scope.run_budget, catalog_transient_charge(new_size), 'catalog-rewrite'):
                identity = publish_catalog(self.catalog_path, catalog,
                                           expected_digest=self.catalog_digest,
                                           cancel=cancel, crash_hook=self.crash_hook,
                                           precondition=still_sealed)
            owner = reservation.commit((catalog, identity))
        previous_owner, self._owner = self._owner, owner
        previous_owner.close()
        self._catalog, self.catalog_digest = catalog, identity

    def _verify_pending(self, *, expected_sha256, expected_logical_seal, head,
                        producer_identity, runtime_identity, cancel=None):
        check_cancel(cancel)
        entries = self._entries()
        interval = len(entries)
        name = f'interval-{interval:04d}.sqlite'
        listed = {os.path.normcase(entry.filename) for entry in entries}
        other = _other_unlisted_interval_file(self.catalog_path.parent, listed, os.path.normcase(name), cancel)
        if other is not None:
            raise ContractError(f'refusing: another unlisted interval file or sidecar is present ({other!r})')
        path = relative_file(self.catalog_path.parent, name)
        if not _immutable(path):
            raise ContractError('pending interval file is not sealed read-only')
        parent_seal = self.head.logical_seal if self.head else None
        with _workspace(self.scope.run_budget, HANDLE_CHARGE + 8 * LIMITS.max_manifest_bytes,
                        'pending-seal-verify'):
            verifier = ReadOnlyNative(path, scope=self.scope)
            try:
                try:
                    body = verifier.manifest(seal_key(self.workflow_id, interval), memo=False)
                except KeyError:
                    raise ContractError("pending file does not carry this workflow's seal "
                                        'for the next interval') from None
                metadata = native._parse(body)['metadata']
                if metadata['schema'] == SEAL_SCHEMA:       # ranges stay ranges, however long the run
                    references = References(metadata['references'], self._seals())
                else:
                    references = tuple(map(tuple, metadata['references']))
                entry = CatalogEntry(interval, name, expected_sha256, expected_logical_seal,
                                     interval - 1 if interval else None, parent_seal, head,
                                     producer_identity, runtime_identity,
                                     references)
                del metadata, body
                self._check_pending_head(verifier, entry, cancel)
            finally:
                verifier.close()
        return entry

    def _check_pending_head(self, verifier, entry, cancel):
        """Ensure the head root and binding index root manifests exist."""
        head = entry.head

        def body(locator):
            check_cancel(cancel)
            try:
                if locator.interval == entry.interval:
                    return verifier.manifest(locator.snapshot_key, memo=False)
                return self._handle(locator.interval, cancel=cancel).value.manifest(locator.snapshot_key)
            except KeyError:
                raise ContractError('pending head manifest is missing') from None
        body(head.root_key)
        body(head.array_bindings.root_key)

    @_serial
    def adopt_and_promote(self, *, expected_sha256, expected_logical_seal, head,
                          producer_identity, runtime_identity, expected_catalog_digest,
                          cancel=None):
        """Promote a sealed, unlisted next-interval file after its reader passed.

        Checks crash-completion state beforehand (_verify_pending: only
        unlisted next-interval file, no sidecars, read-only seal, seal row and
        head manifests present) and checks file presence/sidecars plus the
        expected catalog digest under the publication lock inside
        publish_catalog. Carried identities and digests are accepted as
        recorded without re-hashing the sealed file or re-walking its seal
        inventory. Serialised with quarantine_orphan by the publication lock.
        """
        check_cancel(cancel)
        if expected_catalog_digest != self.catalog_digest:
            raise ContractError('stale expected catalog digest')
        entry = self._verify_pending(
            expected_sha256=expected_sha256, expected_logical_seal=expected_logical_seal,
            head=head, producer_identity=producer_identity, runtime_identity=runtime_identity,
            cancel=cancel)
        path = relative_file(self.catalog_path.parent, entry.filename)
        if self.crash_hook:
            self.crash_hook('adopt_verified')
        self._publish(entry, path, 'pending interval file changed before adoption', cancel)
        return entry

    @_serial
    def close(self):
        if self._closed:
            return
        if self._candidate is not None and not self._candidate._closed:
            self._candidate.close()
        for interval, owner in list(self._handles.items()):
            reader = owner.value
            reader.close()
            owner.close()
            del self._handles[interval]
        self._catalog = None

        self._owner.close()
        self._closed = True
        self._home_access.close()

_HEADER_STRUCT = struct.Struct('<8sI4xQQQ')
_ROW_DTYPE = np.dtype([('id', 'S32'), ('at', '<i4')])
MAPPED_INDEX_CHARGE = 64 << 10
MIN_MERGE_WORKSPACE_BYTES = 1 << 20
MAX_MERGE_WORKSPACE_BYTES = 16 << 20
MERGE_FIXED_OVERHEAD = 512 << 10
BYTES_PER_ROW = 224
FETCH_BATCH = 512
DIGEST_CHUNK = 1024


class _SavedIdsIndex:
    """Writer-only cache of the earliest holder of each sealed chunk and snapshot."""

    def __init__(self, writer, pre_open, cancel):
        self.stores = writer.stores
        self.entries = self.stores._entries()
        self.pre_open = pre_open
        self.cancel = cancel
        self.poll = writer._poll_saved_cancel
        self.owner = self.scratch = None
        self.acquired_stages = set()

    class _Unavailable(Exception):
        pass

    @staticmethod
    @contextmanager
    def _cache_io(*, opening=False):
        try:
            yield
        except InterruptedError:
            raise
        except OSError as error:
            if (opening or error.errno in (errno.ENOSPC, getattr(errno, 'EDQUOT', -1))
                    or getattr(error, 'winerror', None) in (112, 39)):
                raise _SavedIdsIndex._Unavailable(str(error)) from error
            raise

    def _reader(self, idx):
        self.poll(self.cancel)
        with self.stores._lock:
            if idx not in self.stores._handles:
                self._release_temp_handles(self.pre_open, only_if_full=True)
            return self.stores._handle(idx, cancel=self.cancel, validate=False).value._db

    def _release_temp_handles(self, pre_open, *, only_if_full=False):
        with self.stores._lock:
            if only_if_full and len(self.stores._handles) < MAX_OPEN_FILES:
                return
            for interval in list(self.stores._handles):
                if interval in pre_open:
                    continue
                owner = self.stores._handles[interval]
                try:
                    owner.assert_unborrowed()
                except (ValueError, RuntimeError):
                    continue
                owner.value.close()
                owner.close()
                del self.stores._handles[interval]
                if only_if_full and len(self.stores._handles) < MAX_OPEN_FILES:
                    break

    def _counts(self, idx):
        db = self._reader(idx)
        counts = []
        for table in ('chunks', 'snapshots'):
            self.poll(self.cancel)
            cursor = db.execute(f'SELECT count(*) FROM {table}')
            try:
                counts.append(cursor.fetchone()[0])
            finally:
                cursor.close()
        return counts

    def _fill_cursor_slice(self, cursor, interval, arr, filled=0):
        try:
            while filled < len(arr):
                self.poll(self.cancel)
                part = cursor.fetchmany(min(FETCH_BATCH, len(arr) - filled))
                if not part:
                    break
                end = filled + len(part)
                arr['id'][filled:end] = np.frombuffer(bytes.fromhex(''.join(key for key, in part)), 'S32')
                arr['at'][filled:end] = interval
                filled = end
                part = None
            return filled
        finally:
            arr = part = None

    def _batch(self, table, start, end, count):
        try:
            arr = np.empty(count, _ROW_DTYPE)
            filled = 0
            for idx in range(start, end):
                cursor = self._reader(idx).execute(f'SELECT id FROM {table}')
                try:
                    filled = self._fill_cursor_slice(cursor, idx, arr, filled)
                finally:
                    cursor.close()
            if len(arr) > 1:
                order = arr['id'].argsort(kind='stable')
                arr = arr[order]
                order = None
                mask = np.empty(len(arr), dtype=bool)
                mask[0] = True
                mask[1:] = arr['id'][1:] != arr['id'][:-1]
                arr = arr[mask]
                mask = None
            return arr
        finally:
            arr = order = mask = None

    def _table(self, out, old_f, offset, old_total, n_files, kept, end, table, count):
        cursor = arr = None
        remaining = count
        try:
            if count and end == kept + 1:
                cursor = self._reader(kept).execute(f'SELECT id FROM {table} ORDER BY id')
            elif count:
                arr = self._batch(table, kept, end, count)

            def next_new():
                nonlocal arr, remaining
                if cursor is None:
                    out_arr, arr = arr, None
                    return out_arr
                if remaining:
                    arr = np.empty(min(self.rows_cap, remaining), _ROW_DTYPE)
                    remaining -= self._fill_cursor_slice(cursor, kept, arr)
                    out_arr, arr = arr, None
                    return out_arr
                return None

            old_remaining = old_total if old_f is not None and kept else 0
            if old_remaining:
                old_f.seek(offset)

            def next_old():
                nonlocal old_remaining
                blk = None
                try:
                    while old_remaining > 0:
                        self.poll(self.cancel)
                        take = min(self.rows_cap, old_remaining)
                        blk = np.fromfile(old_f, _ROW_DTYPE, count=take)
                        old_remaining -= len(blk)   # advance by physical rows read
                        if kept < n_files:
                            blk = blk[blk['at'] < kept]
                        if len(blk) > 0:
                            return blk
                        blk = None
                    return None
                except BaseException:
                    blk = None
                    raise

            old_blk = new_blk = old_view = new_view = tail = None
            old_pos = new_pos = out_count = 0
            try:
                old_blk = next_old()
                new_blk = next_new()
                while old_blk is not None and new_blk is not None:
                    self.poll(self.cancel)
                    old_view = old_blk[old_pos:]
                    new_view = new_blk[new_pos:]
                    old_max = old_view['id'][-1]
                    new_max = new_view['id'][-1]
                    cut_key = old_max if old_max <= new_max else new_max
                    old_end = len(old_view) if old_max == cut_key else int(old_view['id'].searchsorted(cut_key, side='right'))
                    new_end = len(new_view) if new_max == cut_key else int(new_view['id'].searchsorted(cut_key, side='right'))
                    out_count += self._write_merged_segment(out, old_view[:old_end], new_view[:new_end])
                    old_pos += old_end
                    new_pos += new_end
                    old_view = new_view = None
                    if old_pos == len(old_blk):
                        old_blk = None
                        old_blk = next_old()
                        old_pos = 0
                    if new_pos == len(new_blk):
                        new_blk = None
                        new_blk = next_new()
                        new_pos = 0
                # True EOF on at least one stream: flush the remaining stream directly
                while old_blk is not None:
                    self.poll(self.cancel)
                    tail = old_blk[old_pos:]
                    if len(tail):
                        with _SavedIdsIndex._cache_io():
                            out.write(memoryview(tail).cast('B'))
                        out_count += len(tail)
                    tail = old_blk = None
                    old_blk = next_old()
                    old_pos = 0
                while new_blk is not None:
                    self.poll(self.cancel)
                    tail = new_blk[new_pos:]
                    if len(tail):
                        with _SavedIdsIndex._cache_io():
                            out.write(memoryview(tail).cast('B'))
                        out_count += len(tail)
                    tail = new_blk = None
                    new_blk = next_new()
                    new_pos = 0
            finally:
                old_blk = new_blk = old_view = new_view = tail = None
            return out_count
        finally:
            arr = None
            if cursor is not None:
                cursor.close()

    @staticmethod
    def _write_merged_segment(out, old_seg, new_seg):
        pos = in_bounds = dup = ib_idx = keep = new_out = merged = old_mask = None
        try:
            m, k = len(old_seg), len(new_seg)
            if m == 0:
                if k:
                    with _SavedIdsIndex._cache_io():
                        out.write(memoryview(new_seg).cast('B'))
                return k
            if k == 0:
                with _SavedIdsIndex._cache_io():
                    out.write(memoryview(old_seg).cast('B'))
                return m
            pos = old_seg['id'].searchsorted(new_seg['id'])
            # When old_end < len(old_view), new_seg may hold keys strictly between
            # old_seg['id'][-1] and cut_key, giving pos == m; guard with in_bounds.
            in_bounds = pos < m
            dup = np.zeros(k, dtype=bool)
            if in_bounds.any():
                ib_idx = pos[in_bounds]
                dup[in_bounds] = (old_seg['id'][ib_idx] == new_seg['id'][in_bounds])
                ib_idx = None
            in_bounds = None
            keep = ~dup
            dup = None
            keep_n = int(keep.sum())
            if keep_n == 0:
                pos = keep = None
                with _SavedIdsIndex._cache_io():
                    out.write(memoryview(old_seg).cast('B'))
                return m
            total = m + keep_n
            new_out = pos[keep] + np.arange(keep_n, dtype=np.intp)
            pos = None
            merged = np.empty(total, dtype=_ROW_DTYPE)
            merged[new_out] = new_seg[keep]
            keep = None
            old_mask = np.ones(total, dtype=bool)
            old_mask[new_out] = False
            new_out = None
            merged[old_mask] = old_seg
            old_mask = None
            with _SavedIdsIndex._cache_io():
                out.write(memoryview(merged).cast('B'))
            merged = None
            return total
        finally:
            old_seg = new_seg = pos = in_bounds = dup = ib_idx = keep = new_out = merged = old_mask = None

    @staticmethod
    def _foreign(path):
        _LOG.warning('Leaving %s untouched. It can be deleted if Atlas created it.', path)
        raise SavePointRefused(str(path))

    def _create_stage(self, path, *, private_scratch):
        try:
            info = ordinary_leaf(path)
        except SavePointRefused:
            self._foreign(path)
        if info is not None:
            if not stat.S_ISREG(info.st_mode):
                self._foreign(path)
            if info.st_size:
                with self._cache_io(opening=True), path.open('rb') as prior:
                    if prior.read(8) not in (b'ATLSIDST', b'ATLSID01'):
                        self._foreign(path)
            elif not private_scratch:
                self._foreign(path)
            path.unlink()
        with self._cache_io(opening=True):
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        self.acquired_stages.add(path)
        try:
            return os.fdopen(fd, 'wb')
        except BaseException:
            os.close(fd)
            raise

    @contextmanager
    def _open_stage(self, path, *, private_scratch):
        with self._cache_io():
            out = self._create_stage(path, private_scratch=private_scratch)
        try:
            with self._cache_io():
                out.write(b'ATLSIDST' + bytes(32))
                flush_file(out)
            yield out
        except BaseException:
            try:
                out.close()
            except OSError as error:
                _LOG.warning('Closing failed saved ID stage: %s', error)
            raise
        else:
            with self._cache_io():
                out.close()

    def _prefix(self, path):
        path, info = ordinary_info(path)
        if info is None:
            return None, 0, 0, 0, 0
        if not stat.S_ISREG(info.st_mode):
            self._foreign(path)
        with self._cache_io(opening=True):
            old_f = path.open('rb')
        try:
            hdr = old_f.read(40)
            if len(hdr) < 8 or hdr[:6] != b'ATLSID' or not hdr[6:8].isdigit():
                self._foreign(path)
            if len(hdr) == 40:
                magic, version, n_files, chunks, snapshots = _HEADER_STRUCT.unpack(hdr)
                if magic == b'ATLSID01' and version == 1:
                    entries = self.entries
                    n_target = len(entries)
                    kept = 0
                    limit = min(n_files, n_target)
                    while kept < limit:
                        self.poll(self.cancel)
                        take = min(DIGEST_CHUNK, limit - kept)
                        raw = old_f.read(32 * take)
                        for i in range(take):
                            if raw[32 * i : 32 * (i + 1)] != bytes.fromhex(entries[kept].file_sha256):
                                limit = kept
                                break
                            kept += 1
                    if kept:
                        return old_f, n_files, chunks, snapshots, kept
        except BaseException:
            old_f.close()
            raise
        old_f.close()
        return None, 0, 0, 0, 0

    def _build(self, writer, path, persistent):
        if persistent:
            old_f, n_files, chunks, snapshots, kept = self._prefix(path)
        else:
            old_f, n_files, chunks, snapshots, kept = None, 0, 0, 0, 0
        target = len(self.entries)
        previous = pending = None
        try:
            if kept == n_files == target:
                return path, chunks, snapshots
            protected = 16 << 20
            if os.stat(path.parent).st_dev == os.stat(writer.path.parent).st_dev:
                quota = writer._query_quota_bytes
                if quota is not None:
                    protected = LIMITS.max_store_bytes + LIMITS.max_staging_bytes + quota
                protected += LIMITS.max_store_bytes
            stages = Path(str(path) + '.tmp'), Path(str(path) + '.tmp2')
            stage = stages[0]
            while True:
                self.poll(self.cancel)
                end = kept
                new_c = new_s = 0
                if end < target:
                    new_c, new_s = pending if pending is not None else self._counts(end)
                    pending = None
                    end += 1
                    while end < target and new_c + new_s <= self.rows_cap:
                        c, s = self._counts(end)
                        if new_c + new_s + c + s > self.rows_cap:
                            pending = c, s
                            break
                        new_c += c
                        new_s += s
                        end += 1
                estimate = 40 + 32 * end + 36 * (chunks + snapshots + new_c + new_s)
                if shutil.disk_usage(path.parent).free < protected + estimate:
                    return None
                self.poll(self.cancel)
                with self._open_stage(stage, private_scratch=not persistent) as out:
                    for start in range(0, end, DIGEST_CHUNK):
                        self.poll(self.cancel)
                        with self._cache_io():
                            out.write(b''.join(bytes.fromhex(self.entries[i].file_sha256)
                                               for i in range(start, min(start + DIGEST_CHUNK, end))))
                    base = 40 + 32 * n_files
                    out_c = self._table(out, old_f, base, chunks, n_files, kept, end, 'chunks', new_c)
                    out_s = self._table(out, old_f, base + 36 * chunks, snapshots,
                                        n_files, kept, end, 'snapshots', new_s)
                    self.poll(self.cancel)
                    with self._cache_io():
                        out.seek(0)
                        out.write(_HEADER_STRUCT.pack(b'ATLSID01', 1, end, out_c, out_s))
                        flush_file(out)
                if old_f is not None:
                    old_f.close()
                    old_f = None
                if previous is not None:
                    previous.unlink()
                    self.acquired_stages.remove(previous)
                if end == target:
                    return stage, out_c, out_s
                n_files = kept = end
                chunks, snapshots = out_c, out_s
                previous = stage
                stage = stages[1] if stage == stages[0] else stages[0]
                with self._cache_io(opening=True):
                    old_f = previous.open('rb')
        finally:
            if old_f is not None:
                old_f.close()

    def _prepare(self, writer):
        path = writer._saved_ids_path
        if path is not None:
            try:
                result = self._build(writer, path, True)
            except SavePointRefused as error:
                _LOG.warning('Saved ID path unavailable: %s', error)
                self._cleanup()
            else:
                if result is None:
                    return None
                stage, chunks, snapshots = result
                if stage != path:
                    self.poll(self.cancel)
                    # A failure after rename must propagate even if directory sync ran out of space.
                    durable_replace(stage, path)
                    self.acquired_stages.remove(stage)
                return path, chunks, snapshots
        store_hash = hashlib.sha256(str(self.stores.catalog_path.resolve()).encode('utf-8')).hexdigest()[:16]
        folder, info = ordinary_info(Path(tempfile.gettempdir()) / f'atlas-saved-ids-{store_hash}')
        if info is None:
            with self._cache_io(opening=True):
                folder.mkdir(mode=0o700)
        elif not stat.S_ISDIR(info.st_mode):
            self._foreign(folder)
        self.scratch = folder
        return self._build(writer, folder / 'index', False)

    def open(self, writer):
        self.poll(self.cancel)
        budget = writer.scope.run_budget
        scratch = min(MAX_MERGE_WORKSPACE_BYTES, budget.available_bytes // 2)
        if scratch < MIN_MERGE_WORKSPACE_BYTES:
            return False
        with budget.try_reserve(scratch, category='interval-saved-ids') as funded:
            if not funded:
                return False
            self.rows_cap = min(65_536, (scratch - MERGE_FIXED_OVERHEAD) // BYTES_PER_ROW)
            try:
                result = self._prepare(writer)
            except (SavePointRefused, self._Unavailable) as error:
                _LOG.warning('Saved IDs unavailable: %s', error)
                return False
            if result is None:
                return False
            path, chunks, snapshots = result
        base = 40 + 32 * len(self.entries)
        self.tables = {'chunks': (base, chunks), 'snapshots': (base + 36 * chunks, snapshots)}
        self.poll(self.cancel)
        reservation = writer.scope.reserve(ChargeSpec('interval-owned', MAPPED_INDEX_CHARGE),
                                           required=False, cancel=self.cancel)
        if reservation is None:
            return False
        f = mm = None
        try:
            try:
                f = path.open('rb')
                mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            except InterruptedError:
                raise
            except (OSError, MemoryError, OverflowError) as error:
                _LOG.warning('Cannot map saved IDs: %s', error)
                return False
            self.poll(self.cancel)
            self.owner = reservation.commit((f, mm))
            return True
        finally:
            if self.owner is None:
                try:
                    if mm is not None:
                        mm.close()
                finally:
                    try:
                        if f is not None:
                            f.close()
                    finally:
                        reservation.close()

    def find(self, table, key_bytes):
        base, count = self.tables[table]
        mm = self.owner.value[1]
        lo, hi = 0, count
        while lo < hi:
            mid = (lo + hi) >> 1
            off = base + mid * 36
            cell = mm[off:off + 32]
            if cell < key_bytes:
                lo = mid + 1
            elif cell > key_bytes:
                hi = mid
            else:
                return struct.unpack_from('<i', mm, off + 32)[0]
        return None

    def _cleanup(self):
        for stage in self.acquired_stages:
            try:
                stage.unlink(missing_ok=True)
            except OSError as error:
                _LOG.warning('Cannot remove saved ID stage %s: %s', stage, error)
        self.acquired_stages.clear()
        if self.scratch is not None:
            try:
                self.scratch.rmdir()
            except OSError as error:
                _LOG.warning('Cannot remove saved ID directory %s: %s', self.scratch, error)
            self.scratch = None

    def close(self):
        try:
            if self.owner is not None:
                f, mm = self.owner.value
                try:
                    for resource in (mm, f):
                        try:
                            resource.close()
                        except OSError as error:
                            _LOG.warning('Cannot close saved ID resource: %s', error)
                finally:
                    self.owner.close()
                    self.owner = None
        finally:
            self._cleanup()


class UnlistedCandidate:
    """One unlisted writer. The sole final seal write is followed by read-only mode."""

    def __init__(self, stores, producer_identity, runtime_identity, *, cancel=None, query_quota_bytes=None,
                 saved_ids=None):
        _sha(producer_identity, 'producer identity')
        _sha(runtime_identity, 'runtime identity')
        self.stores, self.scope, self.workflow_id = stores, stores.scope, stores.workflow_id
        self.interval = len(stores._entries())
        self.producer_identity, self.runtime_identity = producer_identity, runtime_identity
        self.expected_catalog_digest = stores.catalog_digest
        self.path = relative_file(stores.catalog_path.parent, f'interval-{self.interval:04d}.sqlite')
        self._state, self._closed, self._failed = 'WRITING', False, False
        self._references = set()
        self._saved_ids_path = None if saved_ids is None else Path(saved_ids)
        self._saved_index = None
        self._query_quota_bytes = query_quota_bytes
        self._cancel = cancel
        self._lock = threading.RLock()
        self._sealed = None
        self._reader = None
        self.limits = LIMITS
        self.compression = native.Compression()
        # G8: the chunk binding (count, sum) lives with the statistics, so a
        # caller that restores _stats after a SAVEPOINT rollback restores it too.
        self._stats = {'encodes': 0, 'local_chunks': 0, 'manifests': 0,
                       'manifest_bytes': 0, 'encoded_payload_bytes': 0,
                       'retained_record_bytes': 0, _CHUNK_BINDING_STAT: (0, 0)}
        check_cancel(cancel)
        with self.scope.reserve(ChargeSpec('interval-owned', WRITER_CHARGE),
                                required=True, cancel=cancel) as reservation:
            self._owner = reservation.commit(None)
        try:
            check_cancel(cancel)
            if self.interval:
                try:
                    self._open_saved_ids(cancel)
                except MemoryLimitError as error:
                    _drop_preserved_workspaces(error)
                    self._close_saved_ids()
            # O_EXCL makes orphan collision a refusal, including stale sealed files.
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            import blosc2
            self._blosc = blosc2
            self._db = sqlite3.connect(self.path, isolation_level=None, timeout=0,
                                       check_same_thread=False)
            self._db.execute('PRAGMA journal_mode=DELETE')
            self._db.execute('PRAGMA synchronous=FULL')
            self._db.execute('PRAGMA trusted_schema=OFF')
            self._db.execute(f'PRAGMA cache_size=-{LIMITS.sqlite_cache_bytes // 1024}')
            page = self._db.execute('PRAGMA page_size').fetchone()[0]
            self._max_bytes = LIMITS.max_store_bytes
            if query_quota_bytes is not None:
                # Past the usual size, grow only into disk the start check doesn't set aside.
                self._max_bytes = max(self._max_bytes, shutil.disk_usage(self.path.parent).free
                    - LIMITS.max_store_bytes - LIMITS.max_staging_bytes - query_quota_bytes)
            self._db.execute(f'PRAGMA max_page_count={self._max_bytes // page}')
            self._db.execute('BEGIN IMMEDIATE')
            for ddl in native._DDL.values():
                self._db.execute(ddl)
            self._db.execute('INSERT INTO settings VALUES(1,?)',
                             (native._json({'schema': native._SCHEMA, 'chunk_bytes': NATIVE_CHUNK_BYTES}),))
        except BaseException:
            try:
                self._close_saved_ids()
            finally:
                try:
                    if hasattr(self, '_db'):
                        self._db.close()
                finally:
                    self._owner.close()
                    self._closed = True
            raise

    def _writing(self, cancel=None):
        try:
            check_cancel(cancel)
        except BaseException:
            self._failed = True
            raise

    @_serial
    def check_usable(self, *, cancel=None):
        """Require this specific candidate to remain an open writer."""
        if self._closed or self._failed or self._state != 'WRITING':
            raise ContractError('candidate is not a usable writer')
        self._owner.value
        self._writing(cancel)

    @_serial
    def sealed_ancestor_stores(self, owners, *, cancel=None):
        """Admit this segment's sealed inputs and record their actual lineage."""
        self.check_usable(cancel=cancel)
        if any(not 0 <= owner <= self.interval for owner in owners):
            raise ContractError('segment owner is outside the candidate ancestry')
        if self.interval in owners:
            return None
        owners = sorted(owners)
        for owner in reversed(owners):      # a later interval brings most earlier ones with it
            self._reference(owner)
        for owner in owners:
            self.stores._handle(owner, cancel=cancel, validate=not self.stores._batched())
        return self.stores

    def _reference(self, owner):
        # An interval already here brought its own references with it.
        if owner != self.interval and owner not in self._references:
            entry = self.stores._entry(owner)
            self._references.add(owner)
            # Preserve complete required closure in the successor's reference set.
            self._references.update(entry.reference_intervals())

    @_serial
    def find_manifest(self, snapshot_key, *, cancel=None):
        self._writing(cancel)
        _sha(snapshot_key, 'snapshot identity')
        if self._db.execute('SELECT 1 FROM snapshots WHERE id=?', (snapshot_key,)).fetchone():
            return SnapshotLocator(self.workflow_id, self.interval, snapshot_key)
        owner = self._earliest_holder('snapshots', snapshot_key, cancel)
        return None if owner is None else SnapshotLocator(self.workflow_id, owner, snapshot_key)

    def _poll_saved_cancel(self, cancel):
        check_cancel(cancel)
        if self._cancel is not None and self._cancel is not cancel:
            check_cancel(self._cancel)

    def _open_saved_ids(self, cancel):
        with self.stores._lock:
            pre_open = frozenset(self.stores._handles)
        index = _SavedIdsIndex(self, pre_open, cancel if cancel is not None else self._cancel)
        try:
            if index.open(self):
                self._saved_index = index
        finally:
            try:
                if self._saved_index is None:
                    index.close()
            finally:
                index._release_temp_handles(pre_open)

    def _close_saved_ids(self):
        index, self._saved_index = self._saved_index, None
        if index is not None:
            index.close()

    def _earliest_holder(self, table, key, cancel):
        """Earliest sealed interval that saved this id, now referenced; None when it is new."""
        if not self.interval:
            return None
        if self._saved_index is not None:
            owner = self._saved_index.find(table, bytes.fromhex(key))
            if owner is None:
                return None
            self._reference(owner)
            return owner
        token = cancel if cancel is not None else self._cancel
        try:
            for owner in range(self.interval):
                self._poll_saved_cancel(cancel)
                if self.stores._handle(owner, cancel=token, validate=False).value.contains(table, key):
                    self._reference(owner)
                    return owner
        except (InterruptedError, CancelledError):
            self._failed = True
            raise
        return None

    @contextmanager
    def _room(self, count, category):
        """Drop the optional mapping before retrying mandatory save work."""
        with ExitStack() as held:
            try:
                held.enter_context(_workspace(self.scope.run_budget, count, category))
            except MemoryLimitError as error:
                if not self.give_up_ids():
                    raise
                _drop_preserved_workspaces(error)
                held.enter_context(_workspace(self.scope.run_budget, count, category))
            yield

    @_serial
    def give_up_ids(self):
        """Release the optional mapped index (69,632 B retained) and fall back to direct contains."""
        if self._saved_index is None:
            return False
        self._close_saved_ids()
        return True

    def _find_chunk_location(self, chunk_id, *, cancel=None):
        # Current candidate first, then deterministic earliest sealed ancestor.
        # Location is only a hint; whoever reads the block authenticates its decoded bytes.
        if self._db.execute('SELECT 1 FROM chunks WHERE id=?', (chunk_id,)).fetchone():
            return self.interval
        return self._earliest_holder('chunks', chunk_id, cancel)

    @_serial
    def put_chunk(self, descriptor, raw, *, cancel=None):
        self._writing(cancel)
        meta, dt = typed_descriptor(descriptor)
        if dt.kind == 'f' and not np.isfinite(np.frombuffer(raw, dtype=dt)).all():
            raise ContractError('nonfinite native chunk values')
        key = chunk_id(descriptor, raw)
        owner = self._find_chunk_location(key, cancel=cancel)
        if owner is not None:
            return owner, key
        with self._room(LIMITS.codec_workspace_bytes + 32 * NATIVE_CHUNK_BYTES, 'interval-chunk-encode'):
            transformed = native.ArrayStore._encode_transformed(self, raw, dt)
            if transformed is None:
                codec, payload = 'raw', raw
            else:
                codec, payload = transformed
            stored = digest(descriptor + b'\0' + codec.encode() + b'\0' + payload)
            addition = len(payload) + len(descriptor) + 128
            term = chunk_binding_term(key, stored)
            self._writing(cancel)
            self._db.execute('INSERT INTO chunks VALUES(?,?,?,?,?)',
                             (key, descriptor, codec, stored, payload))
        self._stats['local_chunks'] += 1
        self._stats['encoded_payload_bytes'] += len(payload)
        self._stats['retained_record_bytes'] += addition
        count, total = self._stats.get(_CHUNK_BINDING_STAT, (0, 0))
        self._stats[_CHUNK_BINDING_STAT] = (count + 1, (total + term) & _CHUNK_BINDING_MASK)
        return self.interval, key

    @_serial
    def put_manifest(self, snapshot_key, metadata, *, arrays=None, cancel=None):
        self._writing(cancel)
        _sha(snapshot_key, 'snapshot identity')
        if snapshot_key == seal_key(self.workflow_id, self.interval):
            raise ContractError('reserved final seal snapshot identity')
        with self._room(8 * SEGMENT_MANIFEST_BYTES, 'interval-manifest-write'):
            body = _manifest_bytes(snapshot_key, metadata, arrays)
            previous = self._db.execute('SELECT body FROM snapshots WHERE id=?', (snapshot_key,)).fetchone()
            if previous:
                return SnapshotLocator(self.workflow_id, self.interval, snapshot_key)
            self._writing(cancel)
            self._db.execute('INSERT INTO snapshots VALUES(?,?,?)', (snapshot_key, body, digest(body)))
            self._stats['manifests'] += 1
            self._stats['manifest_bytes'] += len(body)
            self._stats['retained_record_bytes'] += len(body) + 128
        return SnapshotLocator(self.workflow_id, self.interval, snapshot_key)

    @_serial
    def resolve_manifest(self, locator, *, cancel=None):
        self._writing(cancel)
        if locator.interval != self.interval:
            self._reference(locator.interval)
            return self.stores.resolve_manifest(locator, cancel=cancel)
        def load():
            with self._room(8 * LIMITS.max_manifest_bytes, 'candidate-manifest-verify'):
                body = native.ArrayStore._candidate_manifest_body(self, locator.snapshot_key)
                if body is None:
                    raise KeyError(locator.snapshot_key)
                return body
        return _owned(self.scope, LIMITS.max_manifest_bytes, load, cancel=cancel, dependencies=(self._owner,))

    @_serial
    def resolve_chunk(self, owner_interval, chunk_id, descriptor, *, cancel=None):
        self._writing(cancel)
        if owner_interval != self.interval:
            self._reference(owner_interval)
            return self.stores.resolve_chunk(owner_interval, chunk_id, descriptor, cancel=cancel)
        meta, dt = typed_descriptor(descriptor)
        def load():
            codec, payload = self._db.execute('SELECT codec,payload FROM chunks WHERE id=?', (chunk_id,)).fetchone()
            return native.ArrayStore._decode(self, codec, payload, dt, meta['count'])
        with self._room(LIMITS.codec_workspace_bytes + 8 * NATIVE_CHUNK_BYTES, 'interval-candidate-decode'):
            return _owned(self.scope, NATIVE_CHUNK_BYTES, load, cancel=cancel, dependencies=(self._owner,))

    def local_statistics(self):
        # The G8 binding is read through local_chunk_binding_digest(); these
        # counters (copied into run records) keep their former keys.
        counters = {k: v for k, v in self._stats.items() if k != _CHUNK_BINDING_STAT}
        return dict(counters, state=self._state)

    def local_chunk_binding_digest(self):
        """G8: the writer's binding of every chunk row it inserted (read-only).

        Kept in the statistics, so a put rolled back to its SAVEPOINT with
        the statistics restored (compact_restart_store) is rolled back here too.
        """
        count, total = self._stats.get(_CHUNK_BINDING_STAT, (0, 0))
        return chunk_binding_digest(count, total)

    @_serial
    def recompute_local_chunk_binding_digest(self, *, cancel=None):
        """G8 recomputation over this candidate's chunk rows.

        Reads only (id, stored_sha), in any order: no payload read, no decode,
        constant memory. Equal to local_chunk_binding_digest() unless a row's
        id was paired with other stored content after its put.
        """
        self._writing(cancel)
        count = total = 0
        cursor = self._db.execute('SELECT id,stored_sha FROM chunks')
        try:
            for cid, stored in cursor:
                if count % 256 == 0:
                    check_cancel(cancel)
                total = (total + chunk_binding_term(cid, stored)) & _CHUNK_BINDING_MASK
                count += 1
        finally:
            cursor.close()
        return chunk_binding_digest(count, total)

    @_serial
    def seal(self, head, *, cancel=None):
        self._writing(cancel)
        self._reference(head.root_key.interval)
        if head.array_bindings.root_key.interval != head.root_key.interval:
            self._reference(head.array_bindings.root_key.interval)
        references = References(_ranges(sorted(self._references)), self.stores._seals())
        parent_seal = self.stores.head.logical_seal if self.stores.head else None
        _publication_boundary()
        self._db.execute('COMMIT')
        self._db.close()
        self._state = 'QUIESCED'
        self._close_saved_ids()
        _sidecars_absent(self.path)
        if self.stores.crash_hook:
            self.stores.crash_hook('candidate_quiesced')
        check_cancel(cancel)
        # Transient finalisation handle and scan are explicitly charged.
        with _workspace(self.scope.run_budget, HANDLE_CHARGE + 8 * LIMITS.max_manifest_bytes,
                        'interval-finalise'):
            reader = ReadOnlyNative(self.path, scope=self.scope, require_immutable=False)
            try:
                logical_seal = _seal_digest(reader, workflow_id=self.workflow_id,
                                            interval=self.interval, parent_seal=parent_seal,
                                            references=references, cancel=cancel)
            finally:
                reader.close()
            temporary_entry = CatalogEntry(self.interval, self.path.name, '0' * 64,
                                            logical_seal, self.interval - 1 if self.interval else None,
                                            parent_seal, head, self.producer_identity,
                                            self.runtime_identity, references)
            key = seal_key(self.workflow_id, self.interval)
            seal_metadata = _seal_metadata(temporary_entry, self.workflow_id)
            body = _manifest_bytes(key, seal_metadata)
            if len(body) > LIMITS.max_manifest_bytes:
                raise ContractError("final seal record exceeds the store's record limit")
            final = sqlite3.connect(self.path, isolation_level=None, timeout=0)
            try:
                final.execute('PRAGMA synchronous=FULL')
                page = final.execute('PRAGMA page_size').fetchone()[0]
                final.execute(f'PRAGMA max_page_count={self._max_bytes // page}')
                final.execute('BEGIN IMMEDIATE')
                final.execute('INSERT INTO snapshots VALUES(?,?,?)', (key, body, digest(body)))
                check_cancel(cancel)
                final.execute('COMMIT')
            finally:
                final.close()
            _sidecars_absent(self.path)
            with self.path.open('r+b') as stream:
                flush_file(stream)
            if self.stores.crash_hook:
                self.stores.crash_hook('seal_written')
            # L17: read-only first, then hash carried file_sha256 identity.
            os.chmod(self.path, stat.S_IREAD)
            file_token(self.path, reject_sidecars=True)
            h = hashlib.sha256()
            with self.path.open('rb') as stream:
                while True:
                    check_cancel(cancel)
                    raw = stream.read(NATIVE_CHUNK_BYTES)
                    if not raw:
                        break
                    h.update(raw)
        entry = CatalogEntry(self.interval, self.path.name, h.hexdigest(), logical_seal,
                             self.interval - 1 if self.interval else None, parent_seal,
                             head, self.producer_identity, self.runtime_identity, references)
        self._sealed = SealedCandidate(entry, self.expected_catalog_digest, self.stores)
        self._state = 'SEALED'
        if self.stores.crash_hook:
            self.stores.crash_hook('file_sealed')
        return self._sealed

    @_serial
    def close(self):
        if self._closed:
            return
        try:
            if self._state == 'WRITING':
                self._db.close()
        finally:
            self._references.clear()
            try:
                self._close_saved_ids()
            finally:
                self._owner.close()
                self._closed = True
