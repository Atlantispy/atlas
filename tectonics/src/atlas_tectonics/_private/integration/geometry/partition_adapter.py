"""Partition domain adapter over bounded generic DAG/segment records.

The physical record is the exact native descriptor, including its support list.
The native partition identity still hashes the body only. No scientific issue,
whole-record decode, parent-pool seeding or locality permutation is implied.
"""
from hashlib import sha256
import json
import sys
from types import MappingProxyType

from atlas_tectonics._private.codecs.compact_contracts import LogicalIdentity
from atlas_tectonics._private.codecs.content_cache import ChargeSpec, Owned, OwnedStream
from atlas_tectonics._private.codecs import record_tables as T
from atlas_tectonics._private.codecs.record_views import RecordRef, _owned

DESCRIPTOR = 'atlas.differential-partition-descriptor.v1'
PROFILE = 'atlas.compact-partition.v2'


def _fields(ref, allowed):
    """The names in allowed that ref has, in order, without reading its other keys."""
    present = []
    for name in sorted(allowed):
        try:
            child = ref.field(name)
        except KeyError:
            continue
        child.close()
        present.append(name)
    return tuple(present)


def _scalar(ref):
    try:
        with ref.scalar(max_owned_bytes=1 << 20) as owned:
            return owned.value
    finally:
        ref.close()


class PartitionBodyRef(RecordRef):
    """Exact body projection; normal field access stays a generic owned ref."""
    def iter_json(self, *, max_chunk_bytes=T.CHUNK):
        self._live()
        anchor = self._owner.retain()
        def pieces():
            yield b'{'
            for i, name in enumerate(self._fields):
                if i:
                    yield b','
                yield T.canonical(name)+b':'
                child = self.field(name)
                try:
                    with child.iter_json(max_chunk_bytes=max_chunk_bytes) as stream:
                        for part in stream:
                            with part:
                                yield part.value
                finally:
                    child.close()
            yield b'}'
        def generate():
            scratch = T.Scratch(self.scope.run_budget, 3*T.CHUNK+65536)
            buffer = bytearray()
            for part in pieces():
                for start in range(0, len(part), max_chunk_bytes):
                    chunk = part[start:start+max_chunk_bytes]
                    if len(buffer)+len(chunk) > max_chunk_bytes:
                        yield _owned(self.scope, len(buffer)+128, lambda: bytes(buffer))
                        buffer.clear()
                    buffer.extend(chunk)
            if buffer:
                yield _owned(self.scope, len(buffer)+128, lambda: bytes(buffer))
            del scratch
        return OwnedStream(generate(), owners=(anchor,), scope=self.scope)

    def identity(self):
        digest, count = sha256(), 0
        with self.iter_json() as stream:
            for part in stream:
                with part:
                    digest.update(part.value); count += len(part.value)
        from atlas_tectonics._private.codecs import partition_tables as P
        return LogicalIdentity(P.PARTITION, digest.hexdigest(), count)

    def export(self, *, max_logical_bytes, max_owned_bytes):
        self._live()
        length = getattr(self, '_sealed_body_length', None)
        if length is None:
            length = self.identity().canonical_bytes
        charge = 65536+192*length
        def decode():
            chunks = []
            with self.iter_json() as stream:
                for part in stream:
                    with part:
                        chunks.append(part.value)
            return json.loads(b''.join(chunks))
        return _owned(self.scope, charge, decode, 'partition-body-export')


class PartitionV2:
    """Sealed descriptor with an index of its supports."""
    __slots__ = ('_record', '_index', '_body_fields', '_body_length', '_partition_id', '_segment_ref', '_sealed',
                 '_carrier_pool', '_proven')

    def __init__(self, record, *, segment_ref=None, check=lambda: None):
        self._record, self._segment_ref, self._sealed = record, segment_ref, False
        with record._read_batch():
            self._read_index(check)
        self._carrier_pool = record.scope.partition_carrier_pool(record.identity(), self.support_count)
        # 1 where this process has rebuilt a support from this view and proved its hash.
        self._proven = bytearray(self.support_count)
        self._sealed = True

    def _read_index(self, check):
        """Index the supports. A support's ID is the hash of its canonical JSON, and the record keeps the
        length of each node, so neither needs the support written out again."""
        from atlas_tectonics._private.codecs import partition_tables as P
        record = self._record
        lengths = record._access().column('node.length')
        with record.root() as root, root.field('support_ids') as ids, root.field('supports') as supports:
            self._body_fields = _fields(root, P.PARTITION_FIELDS)
            self._partition_id = _scalar(root.field('partition_id'))
            # The body is the descriptor without these two fields, each written as "name":value and a comma.
            self._body_length = int(lengths[root.index])
            for name in ('partition_id', 'supports'):
                with root.field(name) as child:
                    self._body_length -= len(T.canonical(name)) + 2 + int(lengths[child.index])
            with record.scope.reserve(ChargeSpec('partition-support-index', 65536 + 1024 * ids.size)) as reservation:
                ordered, lookup, identities, nodes = [], {}, [], []
                for i in range(ids.size):
                    check()
                    identity = _scalar(ids.at(i))
                    with supports.at(i) as support:
                        node = support.index
                    ordered.append(identity)
                    lookup[identity] = i
                    identities.append(LogicalIdentity(P.SUPPORT, identity, int(lengths[node])))
                    nodes.append(node)
                self._index = reservation.commit((tuple(ordered), MappingProxyType(lookup),
                                                  tuple(identities), tuple(nodes)))
        check()

    @property
    def record(self):
        return self._record

    @property
    def scope(self):
        return self._record.scope

    @property
    def budget(self):
        return self.scope.run_budget

    @property
    def partition_id(self):
        return self._partition_id

    @property
    def segment_ref(self):
        return self._segment_ref

    @property
    def support_count(self):
        return len(self._index.value[0])

    def bind_segment(self, ref):
        object.__setattr__(self, '_segment_ref', ref)

    def root(self):
        result = PartitionBodyRef(self._record, self._record._root, fields=self._body_fields)
        if self._sealed:
            result._sealed_body_length = self._body_length
        return result

    def support_id(self, index):
        return self._index.value[0][index]

    def support(self, index):
        self.support_id(index)
        self._record._live()
        from atlas_tectonics._private.codecs.record_views import RecordRef
        result = RecordRef(self._record, self._index.value[3][index])
        # Domain provenance for native routing consumers. Direct construction
        # keeps one retained record share per support handle instead of three.
        result._partition = self
        return result

    def support_by_id(self, identity):
        return self.support(self._index.value[1][identity])

    def support_identity(self, support_id):
        """The saved hash and length of one support, while its file is unchanged."""
        self.identity()
        return self._index.value[2][self._index.value[1][support_id]]

    def support_entry(self, support_id):
        """(node, identity) of one support under one freshness check."""
        self.identity()
        index = self._index.value[1][support_id]
        return self._index.value[3][index], self._index.value[2][index]

    def support_node(self, support_id):
        self.identity()
        return self._index.value[3][self._index.value[1][support_id]]

    def identity(self):
        segment = getattr(self._record._columns, 'segment', None)
        if segment is not None:
            segment.check_unchanged()
        return self._record.identity()

    def iter_json(self, *, max_chunk_bytes=T.CHUNK):
        return self._record.iter_json(max_chunk_bytes=max_chunk_bytes)

    def legacy_record(self, ref=None, *, max_logical_bytes=sys.maxsize,
                      max_owned_bytes=sys.maxsize):
        """Explicit native compatibility export; never a normal read."""
        target = self.root() if ref is None else ref
        try:
            return target.export(max_logical_bytes=max_logical_bytes,
                                 max_owned_bytes=max_owned_bytes)
        finally:
            if ref is None:
                target.close()

    def close(self):
        self._index.assert_unborrowed()
        self._index.close()
        self._record.close()
        object.__setattr__(self, '_carrier_pool', None)
        object.__setattr__(self, '_sealed', False)


def pack_partition_v2(body, supports, *, expected_partition_id, scope, check=lambda: None,
                      parent_pool=None, locality_permutation=None, support_cache=False):
    record = pack_partition_v2_record(body, supports, expected_partition_id=expected_partition_id,
        scope=scope, check=check, parent_pool=parent_pool, locality_permutation=locality_permutation,
        support_cache=support_cache)
    return PartitionV2(record, check=check)


def pack_partition_v2_record(body, supports, *, expected_partition_id, scope, check=lambda: None,
                             parent_pool=None, locality_permutation=None, support_cache=False):
    """The packing half of pack_partition_v2 (Step 8): a caller that decoded
    its own body can release it before PartitionV2 indexes the record."""
    from atlas_tectonics._private.codecs import partition_tables as P
    def rows():
        for row in supports:
            check()
            if isinstance(row, Owned):
                yield row.retain()
            else:
                with scope.reserve(ChargeSpec('partition-input-support',
                        65536+192*P.M._width(row))) as reservation:
                    yield reservation.commit(row)
    descriptor = dict(body, partition_id=expected_partition_id,
                      supports=T.StreamingRows(len(body['support_ids']), rows))
    return T.RecordCodec().pack_record(descriptor, record_schema=DESCRIPTOR, scope=scope, check=check)


class PartitionV2Builder:
    """Fresh supports enter the final descriptor DAG once, as they are issued."""
    def __init__(self, *, scope, check=lambda: None):
        self.scope, self.check = scope, check
        self._builder = T.RecordBuilder(scope=scope, check=check, pure_json=True)
        self._supports, self._owners = [], []

    def add_support(self, row):
        from atlas_tectonics._private.codecs import partition_tables as P
        if len(self._supports) % 128 == 0:
            self._owners.append(T.Scratch(self.scope.run_budget, 65536))
        ref = self._builder.append(row, record_schema=P.SUPPORT)
        self._supports.append(ref)
        return ref.identity

    def finish(self, body, *, expected_partition_id):
        descriptor = dict(body, partition_id=expected_partition_id, supports=self._supports)
        record = self._builder.finish(descriptor, record_schema=DESCRIPTOR)
        try:
            result = PartitionV2(record, check=self.check)
        except BaseException:
            record.close()
            raise
        self.close()
        return result

    def close(self):
        self._builder.close()
        self._supports.clear()
        self._owners.clear()
