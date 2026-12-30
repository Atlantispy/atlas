"""Explicit bounded heat-ledger and completed-checkpoint access.

It never turns a compact
ledger into JSON. A row carries its export owner through arithmetic, including
failed frames; successful readers release the index and their bounded fields.
"""
from contextlib import ExitStack, contextmanager, nullcontext
from hashlib import sha256
import json
from types import SimpleNamespace

from atlas_shared.execution.budgets import _ResizableLease
from atlas_tectonics._private.codecs import record_tables as _T
from atlas_tectonics._private.codecs.record_views import RecordRef, _owned
from atlas_tectonics._private.integration.geometry import spatial_validation_patch as V
from atlas_tectonics._private.integration.heat import projection_numerics as PN

# Explicit scalar streaming route for exact rational rows (plan WP2: "an
# oversized row uses an explicit field/scalar streaming route"). Each pair
# member is one canonical hex spelling of at most the fixed 1 MiB binary
# magnitude: sign, '0x', two digits per byte and both JSON quotes.
# Retained per decoded pair beyond the scope's 4 KiB owner charge: the list,
# two ASCII str headers and the owner bookkeeping (measured about 6.2 KiB in
# all with tracemalloc); the characters are added from the widths.
RATIONAL_ROW_FIXED = 2560
# Transient per scalar: one pre-sized byte buffer of the spelling, plus either
# the bounded chunk pipeline of RecordView._hex (raw, reversed, hex text and
# ASCII bytes of one chunk; measured at most about 1.6 chunks at once) while
# it is filled, or the new text once it is full. That text is already booked
# as retained, so the transient is the buffer plus whichever part exceeds it.


def rational_transient(lengths):
    # Each pipeline stage holds at most one chunk and never more than the
    # spelling itself; 1 KiB covers the stage objects' headers.
    widest = max(lengths)
    return 2048+max(widest, 3*min(widest, _T.CHUNK)+1024)


_ARRAYS = frozenset(('cell_ids', 'face_ids', 'exact_corrected_enthalpy_j',
    'exact_paired_face_energy_j', 'exact_retained_solver_residual_j',
    'exact_stock_projection_residual_j', 'exact_cell_storage_residual_j',
    'layer_loaded_enthalpy_j', 'layer_split_delta_j', 'layer_rock_bounds_k', 'layer_wall_in_j'))


class _LedgerValue:
    """Keep an exact native pair alive and paid until its decoder releases it."""
    def __init__(self, owned):
        self.owner = owned

    @property
    def value(self):
        return self.owner.value


def _hex_text(view, node, length, check):
    """One canonical hex spelling, streamed into an exactly sized buffer.

    Equal to json.loads of the node's JSON bytes: a HEX node is always the
    quoted ASCII spelling of its stored exact integer (no escapes).
    """
    buffer = bytearray(length)
    at = 0
    for part in view._parts(node):
        check()
        end = at+len(part)
        buffer[at:end] = part
        at = end
    # The spelling is generated from the authenticated integer columns by
    # RecordView._hex, so it is canonical by construction; the ASCII decode
    # and prefix check keep json.loads' result without a second full scan.
    with memoryview(buffer) as raw:
        text = str(raw[1:-1], 'ascii')
    del buffer
    return text


def rational_row(ref, check):
    """Owned [numerator, denominator] spellings of an exact RATIONAL node.

    Returns None for every other row shape, which keeps the whole-row
    export route. Bounds come from the authenticated per-scalar widths, each checked
    against the 1 MiB magnitude ceiling before any allocation. The owner books
    the retained strings; the decode buffer and chunk work are a transient
    scratch released once both spellings exist.
    """
    if type(ref) is not RecordRef or ref._fields is not None:
        return None
    ref._live()
    view = ref._view
    with view._read_batch():
        if view._v('node.kind', ref.index) != _T.RATIONAL:
            return None
        children = tuple(view._child(ref.index, at) for at in (0, 1))
        lengths = tuple(view._v('node.length', child) for child in children)
    retained = RATIONAL_ROW_FIXED+sum(lengths)
    transient = rational_transient(lengths)
    def decode():
        scratch = _T.Scratch(ref.scope.run_budget, transient)
        with view._read_batch():
            values = [None, None]
            for at, child in enumerate(children):
                values[at] = _hex_text(view, child, lengths[at], check)
        del scratch
        return values
    return _owned(ref.scope, retained, decode, 'heat-ledger-rational-row')


def _bounded_row(row, check):
    owned = rational_row(row, check)
    if owned is not None:
        return owned
    return (row.scalar() if row.kind == 'scalar' else
            row.export())


class _LedgerArray:
    def __init__(self, ref, stack, resources, cancel):
        self.ref, self.stack, self.resources, self.cancel = ref, stack, resources, cancel

    def __len__(self):
        return self.ref.size

    def __getitem__(self, index):
        self.resources.check(self.cancel)
        if type(index) is not int or not 0 <= index < len(self):
            raise IndexError(index)
        with self.ref.at(index) as row:
            return _LedgerValue(_bounded_row(row, lambda: self.resources.check(self.cancel)))

    def __iter__(self):
        for at in range(len(self)):
            yield self[at]

    def __eq__(self, other):
        if isinstance(other, _LedgerArray):
            return self.ref.identity().sha256 == other.ref.identity().sha256
        if type(other) not in (list, tuple) or len(other) != len(self):
            return False
        return all(left.value == right for left, right in zip(self, other, strict=True))


class _LedgerObject:
    def __init__(self, ref, stack, resources, cancel):
        self.ref, self.stack, self.resources, self.cancel = ref, stack, resources, cancel
        self.cache = {}

    def __getitem__(self, key):
        self.resources.check(self.cancel)
        if key in self.cache:
            return self.cache[key]
        child = self.ref.field(key)
        self.stack.callback(child.close)
        if child.kind == 'object':
            value = _LedgerObject(child, self.stack, self.resources, self.cancel)
        elif key in _ARRAYS and child.kind == 'array':
            value = _LedgerArray(child, self.stack, self.resources, self.cancel)
        else:
            owned = _bounded_row(child, lambda: self.resources.check(self.cancel))
            self.stack.enter_context(owned)
            value = owned.value
        self.cache[key] = value
        return value

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    def __iter__(self):
        with self.ref.keys() as keys:
            yield from keys.value

    def __eq__(self, other):
        if isinstance(other, _LedgerObject):
            return self.ref.identity().sha256 == other.ref.identity().sha256
        if type(other) is not dict:
            return False
        with self.resources.codec_for_value(other, budget=self.ref.scope.run_budget, cancel=self.cancel):
            return self.ref.identity().sha256 == self.resources.stream_hash(other, self.cancel)


@contextmanager
def ledger_access(snapshot, budget, cancel, resources):
    """Yield a .value accessor; native snapshots retain the exact r4 branch."""
    from atlas_tectonics._private.codecs.heat_ledger_tables import CompactHeatSnapshot
    resources.check(cancel)
    if type(snapshot) is not CompactHeatSnapshot:
        with resources.decoded(snapshot._metadata, budget=budget, cancel=cancel) as view:
            yield view
        return
    stack = ExitStack()
    ref = snapshot.ledger
    stack.callback(ref.close)
    view = SimpleNamespace(value=_LedgerObject(ref, stack, resources, cancel))
    try:
        yield view
    except BaseException:
        # Tracebacks retain the accessor and its export owners until discarded.
        raise
    else:
        view.value.cache.clear()
        stack.close()


class _LedgerArithmetic(PN._ProjectionArithmetic):
    """Only unwrap the owned row; every numerical operation stays inherited."""
    def decode(self, value):
        if type(value) is _LedgerValue:
            return super().decode(value.value)
        return super().decode(value)


def ledger_codec(view, budget, cancel, resources):
    return (nullcontext() if isinstance(view.value, _LedgerObject)
            else resources.codec(view, budget=budget, cancel=cancel))


def call_identity(origin, arrays, resources, cancel):
    """Stream the original call wrapper in the native canonical key order."""
    from atlas_tectonics._private.codecs.record_tables import canonical
    descriptors = {name: dict(shape=list(value.shape),
        sha256=sha256(memoryview(value).cast('B')).hexdigest()) for name, value in arrays.items()}
    if not isinstance(origin, _LedgerObject):
        from atlas_tectonics.regional.execution import content_metadata
        return resources.stream_hash(dict(metadata=content_metadata(origin), arrays=descriptors), cancel)
    # The wrapper descriptors are tiny but nevertheless paid before encoding.
    with resources.codec_for_value(descriptors, budget=origin.ref.scope.run_budget, cancel=cancel):
        from atlas_tectonics._private.codecs.record_views import feed_result_metadata
        digest = sha256(b'{"arrays":'+canonical(descriptors)+b',"metadata":')
        feed_result_metadata((digest,), origin.ref, lambda: resources.check(cancel))
        digest.update(b'}')
        return digest.hexdigest()


@contextmanager
def state_view(snapshot, budget, cancel, resources):
    """Small indexed state header plus a borrowed compact cell row source."""
    from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import IndexedSpatialSnapshot
    resources.check(cancel)
    if type(snapshot) is not IndexedSpatialSnapshot:
        with resources.decoded(snapshot._metadata, budget=budget, cancel=cancel) as view:
            yield view
        return
    stack = ExitStack()
    try:
        # The paid plain copy respects resources r4's exact-bytes contract.
        stack.enter_context(budget.reserve(65536+len(snapshot._metadata),
                                          category='private-cold-indexed-metadata'))
        view = stack.enter_context(resources.decoded(bytes(snapshot._metadata), budget=budget, cancel=cancel))
        if snapshot._cells is not None:
            cells = snapshot._cells.borrow()
            stack.callback(cells.close)
            view.value['cells'] = V.rows(cells)
        yield view
    except BaseException:
        raise
    else:
        stack.close()


def snapshot_charge(record, arrays, ordinary):
    """Compact state data already owns its cells/mesh on the common scope."""
    from atlas_tectonics._private.integration.geometry import spatial_validation_patch as validation
    if type(record) is dict or not validation.is_state_record(record):
        return ordinary(record, arrays)
    # The native restored snapshot retains the same compact references; only
    # the existing numeric-array copy and small header need additional charge.
    from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import retained_metadata_nbytes
    return 65536+4*retained_metadata_nbytes(record)+4*sum(v.nbytes for v in arrays.values())+8192*len(arrays)


def native_plan(value, stack):
    ref = V._reference(value)
    if not isinstance(ref, RecordRef):
        return value
    return stack.enter_context(ref.export()).value


def owned_plan_bytes(plan, work, budget, cancel, resources):
    # Single-pass encode booked incrementally on the returned binding's
    # workspace. Plans <= 64 KiB return the single chunk without a copy.
    encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), allow_nan=False)
    lease = work.stack.enter_context(_ResizableLease(budget, category='private-cold-retained-plan'))
    booked = 65536
    lease.resize(booked)
    chunks, buf, size = [], bytearray(), 0

    def _grow(extra):
        nonlocal booked
        need = size + extra + 65536
        if need > booked:
            booked = need if not size else max(booked * 2, need)
            lease.resize(booked)

    def _append(data):
        nonlocal size
        _grow(len(data))
        chunks.append(data)
        size += len(data)

    with resources.codec_for_value(plan, budget=budget, cancel=cancel):
        for text in encoder.iterencode(plan):
            part = text.encode('ascii')
            if len(buf) + len(part) >= 65536:
                if buf:
                    _grow(len(buf))
                    chunks.append(bytes(buf))
                    size += len(buf)
                    buf.clear()
                if len(part) >= 65536:
                    _append(part)
                    continue
            buf.extend(part)
        if buf:
            _grow(len(buf))
            chunks.append(bytes(buf))
            size += len(buf)
            buf.clear()
        lease.resize(size + 65536)
        if len(chunks) == 1:
            return chunks[0]
        with budget.reserve(size + 4096, category='private-cold-plan-encode'):
            out = b''.join(chunks)
            chunks.clear()
            return out


class _CellLookup:
    """Paid ID-to-row index; endpoint row bodies remain in compact columns."""
    def __init__(self, rows):
        from atlas_tectonics._private.codecs.content_cache import ChargeSpec
        self.ref = rows.ref
        count = self.ref.size
        with self.ref.scope.reserve(ChargeSpec('heat-endpoint-cell-index', 4096+2048*count)) as reservation:
            index = {}
            for at in range(count):
                with self.ref.at(at) as row, row.field('cell_id') as field, field.scalar(max_owned_bytes=65536) as cell:
                    key = cell.value
                    # The new string is covered by the index's own reservation.
                    index[(' '+key)[1:]] = at
            self.owner = reservation.commit(index)

    def __getitem__(self, key):
        with self.ref.at(self.owner.value[key]) as row:
            owned = row.export()
            return V._OwnedRow(owned.value, owned)


def endpoint_cells(rows):
    return _CellLookup(rows) if isinstance(rows, V._Rows) else {row['cell_id']: row for row in rows}
