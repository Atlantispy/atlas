"""ArrayStore-bound compact partition workflow publication and reopening.

Runtime helpers for the seams in partition_workflow_transform. A converted or
published DAG is storage integrity, not scientific admission: every native
source/funding/collar/geometry gate still runs through from_compact or the
explicit geometry transfer. Normal reopen keeps indexed NodeRef/support handles;
identity is bound by bounded streaming of the exact legacy descriptor bytes, and
no complete support JSON is rebuilt. A fresh native chart's working dictionary
is converted once, at publication.
"""
from contextlib import contextmanager
from hashlib import sha256
import json
import math
import time

import numpy as np

from atlas_shared.errors import AtlasError
from atlas_shared.execution.budgets import MemoryLimitError
from atlas_tectonics._private.integration import native_transfer as N
from atlas_tectonics._private.codecs import mesh_tables as M
from atlas_tectonics._private.codecs import partition_tables as P
from atlas_tectonics._private.integration.geometry import partition_native_patch as PN
from atlas_tectonics._private.codecs import partition_store as PS
from atlas_tectonics._private.integration.geometry import spatial_workflow_patch as Y
from atlas_tectonics._private.codecs.compact_store import _cancel


PREFIX = 'partition-dag:'
HEADER_KEYS = ('partition_id', 'scope', 'funding_id', 'collar_plan_id', 'grid_id',
               'start_time_s', 'end_time_s', 'current_geometry_id', 'interval_id', 'parent_partition_id')
DESCRIPTOR_EXTRAS = ('partition_id', 'supports')
CHECK_INTERVAL_S = 0.25


class CompactPartitionWorkflowRefused(ValueError, AtlasError):
    pass


def require(value, message):
    if not value:
        raise CompactPartitionWorkflowRefused(message)


def throttled(check, interval=CHECK_INTERVAL_S):
    """Forward per-node codec callbacks to `check` at most once per interval.

    Phase boundaries still call the caller's check directly. A raising check is
    propagated at once and is retried on the next callback.
    """
    last = [None]
    def bounded():
        now = time.monotonic()
        if last[0] is None or now-last[0] >= interval:
            check()
            last[0] = time.monotonic()
    return bounded


def _extra(view, name):
    yield M.canonical(name)+b':'
    if name == 'partition_id':
        yield M.canonical(view.partition_id)
        return
    yield b'['
    for i in range(view.support_count):
        if i:
            yield b','
        yield from view.iter_legacy_json(view.support(i))
    yield b']'


def iter_descriptor_json(view):
    """Exact canonical bytes of dict(partition_id, **body, supports=[...]).

    This is the legacy 'partition-record:partition' blob, streamed from the DAG
    in sorted-key order without decoding the graph or any support record.
    """
    if type(view) is P.PartitionV2:
        with view.iter_json() as stream:
            for part in stream:
                with part:
                    yield part.value
        return
    require(view.root().kind == 'object', 'partition body object required')
    lo, hi = view._bounds(view._body)
    keys, children = view._arrays['edge.key'], view._arrays['edge.child']
    offsets, strings = view._arrays['string.offset'], view._arrays['string.bytes']
    owner = M._Allocation(view.budget, 65536+8*P.MAX_STRING_BYTES)
    pending, first = list(DESCRIPTOR_EXTRAS), True
    yield b'{'
    for edge in range(lo, hi):
        k = int(keys[edge])
        raw = strings[int(offsets[k]):int(offsets[k+1])].tobytes()
        name = json.loads(raw)
        while pending and pending[0] < name:
            if not first:
                yield b','
            first = False
            yield from _extra(view, pending.pop(0))
        if not first:
            yield b','
        first = False
        yield raw+b':'
        yield from view.iter_legacy_json(P.NodeRef(view, int(children[edge])))
    while pending:
        if not first:
            yield b','
        first = False
        yield from _extra(view, pending.pop(0))
    yield b'}'
    _ = owner


def descriptor_stats(view):
    digest, size = sha256(), 0
    for part in iter_descriptor_json(view):
        digest.update(part)
        size += len(part)
    return {'sha256': digest.hexdigest(), 'nbytes': size}


class _OwnedHeader(dict):
    """Small header carrying its own charge; a nested reference keeps its own."""
    def __init__(self, value, budget):
        charged = {k: v for k, v in value.items() if k != 'compact_partition'}
        allocation = N._Allocation(budget, 4*N._width(charged)+4096, category='compact-partition-header')
        super().__init__(value)
        object.__setattr__(self, '_allocation', allocation)

    def __setattr__(self, name, value):
        raise CompactPartitionWorkflowRefused('immutable header ownership')


def compact_header(view, refs, reference=None):
    """CollarWorkflow._partition_header(descriptor, refs), plus a compact reference."""
    owned = PN._view_fields(view, view.root(), HEADER_KEYS[1:])
    value = dict({'partition_id': view.partition_id}, **owned.value)
    value['record_blobs'] = refs
    if reference is not None:
        value['compact_partition'] = reference
    # Charge the returned header before the selected-field owners are released.
    result = _OwnedHeader(value, view.budget)
    del value, owned
    return result


def field(partition, name):
    """Owned scalar or bounded subtree; the native path keeps its full decode."""
    view = PN.compact_view(partition)
    if view is None:
        # The ordinary expression, unchanged: record()[name] with its own lifetime.
        return M.OwnedRow(partition.record()[name], None)
    owned = PN._view_fields(view, view.root(), (name,))
    return M.OwnedRow(owned.value[name], owned)


def binding(partition, hash_function):
    """The workflow's (pid, parent pid, support-ID hash, pid) partition binding.

    The native path is the original expression. The compact path streams the
    canonical support_ids bytes, i.e. the same sha256-of-canonical-JSON as the
    workflow's _hash; any difference refuses, it cannot accept another partition.
    """
    view = PN.compact_view(partition)
    if view is None:
        p = partition.record()
        return (partition.partition_id, p['parent_partition_id'], hash_function(p['support_ids']), partition.partition_id)
    parent = PN.partition_fields(partition, ('parent_partition_id',))
    digest = sha256()
    if type(view) is P.PartitionV2:
        root = view.root()
        ids = root.field('support_ids')
        try:
            with ids.iter_json() as stream:
                for part in stream:
                    with part:
                        digest.update(part.value)
        finally:
            ids.close(); root.close()
    else:
        for part in view.iter_legacy_json(view.root().field('support_ids')):
            digest.update(part)
    return (view.partition_id, parent.value['parent_partition_id'], digest.hexdigest(), view.partition_id)


class _NativeSupportRows:
    """Decode one native support at a time; each row stays charged while live.

    The packer's loop name holds a row until the next one is yielded, so the
    previous charge is kept one step longer and the last until this is dropped.
    With a retained scope each row is one scope-owned carrier, admitted before
    its decode, so pack_partition_v2_record retains it instead of paying a
    second per-row carrier; the charge lives exactly as long as the row.
    """
    __slots__ = ('_supports', '_budget', '_held', '_scope')

    def __init__(self, supports, budget, scope=None):
        self._supports, self._budget, self._held, self._scope = supports, budget, (), scope

    def __iter__(self):
        if self._scope is not None:
            from atlas_tectonics._private.codecs.content_cache import ChargeSpec
            for support in self._supports:
                with self._scope.reserve(ChargeSpec('partition-input-support',
                        M._decode_charge(support._json)+65536)) as reservation:
                    row = reservation.commit(json.loads(support._json))
                yield row
                row = None
            return
        for support in self._supports:
            owner = M._Allocation(self._budget, M._decode_charge(support._json)+65536)
            row = json.loads(support._json)
            self._held = self._held[-1:]+(owner,)
            del owner
            yield row
            row = None


def _pack_issued_bytes(partition, budget, pack, *, check, scope):
    """Compiled pack of the descriptor joined from the issued canonical JSON, or None without room for it.

    Same logical record as pack_partition_v2_record; the packers number its nodes differently.
    """
    from atlas_tectonics._private.integration.geometry.partition_adapter import DESCRIPTOR
    supports = partition.supports
    size = len(partition._json)+sum(len(support._json) for support in supports)
    try:
        owner = M._Allocation(budget, M._decode_charge(partition._json)+size+128*len(supports)+65536)
        body = json.loads(partition._json)
        parts = []
        for key in sorted((*body, *DESCRIPTOR_EXTRAS)):
            parts.append((b',' if parts else b'{')+N._json(key)+b':')
            if key == 'supports':
                parts.append(b'[')
                for i, support in enumerate(supports):
                    parts.extend((b',', support._json) if i else (support._json,))
                parts.append(b']')
            else:
                parts.append(N._json(partition.partition_id if key == 'partition_id' else body[key]))
        parts.append(b'}')
        raw = b''.join(parts)
        del body, parts
        record = pack(raw, record_schema=DESCRIPTOR, scope=scope, check=check)[0]
        del raw, owner
        return record
    except MemoryLimitError:
        return None


def convert_native(partition, budget, *, check=lambda: None, scope=None):
    """Fresh native partition -> sealed CompactPartition, converted exactly once."""
    from atlas_tectonics._private.integration.geometry import exchange_record_patch as XP
    if scope is not None and XP._compiled_pack_bytes is not None:
        from atlas_tectonics._private.integration.geometry.partition_adapter import PartitionV2
        record = _pack_issued_bytes(partition, budget, XP._compiled_pack_bytes, check=check, scope=scope)
        if record is not None:
            return PartitionV2(record, check=check)
    owner = M._Allocation(budget, M._decode_charge(partition._json)+65536)
    body = json.loads(partition._json)
    rows = _NativeSupportRows(partition.supports, budget, scope)
    if scope is not None:
        from atlas_tectonics._private.integration.geometry.partition_adapter import PartitionV2, pack_partition_v2_record
        record = pack_partition_v2_record(body, rows, expected_partition_id=partition.partition_id,
                                          scope=scope, check=check)
        # Step 8: the decoded body, its rows and their decode charge end before
        # the record is indexed, as on the CompactPartition branch below.
        del body, rows, owner
        return PartitionV2(record, check=check)
    metadata, arrays = P.pack_partition(body, rows, expected_partition_id=partition.partition_id,
                                        budget=budget, check=check)
    del body, rows, owner
    view = P.CompactPartition(metadata, arrays, expected_partition_id=partition.partition_id,
                              budget=budget, check=check)
    del metadata, arrays
    return view


def _aliases(store, ref):
    return {PREFIX+name: store.reference(ref['snapshot_key'], name) for name in ref['array_bindings']}


def historical_partition(*, original_store, working_store, admission, head, source_producer, budget, check,
                         phase=None):
    """Find or convert once from the authenticated original, then open from the working copy.

    Both the converting and every later process use a view opened from the
    working store, bound to the historical header and byte-exactly to the
    original 'partition-record:partition' blob. A reopen reads no partition JSON
    and writes nothing. Pass the caller's forced check unwrapped: per-node codec
    callbacks are throttled here, while phase boundaries and the per-chunk
    original read and publication call it directly.
    """
    from atlas_tectonics._private.integration import historical_admission as H
    from atlas_tectonics._private.integration import materialise_endpoint as E
    header = head['differential_partition']
    adapter = PS.CompactPartitionStore(working_store, budget=budget)
    bounded = throttled(check)
    ref = adapter.find(header['partition_id'], source_producer)
    if ref is None:
        if phase is not None:
            phase('convert-historical-partition')
        check()
        arrays = H.read_selected_arrays(original_store, head['key'], ['partition-record:partition'],
                                        admission=admission, budget=budget, check=check)
        with E.partition_record(header, arrays, budget) as decoded:
            record = decoded.value
            body = {k: v for k, v in record.items() if k not in DESCRIPTOR_EXTRAS}
            metadata, packed = P.pack_partition(body, iter(record['supports']), expected_partition_id=header['partition_id'],
                                                budget=budget, check=bounded)
            del body, record
        # The decoded graph and raw blob die before the second (validated) copy.
        del decoded, arrays
        check()
        view = P.CompactPartition(metadata, packed, expected_partition_id=header['partition_id'],
                                  budget=budget, check=bounded)
        del metadata, packed
        if phase is not None:
            phase('publish-compact-partition')
        ref = adapter.publish(view, source_producer=source_producer, check=check)
        del view
        check()
    view = adapter.open(ref, expected_partition_id=header['partition_id'], check=bounded)
    return view


def root_partition(store, partition, source_producer, *, persist, cancel=None):
    """Migrated-root reference/aliases for a compact base partition; never converts."""
    view = PN.compact_view(partition)
    adapter = PS.CompactPartitionStore(store, budget=view.budget)
    ref = adapter.find(view.partition_id, source_producer)
    if ref is None:
        ref = adapter.publish(view, source_producer=source_producer, cancel=cancel)
    return ref, _aliases(store, ref)


def _native_header(partition, reference):
    """compact_header's value for a native partition whose root is already stored."""
    owned = PN.partition_fields(partition, HEADER_KEYS[1:])
    value = dict({'partition_id': partition.partition_id},
                 **{k: owned.value[k] for k in HEADER_KEYS[1:] if k in owned.value})
    value['record_blobs'] = {}
    value['compact_partition'] = reference
    # Charge the returned header before the decoded record's owner is released.
    result = _OwnedHeader(value, partition._resource)
    del value, owned
    return result


@contextmanager
def payload(cls, partition, geometry, funding, collar, budget, *, store, source_producer, cancel=None):
    """Native interval-scope publication gates on owned fields, then one compact root.

    Yields (header, aliases). The root is a separate immutable put before the
    successor's; cancellation can leave a reusable root, never a successor. A
    native partition whose root is already stored (a retry after cancellation or
    a republication) is found first and not converted again; restore() still
    opens and fully validates that root against this header.
    """
    from atlas_tectonics.codecs.storage import ArrayStore
    compact_candidate = type(store) is not ArrayStore and getattr(store, 'scope', None) is not None
    token = Y._token(lambda: None, cancel)
    _cancel(token)
    if compact_candidate:
        view = PN.compact_view(partition)
        if view is None:
            view = convert_native(partition, budget, scope=store.scope,
                                  check=throttled(lambda: _cancel(token)))
        ref = PS.publish_partition_v2(store, view, producer=sha256(N._json(source_producer)).hexdigest(),
                                      cancel=token)
        header = compact_header(view, {}, ref.to_wire())
        del view
        yield header, {}
        return
    adapter = PS.CompactPartitionStore(store, budget=budget)
    view = PN.compact_view(partition)
    ref = None if view is not None else adapter.find(partition.partition_id, source_producer)
    if ref is not None:
        header = _native_header(partition, ref)
    else:
        if view is None:
            view = convert_native(partition, budget, check=throttled(lambda: _cancel(token)))
        ref = adapter.publish(view, source_producer=source_producer, cancel=token)
        header = compact_header(view, {}, ref)
    del view
    yield header, {}


def held_partition(mesh):
    """C-1: the partition view the restored mesh's support source holds (open A), or None."""
    return getattr(getattr(getattr(mesh, '_reader', None), 'source', None), '_partition', None)


def restore(cls, header, arrays, funding, collar, budget, *, interval, store, opened=None):
    """Open the successor's compact partition by reference; no legacy blob or transfer."""
    from atlas_tectonics.integration.geometry.differential_geometry import DifferentialPartition
    from atlas_tectonics.codecs.storage import ArrayStore
    compact_resolver = type(store) is not ArrayStore and getattr(store, 'scope', None) is not None
    ref = header['compact_partition']
    if compact_resolver:
        from atlas_tectonics._private.codecs.compact_contracts import SegmentRef
        wanted = SegmentRef.from_wire(ref)
        # C-1: the partition open A already holds, only when it is this very reference on this scope.
        view = (opened if opened is not None and getattr(opened, '_sealed', False) and
                opened.segment_ref == wanted and opened.scope is store.scope else
                PS.open_partition_v2(store, wanted, scope=store.scope))
    else:
        view = PS.CompactPartitionStore(store, budget=budget).open(ref, expected_partition_id=header['partition_id'])
    from atlas_tectonics._private.codecs.compact_contracts import proving
    if proving():    # proof mode only
        require(compact_header(view, {}, ref) == header, 'saved compact partition lineage differs from its stored DAG')
    elif compact_resolver:
        require(view.partition_id == header['partition_id'],
                'saved compact partition lineage differs from its stored DAG')
    # New partitions carry the current collar plan: no parent geometry transfer.
    partition = DifferentialPartition.from_compact(view, funding, collar, interval, budget=budget)
    return partition, interval


def workflow_arrays(store, key, *, budget):
    """Read non-geometry operands; partition/mesh aliases authenticate, not duplicate."""
    from atlas_shared.execution.budgets import _workspace
    with _workspace(budget, 65536+8*store.limits.max_manifest_bytes, 'compact-partition-workflow-manifest'):
        with store._read_scope(budget=budget):
            manifest = store._manifest(key)
            if manifest is None:
                return None
            arrays = manifest['arrays']
            del manifest        # its metadata can be large and isn't read here
            if any(name.startswith(PREFIX) for name in arrays):
                return _aliased_arrays(store, key, arrays, budget)
            meshes = any(name.startswith(Y.PREFIX) for name in arrays)
            compact = getattr(store, 'scope', None) is not None
            if meshes or not compact:
                del arrays
    if meshes:
        # Mesh aliases only: the tested spatial reader runs unchanged.
        return Y.workflow_arrays(store, key, budget=budget)
    if compact:      # plain compact read: reuse the index already built
        return store._read_arrays(key, arrays, budget)
    # No alias of either kind on the native store: ordinary read after this manifest
    # workspace is released, so its peak is unchanged. Snapshot keys are
    # append-only and immutable, so it reads the manifest classified above.
    return store.get(key, budget=budget)


def _aliased_arrays(store, key, arrays, budget):
    from atlas_shared.execution.budgets import _workspace
    selected = {n: row for n, row in arrays.items() if not n.startswith((PREFIX, Y.PREFIX))}
    total = sum(math.prod(r['shape'])*np.dtype(r['dtype']).itemsize for r in selected.values())
    allocation = N._Allocation(budget, total+65536+1024*len(selected), category='compact-partition-workflow-arrays')
    result = {}
    for name, row in selected.items():
        dtype = np.dtype(row['dtype'])
        size = math.prod(row['shape'])*dtype.itemsize
        with _workspace(budget, 2*size+65536, 'compact-partition-workflow-array-read'):
            buffer, count = bytearray(size), 0
            for offset, values in store.iter_chunks(key, name, budget=budget):
                raw = memoryview(values).cast('B')
                buffer[count:count+len(raw)] = raw
                count += len(raw)
            result[name] = np.frombuffer(N._RecordBytes(buffer, allocation), dtype=dtype).reshape(row['shape'])
    return result
