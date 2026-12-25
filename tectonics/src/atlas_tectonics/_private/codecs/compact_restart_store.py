"""Bounded native-workflow facade over the sealed interval/segment store.

This is a storage compatibility boundary, not scientific admission. Native
invocation and ArrayReference identities are preserved by reconstructing their
exact v1 manifests. Only bounded metadata is accepted; large logical records
must already be represented by the compact record adapters.
"""
from __future__ import annotations

from collections import deque
from contextlib import ExitStack, contextmanager
from functools import partial
from hashlib import sha256
import math
from threading import RLock
from typing import TYPE_CHECKING, cast

import numpy as np

from atlas_shared.execution.budgets import MemoryLimitError, _ResizableLease, _drop_preserved_workspaces
from atlas_shared.execution.run_logging import emit
from atlas_tectonics.codecs import storage as N
from atlas_tectonics._private.codecs.compact_contracts import (ContractError, LogicalIdentity, SegmentRef,
                               ROOT_METADATA_MAX)
from atlas_tectonics._private.codecs.content_cache import ChargeSpec, OwnedStream
from atlas_tectonics._private.codecs.interval_catalog import file_token
from atlas_tectonics._private.codecs.interval_store_set import IntervalStoreSet, UnlistedCandidate, LIMITS
from atlas_tectonics._private.codecs.segment_store import SegmentBackend, ArrayInfo, canonical, cancel_check, parse
if TYPE_CHECKING:
    from atlas_tectonics._private.codecs.segment_store import SegmentView

ALIAS_SCHEMA = 'atlas.restart-native-alias.v1'
SNAPSHOT_SCHEMA = 'atlas.restart-native-snapshot.v1'
PROFILE = 'atlas.restart-native-arrays.v1'
# Route (1), fresh start. A workflow root carries its
# admission descriptors in metadata, and at interval-1 size they exceed the
# 64 KiB bounded-metadata limit: r9's root metadata is 337,074 B (funding
# 150,115, exterior_owner 94,901, collar_plan 61,799, exterior_remainder 26,972).
# A successor's metadata grows with its collar cells too. Only a row over that
# limit moves its large fields into compact records; the bounded segment metadata
# keeps their references, and the snapshot's native manifest, and so its identity,
# is rebuilt byte for byte from them on every read.
EXTERNAL_PROFILE = 'atlas.restart-native-arrays.v2'
EXTERNAL_FIELD_SCHEMA = 'atlas.restart-metadata-field.v1'
# One segment per field holding only its canonical JSON bytes (one uint8 array):
# reading it back is a few chunk reads and one hash, never a per-node record
# validation (which walks the unsealed page index once per value).
EXTERNAL_FIELD_PROFILE = 'atlas.restart-metadata-bytes.v1'
EXTERNAL_MIN_BYTES = 4096


class _HeldBytes(bytes):
    """An ordinary immutable NumPy backing buffer with one retained charge."""
    def __new__(cls, value, owner):
        result = super().__new__(cls, value)
        result._owner = owner
        return result

    def __del__(self):
        owner = getattr(self, '_owner', None)
        if owner is not None:
            owner.close()


class _ArraySource:
    def __init__(self, store, name, value):
        self.store, self.name, self.value = store, name, value
        self.reference = None
        self.edits = None
        if isinstance(value, (N.ArrayReference, N._EditedReference)):
            self.reference = value.reference if isinstance(value, N._EditedReference) else value
            desc = store._reference_description(self.reference)
            self.edits = dict(value.replacements) if isinstance(value, N._EditedReference) else {}
            dtype, shape = desc['dtype'], tuple(desc['shape'])
        else:
            array = N._array_view(value)
            dtype, shape = N._dtype(array.dtype.str).str, tuple(array.shape)
        size = math.prod(shape) * np.dtype(dtype).itemsize
        self.info = ArrayInfo(name, dtype, shape, size)

    def _raw(self):
        dt = np.dtype(self.info.dtype)
        width = self.store.limits.chunk_bytes // dt.itemsize
        count = math.prod(self.info.shape)
        if self.reference is None:
            array = N._array_view(self.value)
            flat = array.reshape(-1) if array.flags.c_contiguous else array.flat
        for index, start in enumerate(range(0, count, width)):
            size = min(width, count - start)
            if self.reference is None:
                value = flat[start:start + size]
            elif index in self.edits:
                value = N._array_view(self.edits[index])
            else:
                _, value = self.store.read_chunk(self.reference.invocation,
                                                 self.reference.array_name, index)
            raw = np.asarray(value, dtype=dt, order='C').tobytes()
            del value
            yield raw

    def blocks(self, *, max_owned_bytes):
        def stream():
            for raw in self._raw():
                with self.store.scope.reserve(ChargeSpec('restart-source', len(raw))) as reservation:
                    yield reservation.commit(raw)
        return OwnedStream(stream(), scope=self.store.scope)

    def description(self, cancel):
        ids = []
        dt = np.dtype(self.info.dtype)
        for raw in self._raw():
            cancel_check(cancel)
            descriptor = canonical(dict(dtype=dt.str, count=len(raw) // dt.itemsize))
            ids.append(N.ArrayStore._blob_id(None, descriptor, raw))
        return dict(dtype=dt.str, shape=list(self.info.shape), chunks=ids)


class CompactRestartStore:
    """One facade, one actual candidate/resolver, and the caller's shared scope."""
    def __init__(self, resolver, *, scope, owns_resolver=False):
        self.resolver, self.scope = resolver, scope
        self.candidate = resolver if type(resolver) is UnlistedCandidate else None
        self.store_set = resolver.stores if self.candidate is not None else resolver
        self._budget = scope.run_budget
        self.catalog_path = self.store_set.catalog_path
        # Reference identity stays constant across successor interval files.
        self.path = self.catalog_path
        self.limits, self.compression = LIMITS, N.Compression()
        self.readonly = self.candidate is None
        self._historical_readonly = self.readonly
        self.in_publication = False
        self._read_scope_depth = 0
        self._last_sealed_candidate = None
        self._owns_resolver, self._closed = owns_resolver, False
        self._lock = RLock()
        self._stats = dict(puts=0, reused_invocations=0, maximum_native_manifest_bytes=0,
                           maximum_metadata_bytes=0, maximum_put_array_bytes=0)
        self._put_usage = deque(maxlen=64)
        self._control = scope.reserve(ChargeSpec('restart-facade-control', 128 << 10)).commit(self._put_usage)

    def __getattr__(self, name):
        # Segment/record adapters use their existing candidate/resolver protocol.
        # In particular, readonly facades must NOT acquire an `interval` member.
        resolver = self.__dict__.get('resolver')
        if resolver is None or name.startswith('__'):
            raise AttributeError(name)
        return getattr(resolver, name)

    @classmethod
    def create_migration(cls, catalog_path, *, workflow_id, scope,
                         producer_identity, runtime_identity, cancel=None, query_quota_bytes=None):
        stores = IntervalStoreSet.create_migration(catalog_path, workflow_id=workflow_id,
                                                   scope=scope, cancel=cancel)
        try:
            candidate = stores.begin_interval(None, producer_identity=producer_identity,
                                               runtime_identity=runtime_identity, cancel=cancel,
                                               query_quota_bytes=query_quota_bytes)
            return cls(candidate, scope=scope, owns_resolver=True)
        except BaseException:
            stores.close()
            raise

    @classmethod
    def open_catalog(cls, catalog_path, *, scope, cancel=None):
        stores = IntervalStoreSet.open_catalog(catalog_path, scope=scope, cancel=cancel)
        try:
            return cls(stores, scope=scope, owns_resolver=True)
        except BaseException:
            stores.close()
            raise

    def _resume_quarantine(self, reason, cancel):
        """Decision 4: when resuming after a failure, quarantine (rename, never
        delete) an orphaned candidate for the next interval, with a log line.
        The store set refuses unless the file is provably not accepted state."""
        if reason is None:
            return None
        record = self.store_set.quarantine_orphan(reason=reason, cancel=cancel)
        if record is not None:
            emit('WARNING', 'compact restart: quarantined orphaned interval candidate: '
                 + canonical(record).decode('ascii'))
        return record

    def begin_interval(self, *, producer_identity, runtime_identity, cancel=None,
                       resume_after_failure=None):
        """`resume_after_failure`: None (default, unchanged behaviour) or the
        logged reason for quarantining an orphan left by a failed attempt."""
        self._live()
        self._resume_quarantine(resume_after_failure, cancel)
        candidate = self.store_set.begin_interval(self.store_set.head,
            producer_identity=producer_identity, runtime_identity=runtime_identity, cancel=cancel)
        try:
            return type(self)(candidate, scope=self.scope)
        except BaseException:
            candidate.close()
            raise

    def start_next_interval(self, *, producer_identity, runtime_identity, cancel=None,
                            resume_after_failure=None, query_quota_bytes=None):
        """Switch this stable resolver only at a quiescent native boundary.

        Candidate-created compact views retain this facade and resolve their
        old locators through the new candidate's sealed ancestry. A view that
        already enabled a sealed-page cache keeps SegmentView's existing
        fail-closed candidate/cache check; no cache identity is silently repinned.
        """
        with self._lock:
            self._live()
            self._resume_quarantine(resume_after_failure, cancel)
            candidate = self.store_set.begin_interval(self.store_set.head,
                producer_identity=producer_identity, runtime_identity=runtime_identity, cancel=cancel,
                query_quota_bytes=query_quota_bytes)
            self.resolver = self.candidate = candidate
            self.readonly = self._historical_readonly = False
            return self

    def _live(self):
        if self.candidate is not None:
            self.candidate._writing()

    def _workspace(self, count, budget=None, *, category='store-work'):
        return self._budget.reserve(count, category=category)

    @contextmanager
    def _read_scope(self, *, budget=None):
        with self._lock:
            self._live()
            # K1: a scope is one store-set batch; a nested scope joins it and sweeps nothing.
            with self.store_set.read_batch():
                self._read_scope_depth += 1
                try:
                    yield
                finally:
                    self._read_scope_depth -= 1

    def _intervals(self):
        head = self.store_set.head
        if head is None:
            return ()
        return tuple(sorted({head.interval, *head.reference_intervals()}, reverse=True))

    def _alias(self, invocation):
        if self.candidate is not None:
            locator = self.candidate.find_manifest(invocation)
            held = None if locator is None else self.candidate.resolve_manifest(locator)
        else:
            held = self.store_set.held_manifest(invocation)   # C-5: found and held in one call
        if held is None:
            return None
        with held:
            manifest = parse(held.value)
            value = manifest['metadata']
            ref = SegmentRef.from_wire(value['reference'])
        return ref

    @contextmanager
    def _segment(self, invocation):
        ref = self._alias(invocation)
        if ref is None:
            yield None
            return
        view = SegmentBackend().open(self.resolver, ref, scope=self.scope)
        try:
            metadata = view._owner.value['metadata']
            profile = view._owner.value['representation_profile']
            if profile == EXTERNAL_PROFILE:
                _, _ = metadata['external'], metadata['metadata']
        except BaseException:
            view.close()            # nothing has borrowed from the view yet
            raise
        # Close only after the caller's block succeeds. A refusal inside it (for
        # example a chunk checksum mismatch) can leave child borrows of the view
        # in the failed frames; closing then would refuse and replace that error
        # with "owner has live child borrows". On failure the view stays paid
        # until those frames are released, then its owner retires.
        yield view
        view.close()

    def _manifest_from_segment(self, invocation, view):
        arrays, chunks = {}, 0
        for entry in view._entries():
            leaf = entry['content']
            name = leaf['name']
            if name not in arrays:
                arrays[name] = dict(dtype=leaf['dtype'], shape=list(leaf['shape']), chunks=[])
            if leaf['chunk_id'] is not None:
                arrays[name]['chunks'].append(leaf['chunk_id'])
                chunks += 1
        metadata = view._owner.value['metadata']
        manifest = dict(schema=N._SCHEMA, invocation=invocation, arrays=arrays,
                        metadata=self._full_metadata(metadata))
        raw = N._json(manifest)
        return N._parse(raw)

    def _manifest_work(self, view):
        """Estimated work to rebuild a native manifest, from the canonical size in the snapshot's identity."""
        return 8 * max(self.limits.max_manifest_bytes, view._owner.value['identity']['canonical_bytes'])

    def _manifest(self, invocation):
        with self._read_scope(), self._segment(invocation) as view:
            if view is None:
                return None
            with self._workspace(self._manifest_work(view)):
                return self._manifest_from_segment(invocation, view)

    def metadata(self, invocation):
        with self._read_scope(), self._segment(invocation) as view:
            if view is None:
                return None
            if 'external' not in view._owner.value['metadata']:
                return N._parse(N._json(view._owner.value['metadata']['metadata']))
            # _external_field reserves nothing for the field bytes it holds.
            with self._workspace(self._manifest_work(view)):
                return N._parse(N._json(self._full_metadata(view._owner.value['metadata'])))

    @staticmethod
    def _external_plan(parsed):
        """The encoded fields of an oversized metadata row that move to compact records and the rest, or refuse."""
        if type(parsed) is dict:
            fields = {name: raw for name in sorted(parsed) if len(raw := N._json(parsed[name])) > EXTERNAL_MIN_BYTES}
            bounded = {key: value for key, value in parsed.items() if key not in fields}
            # Each reference is a small SegmentRef wire (well under 1 KiB) beside its field's name.
            if fields and (len(N._json(bounded)) + 128 + sum(1024 + len(N._json(name)) for name in fields)
                           <= ROOT_METADATA_MAX):
                return fields, bounded
        raise N.StoreError('snapshot metadata exceeds 64 KiB after its large fields move to compact records')

    def _publish_field(self, candidate, raw, cancel):
        identity = LogicalIdentity(EXTERNAL_FIELD_SCHEMA, sha256(raw).hexdigest(), len(raw))
        source = _ArraySource(self, 'canonical', np.frombuffer(raw, dtype='u1'))
        return SegmentBackend().publish(candidate, record_schema=EXTERNAL_FIELD_SCHEMA, identity=identity,
            metadata=canonical({'schema': EXTERNAL_FIELD_SCHEMA}), arrays=lambda: iter((source,)),
            producer=candidate.producer_identity, representation_profile=EXTERNAL_FIELD_PROFILE,
            scope=self.scope, cancel=cancel)

    def _external_field(self, wire):
        ref = SegmentRef.from_wire(wire)
        size = ref.identity.canonical_bytes
        with SegmentBackend().open(self.resolver, ref, scope=self.scope) as view:
            with view.info.array('canonical'):
                pass
            raw = bytearray(size)
            for start in range(0, size, self.limits.chunk_bytes):
                stop = min(size, start + self.limits.chunk_bytes)
                with view.read('canonical', start, stop, max_owned_bytes=self.limits.chunk_bytes) as held:
                    raw[start:stop] = held.value
        return N._parse(bytes(raw))

    def _full_metadata(self, bound):
        """The native metadata of a snapshot: bounded fields plus any externalised ones."""
        if 'external' not in bound:
            return bound['metadata']
        full = dict(bound['metadata'])
        for name in sorted(bound['external']):
            full[name] = self._external_field(bound['external'][name])
        return full

    def contains(self, invocation):
        with self._read_scope():
            return self._alias(invocation) is not None

    reference = N.ArrayStore.reference
    _reference_description = N.ArrayStore._reference_description
    put_incremental = N.ArrayStore.put_incremental

    def put(self, invocation, arrays, metadata=None, *, publication_check=None, cancel=None, budget=None):
        save = partial(self._put, invocation, arrays, metadata, publication_check=publication_check, cancel=cancel,
                       budget=budget)
        try:
            return save()
        except MemoryLimitError as error:       # undone; the memory of the lists of earlier ids may be enough
            if self.candidate is None or not self.candidate.give_up_ids():
                raise
            _drop_preserved_workspaces(error)
        return save()

    def _put(self, invocation, arrays, metadata, *, publication_check, cancel, budget):
        for name in arrays:
            if type(name) is not str or not name or len(name.encode('utf-8')) > 256:
                raise N.StoreError('short nonempty UTF-8 array names required')
        with self._read_scope(budget=budget), _ResizableLease(self._budget, category='restart-put') as work:
            # Each array's name, type and shape, then one quoted digest per chunk; the metadata joins once encoded.
            size = 2048 * len(arrays)
            work.resize(max(16 << 20, 8 * size))
            sources = [_ArraySource(self, name, arrays[name]) for name in sorted(arrays, key=lambda n: n.encode('utf-8'))]
            total = sum(source.info.logical_bytes for source in sources)
            size += 68 * sum(
                -(-math.prod(source.info.shape) // (self.limits.chunk_bytes // np.dtype(source.info.dtype).itemsize))
                for source in sources)
            work.resize(max(16 << 20, 8 * size))
            meta = N._json({} if metadata is None else metadata)
            work.resize(max(16 << 20, 8 * (size + len(meta))))
            parsed = N._parse(meta)
            external = self._external_plan(parsed) if len(meta) > ROOT_METADATA_MAX else None
            descriptions = {source.name: source.description(cancel) for source in sources}
            manifest = dict(schema=N._SCHEMA, invocation=invocation, arrays=descriptions, metadata=parsed)
            previous = self._manifest(invocation)
            if previous is not None:
                # An idempotent call keeps the stored bytes, a legacy execution_mode field included.
                manifest = previous
            raw = N._json(manifest)
            candidate = cast(UnlistedCandidate, self.candidate)
            before = dict(candidate._stats)
            references = set(candidate._references)
            candidate._db.execute('SAVEPOINT restart_native_put')
            try:
                if previous is None:
                    identity = LogicalIdentity(SNAPSHOT_SCHEMA, sha256(raw).hexdigest(), len(raw))
                    bound = dict(invocation=invocation, metadata=manifest['metadata'])
                    if external is not None:
                        # Inside this savepoint: a failed put leaves no field record.
                        fields, bound['metadata'] = external
                        bound['external'] = {name: self._publish_field(candidate, raw_field, cancel).to_wire()
                                             for name, raw_field in fields.items()}
                    bounded = canonical(bound)
                    ref = SegmentBackend().publish(candidate, record_schema=SNAPSHOT_SCHEMA,
                        identity=identity, metadata=bounded, arrays=lambda: iter(sources),
                        producer=candidate.producer_identity,
                        representation_profile=PROFILE if external is None else EXTERNAL_PROFILE,
                        scope=self.scope, cancel=cancel)
                    with SegmentBackend().open(candidate, ref, scope=self.scope):
                        pass
                    candidate.put_manifest(invocation, dict(schema=ALIAS_SCHEMA, invocation=invocation,
                                                             reference=ref.to_wire()), cancel=cancel)
                cancel_check(cancel)
                self.in_publication = True
                if publication_check is not None:
                    publication_check()
                cancel_check(cancel)
                candidate._db.execute('RELEASE restart_native_put')
            except BaseException:
                candidate._db.execute('ROLLBACK TO restart_native_put')
                candidate._db.execute('RELEASE restart_native_put')
                candidate._stats = before
                candidate._references = references
                raise
            finally:
                self.in_publication = False
            self._stats['puts'] += 1
            self._stats['reused_invocations'] += int(previous is not None)
            self._stats['maximum_native_manifest_bytes'] = max(self._stats['maximum_native_manifest_bytes'], len(raw))
            self._stats['maximum_metadata_bytes'] = max(self._stats['maximum_metadata_bytes'], len(meta))
            self._stats['maximum_put_array_bytes'] = max(self._stats['maximum_put_array_bytes'], total)
            after = candidate.local_statistics()
            held = self.scope.stats()
            self._put_usage.append(dict(invocation=invocation,
                native_manifest_bytes=len(raw), metadata_bytes=len(meta), array_bytes=total,
                reused=previous is not None,
                added_manifest_bytes=after['manifest_bytes'] - before['manifest_bytes'],
                added_encoded_payload_bytes=after['encoded_payload_bytes'] - before['encoded_payload_bytes'],
                added_chunks=after['local_chunks'] - before['local_chunks'],
                retained_bytes=held.retained_bytes, peak_retained_bytes=held.peak_retained_bytes))
        return invocation

    def _output(self, raw):
        with self.scope.reserve(ChargeSpec('restart-native-output', len(raw))) as reservation:
            return _HeldBytes(raw, reservation.commit(None))

    def read_chunk(self, invocation, array_name, index, *, budget=None):
        with self._read_scope(budget=budget), self._segment(invocation) as view:
            return self._chunk(view, array_name, index)

    def _chunk(self, view, array_name, index, *, info=None):
        if info is None:
            with view.info.array(array_name) as descriptor:
                info = descriptor.value
        dt = np.dtype(info.dtype)
        start = index * (self.limits.chunk_bytes // dt.itemsize)
        count = math.prod(info.shape)
        with view.read(array_name, start, min(count, start + self.limits.chunk_bytes // dt.itemsize),
                       max_owned_bytes=self.limits.chunk_bytes) as held:
            result = np.frombuffer(self._output(held.value), dtype=dt)
        return start, result

    def iter_chunks(self, invocation, array_name, *, budget=None):
        # K3: one view for the iteration (one index walk); each chunk still leaves only after
        # its own scope's closing sweep. A seal or new interval between chunks refuses.
        with ExitStack() as opened:
            with self._read_scope(budget=budget):
                view = cast('SegmentView', opened.enter_context(self._segment(invocation)))
                with view.info.array(array_name) as descriptor:
                    info = descriptor.value
            width = self.limits.chunk_bytes // np.dtype(info.dtype).itemsize
            for index in range((math.prod(info.shape) + width - 1) // width):
                with self._read_scope(budget=budget):
                    chunk = self._chunk(view, array_name, index)
                yield chunk
            with self._lock:
                opened.close()

    def get(self, invocation, *, budget=None):
        with self._read_scope(budget=budget):
            manifest = self._manifest(invocation)
            if manifest is None:
                return None
            arrays = manifest['arrays']
            del manifest        # its metadata can be large and isn't read here
            return self._read_arrays(invocation, arrays, budget)

    def _read_arrays(self, invocation, arrays, budget):
        """Selected descriptors from this snapshot's manifest within its read scope."""
        if not arrays:
            return {}
        total = sum(math.prod(a['shape']) * np.dtype(a['dtype']).itemsize for a in arrays.values())
        result = {}
        with (self._read_scope(budget=budget),
              self._workspace(total + 2 * self.limits.chunk_bytes, budget, category='restart-get'),
              self._segment(invocation) as view):
            for name, desc in arrays.items():
                with view.info.array(name) as descriptor:
                    info = descriptor.value
                dt = np.dtype(info.dtype)
                width = self.limits.chunk_bytes // dt.itemsize
                count = math.prod(info.shape)
                buffer = bytearray(count * dt.itemsize)
                for index in range((count + width - 1) // width):
                    start, chunk = self._chunk(view, name, index, info=info)
                    buffer[start * dt.itemsize:start * dt.itemsize + chunk.nbytes] = memoryview(chunk).cast('B')
                result[name] = np.frombuffer(self._output(buffer), dtype=dt).reshape(desc['shape'])
                del buffer
        return result

    def snapshot_keys(self):
        """Explicit streamed logical-alias census; never an implicit history cache."""
        self._live()
        intervals = self._intervals()
        if self.candidate is not None:
            intervals = (self.candidate.interval, *intervals)
        for interval in intervals:
            pin = None
            if self.candidate is not None and interval == self.candidate.interval:
                db = self.candidate._db
            else:
                pin = self.store_set.borrow_handle(interval)
                db = pin.value._db
            cursor = db.execute('SELECT id FROM snapshots ORDER BY id')
            try:
                for (key,) in cursor:
                    with self._workspace(8 * self.limits.max_manifest_bytes, category='restart-alias-scan'):
                        if pin is None:
                            parsed = N.ArrayStore._manifest(self.candidate, key)
                        else:
                            parsed = parse(pin.value.manifest(key))
                        meta = parsed['metadata']
                        if type(meta) is dict and meta.get('schema') == ALIAS_SCHEMA:
                            self._alias(key)
                            yield key
            finally:
                cursor.close()
                if pin is not None:
                    pin.close()

    def change_token(self):
        with self._read_scope():
            catalog_token = file_token(self.catalog_path) if self.catalog_path.exists() else None
            return (self.store_set.catalog_digest, catalog_token,
                    None if self.candidate is None else (self.candidate.interval, self.candidate._db.total_changes))

    def seal_and_promote(self, head_key, *, cancel=None):
        with self._lock:
            self._live()
            head = self._alias(head_key)
            sealed = cast(UnlistedCandidate, self.candidate).seal(head, cancel=cancel)
            entry = self.store_set.promote(sealed, expected_catalog_digest=sealed.expected_catalog_digest, cancel=cancel)
            self._last_sealed_candidate = dict(cast(UnlistedCandidate, self.candidate).local_statistics(), interval=entry.interval)
            self.resolver, self.candidate = self.store_set, None
            self.readonly = self._historical_readonly = True
            return entry

    def seal_pending(self, head_key, *, record_head, cancel=None):
        """Step 9(a), option B: seal the candidate WITHOUT promoting it.

        The launcher promotes only after the independent reader has passed, with
        IntervalStoreSet.adopt_and_promote; nothing is adopted automatically.
        ``record_head(head_wire)`` must durably record the head SegmentRef (with
        the caller's producer and runtime identities) BEFORE the seal: the
        launcher takes them from that record, never from its own arguments, and
        without such a record a recovery is quarantine-only (storage chat, 16 Oct
        2026). Returns the sealed entry and the expected catalog digest as wire
        values. The facade is then read-only over the accepted state, which does
        not list the sealed file.
        """
        with self._lock:
            self._live()
            head = self._alias(head_key)
            record_head(cast(SegmentRef, head).to_wire())
            sealed = cast(UnlistedCandidate, self.candidate).seal(head, cancel=cancel)
            self._last_sealed_candidate = dict(cast(UnlistedCandidate, self.candidate).local_statistics(), interval=sealed.entry.interval)
            self._pending_candidate, self.resolver, self.candidate = self.candidate, self.store_set, None
            self.readonly = self._historical_readonly = True
            return {'entry': sealed.entry.to_wire(), 'expected_catalog_digest': sealed.expected_catalog_digest}

    def statistics(self):
        self._live()
        scope = self.scope.stats()
        local = self.candidate.local_statistics() if self.candidate is not None else {}
        entries = self.store_set._entries()
        # Scalar diagnostic aggregation only: routine statistics must not build
        # or authenticate a decoded all-history inventory. Explicit evidence
        # consumers use snapshot_keys(), which checks every selected alias.
        snapshots = 0
        for interval in self._intervals():
            with self.store_set.borrow_handle(interval) as owner:
                snapshots += owner.value._db.execute(
                    "SELECT count(*) FROM snapshots WHERE json_extract(body, '$.metadata.schema')=?",
                    (ALIAS_SCHEMA,)).fetchone()[0]
        if self.candidate is not None:
            snapshots += self.candidate._db.execute(
                "SELECT count(*) FROM snapshots WHERE json_extract(body, '$.metadata.schema')=?",
                (ALIAS_SCHEMA,)).fetchone()[0]
        return dict(snapshots=snapshots,
            database_bytes=sum((self.catalog_path.parent / e.filename).stat().st_size for e in entries)
                + (self.candidate.path.stat().st_size if self.candidate is not None else 0),
            operations=dict(self._stats), candidate=local,
            last_sealed_candidate=self._last_sealed_candidate,
            put_usage=list(self._put_usage),
            omitted_earlier_put_usage=max(0, self._stats['puts'] - len(self._put_usage)),
            compact_references_verified=dict(scope='manifest/index bindings only',
                payloads_verified=False, logical_body_verified=False),
            retained=dict(bytes=scope.retained_bytes, peak_bytes=scope.peak_retained_bytes,
                pending_bytes=scope.pending_bytes, pinned_bytes=scope.pinned_bytes,
                purpose_bytes=dict(scope.purpose_bytes)),
            cache=dict(hits=dict(scope.hits), misses=dict(scope.misses),
                entries=dict(scope.entries), category_bytes=dict(scope.category_bytes)),
            resource_allowances=dict(chunk_bytes=LIMITS.chunk_bytes,
                max_array_bytes=LIMITS.max_array_bytes, max_store_bytes=LIMITS.max_store_bytes,
                shared_retained_bytes=256 << 20),
            shared_budget=self._budget.statistics())

    def close(self):
        if self._closed:
            return
        if self.candidate is not None:
            self.candidate.close()
        pending = self.__dict__.get('_pending_candidate')
        if pending is not None:
            pending.close()
        if self._owns_resolver:
            self.store_set.close()
        self._put_usage.clear()
        self._control.close()
        self._closed = True

    def __enter__(self):
        self._live()
        return self

    def __exit__(self, *_):
        self.close()


def is_compact_restart_store(value):
    return type(value) is CompactRestartStore
