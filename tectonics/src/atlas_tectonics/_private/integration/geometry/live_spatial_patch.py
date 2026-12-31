"""Step 8 spatial/heat construction lifetimes; no numerical kernel changes.

Apply these exact source seams after the compact Step 7 transformations. The
shared dictionaries below remain inside their original producer frames; no
new public record or unowned result is issued.
"""
import io
import sys
import weakref
import zlib

import numpy as np

from atlas_shared.execution.budgets import _ResizableLease, _workspace
from atlas_tectonics._private.codecs.compact_contracts import ContractError
from atlas_tectonics._private.codecs.content_cache import ChargeSpec
from atlas_tectonics.integration.resources import canonical_json, json_sha256


class _FloatSequence:
    """Borrow immutable paid binary64 backing, yielding original Python floats."""
    __slots__ = ('_owner',)

    def __init__(self, array, scope):
        backing = array.base
        for _ in range(8):
            if type(backing) is np.ndarray:
                backing = backing.base
            elif isinstance(backing, memoryview):
                backing = backing.obj
            else:
                break
        self._owner = scope.reserve(ChargeSpec('heat-public-field-view', 512)).commit(array)

    def __len__(self):
        return len(self._owner.value)

    def __iter__(self):
        for value in self._owner.value:
            yield float(value)


def float_sequence(array, *, scope):
    return _FloatSequence(array, scope)


def float_list(values):
    """Preserve the old conversion for external integer inputs; share floats."""
    return values if all(type(value) is float for value in values) else list(map(float, values))


def normalisation_capacity(value, check, depth=0):
    """Charge only tuple conversions and the containers on their parent paths."""
    check()
    if type(value) not in (dict, list, tuple):
        return 0
    children = value.values() if type(value) is dict else value
    changed, size = type(value) is tuple, 0
    for child in children:
        cost = normalisation_capacity(child, check, depth+1)
        changed |= cost != 0
        size += cost
    if not changed:
        return 0
    return size+(2*sys.getsizeof(value) if type(value) is dict else 256+16*len(value))


def normalise_containers(value, check):
    """Borrow unchanged producer containers only until synchronous packing ends."""
    if not normalisation_capacity(value, check):
        return value
    if type(value) is dict:
        return {key: normalise_containers(child, check) for key, child in value.items()}
    return [normalise_containers(child, check) for child in value]


# Fresh physical graph/bounds use the caller's one existing scope. Construction
# never installs a cache or creates a new scope on a view or holder.
from atlas_shared.execution.profiling import inclusive_timing
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from hashlib import sha256
import json

from atlas_tectonics._private.integration import live_composite as LIVE_COMPOSITE
from atlas_tectonics._private.codecs.record_tables import RecordBuilder, RecordCodec, Scratch
from atlas_tectonics._private.codecs.record_views import RecordRef
from atlas_tectonics._private.integration.geometry import spatial_validation_patch as VALIDATION

_ACTIVE = ContextVar('live-spatial-construction', default=None)
_LEGACY_READS = ContextVar('live-spatial-lexical-legacy-reads', default=())
_SHARED_BYTES: ContextVar = ContextVar('_SHARED_BYTES', default=())
_UNSPECIFIED = object()
# Step 8 early releases: the transport advance tail drops its exact rational
# tables once the metadata holds them encoded, and finish releases transport
# columns after their last use instead of at scope exit. Lifetimes only, no
# value changes. Test-only switch for same-source before/after measurement;
# the heat issuer captures it as part of its loaded identity.
EARLY_RELEASE = True
# Step 8: finish streams each state cell row into one exact builder instead
# of collecting the complete Python row list and packing it at issue. Same
# canonical bytes and cell_id order. Test-only switch, captured like the above.
STREAM_CELLS = True
STATE_CELLS_SCHEMA = 'atlas.spatial-state-cells.v1'
STATE_CELL_ROW_SCHEMA = 'atlas.spatial-state-cell.v1'
_ROW_FIELDS = frozenset(('cells', 'face_intervals', 'transfers',
    'inactive_zero_measure_cells', 'original_face_intervals',
    'selected_face_representatives'))


@contextmanager
def construction(scope, *, budget):
    token = _ACTIVE.set(scope)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def active_scope(budget):
    scope = _ACTIVE.get()
    return scope


def issue(cls, record, budget, ordinary):
    scope = active_scope(budget)
    if scope is None:
        return ordinary(cls, record, budget)
    from atlas_tectonics._private.integration.geometry import live_finite_patch as finite
    value = dict(record) if type(record) is finite.MutableRecord else record
    # Fields still borrowed from live bounds (remaining(), original intervals,
    # a differential bounds reference) stay borrowed: only native fields pack.
    packed = LIVE_COMPOSITE.compose_record(value, record_schema='atlas.spatial-working-record.v1',
                                           scope=scope, check=lambda: active_scope(budget))
    if packed is None:
        packed = RecordCodec().pack_record(value, record_schema='atlas.spatial-working-record.v1',
                                          scope=scope, check=lambda: active_scope(budget))
    # The original exact class, resource token and canonical identity remain.
    result = object.__new__(cls)
    object.__setattr__(result, '_json', packed)
    object.__setattr__(result, '_resource', budget)
    return result


def bind_bounds_frame(bounds, store, path, size):
    """Only committed enclosure frames, immutable under their request key, may back issued bounds."""
    from atlas_tectonics.integration.coupling.spatial_ale import SpatialALEBounds
    if type(bounds) is SpatialALEBounds:
        object.__setattr__(bounds, '_backing', (path, size, weakref.ref(store)))


def release_bounds(bounds):
    backing = getattr(bounds, '_backing', None)
    if backing is None or bounds._json is None:
        return
    store = backing[2]()
    if store is None or not store._active:
        return
    # Content may omit source metadata. Pin the exact issued bytes before dropping them.
    holder_identity(bounds)
    object.__setattr__(bounds, '_json', None)
    bounds._retained_lease()


def bind_graph_frame(graph, store, path, size):
    """Only committed solution-graph frames, immutable under their request key, may back issued graphs."""
    from atlas_tectonics.integration.coupling.spatial_ale import SpatialALEGraph
    if type(graph) is SpatialALEGraph:
        object.__setattr__(graph, '_backing', (path, size, weakref.ref(store)))


def release_graph(graph):
    backing = getattr(graph, '_backing', None)
    if backing is None or graph._json is None:
        return
    store = backing[2]()
    lease = getattr(graph, '_retained_lease', None)
    if store is None or not store._active or lease is None:
        return
    # Cache geometry_id before dropping bytes; do not compute a full-byte SHA-256 on eviction.
    holder_content_identity(graph)
    object.__setattr__(graph, '_json', None)
    lease()


def has_bytes(holder):
    """True when holder carries canonical JSON bytes, resident or evicted to a backing frame."""
    raw = getattr(holder, '_json', None)
    return type(raw) is bytes or (raw is None and getattr(holder, '_backing', None) is not None)


@contextmanager
def bytes_payload(holder, *, budget=None):
    """Borrow resident bytes or fund a transient read of the committed frame."""
    if holder._json is not None:
        yield holder._json
        return
    for item in reversed(_SHARED_BYTES.get()):
        if item[0] is holder:
            yield item[1]
            return
    from atlas_shared.execution import byte_frames
    path, size, _ = holder._backing
    target = holder._resource if budget is None else budget
    with _ResizableLease(target, category='spatial-bytes-read') as lease:
        lease.resize(65536 + 2 * size)
        raw = byte_frames.read(path, expect=size)
        expected_sha = getattr(holder, '_bytes_sha256', None)
        if expected_sha is not None and sha256(raw).hexdigest() != expected_sha:
            raise ContractError('saved enclosure differs from issued bounds')
        lease.resize(4096 + size)
        try:
            yield raw
        finally:
            del raw


@contextmanager
def shared_bytes(holder, *, budget=None):
    """Read an evicted frame once for nested bytes_payload callers, dropping scratch immediately."""
    if holder._json is not None or getattr(holder, '_backing', None) is None:
        yield
        return
    for item in reversed(_SHARED_BYTES.get()):
        if item[0] is holder:
            yield
            return
    with bytes_payload(holder, budget=budget) as raw:
        token = _SHARED_BYTES.set(_SHARED_BYTES.get() + ((holder, raw),))
        try:
            yield
        finally:
            _SHARED_BYTES.reset(token)


def holder_identity(holder):
    known = getattr(holder, '_bytes_sha256', None)
    if known is None:
        payload = holder._json
        known = payload.identity().sha256 if LIVE_COMPOSITE.is_compact(payload) else sha256(payload).hexdigest()
        if hasattr(type(holder), '_bytes_sha256'):
            object.__setattr__(holder, '_bytes_sha256', known)
    return known


def _code_keys():
    import re
    from atlas_tectonics.integration.reuse import _CODE_FIELDS
    return re.compile(b'"(?:'+b'|'.join(name.encode('ascii') for name in sorted(_CODE_FIELDS))+b')":')


# Any field content_record() drops, as it appears as a key in canonical JSON bytes: found in one pass.
_CODE_KEYS = _code_keys()


def may_have_code_fields(payload):
    return _CODE_KEYS.search(payload) is not None


def holder_content_identity(holder):
    """E-22: bounds_id / geometry_id, the digest of the record's content form, made once per holder. A packed record
    is streamed. Canonical bytes need decoding only when they may contain a code-field key.
    holder_identity stays the byte guard of the stored bytes."""
    known = getattr(holder, '_content_id', None)
    if known is None:
        payload = holder._json
        if payload is not None and LIVE_COMPOSITE.is_compact(payload):
            with payload.root() as root:
                known = VALIDATION.content_identity(root, None)
        else:
            with bytes_payload(holder) as raw:
                if not may_have_code_fields(raw):
                    # Canonical bytes that name no code field anywhere are their own content form: nothing is decoded.
                    # (A string that happens to hold such a key only sends the record to the decode below.)
                    known = holder_identity(holder)
                else:
                    from atlas_tectonics.integration.reuse import content_record
                    with holder._resource.reserve(65536+4*len(raw), category='spatial-content-id'):
                        record = json.loads(raw)
                        content = content_record(record)
                        known = holder_identity(holder) if content is record else json_sha256(content)
        object.__setattr__(holder, '_content_id', known)
    return known


_ISSUED = ContextVar('live-spatial-issued-graph-identity', default=None)


@contextmanager
def issued_identity(graph, content_id):
    """While open, ``content_id`` (not None) is the content identifier of this one graph object.

    Opened only by live_finite_patch.transport_operator, around the construction of the operator of the
    graph it has just decoded from the bytes the identifier was taken from.
    """
    if content_id is None:
        yield
        return
    token = _ISSUED.set((graph, content_id))
    try:
        yield
    finally:
        _ISSUED.reset(token)


def _issued_content_id(value):
    """The identifier standing for this graph object now (issued_identity), else None."""
    issued = _ISSUED.get()
    return issued[1] if issued is not None and issued[0] is value else None


def graph_content_identity(value, ordinary):
    """E-22: a spatial graph identifier from its content form; graph_identity is the byte form."""
    known = _issued_content_id(value)
    return VALIDATION.content_identity(reference(value), ordinary) if known is None else known


def holder_record(holder):
    payload = holder._json
    if payload is not None and LIVE_COMPOSITE.is_compact(payload):
        return payload.root()
    with bytes_payload(holder) as raw:
        return json.loads(raw)


def holder_member(holder, name, default=None):
    """One top-level member of a holder's record, as holder_record() would give it, else ``default``.

    An issued body kept as bytes is read for that member alone; the rest stays the bytes it is. The
    copy of the member and its decode are reserved on the holder's ledger while they are made; the
    value returned is the caller's. A packed holder is refused: its members are views that live only
    inside record_access().
    """
    payload = holder._json
    if payload is not None and LIVE_COMPOSITE.is_compact(payload):
        raise ContractError('a packed holder is read through record_access, not holder_member')
    from atlas_tectonics._private.codecs.compact_restart_patch import member_span
    from atlas_tectonics._private.codecs.mesh_tables import _decode_charge_funded
    with bytes_payload(holder) as raw:
        try:
            start, end = member_span(raw, name)
        except KeyError:
            return default
        with workspace(holder._resource, 65536+end-start):
            part = raw[start:end]
            with workspace(holder._resource, _decode_charge_funded(part, holder._resource)):
                return json.loads(part)


def holder_members(holder, names, *, budget=None):
    """Selected top-level members of a bytes-held holder's record, leaving unselected members unread."""
    payload = holder._json
    if payload is not None and LIVE_COMPOSITE.is_compact(payload):
        raise ContractError('a packed holder is read through record_access, not holder_members')
    from atlas_tectonics._private.codecs.compact_restart_patch import read_object_members
    target_budget = holder._resource if budget is None else budget
    with bytes_payload(holder, budget=target_budget) as raw:
        return read_object_members(raw, names, budget=target_budget)


def holder_bytes(holder):
    payload = holder._json
    if payload is None:
        return holder._backing[1]
    return payload.identity().canonical_bytes if LIVE_COMPOSITE.is_compact(payload) else len(payload)


class _Object(VALIDATION._Object):
    def __getitem__(self, key):
        if key in self.cache:
            return self.cache[key]
        if key in _ROW_FIELDS:
            child = self.ref.field(key)
            if child.kind != 'array':
                child.close()
                raise ContractError('complete spatial row array required')
            self.stack.enter_context(child)
            value = VALIDATION._Rows(child)
            self.cache[key] = value
            return value
        return super().__getitem__(key)


def is_record(value):
    return type(value) is dict or type(value) in (_Object, _TransportObject)


def reference(value):
    if type(value) in (_Object, VALIDATION._Object, _TransportObject, _Columns):
        return value.ref
    if type(value) is VALIDATION._Rows:
        return value.ref
    return value


class _Columns:
    """Explicit bounded per-field working lists, never a metadata export.

    Each column owns its own stack inside the shared one, so a column can be
    released after its last use (release) while every other column, and every
    column on a failure path, keeps the shared scope's retention rule.
    """
    def __init__(self, ref, stack):
        self.ref, self.stack, self.cache, self.columns = ref, stack, {}, {}

    def __iter__(self):
        with self.ref.keys() as names:
            yield from names.value

    def __len__(self):
        return self.ref.size

    def __getitem__(self, name):
        if name not in self.cache:
            column = ExitStack()
            self.stack.callback(column.close)
            self.columns[name] = column
            child = self.ref.field(name)
            column.callback(child.close)
            owned = child.export()
            column.enter_context(owned)
            self.cache[name] = owned.value
        return self.cache[name]

    def release(self, name):
        """End one column's paid export; the caller holds no alias of it."""
        self.cache.pop(name, None)
        column = self.columns.pop(name, None)
        if column is not None:
            column.close()

    def values(self):
        for name in self:
            yield self[name]

    def items(self):
        for name in self:
            yield name, self[name]


class _TransportObject(_Object):
    def __getitem__(self, key):
        if key not in self.cache and (key.startswith('exact_') or key == 'binary_stock_projection_accounts'):
            child = self.ref.field(key)
            self.stack.enter_context(child)
            value = _Columns(child, self.stack)
            self.cache[key] = value
        return super().__getitem__(key)


class CellSink:
    """Finish's state cell rows, streamed into one exact builder.

    The native loop appends one row dict at a time and may still set a key on
    the row it has just appended (cells[-1][...] = ...), so the newest row
    stays pending until the next append or the final sort. Every earlier row
    exists only as packed nodes in the builder's shared tables; the complete
    Python row list never exists. The finished array has exactly the
    canonical bytes of the sorted list the native issue would have packed.
    A failure leaves the builder and the pending row with the failed frame,
    paid until that traceback is released, like any other pack.
    """
    def __init__(self, scope, check):
        self._builder = RecordBuilder(scope=scope, check=check, pure_json=True)
        self._nodes, self._pending, self._record = [], None, None

    def append(self, row):
        self._commit()
        self._pending = row

    def __getitem__(self, index):
        return self._pending

    def _commit(self):
        if self._pending is None:
            return
        row, self._pending = self._pending, None
        self._nodes.append((row['cell_id'], self._builder.append(row, record_schema=STATE_CELL_ROW_SCHEMA)))

    def sort_by_cell_id(self):
        self._commit()
        # The native key: rows ordered by cell_id with a stable sort.
        self._nodes.sort(key=lambda item: item[0])

    def finish(self):
        if self._record is None:
            self.sort_by_cell_id()
            nodes = [node for _, node in self._nodes]
            self._record = self._builder.finish(nodes, record_schema=STATE_CELLS_SCHEMA)
            self._nodes = []
        return self._record.root()


def cell_sink(owner, cancel=None):
    """A streamed sink when the owner issues compact state, else the native list."""
    scope = getattr(owner, '_record_scope', None)
    if not STREAM_CELLS or scope is None:
        return []
    return CellSink(scope, check=lambda: check_cancel(cancel))


def sort_cells(cells):
    if type(cells) is CellSink:
        cells.sort_by_cell_id()
    else:
        cells.sort(key=lambda row: row['cell_id'])


def state_cells(cells):
    """The value placed in the state record: compact array root or the list."""
    return cells.finish() if type(cells) is CellSink else cells


def release_columns(value, key, keep=()):
    """Release one exact_* object's columns after their last use.

    Called only on the success path, after the last read of those columns and
    once no caller alias of them is alive. Columns named in keep stay paid
    (the grouped heat account holds slices of the enthalpy columns until its
    context exits). Legacy dict records have nothing to release.
    """
    if type(value) is not _TransportObject:
        return
    columns = value.cache.get(key)
    if type(columns) is not _Columns:
        return
    for name in [name for name in columns.columns if name not in keep]:
        columns.release(name)


def is_transport_snapshot(value):
    from atlas_tectonics._private.integration.live_transport_result import CompactTransportSnapshot
    return type(value) is CompactTransportSnapshot


def transport_identity(value, budget, cancel=None):
    from atlas_tectonics._private.integration.live_transport_result import identity
    return identity(value, budget, cancel=cancel)


@contextmanager
def transport_access(result, *, scope=_UNSPECIFIED):
    if not is_transport_snapshot(result._snapshot):
        from atlas_tectonics._private.codecs.mesh_tables import _decode_charge
        with _workspace(result._budget, _decode_charge(result._snapshot._metadata), 'record-workspace'):
            record = result.record()
            yield record
            del record
        return
    record = result.record()
    stack = ExitStack()
    stack.callback(record.close)
    value = _TransportObject(record, stack)
    try:
        yield value
    except BaseException:
        raise
    else:
        value.cache.clear()
        stack.close()


@contextmanager
def access(value):
    if not isinstance(value, RecordRef):
        yield value
        return
    stack = ExitStack()
    borrowed = value.borrow()
    stack.callback(borrowed.close)
    converted = _Object(borrowed, stack)
    try:
        yield converted
    except BaseException:
        # Never close paid field/row backing still held by a failed caller.
        raise
    else:
        converted.cache.clear()
        stack.close()


# Report only (atlas_shared.execution.profiling.inclusive_timing): the two halves of a first whole read of a
# bytes-held record, one after the other, so their seconds add. A nested read of an open record reaches neither.
@inclusive_timing('held-record-read:decode-charge')
def _held_charge(holder):
    from atlas_tectonics._private.codecs.mesh_tables import _decode_charge_funded
    return _decode_charge_funded(holder._json, holder._resource)


@inclusive_timing('held-record-read:decode')
def _held_record(holder):
    return holder.record()


def open_record(holder):
    """The decode an enclosing ``record_access`` holds for this bytes-held holder, or None."""
    for original, payload, budget, record in reversed(_LEGACY_READS.get()):
        if original is holder:
            return record
    return None


def receipt_projection(kind, names, face_names, moving_names):
    if kind == 'component-fixed-voxel-face':
        return names, face_names
    if moving_names and kind == 'component-moving-radial-interface':
        return (*names, *moving_names), ()
    return (), ()


class ReceiptSpan:
    """Borrowed only during joined transport. A missing surface starts one sparse scan."""
    def __init__(self, payload, first, last, budget, held):
        self.view = memoryview(payload)[first:last]
        self.budget = budget
        self.held = held
        self.spans = None
        self.full = None

    @property
    def size(self):
        return len(self.view)

    def write_to(self, out):
        out.write(self.view)

    def _ensure_spans(self, record, certificate):
        from atlas_tectonics._private.codecs import compact_restart_patch as codec
        if self.spans is not None:
            return
        face_intervals = record.get('face_intervals', ())
        transfers = record.get('transfers', ())
        # Book the union upper bound before building wanted so neither reader starves the other.
        max_wanted = len(face_intervals) + len(transfers) + 1
        self.held.enter_context(_workspace(self.budget, 65536 + 384 * (1 + max_wanted), 'record-workspace'))
        wanted = {
            row['physical_certificate_id']
            for rows in (face_intervals, transfers)
            for row in rows
            if type(row.get('physical_certificate_id')) is str
        }
        wanted.add(certificate)
        self.spans = codec.optional_member_spans(self.view, wanted, budget=self.budget)

    def surface_fields(self, record, certificate, names):
        from atlas_tectonics._private.codecs import compact_restart_patch as codec
        self._ensure_spans(record, certificate)
        span = self.spans.get(certificate)
        if span is None or self.view[span[0]] != ord('{'):
            return None
        try:
            start, end = codec.member_span(self.view, 'face', start=span[0], budget=self.budget)
            if self.view[start] != ord('{'):
                return None
            # The physical keys derived from these values live through ordering.
            self.held.enter_context(_workspace(self.budget, 4096 + 16 * (end - start), 'record-workspace'))
            return codec.read_object_members(self.view, names, start=start, budget=self.budget)
        except KeyError:
            return None

    def receipt_fields(self, record, certificate, names, *, face_names=(), moving_names=()):
        from atlas_tectonics._private.codecs import compact_restart_patch as codec
        self._ensure_spans(record, certificate)
        span = self.spans.get(certificate)
        if span is None or self.view[span[0]] != ord('{'):
            return None
        rec_view = self.view[span[0]:span[1]]
        top = codec.optional_member_spans(
            rec_view, ('kind', 'normal_polynomial', 'face', *names, *moving_names), budget=self.budget,
        )
        if 'normal_polynomial' in top:
            return {'has_normal_polynomial': True}
        kind_span = top.get('kind')
        if kind_span is None:
            return None
        ks, ke = kind_span
        with workspace(self.budget, 4096 + 16 * (ke - ks)):
            kind = json.loads(bytes(rec_view[ks:ke]))
        names, face_names = receipt_projection(kind, names, face_names, moving_names)
        if not names and not face_names:
            return {'kind': kind}
        if any(name not in top for name in names) or (face_names and 'face' not in top):
            return None
        total_len = sum(top[name][1] - top[name][0] for name in names)
        result = {'kind': kind}
        with workspace(self.budget, 4096 + 16 * total_len):
            for name in names:
                s, e = top[name]
                result[name] = json.loads(bytes(rec_view[s:e]))
        if face_names:
            fs, fe = top['face']
            if rec_view[fs] != ord('{'):
                return None
            face_view = rec_view[fs:fe]
            with workspace(self.budget, 4096 + 16 * (fe - fs)):
                result['face'] = codec.read_object_members(face_view, face_names, budget=self.budget)
        return result

    def materialize(self):
        from atlas_tectonics._private.codecs.mesh_tables import _decode_charge_funded
        if self.full is None:
            self.held.enter_context(_workspace(self.budget, _decode_charge_funded(self.view, self.budget), 'record-workspace'))
            with workspace(self.budget, 65536 + len(self.view)):
                self.full = json.loads(bytes(self.view))
        return self.full


class PackedReceipts:
    """The receipt table of an enclosure still being measured: each row's canonical bytes, deflated in groups.

    Neighbouring rows repeat most of their text. Ids are ASCII, each set once. ``keep`` books what is held, for the enclosure's lifetime.
    """
    GROUP = 1 << 18

    def __init__(self, keep):
        self._keep, self._at, self._groups, self._open = keep, {}, [], bytearray()
        keep(3*self.GROUP)      # the open group and one group's deflate or inflate

    def __contains__(self, ident):
        return ident in self._at

    def __setitem__(self, ident, row):
        body = canonical_json(row)
        self._keep(512 + 3*max(0, len(body)-self.GROUP))
        if len(self._open)+len(body) > self.GROUP and self._open:
            packed = zlib.compress(self._open, 1)
            self._keep(64+len(packed))
            self._groups.append(packed)
            self._open = bytearray()
        self._at[ident] = len(self._groups), len(self._open), len(self._open)+len(body)
        self._open += body

    def _group(self, index):
        return self._open if index == len(self._groups) else zlib.decompress(self._groups[index])

    def get(self, ident):
        if ident not in self._at:
            return None
        index, first, last = self._at[ident]
        return json.loads(self._group(index)[first:last])

    @property
    def size(self):
        return max(2, 1 + sum(len(ident)+4+last-first for ident, (_, first, last) in self._at.items()))

    def write_to(self, out):
        """Write the table as canonical JSON at ``out``'s position: rows in id order, each group inflated once."""
        starts, at = {}, out.tell()+1
        out.write(b'{')
        for ident in sorted(self._at):
            starts[ident] = at
            _, first, last = self._at[ident]
            at += len(ident)+4+last-first
        current = None
        for ident, (index, first, last) in self._at.items():
            if index != current:
                current, group = index, self._group(index)
            out.seek(starts[ident])
            out.write(b'"%s":%s,' % (ident.encode(), group[first:last]))
        out.seek(at-bool(starts))
        out.write(b'}')         # over the last row's comma


def materialize_receipts_record(graph):
    """Full-codec fallback for a layout that cannot borrow the original graph spans."""
    receipts = graph.get('physical_measure_receipts') if type(graph) is dict else None
    if type(receipts) is ReceiptSpan:
        return dict(graph, physical_measure_receipts=receipts.materialize())
    return graph


@contextmanager
def encoded_record(record, budget):
    """Lend canonical_json(record), writing receipts held as canonical bytes (borrowed or packed) as they are."""
    name = 'physical_measure_receipts'
    receipts = record.get(name)
    if type(receipts) not in (ReceiptSpan, PackedReceipts):
        yield canonical_json(record)
        return
    # An issued record always has members that sort on both sides of its receipts.
    before = canonical_json({key: value for key, value in record.items() if key < name})
    after = canonical_json({key: value for key, value in record.items() if key > name})
    joint = b',"physical_measure_receipts":'
    size = len(before) + len(joint) + receipts.size + len(after) - 1
    with workspace(budget, 65536 + 2*(len(before) + len(after)) + receipts.size):
        out = io.BytesIO()
        out.seek(size-1)
        out.write(b'}')         # the whole length at once, so the buffer never grows by copying
        out.seek(0)
        out.write(memoryview(before)[:-1])
        out.write(joint)
        receipts.write_to(out)
        out.write(b',')
        out.write(memoryview(after)[1:])
        yield out.getvalue()


@contextmanager
def shared_read(holder):
    """Decode the graph once for both transport readers. Borrow its canonical receipt table."""
    from atlas_tectonics._private.codecs.compact_restart_patch import member_span
    from atlas_tectonics._private.codecs.mesh_tables import _decode_charge_funded
    payload, budget = holder._json, holder._resource
    if LIVE_COMPOSITE.is_compact(payload):
        yield
        return
    span = None
    if type(payload) is bytes and open_record(holder) is None and active_scope(budget) is None:
        try:
            span = member_span(payload, 'physical_measure_receipts', budget=budget)
        except KeyError:
            pass
    if span is None or payload[span[0]] != ord('{'):
        with record_access(holder):
            yield
        return
    first, last = span
    with ExitStack() as held:
        with workspace(budget, 65536 + len(payload) - (last - first) + 4):
            with memoryview(payload) as view:
                reduced = b''.join((view[:first], b'null', view[last:]))
            held.enter_context(_workspace(budget, _decode_charge_funded(reduced, budget), 'record-workspace'))
            record = json.loads(reduced)
            del reduced
        record['physical_measure_receipts'] = ReceiptSpan(payload, first, last, budget, held)
        token = _LEGACY_READS.set(_LEGACY_READS.get() + ((holder, payload, budget, record),))
        try:
            yield
        finally:
            _LEGACY_READS.reset(token)


@contextmanager
def record_access(holder, *, scope=_UNSPECIFIED):
    payload = holder._json
    if payload is None or not LIVE_COMPOSITE.is_compact(payload):
        current = _LEGACY_READS.get()
        record = open_record(holder)
        if record is not None:
            yield record
            return
        from atlas_tectonics._private.codecs.mesh_tables import _decode_charge_funded
        with ExitStack() as held:
            with bytes_payload(holder) as raw:
                charge = _held_charge(holder) if payload is not None else _decode_charge_funded(raw, holder._resource)
                held.enter_context(_workspace(holder._resource, charge, 'record-workspace'))
                record = _held_record(holder) if payload is not None else json.loads(raw)
                del raw
            token = _LEGACY_READS.set(current+((holder, payload, holder._resource, record),))
            try:
                yield record
            finally:
                _LEGACY_READS.reset(token)
            del record
        return
    record = holder.record()
    if isinstance(record, RecordRef):
        with construction(record.scope, budget=holder._resource):
            with access(record) as value:
                yield value
            record.close()
    else:
        yield record


@contextmanager
def cells_access(holder, *, scope=_UNSPECIFIED, times=None):
    """record_access for a reader of the graph's cells alone, or of its cells and its two interval times.

    A holder kept as bytes, with no decode already open, is read for 'cells' only: the copy and its decode
    are reserved on the holder's ledger for as long as the value is held, and the rest of the record stays
    the bytes it is. ``times`` are the record's (start_time_s, end_time_s), from a reader that had it open;
    they sort after the largest member, so they are not looked for here. Any other holder is record_access.
    """
    if not has_bytes(holder):
        with record_access(holder, scope=scope) as record:
            yield record
        return
    record = open_record(holder)
    if record is not None:
        yield record    # the whole decode an enclosing reader holds, as record_access would lend it
        return
    with cells_only(holder, times) as record:
        yield record


@contextmanager
def cells_only(holder, times=None):
    """The cells of a holder the caller knows is kept as bytes with no decode open: see cells_access."""
    from atlas_tectonics._private.codecs.compact_restart_patch import member_span
    from atlas_tectonics._private.codecs.mesh_tables import _decode_charge_funded
    with bytes_payload(holder) as payload:
        start, end = member_span(payload, 'cells')
        with workspace(holder._resource, 65536+end-start):    # the copy alone: it is gone before the value is lent
            part = payload[start:end]
            held = _workspace(holder._resource, _decode_charge_funded(part, holder._resource), 'record-workspace')
            held.__enter__()
            try:
                record = {'cells': json.loads(part)}
            except BaseException:
                held.__exit__(*sys.exc_info())
            del part
        del payload
    try:
        if times is not None:
            record['start_time_s'], record['end_time_s'] = times
        yield record
    except BaseException:
        held.__exit__(*sys.exc_info())
    else:
        del record
        held.__exit__(None, None, None)


@contextmanager
def workspace(budget, size):
    owner = Scratch(budget, size)
    try:
        yield owner
    except BaseException:
        raise
    else:
        del owner


def remaining(value, excluded):
    """Preserve untouched metadata as child refs; no whole graph inventory."""
    ref = reference(value)
    if not isinstance(ref, RecordRef):
        return {key: child for key, child in value.items() if key not in excluded}
    # This is only the top-level field list, never history or payload.
    with ref.keys() as keys:
        return {key: ref.field(key) for key in keys.value if key not in excluded}


def graph_identity(value, ordinary):
    ref = reference(value)
    return ref.identity().sha256 if isinstance(ref, RecordRef) else ordinary(value)


def graph_encoding(value, budget, ordinary):
    if isinstance(reference(value), RecordRef) or _issued_content_id(value) is not None:
        return (0, 0)
    return ordinary(value, budget)


def graph_encoded(value, ordinary):
    if isinstance(reference(value), RecordRef) or _issued_content_id(value) is not None:
        return None
    return ordinary(value)


class _MeshInput:
    """Actual indexed cell rows plus an explicit face-count operand."""
    def __init__(self, mesh):
        from atlas_tectonics._private.integration.heat import indexed_runtime as INDEXED
        self.mesh, self.rows = mesh, INDEXED.mesh_rows(mesh)
        self.required = None

    def __getitem__(self, key):
        if key == 'required_thermal_boundary_faces':
            view = self.mesh._compact
            if not view._required:
                raise KeyError(key)
            if self.required is None:
                from atlas_tectonics._private.codecs.mesh_tables import OwnedRow, _view_allocation
                owner = _view_allocation(view, 65536+256*len(view._arrays['required.face']))
                self.required = OwnedRow([view.face_id(int(index)) for index in view._arrays['required.face']], owner)
            return self.required.value
        # Native heat-plan validation uses only len(metric['faces']).
        return range(self.mesh._compact.face_count) if key == 'faces' else self.rows[key]

    def __contains__(self, key):
        return (self.mesh._compact._required if key == 'required_thermal_boundary_faces'
                else key in ('cells', 'faces') or key in self.rows.header.value)

    def get(self, key, default=None):
        return self[key] if key in self else default


def mesh_input(mesh):
    return _MeshInput(mesh) if mesh.is_compact else mesh.record()


def thermal_geometry(mesh, metric, budget, ordinary):
    return ordinary.from_compact(mesh._compact, budget=budget) if mesh.is_compact else ordinary(metric, budget=budget)


def mesh_value(mesh, metric):
    if not mesh.is_compact:
        return metric
    from atlas_tectonics._private.integration.heat import indexed_runtime as INDEXED
    return INDEXED.stored_mesh(mesh)


def check_cancel(cancel):
    from atlas_tectonics.regional.heat3d import _cancel
    _cancel(cancel)


