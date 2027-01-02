"""Additive native partition admission and bounded readers; frozen source intact.

Compact admission books the native wrapper on the caller's budget and wraps
the compact view without repeating native restore work.
Native supports are issued one at a time for existing exact query validators.
They carry a compact reference so routing/schedulers can retain that reference
instead of their temporary JSON. Those callers need their own explicit adapter:
this module does NOT claim the complete ALE routing path has been converted.

The continuation transform reads the old partition's selected fields and source
region projections. Native construction of the NEW charts/partition is unchanged;
its chart dictionaries are still live work, not eliminated by this reader seam.
"""
from array import array
from dataclasses import dataclass
import json
import sys
from typing import Any, cast
import weakref

from atlas_shared.execution.budgets import MemoryLimitError
from atlas_tectonics._private.codecs import mesh_tables as M
from atlas_tectonics._private.codecs.partition_tables import CompactPartition


def _is_v2(view):
    from atlas_tectonics._private.integration.geometry.partition_adapter import PartitionV2
    return type(view) is PartitionV2


def _native():
    from atlas_tectonics.integration.geometry import differential_geometry as D
    return D


def compact_view(partition):
    _native()
    view = getattr(partition, '_compact', None)
    return view


def _size(view, ref):
    from atlas_tectonics._private.codecs.record_views import RecordRef
    if isinstance(ref, RecordRef):
        return ref._logical_length() if type(ref) is RecordRef else ref.identity().canonical_bytes
    return sum(map(len, view.iter_legacy_json(ref)))


def _view_fields(view, ref, fields):
    from atlas_tectonics._private.codecs.record_views import RecordRef
    if isinstance(ref, RecordRef):
        allocation = M._Allocation(ref.scope.run_budget, 4096+512*len(fields))
        result, owners = {}, []
        for name in fields:
            try:
                child = ref.field(name)
            except KeyError:
                continue
            try:
                owner = child.export()
                owners.append(owner); result[name] = owner.value
            finally:
                child.close()
        return M.OwnedRow(result, (allocation, tuple(owners), view))
    names = ref.row()
    allocation = M._Allocation(view.budget, 4096+512*len(fields))
    result, owners = {}, []
    for name in fields:
        if name not in names.value:
            continue
        child = names.value[name]
        owner = child.scalar() if child.kind not in ('object', 'list') else view.legacy_record(child)
        owners.append(owner)
        result[name] = owner.value
    return M.OwnedRow(result, (allocation, tuple(owners), view))


def partition_fields(partition, fields):
    """Owned selection; never turn the compact root into a complete dictionary."""
    view = compact_view(partition)
    if view is not None:
        return _view_fields(view, view.root(), fields)
    # Ordinary native path has the same complete record, with explicit lifetime
    # accounting for the decoded copy; no native field or gate is removed.
    owner = M._Allocation(partition._resource, M._decode_charge(partition._json)+65536)
    return M.OwnedRow(partition.record(), owner)


_CARRIED_HEAD_FIELDS = ('plate_id', 'source_chart_id', 'radial_layer', 'voxel_index', 'components')
_CARRIED_META_FIELDS = ('source_key', 'radial_band')


def partition_rows(partition, field, *, fields=None):
    """Yield owned rows. Keep each yielded wrapper while borrowing its value."""
    view = compact_view(partition)
    if view is None:
        owner = partition_fields(partition, ())
        for row in owner.value[field]:
            yield M.OwnedRow(row if fields is None else {k: row[k] for k in fields if k in row}, owner)
        return
    if _is_v2(view):
        with view.record._read_batch(), view.root() as root, root.field(field) as rows:
            for i in range(rows.size):
                with rows.at(i) as row:
                    if fields is None:
                        yield view.legacy_record(row)
                    else:
                        yield _view_fields(view, row, fields)
        return
    rows = view.root().field(field)
    for i in range(rows.size):
        row = rows.at(i)
        if fields is None:
            yield view.legacy_record(row)
        else:
            yield _view_fields(view, row, fields)


def v2_carried_supports(view):
    """Yield PartitionV2 (head, get_meta, get_constraint) under one read batch."""
    with view.record._read_batch():
        for index in range(view.support_count):
            with view.support(index) as ref:
                head = _view_fields(view, ref, _CARRIED_HEAD_FIELDS)
                constraints_ref = None
                meta_owner = None
                constraint_owners = {}
                try:
                    def get_meta():
                        nonlocal meta_owner
                        if meta_owner is None:
                            meta_owner = _view_fields(view, ref, _CARRIED_META_FIELDS)
                        val = meta_owner.value
                        return val['source_key'], val['radial_band'], meta_owner

                    def get_constraint(name):
                        nonlocal constraints_ref
                        owned = constraint_owners.get(name)
                        if owned is None:
                            if constraints_ref is None:
                                constraints_ref = ref.field('constraints')
                            with constraints_ref.field(name) as target:
                                owned = target.export(
                                    max_logical_bytes=sys.maxsize,
                                    max_owned_bytes=sys.maxsize)
                            constraint_owners[name] = owned
                        return owned.value, owned

                    yield head, get_meta, get_constraint
                except BaseException:
                    if constraints_ref is not None:
                        constraints_ref.__exit__(*sys.exc_info())
                        constraints_ref = None
                    raise
                finally:
                    if constraints_ref is not None:
                        constraints_ref.close()
                        constraints_ref = None
                    for owned in constraint_owners.values():
                        owned._retire()
                    constraint_owners.clear()
                    meta_owner = None
                    head = None


class MemoryDecoder:
    """Decode PartitionV2 nodes held in memory straight from the columns, with their decoded capacity.

    A row equals json.loads of the support's canonical bytes, and its capacity is what
    routing_views._decoded_json_capacity counts for those bytes (each string token is counted
    on its own bytes by that function), so a caller needs neither the bytes nor a second walk.
    The row is funded as it grows and its charge is kept until release(); the caches of repeated
    tokens, numbers and shapes are charged before they grow and leave with close().
    """
    def __init__(self, view, budget):
        from atlas_tectonics._private.codecs import record_tables as T
        from atlas_tectonics._private.codecs import record_views as RV
        from atlas_shared.execution.budgets import _GrowingLease
        self.T, self.budget, self.capacity, self._free = T, budget, 0, 0
        self._lease, self._row, self._row_free = _GrowingLease(budget), None, 0
        self._tokens, self._keys, self._hex, self._ids, self._ints = {}, {}, {}, {}, {}
        try:
            self._hold(T.CHUNK)
            record = view._record
            arrays, access = record._columns.arrays, record._access()

            def column(name):
                array = arrays[name]
                cast = RV._cast(array, array.dtype.str)
                return cast if cast is not None else access.column(name)
            (self.kinds, self.payloads, self.shapes, self.offsets, self.edges, self.shape_offsets,
             self.shape_keys, self.token_offsets, self.int_offsets, self.int_signs, self.int_modes,
             self.int_exponents, self.numerators, self.denominators, self.floats) = map(column, (
                'node.kind', 'node.payload', 'node.shape', 'node.offset', 'edge.child', 'shape.offset',
                'shape.key', 'token.offset', 'int.offset', 'int.sign', 'int.mode', 'int.exponent',
                'q.numerator', 'q.denominator', 'float.value'))
            self.lengths = column('node.length')
            self.token_bytes, self.int_bytes, self.id_bytes = (
                memoryview(arrays[name].reshape(-1)).cast('B') for name in ('token.bytes', 'int.bytes', 'id.bytes'))
            self.nodes = view._index.value[3]
        except BaseException:
            self.close()
            raise

    def _hold(self, size):
        if size > self._free:
            count = max(self.T.CHUNK, size)
            self._lease.add(count, category='record-workspace')
            self._free += count
        self._free -= size

    def _grow_row(self):
        if self.capacity > self._row_free:
            count = max(self.T.CHUNK, self.capacity-self._row_free)
            cast(Any, self._row).add(count, category='component-volume-decoded-input')   # set by begin()
            self._row_free += count

    def take_row(self):
        """Hand the last row's live charge (at least its capacity) to a new owner, or None."""
        row, self._row, self._row_free = self._row, None, 0
        return row

    def release(self):
        """End the charge of the last row decoded."""
        row, self._row, self._row_free = self._row, None, 0
        if row is not None:
            row.__exit__(None, None, None)

    def close(self):
        self.release()
        for cache in (self._tokens, self._keys, self._hex, self._ids, self._ints):
            cache.clear()
        self._lease.__exit__(None, None, None)

    def _token(self, t):
        held = self._tokens.get(t)
        if held is None:
            from atlas_tectonics.integration.coupling.routing_views import (
                _decoded_json_capacity,
            )
            a, b = self.token_offsets[t], self.token_offsets[t+1]
            self._hold(256+10*(b-a))   # the copy, its text and the cache entry, admitted before any of them
            encoded = bytes(self.token_bytes[a:b])
            held = self._tokens[t] = (json.loads(encoded), _decoded_json_capacity(encoded))
        return held

    def _shape(self, s):
        held = self._keys.get(s)
        if held is None:
            a, b = self.shape_offsets[s], self.shape_offsets[s+1]
            self._hold(192+32*(b-a))
            keys = tuple(self._token(self.shape_keys[k]) for k in range(a, b))
            # the {, a : per key, a , between keys, and each key's string
            held = self._keys[s] = (tuple(k for k, _ in keys),
                                    192+96*len(keys)+16*max(0, len(keys)-1)+sum(c for _, c in keys))
        return held

    def _hex_text(self, node):
        text = self._hex.get(node)
        if text is None:
            p = self.payloads[node]
            if self.int_modes[p]:
                e = self.int_exponents[p]
                self._hold(160+2*(e//4))    # admitted before the digits exist
                text = '1248'[e % 4]+'0'*(e//4)
            else:
                a, b = self.int_offsets[p], self.int_offsets[p+1]
                self._hold(160+6*(b-a))     # the integer and its digits
                text = format(int.from_bytes(self.int_bytes[a:b], 'little'), 'x') if a != b else '0'
            text = ('-0x' if self.int_signs[p] else '0x')+text
            self._hex[node] = text
        self.capacity += 80+4*len(text)
        self._grow_row()
        return text

    def _integer(self, p, node):
        held = self._ints.get(p)
        if held is None:
            a, b = self.int_offsets[p], self.int_offsets[p+1]
            exponent = self.int_exponents[p] if self.int_modes[p] else None
            bits = exponent+1 if exponent is not None else 8*(b-a)
            self._hold(256+bits//4+bits//3)   # the value, a working copy and its decimal digits, admitted first
            if exponent is not None:
                value = 1 << exponent
            else:
                value = int.from_bytes(self.int_bytes[a:b], 'little')
            from atlas_tectonics.integration.coupling.routing_views import _integer_json_capacity
            sign = self.int_signs[p]
            digits = self.lengths[node] - sign
            held = self._ints[p] = (-value if sign else value, _integer_json_capacity(digits))
        return held

    def decode(self, node):
        T, kind, p = self.T, self.kinds[node], self.payloads[node]
        if kind == T.OBJECT:
            keys, charge = self._shape(self.shapes[node])
            self.capacity += charge
            self._grow_row()
            at, edges, decode = self.offsets[node], self.edges, self.decode
            return {key: decode(edges[at+i]) for i, key in enumerate(keys)}
        if kind == T.ARRAY:
            a, b = self.offsets[node], self.offsets[node+1]
            self.capacity += 128+16*max(0, b-a-1)
            self._grow_row()
            edges, decode = self.edges, self.decode
            return [decode(edges[i]) for i in range(a, b)]
        if kind == T.RATIONAL:
            self.capacity += 128+16
            return [self._hex_text(self.numerators[p]), self._hex_text(self.denominators[p])]
        if kind == T.TEXT:
            value, charge = self._token(p)
            self.capacity += charge
            self._grow_row()
            return value
        if kind == T.HEX:
            return self._hex_text(node)
        if kind == T.IDENT:
            text = self._ids.get(p)
            if text is None:
                self._hold(256)
                text = self._ids[p] = bytes(self.id_bytes[32*p:32*(p+1)]).hex()
            self.capacity += 80+4*len(text)
            self._grow_row()
            return text
        self.capacity += 64
        self._grow_row()
        if kind == T.NULL:
            return None
        if kind == T.BOOL:
            return bool(p)
        if kind == T.INTEGER:
            value, charge = self._integer(p, node)
            self.capacity += charge-64
            self._grow_row()
            return value
        return float(self.floats[p])

    def begin(self):
        """Start a new row: the last one's charge ends, and what decode() builds next is charged afresh."""
        from atlas_shared.execution.budgets import _GrowingLease
        self.release()
        self.capacity, self._row = 0, _GrowingLease(self.budget)

    def support(self, index):
        """One support's row and decoded capacity; the row stays charged until release()."""
        self.begin()
        row = self.decode(self.nodes[index])
        self._grow_row()
        return row, self.capacity


_TOKEN_CHUNK = 16384
_POLL_MASK = 1023


class _CapacityDeclined(Exception):
    """A long escaped token needs the streaming route."""


def _run_v2_capacity_pass(record, nodes, n, n_tokens, n_shapes, budget, scratch_bytes):
    with budget.try_reserve(scratch_bytes, category='routing-diagnostic-decoder') as admitted:
        if not admitted:
            return None
        from atlas_tectonics._private.codecs import record_tables as T
        from atlas_tectonics.integration.coupling.routing_views import (
            _integer_json_capacity, _walked_json_capacity,
        )
        token_cap = shape_cap = cap = out = raw = None
        try:
            access = record._access()
            column = access.column
            token_offsets = column('token.offset')
            shape_offsets = column('shape.offset')
            shape_keys = column('shape.key')
            kinds = column('node.kind')
            payloads = column('node.payload')
            shapes = column('node.shape')
            lengths = column('node.length')
            offsets = column('node.offset')
            edges = column('edge.child')
            int_signs = column('int.sign')
            numerators = column('q.numerator')
            denominators = column('q.denominator')

            live = record._live
            poll = 0

            token_cap = array('Q', [0]) * n_tokens
            for t in range(n_tokens):
                poll += 1
                if (poll & _POLL_MASK) == 0:
                    live()
                a, b = token_offsets[t], token_offsets[t + 1]
                span = b - a
                if span <= _TOKEN_CHUNK:
                    raw = access.get('token.bytes', a, b)
                    token_cap[t] = _walked_json_capacity(raw) if b'\\' in raw else 72 + 4 * span
                    raw = None
                else:
                    pos = a
                    while pos < b:
                        stop = pos + _TOKEN_CHUNK
                        if stop > b:
                            stop = b
                        raw = access.get('token.bytes', pos, stop)
                        if b'\\' in raw:
                            raw = None
                            raise _CapacityDeclined()
                        raw = None
                        pos = stop
                        poll += 1
                        if (poll & _POLL_MASK) == 0:
                            live()
                    token_cap[t] = 72 + 4 * span

            shape_cap = array('Q', [0]) * n_shapes
            for s in range(n_shapes):
                poll += 1
                if (poll & _POLL_MASK) == 0:
                    live()
                sa, sb = shape_offsets[s], shape_offsets[s + 1]
                m = sb - sa
                total = 192 + 96 * m + (16 * (m - 1) if m > 1 else 0)
                for j in range(sa, sb):
                    total += token_cap[shape_keys[j]]
                    poll += 1
                    if (poll & _POLL_MASK) == 0:
                        live()
                shape_cap[s] = total

            cap = array('Q', [0]) * n
            # Children precede their parents. Charge each incoming edge, including repeats.
            for i in range(n):
                poll += 1
                if (poll & _POLL_MASK) == 0:
                    live()
                kind = kinds[i]
                if kind == T.OBJECT or kind == T.ARRAY:
                    a, b = offsets[i], offsets[i + 1]
                    if kind == T.OBJECT:
                        total = shape_cap[shapes[i]]
                    else:
                        total = 128 + 16 * max(0, b - a - 1)
                    for j in range(a, b):
                        total += cap[edges[j]]
                        poll += 1
                        if (poll & _POLL_MASK) == 0:
                            live()
                    cap[i] = total
                elif kind == T.HEX:
                    cap[i] = 72 + 4 * lengths[i]
                elif kind == T.RATIONAL:
                    p = payloads[i]
                    cap[i] = 144 + cap[numerators[p]] + cap[denominators[p]]
                elif kind == T.TEXT:
                    cap[i] = token_cap[payloads[i]]
                elif kind == T.IDENT:
                    cap[i] = 336
                elif kind == T.INTEGER:
                    p = payloads[i]
                    cap[i] = _integer_json_capacity(lengths[i] - int_signs[p])
                else:  # NULL, BOOL and FLOAT
                    cap[i] = 64

            out = array('Q')
            for node in nodes:
                poll += 1
                if (poll & _POLL_MASK) == 0:
                    live()
                out.append(cap[node])
            live()
            result = out
            out = None
            return result
        finally:
            raw = None
            if out is not None:
                del out[:]
                out = None
            if token_cap is not None:
                del token_cap[:]
                token_cap = None
            if shape_cap is not None:
                del shape_cap[:]
                shape_cap = None
            if cap is not None:
                del cap[:]
                cap = None


def v2_support_capacities(view, budget):
    """Price v2 support roots in index order, or decline to streaming.

    The routing arena funds the result. Enter the mandatory batch before
    attempting scratch so a store admission failure still propagates.
    """
    record = view._record
    record._live()
    nodes = view._index.value[3]
    with record._read_batch():
        if not nodes:
            record._live()
            return array('Q')
        n = max(nodes) + 1
        n_tokens = record._n('token.offset') - 1
        n_shapes = record._n('shape.offset') - 1
        scratch_bytes = 65536 + 2 * _TOKEN_CHUNK + 8 * (n + n_shapes + n_tokens)
        try:
            return _run_v2_capacity_pass(record, nodes, n, n_tokens, n_shapes, budget, scratch_bytes)
        except (_CapacityDeclined, MemoryLimitError):
            return None


class DirectSupport:
    """A support decoded straight from an in-memory PartitionV2, for a single pass over the supports.

    It has no canonical bytes: record() is the decoded row, whose charge the decoder holds until the
    next support or take_charge(). ``_compact_ref`` is the support's reference when a caller retains it.
    """
    __slots__ = ('_compact_ref', '_resource', '_row', '_take', 'decoded_capacity', 'encoded_size', 'support_id')

    def __init__(self, support_id, row, capacity, size, resource, ref, take):
        self.support_id, self._row, self.decoded_capacity, self.encoded_size = support_id, row, capacity, size
        self._resource, self._compact_ref, self._take = resource, ref, take

    def record(self):
        return self._row

    def take_charge(self, budget):
        """The row's live charge, handed once to an owner reserving on ``budget``; None after that, once a later
        row is read, or when the charge does not also bind ``budget`` (the row's budget or one of its ancestors)."""
        if not any(b is budget for b in self._resource._ordered):
            return None
        take, self._take = self._take, None
        return None if take is None else take()


def direct_supports(view, *, refs=False):
    """The supports of an in-memory PartitionV2 in order, each decoded once from the columns.

    The same rows, sizes and admission as materialise_support, without rendering canonical bytes
    to decode them again. Close the generator (contextlib.closing) to end the decoder's charges.
    """
    view.identity()
    identities = view._index.value[2]
    decoder = MemoryDecoder(view, view.budget)
    try:
        with view.record._read_batch():
            for index in range(view.support_count):
                size = identities[index].canonical_bytes
                row, capacity = decoder.support(index)
                current = decoder._row

                def take(current=current):
                    return decoder.take_row() if decoder._row is current else None
                yield DirectSupport(view.support_id(index), row, capacity, size, view.budget,
                                    view.support(index) if refs else None, take)
    finally:
        decoder.close()


def v2_mesh_inventory(view, fields, foreign):
    """A PartitionV2 support inventory read in place: the components' logical cell ids, in support order.

    None when a support is foreign or its components are not a list: the decoding passes decide those.
    """
    view.identity()
    from atlas_tectonics._private.codecs import record_views as RV
    if type(view._record._columns) is RV._Memory:
        return _memory_inventory(view, fields, foreign)
    ids = []
    with view.record._read_batch():
        for index in range(view.support_count):
            with view.support(index) as ref:
                head = _view_fields(view, ref, fields)
                try:
                    if foreign(head.value):
                        return None
                finally:
                    head = None
                with ref.field('components') as rows:
                    if rows.kind != 'array':
                        return None
                    for k in range(rows.size):
                        with rows.at(k) as row, row.field('logical_cell_id') as cell:
                            with cell.scalar(max_owned_bytes=sys.maxsize) as owned:
                                ids.append(owned.value)
    return ids


def _memory_inventory(view, fields, foreign):
    """v2_mesh_inventory read straight from in-memory columns."""
    ids = []
    decoder = MemoryDecoder(view, view.budget)
    T = decoder.T
    try:
        with view.record._read_batch():
            for index in range(view.support_count):
                decoder.begin()
                node = decoder.nodes[index]
                if decoder.kinds[node] != T.OBJECT:
                    return None
                keys = decoder._shape(decoder.shapes[node])[0]
                at = decoder.offsets[node]
                child = {key: decoder.edges[at+i] for i, key in enumerate(keys)}
                head = {}
                for name in fields:
                    if name in child:
                        head[name] = decoder.decode(child[name])
                if 'components' not in child or decoder.kinds[child['components']] != T.ARRAY:
                    return None
                if foreign(head):
                    return None
                rows = child['components']
                for k in range(decoder.offsets[rows], decoder.offsets[rows+1]):
                    row = decoder.edges[k]
                    if decoder.kinds[row] != T.OBJECT:
                        return None
                    names = decoder._shape(decoder.shapes[row])[0]
                    if 'logical_cell_id' not in names:
                        return None
                    cell = decoder.edges[decoder.offsets[row]+names.index('logical_cell_id')]
                    ids.append(decoder.decode(cell))
    finally:
        decoder.close()
    return ids


def owned_support_record(support):
    """One owned decoded support, respecting legacy and compact source routes."""
    _native()
    ref = getattr(support, '_compact_ref', None)
    if ref is not None:
        from atlas_tectonics._private.codecs.record_views import RecordRef
        if isinstance(ref, RecordRef):
            return ref.export(max_logical_bytes=sys.maxsize, max_owned_bytes=sys.maxsize)
        return ref._view.legacy_record(ref)
    owner = M._Allocation(support._resource, M._decode_charge(support._json)+65536)
    return M.OwnedRow(support.record(), owner)


def support_records(partition, *, fields=None):
    """One paid support row/selection; keep the yielded owner while borrowing."""
    view = compact_view(partition)
    if view is None:
        for support in partition.supports:
            yield owned_support_record(support)
        return
    for index in range(view.support_count):
        ref = view.support(index)
        if fields is not None:
            owned = _view_fields(view, ref, fields)
        elif _is_v2(view):
            owned = ref.export(max_logical_bytes=sys.maxsize,
                               max_owned_bytes=sys.maxsize)
        else:
            owned = view.legacy_record(ref)
        if _is_v2(view):
            ref.close()
        yield owned
        del owned, ref


def materialise_support(view, index):
    """Actual native exact-query handle; caller must not retain all JSON handles."""
    D = _native()
    ref = view.support(index)
    try:
        if _is_v2(view):
            # Its canonical bytes, streamed: decoding them only to encode the same bytes again is skipped.
            from atlas_tectonics._private.integration.geometry.partition_routing_patch import (
                _stream_native_support,
            )
            return _stream_native_support(ref, view.support_id(index), _size(view, ref), None, view.budget)
        owned = view.legacy_record(ref)
        result = D._issue(D.DifferentialSupport, owned.value, view.budget)
        object.__setattr__(result, '_compact_ref', ref)
        # The index holds this support's id (the digest of these same bytes): the handle need not hash them again.
        object.__setattr__(result, '_support_id', view.support_id(index))
    except BaseException:
        # As issue_compact_operand: a failed issue retires its borrow, so the view can close.
        from atlas_tectonics._private.codecs.record_views import RecordRef
        if isinstance(ref, RecordRef):
            ref.__exit__(*sys.exc_info())
        raise
    return result


@dataclass(frozen=True, slots=True)
class _Supports:
    view: CompactPartition
    owner: object = None

    def __len__(self):
        return self.view.support_count

    def __iter__(self):
        for i in range(len(self)):
            yield materialise_support(self.view, i)

    def __getitem__(self, i):
        if i < 0:
            i += len(self)
        return materialise_support(self.view, i)


class _RetainedRows:
    """Retain decode charges, not whole rows, for descendants in new charts."""
    def __init__(self, partition):
        self.owner = M._Allocation(partition._resource, 4096+256*len(partition.supports))
        self.leases = []

    def keep(self, row):
        from atlas_tectonics._private.codecs.content_cache import Owned
        self.leases.append(row.retain() if isinstance(row, Owned) else row._owner)


def admit_partition(cls, view, funding, collar, geometry, *, budget, _runtime_transfer=None, _source=None):
    """Wrap a compact partition. _runtime_transfer and _source remain for compatibility."""
    M._budget(budget)
    lease = budget.reserve(2048, category='compact-partition-native-wrapper')
    lease.__enter__()
    try:
        result = object.__new__(cls)
        # Distinct compact identities must not compare equal through the native
        # dataclass's byte field. This is explicitly NOT a legacy JSON payload.
        object.__setattr__(result, '_json', b'compact-partition:'+view.partition_id.encode('ascii'))
        object.__setattr__(result, '_resource', budget)
        object.__setattr__(result, '_compact', view)
        object.__setattr__(result, '_supports', _Supports(view,
            view.record._owner.retain() if _is_v2(view) else None))
        weakref.finalize(result, lease.__exit__, None, None, None)
        return result
    except BaseException:
        lease.__exit__(None, None, None)
        raise
