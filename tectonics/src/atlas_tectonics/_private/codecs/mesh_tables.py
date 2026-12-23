"""Private lossless ExteriorMesh tables; no scientific admission or native patch.

Metrics/connectivity are fixed numeric arrays. Exact rationals use a deduplicated
arbitrary-integer pool, never float conversion. Physical support records are
separate content-addressed canonical blobs. A reader reconstructs at most ONE
requested row/support; full legacy reconstruction is explicit diagnostic export.

The supplied support writer/reader owns persistence and its returned input bytes.
Publish the mesh arrays/header through the existing ArrayStore transaction only
after support blobs are durable. Unreferenced blobs after cancellation confer no
completion. Caller must retain OwnedRow while borrowing its .value, just as the
native owned-view APIs require. This module changes no native source or guards.
"""
from atlas_shared.errors import AtlasError
from dataclasses import dataclass
from contextlib import contextmanager, nullcontext
from fractions import Fraction
from hashlib import sha256
from itertools import chain
import json
import math
from types import MappingProxyType

import numpy as np
from atlas_tectonics.integration.resources import canonical_json as canonical
from atlas_tectonics.integration.resources import json_sha256


SCHEMA = 'atlas.compact-exterior-mesh.v1'
LEGACY = 'atlas.source-bound-exterior-thermal-mesh.v1'
METHOD = 'continuous-cartesian-quadratic-interpolant-exact-mortar-v1'
NULL = (1 << 64)-1
MAX_ITEMS = 1_000_000
MAX_BYTES = 1 << 30
MAX_SUPPORT_BYTES = 128 << 20
MAX_INTEGER_BYTES = 1 << 20
MAX_HEADER_BYTES = 2 << 20
MAX_TAG_BYTES = 1 << 16
TABLES = ('voxels', 'radial_layers', 'cones', 'differential_supports')
CELL_TAGS = frozenset(('kind', 'index', 'source_key', 'plate_id', 'material_support_kind',
                       'metric_point_kind', 'voxel_index', 'radial_band', 'chart'))
CELL_FIELDS = CELL_TAGS | {'cell_id', 'logical_cell_id', 'physical_cell_id', 'volume_m3',
    'centroid_m', 'faces', 'physical_volume_bounds_m3', 'geometry_volume_max_deviation_m3',
    'physical_support', 'volume_centroid_m'}
FACE_TAGS = frozenset(('kind', 'geometry_kind', 'relative_advection', 'boundary_role'))
FACE_FIELDS = FACE_TAGS | {'face_id', 'centroid_m', 'area_vector_m2', 'owners',
                         'vertices_m', 'cartesian_support', 'reservoir_cut'}
HEADER_FIELDS = frozenset(('schema', 'method', 'physical_geometry_family', 'funding_id',
    'source', 'support_id', 'trajectory_id', 'endpoint',
    'wall_measure_id', 'time_s', 'grid_id', 'support_ids', 'representative_quaternion',
    'pose_operator_error_bound', 'geometry_volume_max_deviation_m3',
    'max_geometry_volume_error_m3', 'radial_rule', 'endpoint_lower_rule', 'advection_rule',
    'scope', 'booked_cell_rule', 'current_geometry_id', 'partition_id', 'initial_bounds_id',
    'interval_id', 'ale_bounds_id', 'parent_partition_id', 'thermal_subdivisions',
    'thermal_witness_refinements', 'max_thermal_witness_refinements', 'thermal_aggregation',
    'max_thermal_span_m'))
SPECIAL = frozenset(('cells', 'faces', 'support_tables', 'grid_lines',
                     'thermal_shared_lines', 'required_thermal_boundary_faces'))
SUPPORT_KEYS = ('voxel_id', 'radial_layer_id', 'cone_id', 'differential_support_id', 'logical_cell_id')


digest = json_sha256


class MeshTablesRefused(ValueError, AtlasError):
    pass


def require(test, message):
    if not test:
        raise MeshTablesRefused(message)


def _sha(value):
    return value


def _width(value, depth=0, top=None):
    """Allocation-free encoded upper width; only bounded JSON-domain inputs.

    x-mesh-booking (A5): when `top` is a three-item list, top[0] >= top[1]
    are kept as the two largest scalar (string/number) widths seen, and
    top[2] (re-check defect 4) as the largest sum of two scalar widths that
    are consecutive elements of one list: json's iterencode yields those as
    consecutive chunks, while a container element, or a dict key and its
    separator, puts small chunks of its own between two scalars. The width
    returned is unchanged. pack_mesh books its transient token copies from it.
    """
    if value is None or type(value) is bool:
        return 5
    if type(value) is str:
        # ensure_ascii emits two UTF-16 escapes for non-BMP code points.
        # ASCII control characters also escape even when no quote/backslash
        # occurs; an isascii() fast path alone underestimates these strings.
        # x-mesh-cert: printable ASCII (0x20-0x7e, the only characters the
        # formula below counts as 1 or 2) gives the identical value at C speed.
        if value.isascii() and value.isprintable():
            result = 2+len(value)+value.count('"')+value.count('\\')
        else:
            result = 2+sum(12 if ord(c) > 0xffff else 6 if ord(c) < 32 or ord(c) > 126
                           else 2 if c in ('"', '\\') else 1 for c in value)
    elif type(value) is int:
        result = 3+abs(value).bit_length()
    elif type(value) is float:
        result = 32
    elif type(value) is list:
        require(len(value) <= MAX_ITEMS, 'list exceeds bound')
        if top is None:
            return 2+sum(1+_width(v, depth+1) for v in value)
        total, previous = 2, 0
        for v in value:
            current = _width(v, depth+1, top)
            total += 1+current
            if type(v) is list or type(v) is dict:
                previous = 0
            else:
                top[2] = max(top[2], previous+current)
                previous = current
        return total
    elif type(value) is dict:
        require(len(value) <= MAX_ITEMS and all(type(k) is str for k in value), 'JSON object required')
        return 2+sum(2+_width(k, depth+1, top)+_width(v, depth+1, top) for k, v in value.items())
    else:
        raise MeshTablesRefused('unsupported record value; no implicit conversion')
    if top is not None and result > top[1]:
        top[0], top[1] = (result, top[0]) if result > top[0] else (top[0], result)
    return result


def _decode_charge(raw):
    """Bound decoded JSON objects without first creating those objects.

    Count syntax only outside strings. Containers, entries, scalar slots and
    string headers have separate overhead: a forest of tiny empty objects does
    not fit a simple encoded-byte multiplier. Four bytes per source byte also
    covers decoded Unicode storage and integer magnitude. This is allocation
    admission, not a parser or a replacement for canonical JSON validation.
    """
    total, quoted, escaped = 65536+4*len(raw), False, False
    for value in raw:
        if quoted:
            if escaped:
                escaped = False
            elif value == 92:
                escaped = True
            elif value == 34:
                quoted = False
        elif value == 34:
            quoted = True
            total += 128
        elif value in (123, 91):
            total += 256
        elif value in (44, 58):
            total += 128
    return total


_CHARGE_BLOCK = 4096
# What _decode_charge_funded holds while it counts: its block arrays, with room for those that overlap
# (150 KB was the most measured, on a block of escapes).
_CHARGE_SCRATCH = 64*_CHARGE_BLOCK


def _decode_charge_funded(raw, budget):
    """_decode_charge(raw), counted a block at a time when ``budget`` can hold the arrays that takes.

    The arrays are reserved before they are made and released before this returns, so the caller's
    own reservation of the charge follows them. The reservation is optional: where it does not fit,
    nothing is revoked or counted as a refusal, and the count is _decode_charge's own, as it is for a
    short input or one with a backslash outside a string (not JSON).
    """
    if len(raw) < _CHARGE_BLOCK:
        return _decode_charge(raw)
    with budget.try_reserve(_CHARGE_SCRATCH, category='decode-charge-scratch') as admitted:
        return _decode_charge_blocks(raw) if admitted else _decode_charge(raw)


def _decode_charge_blocks(raw):
    # The same count a block at a time. A backslash outside a string (not JSON) is counted bytewise instead.
    # The blocks are small so the arrays held for one are a fixed few bytes a block byte, whatever the input's size.
    total, quoted, odd, view = 65536+4*len(raw), False, 0, memoryview(raw)
    for offset in range(0, len(view), _CHARGE_BLOCK):
        block = np.frombuffer(view[offset:offset+_CHARGE_BLOCK], dtype=np.uint8)
        slash, quote = block == 92, block == 34
        slashed = bool(slash.any())
        if odd or slashed:
            # A byte is escaped when the run of backslashes before it is odd, counted on from the last block.
            index = np.arange(1, len(block)+1, dtype=np.int32)
            last = np.maximum.accumulate(np.where(slash, np.int32(0), index))    # one past the last other byte so far
            before = np.empty(len(block), dtype=np.int32)
            before[0], before[1:] = 0, last[:-1]
            run = index-1-before+np.where(before == 0, np.int32(odd), np.int32(0))
            quote &= (run & 1) == 0
            odd = int(len(block)-last[-1]+(odd if last[-1] == 0 else 0)) & 1
        count = np.cumsum(quote, dtype=np.int32)
        inside = ((count-quote+quoted) & 1).astype(bool)                 # in a string before this byte
        outside = ~inside
        if slashed and (slash & outside).any():
            return _decode_charge(raw)
        total += (128*int(np.count_nonzero(quote & outside))
                  + 256*int(np.count_nonzero(((block == 123) | (block == 91)) & outside))
                  + 128*int(np.count_nonzero(((block == 44) | (block == 58)) & outside)))
        quoted = (quoted+int(count[-1])) & 1
    return total


class _Allocation:
    def __init__(self, budget, size):
        self.guard = None
        self.size = size
        guard = budget.reserve(size, category='compact-mesh-owned')
        guard.__enter__()
        self.guard = guard

    def __del__(self):
        guard = getattr(self, 'guard', None)
        if guard is not None:
            self.guard = None
            guard.__exit__(None, None, None)


def _view_allocation(view, size):
    if view._scope is None:
        return _Allocation(view._budget, size)
    from atlas_tectonics._private.codecs.content_cache import ChargeSpec
    return view._scope.reserve(ChargeSpec('mesh-row', size)).commit(None, dependencies=(view._owner,))


class _Bytes(bytes):
    def __new__(cls, data, owner):
        result = super().__new__(cls, data)
        object.__setattr__(result, 'owner', owner)
        return result

    def __setattr__(self, name, value):
        raise AttributeError('immutable owned bytes')


def _raw_view(array):
    # Flatten first: memoryview.cast rejects some zero-length multi-D arrays.
    return memoryview(array.reshape(-1)).cast('B')


@dataclass(frozen=True)
class OwnedRow:
    """Small decoded result; retain this object while borrowing its value."""
    value: object
    _owner: object


@dataclass(frozen=True, slots=True)
class SharedSupportRecord:
    """One reference, not a retained decoded support or compatibility JSON."""
    view: object
    identity: str

    def open(self):
        from atlas_tectonics._private.integration.geometry.support_source import SupportSource
        ref = (self.view.ref_for(self.identity) if type(self.view) is SupportSource else
               self.view.support_by_id(self.identity))
        # Close only after a successful export. A failed export's frames still
        # hold child borrows of ``ref``, so closing it then would refuse and
        # replace the original error (a guard stop or cancellation) with "owner
        # has live child borrows". On failure ``ref`` stays paid until those
        # frames are released; its owner then retires (content_cache.Owned).
        exported = ref.export(max_logical_bytes=MAX_SUPPORT_BYTES, max_owned_bytes=256 << 20)
        ref.close()
        return exported


def _budget(budget):
    pass


def _freeze(arrays, metadata, budget, *, owner=None, return_metadata=False):
    """Freeze the arrays, optionally returning the metadata sized for a new owner."""
    size = sum(a.nbytes for a in arrays.values())
    require(size <= MAX_BYTES, 'compact arrays exceed byte bound')
    metadata_bytes = None
    if owner is None:
        metadata_bytes = canonical(metadata)
        metadata_size = len(metadata_bytes)
        if not return_metadata:
            metadata_bytes = None
        owner = _Allocation(budget, size+8*metadata_size+512*len(arrays)+65536)
    result = {}
    for name, array in arrays.items():
        raw = _Bytes(_raw_view(array), owner)
        result[name] = np.frombuffer(raw, dtype=array.dtype).reshape(array.shape)
    if metadata_bytes is not None:
        return result, metadata_bytes
    return result


class _Pools:
    def __init__(self):
        self.integers, self.integer_values = {}, []
        self.rationals, self.rational_values = {}, []
        self.ids, self.id_values = {}, []
        self.tags, self.tag_values = {}, []

    @staticmethod
    def _index(mapping, values, value):
        if value not in mapping:
            require(len(values) < MAX_ITEMS, 'shared pool exceeds bound')
            mapping[value] = len(values)
            values.append(value)
        return mapping[value]

    def ident(self, value):
        return self._index(self.ids, self.id_values, value)

    def integer(self, value):
        require((abs(value).bit_length()+7)//8 <= MAX_INTEGER_BYTES, 'arbitrary integer exceeds byte bound')
        return self._index(self.integers, self.integer_values, value)

    def rational(self, pair):
        try:
            n, d = (int(v, 16) for v in pair)
        except ValueError as error:
            raise MeshTablesRefused('invalid rational integer') from error
        value = self.integer(n), self.integer(d)
        return self._index(self.rationals, self.rational_values, value)

    def vector(self, value, count=3):
        return [self.rational(v) for v in value]

    def tag(self, value):
        require(_width(value) <= MAX_TAG_BYTES, 'row annotation exceeds bound')
        raw = canonical(value)
        return self._index(self.tags, self.tag_values, raw)

    def finish(self, arrays):
        offsets, magnitude, signs = [0], bytearray(), []
        for value in self.integer_values:
            signs.append(0 if value == 0 else 1 if value > 0 else -1)
            magnitude.extend(abs(value).to_bytes((abs(value).bit_length()+7)//8, 'little'))
            offsets.append(len(magnitude))
        tag_offsets, tag_bytes = [0], bytearray()
        for raw in self.tag_values:
            tag_bytes.extend(raw)
            tag_offsets.append(len(tag_bytes))
        arrays.update({'int.sign': np.array(signs, dtype='i1'),
            'int.offset': np.array(offsets, dtype='<u8'), 'int.bytes': np.frombuffer(magnitude, dtype='u1'),
            'q.pair': np.array(self.rational_values, dtype='<u8').reshape(-1, 2),
            'id.bytes': np.frombuffer(b''.join(bytes.fromhex(v) for v in self.id_values), dtype='u1').reshape(-1, 32),
            'tag.offset': np.array(tag_offsets, dtype='<u8'), 'tag.bytes': np.frombuffer(tag_bytes, dtype='u1')})


def _array(rows, width=None, dtype='<u8'):
    result = np.array(rows, dtype=dtype)
    return result if width is None else result.reshape(-1, width)


def _support_value(table, value):
    if table != 'differential_supports' or type(value) is dict:
        return value
    return value.record()


@contextmanager
def _support_record(table, value):
    # Fresh compact construction may name an ephemeral partition support.
    # Keep its paid export alive for exactly this one operation.
    if table == 'differential_supports' and type(value) is SharedSupportRecord:
        held = value.open()
        try:
            yield held.value
        except BaseException:
            # An escaped failing consumer frame may still hold the value.
            raise
        else:
            del held
    else:
        yield _support_value(table, value)


def _support_width(table, value):
    with _support_record(table, value) as decoded:
        return _width(decoded)


def _shared_view(value):
    from atlas_tectonics._private.integration.geometry.support_source import SupportSource
    view = value.view
    return view, type(view) is SupportSource


def _shared_identity(value):
    """The sealed partition's authenticated identity of one shared support."""
    view, source = _shared_view(value)
    found = view.identity(value.identity) if source else view.support_identity(value.identity)
    return found


_SUPPORT_CHUNK = 65536


def _compiled_support_eligible(record, size):
    """True when a compact record support can take the compiled memory emitter."""
    from atlas_tectonics._private.codecs import record_tables as T, record_views as RV
    return (
        type(record) is RV.CompactRecord
        and isinstance(record._columns, RV._Memory)
        and RV._compiled_memory_emitter is not None
        and min(size, T.CHUNK) >= 256
    )


def _compiled_support_bytes(record, node, size, *, check=None, budget=None):
    """Render one in-memory compact support via the compiled emitter, or return None.

    Call only after _compiled_support_eligible. Return None if optional workspace
    admission is refused, or emitted length mismatches ``size`` (including
    ``_Overflow``), so the caller keeps its existing fallback. ``check`` runs on
    each ``_emit_chunk`` / long bigint slice (bounded by ``4096``-node yields)
    and once after completion.
    """
    from atlas_shared.execution import budgets as R
    from atlas_tectonics._private.codecs import record_tables as T, record_views as RV
    limit = min(size, T.CHUNK)
    run_budget = record.scope.run_budget
    budgets = (run_budget,) if budget is None or budget is run_budget else (run_budget, budget)
    out_need = 2 * size + 4096
    charged = None
    if run_budget.available_bytes >= out_need + limit + 16384:
        charged = R._admit_budgets(out_need, *budgets, category='record-workspace', _optional=True)
    if charged is None:
        return None
    try:
        out_raw = bytearray(size)
    except BaseException:
        R._release(charged, out_need)
        raise
    offset = 0

    def write(chunk):
        nonlocal offset
        end = offset + len(chunk)
        if end > size:
            raise RV._Overflow
        out_raw[offset:end] = chunk
        offset = end

    try:
        if RV._compiled_memory_emitter(
            record,
            node,
            bytearray(),
            limit,
            write,
            RV._noop if check is None else check,
        ) and offset == size:
            if check is not None:
                check()
            return bytes(out_raw)
    except RV._Overflow:
        pass
    finally:
        out_raw.clear()
        R._release(charged, out_need)
    return None


def _shared_bytes(value, renderers=None, *, budget=None):
    """One shared support's exact bytes and the SHA-256 that keys its blob.

    A sealed PartitionV2 (directly or through a SupportSource) over a
    CompactRecord already authenticated every support body into its index
    (_validate_domain), and its columns are frozen in memory or chunk-verified
    on read; so its bytes are rendered once from the columns and keyed by that
    indexed SHA-256, after an exact length check. Any other view, or a render
    that overflows the indexed length, streams the support and keys it by the
    SHA-256 of the streamed bytes: support_writer stores the blob under that
    key, which an equal length alone cannot establish. ``renderers`` (from
    pack_mesh) keeps one renderer per in-memory record across supports.
    """
    from atlas_tectonics._private.codecs import record_views as RV
    from atlas_tectonics._private.integration.geometry.partition_adapter import PartitionV2
    from atlas_tectonics._private.integration.geometry.support_source import _sha
    CompactRecord, _Memory, _Overflow = RV.CompactRecord, RV._Memory, RV._Overflow
    view, source = _shared_view(value)
    partition = view._partition if source else view
    record = partition._record if type(partition) is PartitionV2 else None
    compact = type(record) is CompactRecord
    if compact:
        if source:
            view._live()
            _sha(value.identity, 'support ID')
        node, found = partition.support_entry(value.identity)
    else:
        node, found = None, _shared_identity(value)
    size = found.canonical_bytes
    require(size <= MAX_SUPPORT_BYTES, 'support blob exceeds bound')
    # A SupportSource's own check and cancel run per streamed block; a support of
    # more than one block keeps that cadence on the stream.
    if compact and not (source and size > _SUPPORT_CHUNK):
        if _compiled_support_eligible(record, size):
            raw = _compiled_support_bytes(
                record, node, size,
                check=view.check_unchanged if source else None,
                budget=budget,
            )
            if raw is not None:
                return found.sha256, raw
        memory = isinstance(record._columns, _Memory)
        cache = {} if renderers is None else renderers
        out = bytearray()
        try:
            with record._read_batch():
                record._check()
                # Frozen in-memory columns: one renderer serves every support;
                # paged columns get a fresh one that dies with this read batch.
                emit = cache.get(record) if memory else None
                if emit is None:
                    emit = record._renderer(record._access())
                    if memory:
                        cache[record] = emit
                emit(node, 0, out, size)
            if source:
                view.check_unchanged()
            if len(out) == size:
                return found.sha256, bytes(out)
        except _Overflow:
            pass
        finally:
            out.clear()
    ref = view.ref_for(value.identity) if source else view.support_by_id(value.identity)
    try:
        raw, digest, offset = bytearray(size), sha256(), 0
        with ref.iter_json(max_chunk_bytes=_SUPPORT_CHUNK) as stream:
            for part in stream:
                with part:
                    stop = offset+len(part.value)
                    require(stop <= size, 'fresh support differs from compact partition')
                    raw[offset:stop] = part.value
                    digest.update(part.value)
                    offset = stop
        require(offset == size, 'fresh support differs from compact partition')
        content = digest.hexdigest()
        result = bytes(raw)
        del raw
    except BaseException:
        # A failed stream frame may still borrow the reference; an explicit
        # close would replace the original refusal. The traceback owns it.
        del ref
        raise
    ref.close()
    return content, result


def _largest_support(table, value):
    if table == 'differential_supports' and type(value) is SharedSupportRecord:
        # Exact canonical length from the authenticated identity: no decode.
        return _shared_identity(value).canonical_bytes
    return _support_width(table, value)


def _input_stream(record, *, check, support):
    """iter_input_json's exact bytes; support(table, ident, value) gives each support's bytes."""
    encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), allow_nan=False)
    buf = bytearray()

    def out(piece):
        if len(piece) >= _SUPPORT_CHUNK:
            if buf:
                yield bytes(buf)
                buf.clear()
            yield piece
        else:
            if len(buf) + len(piece) > _SUPPORT_CHUNK and buf:
                yield bytes(buf)
                buf.clear()
            buf.extend(piece)
            if len(buf) >= _SUPPORT_CHUNK:
                yield bytes(buf)
                buf.clear()

    try:
        buf.extend(b'{')
        for at, (name, value) in enumerate(sorted(record.items())):
            check()
            if at:
                buf.extend(b',')
            buf.extend(canonical(name))
            buf.extend(b':')
            if name != 'support_tables':
                for text in encoder.iterencode(value):
                    yield from out(text.encode('ascii'))
                continue
            buf.extend(b'{')
            for ti, (table, entries) in enumerate(sorted(value.items())):
                if ti:
                    buf.extend(b',')
                buf.extend(canonical(table))
                buf.extend(b':{')
                for si, (ident, item) in enumerate(sorted(entries.items())):
                    check()
                    if si:
                        buf.extend(b',')
                    buf.extend(canonical(ident))
                    buf.extend(b':')
                    yield from out(support(table, ident, item))
                buf.extend(b'}')
            buf.extend(b'}')
        buf.extend(b'}')
        if buf:
            yield bytes(buf)
            buf.clear()
    finally:
        buf.clear()


def iter_input_json(record, *, check=lambda: None):
    """Canonical fresh-producer bytes, with only one native support decoded."""
    encoder = json.JSONEncoder(sort_keys=True, separators=(',', ':'), allow_nan=False)
    yield b'{'
    for at, (name, value) in enumerate(sorted(record.items())):
        check()
        if at:
            yield b','
        yield canonical(name)+b':'
        if name != 'support_tables':
            for text in encoder.iterencode(value):
                yield text.encode('ascii')
            continue
        yield b'{'
        for ti, (table, entries) in enumerate(sorted(value.items())):
            if ti:
                yield b','
            yield canonical(table)+b':{'
            for si, (ident, support) in enumerate(sorted(entries.items())):
                check()
                if si:
                    yield b','
                yield canonical(ident)+b':'
                with _support_record(table, support) as decoded:
                    for text in encoder.iterencode(decoded):
                        yield text.encode('ascii')
                del decoded
            yield b'}'
        yield b'}'
    yield b'}'


def _dict_bytes(count):
    """Upper traced bytes of a dict holding `count` entries (CPython 3.12).

    Key tables are powers of two from 8 with 2/3 usable entries of 24 bytes
    and 1-8 byte indices; a full table is rebuilt at the smallest power of
    two >= 3*used, the old table living until the new one is filled.
    """
    def table(size):
        index = 1 if size <= 0x80 else 2 if size <= 0x8000 else 4 if size <= 0x80000000 else 8
        return 40+size*index+(2*size//3)*24
    size, previous = 8, 0
    while 2*size//3 < count:
        previous = size
        size = 1 << max(3, (3*(2*size//3)-1).bit_length())
    return 64+table(size)+(table(previous) if previous else 0)


def _list_bytes(count):
    return 64+8*(count+(count >> 3)+6)


def _scratch_bytes(record, cells, faces, supports, width, support_count, largest_support, longest=(0, 0, 0)):
    """Peak builder bytes of pack_mesh, assuming no value is shared (W3, M12).

    Structure counts come from one allocation-free pass over the admitted
    rows (malformed rows count as empty; the main loop refuses them). Each
    term is an upper bound of the traced CPython/numpy objects pack_mesh
    builds for that structure (64-bit, CPython 3.12), see
    test_w3_mesh_booking for the measured comparison:
    - rational pool: 2-tuple 56 + index int 32 + list slot 9 + q.pair 16 per
      reference, plus its dict; integer pool per integer: int header 32 +
      index int 32 + slot 9 + finish offset/sign rows 59, plus its dict;
      integer digits: int objects 4 B per 30 bits and the magnitude buffer
      (with growth) are at most 1.1 B per encoded hex digit, <= 1.1*width;
    - IDs: index int 32 + slot 9 + finish fromhex/join 113 per reference (the
      64-character strings are the caller's, except support content hashes,
      113 B each); tags: index int 32 + slot 9 + bytes 33 + finish 45 plus
      2.25 B per encoded tag byte;
    - cell rows 394 + cell columns 169 + lookup 53 per cell, 27 per face
      reference; face rows 341 + columns 190 per face, 113 per vertex, 17
      per owner, 145 per Cartesian support; cell/face ID maps;
    - one support decode and its canonical blob (4x its width), 230 B per
      support inventory entry, and 64 KiB of fixed allocator and stream slack;
    - x-mesh-booking (A5): transient copies of the widest scalar tokens,
      2*max(L1, P)+256 for the largest scalar width L1 and the largest sum P
      of two scalar widths adjacent in one list (longest[0], longest[2]).
      The input stream holds at most two tokens' copies at once: the
      previous chunk's str and bytes (its generator and loop variables)
      while json builds the next chunk's escaped str and its separator
      concatenation, each about one token width plus a 41/33 B header.
      Two such tokens are consecutive chunks only as neighbouring scalars of
      one list (re-check defect 4: 2*(L1+L2) over-booked about 2x when the
      two widest tokens were not neighbours).
      The canonical-spelling check (hex(n), hex(d) next to fresh ints) and
      the finish of the widest integer (abs copy + to_bytes) are smaller and
      run in other phases. The steady int digits/magnitude stay in 1.1*width.
    """
    def rows(value):
        return value if type(value) is list else ()
    rationals = sum(len(rows(axis)) for field in ('grid_lines', 'thermal_shared_lines')
                    for axis in rows(record.get(field)))
    ids = 2*support_count
    tags = tag_width = face_refs = vertices = owners = carts = 0
    for row in cells:
        if type(row) is not dict:
            continue
        rationals += 4+2*('physical_volume_bounds_m3' in row)+('geometry_volume_max_deviation_m3' in row)+(
            3*('volume_centroid_m' in row))
        ids += 1+('logical_cell_id' in row)+('physical_cell_id' in row)+(
            len(row['physical_support']) if type(row.get('physical_support')) is dict else 0)
        face_refs += len(rows(row.get('faces')))
        tags += 1
        tag_width += _width({k: v for k, v in row.items() if k in CELL_TAGS})
    for row in faces:
        if type(row) is not dict:
            continue
        count = len(rows(row.get('vertices_m')))
        cart = len(rows(row.get('cartesian_support')))
        rationals += 6+3*count+cart
        ids += 1+2*cart+('reservoir_cut' in row)
        vertices += count; carts += cart; owners += len(rows(row.get('owners')))
        tags += 1
        tag_width += _width({k: v for k, v in row.items() if k in FACE_TAGS})
    integers = 2*rationals
    count_cells, count_faces = len(cells), len(faces)
    return (113*rationals+_dict_bytes(rationals)+_list_bytes(rationals)+
            132*integers+_dict_bytes(integers)+_list_bytes(integers)+(11*width+9)//10+
            154*ids+_dict_bytes(ids)+_list_bytes(ids)+113*support_count+
            119*tags+_dict_bytes(tags)+_list_bytes(tags)+(9*tag_width+3)//4+
            (394+169+53+32)*count_cells+_dict_bytes(count_cells)+27*face_refs+
            (341+190+53+32)*count_faces+_dict_bytes(count_faces)+113*vertices+17*owners+145*carts+
            4*largest_support+230*support_count+65536+2*max(longest[0], longest[2])+256)


def pack_mesh(record, *, support_writer, budget, check=lambda: None, _defer_freeze=False):
    """Return (small metadata, immutable numeric arrays); no whole output JSON.

    Input is an already-owned legacy record. support_writer(content_sha, bytes)
    must persist/own one canonical blob without collecting all support dicts.
    A future native builder can emit these same tables without a legacy import.
    """
    _budget(budget)
    cells, faces, supports = record['cells'], record['faces'], record['support_tables']
    require(type(cells) is list and type(faces) is list and 0 < len(cells) <= MAX_ITEMS and
            0 < len(faces) <= MAX_ITEMS, 'bounded nonempty cells/faces required')
    header = {k: v for k, v in record.items() if k not in SPECIAL}
    require(_width(header) <= MAX_HEADER_BYTES, 'small mesh header exceeds bound')
    longest = [0, 0, 0]
    width = _width(header, 0, longest)+_width(cells, 0, longest)+_width(faces, 0, longest)+sum(
        _width(record[field], 0, longest) for field in ('grid_lines', 'thermal_shared_lines',
            'required_thermal_boundary_faces') if field in record)
    support_count = sum(len(table) for table in supports.values())
    require(support_count <= MAX_ITEMS, 'support inventory exceeds bound')
    largest_support = max((_largest_support(name, v) for name, table in supports.items()
                           for v in table.values()), default=0)
    require(width <= MAX_BYTES and largest_support <= MAX_SUPPORT_BYTES, 'mesh import exceeds bounded size')
    # Support values stay caller-owned and only one is encoded at a time. The
    # sorted inventory, shared IDs, content hashes and numeric column builders
    # nevertheless grow with every support entry, not its largest blob.
    # W3 (M12): derived from per-structure costs, not 12x the encoded width.
    scratch = _Allocation(budget, _scratch_bytes(record, cells, faces, supports, width,
                                                 support_count, largest_support, longest))
    pool, arrays = _Pools(), {}
    cell_ids = {r['cell_id']: i for i, r in enumerate(cells)}
    face_ids = {r['face_id']: i for i, r in enumerate(faces)}
    ids, qs, tags, refs, masks, offsets, incidence, signs = [], [], [], [], [], [0], [], []
    for row in cells:
        check()
        mask = 0
        row_ids = [pool.ident(row['cell_id']), NULL, NULL]
        for bit, name in enumerate(('logical_cell_id', 'physical_cell_id')):
            if name in row:
                mask |= 1 << bit
                row_ids[bit+1] = pool.ident(row[name])
        values = [pool.rational(row['volume_m3']), *pool.vector(row['centroid_m']), *([NULL]*6)]
        for bit, name, start, count in ((2, 'physical_volume_bounds_m3', 4, 2),
                (3, 'geometry_volume_max_deviation_m3', 6, 1), (4, 'volume_centroid_m', 7, 3)):
            if name in row:
                mask |= 1 << bit
                values[start:start+count] = ([pool.rational(row[name])] if count == 1 else pool.vector(row[name], count))
        support = [NULL]*5
        if 'physical_support' in row:
            mask |= 32
            item = row['physical_support']
            for at, name in enumerate(SUPPORT_KEYS):
                if name in item:
                    support[at] = pool.ident(item[name])
        for item in row['faces']:
            incidence.append(face_ids[item[0]]); signs.append(item[1])
        offsets.append(len(incidence))
        ids.append(row_ids); qs.append(values); refs.append(support); masks.append(mask)
        tags.append(pool.tag({k: v for k, v in row.items() if k in CELL_TAGS}))
    arrays.update({'c.id': _array(ids, 3), 'c.q': _array(qs, 10), 'c.tag': _array(tags),
        'c.support': _array(refs, 5), 'c.mask': _array(masks, dtype='u1'),
        'c.face_offset': _array(offsets), 'c.face': _array(incidence), 'c.sign': _array(signs, dtype='i1'),
        'c.lookup': _array(sorted(range(len(cells)), key=lambda i: cells[i]['cell_id']))})
    del ids, qs, tags, refs, masks, offsets, incidence, signs
    ids, qs, tags, masks, vertices, voff, owners, ooff, cart, coff, cuts = [], [], [], [], [], [0], [], [0], [], [0], []
    for row in faces:
        check()
        ids.append(pool.ident(row['face_id'])); qs.append(pool.vector(row['centroid_m'])+pool.vector(row['area_vector_m2']))
        tags.append(pool.tag({k: v for k, v in row.items() if k in FACE_TAGS}))
        owners.extend(cell_ids[v] for v in row['owners']); ooff.append(len(owners))
        vertices.extend(pool.vector(v) for v in row['vertices_m']); voff.append(len(vertices))
        mask = 0
        if 'cartesian_support' in row:
            mask |= 1
            for item in row['cartesian_support']:
                cart.append([pool.ident(item['cell_id']), pool.ident(item['physical_voxel_id']), item['axis'], item['end'],
                             pool.rational(item['local_coordinate_m'])])
        coff.append(len(cart))
        cut = [NULL]*3
        if 'reservoir_cut' in row:
            mask |= 2
            item = row['reservoir_cut']
            cut = [pool.ident(item['cell_id']), item['axis'], item['end']]
        cuts.append(cut); masks.append(mask)
    arrays.update({'f.id': _array(ids), 'f.q': _array(qs, 6), 'f.tag': _array(tags), 'f.mask': _array(masks, dtype='u1'),
        'f.vertex_offset': _array(voff), 'f.vertex': _array(vertices, 3), 'f.owner_offset': _array(ooff),
        'f.owner': _array(owners), 'f.cart_offset': _array(coff), 'f.cart': _array(cart, 5), 'f.cut': _array(cuts, 3),
        'f.lookup': _array(sorted(range(len(faces)), key=lambda i: faces[i]['face_id']))})
    del ids, qs, tags, masks, vertices, voff, owners, ooff, cart, coff, cuts, cell_ids
    grid_fields = [k for k in ('grid_lines', 'thermal_shared_lines') if k in record]
    for field in grid_fields:
        axes = record[field]
        off, values = [0], []
        for axis in axes:
            values.extend(pool.rational(q) for q in axis); off.append(len(values))
        arrays[field+'.offset'], arrays[field+'.q'] = _array(off), _array(values)
        del off, values
    if 'required_thermal_boundary_faces' in record:
        arrays['required.face'] = _array([face_ids[v] for v in record['required_thermal_boundary_faces']])
    del face_ids
    tables, support_ids, blob_ids, sizes = [], [], [], []
    table_names = sorted(supports)
    # x-mesh-cert (F5): the geometry stream and the support blobs share ONE
    # pass in the same sorted (table, ID) order as before; pool IDs are
    # assigned in that same order, so every column and blob is unchanged.
    # Each support's exact bytes feed its writer and the geometry hash once.
    renderers = {}
    def support(table, ident, value, pool=pool, tables=tables, support_ids=support_ids,
                blob_ids=blob_ids, sizes=sizes, renderers=renderers):
        check()
        if table == 'differential_supports' and type(value) is SharedSupportRecord:
            content, raw = _shared_bytes(value, renderers, budget=budget)
        else:
            with _support_record(table, value) as decoded:
                raw = canonical(decoded)
            del decoded
            require(len(raw) <= MAX_SUPPORT_BYTES, 'support blob exceeds bound')
            content = sha256(raw).hexdigest()
        support_writer(content, raw)
        tables.append(TABLES.index(table)); support_ids.append(pool.ident(ident))
        blob_ids.append(pool.ident(content)); sizes.append(len(raw))
        return raw
    original_hash, input_size, scan = sha256(), 0, None
    if _defer_freeze:
        from atlas_tectonics._private.integration import width_gate as WG
        if WG.collecting():
            scan = WG.OptionalScan()
    for raw in _input_stream(record, check=check, support=support):
        check()
        original_hash.update(raw)
        if _defer_freeze:
            input_size += len(raw)
            if scan is not None:
                scan.feed(raw)
    del raw, support, renderers
    arrays.update({'s.table': _array(tables, dtype='u1'), 's.id': _array(support_ids),
                   's.blob': _array(blob_ids), 's.size': _array(sizes)})
    pool.finish(arrays)
    del pool, tables, support_ids, blob_ids, sizes
    metadata = dict(schema=SCHEMA, geometry_id=original_hash.hexdigest(), header=header,
        grid_fields=grid_fields, support_tables=table_names,
        required_faces_present='required_thermal_boundary_faces' in record,
        cell_count=len(cells), face_count=len(faces),
        arrays={k: dict(dtype=v.dtype.str, shape=list(v.shape), sha256=sha256(_raw_view(v)).hexdigest())
                for k, v in arrays.items()})
    if _defer_freeze:
        # Private producer transfer: the returned owner must accompany these
        # mutable builders until CompactMesh has validated and frozen them.
        return metadata, arrays, scratch, (input_size, None if scan is None else scan.result())
    frozen = _freeze(arrays, metadata, budget)
    _ = scratch
    return metadata, frozen


class _Count:
    """len() only: the cell or face count of a sealed view, for the heat-plan checks on restore."""
    __slots__ = ('_n',)

    def __init__(self, n):
        self._n = n

    def __len__(self):
        return self._n


class CompactMesh:
    """Authenticated storage view, NOT an issued scientific ExteriorMesh."""
    __slots__ = ('_metadata', '_budget', '_reader', '_check', '_arrays', 'geometry_id',
                 '_header', 'cell_count', 'face_count', '_grids', '_tables', '_required', '_sealed',
                 '_scope', '_owner', '_segment', '_logical_identity', '_width_scan',
                 '_canonical_pairs')

    def __getitem__(self, key):
        # restore passes the bare sealed view to len(mesh['cells']) and len(mesh['faces']); counts only
        if key == 'cells':
            return _Count(self.cell_count)
        if key == 'faces':
            return _Count(self.face_count)
        raise KeyError(key)

    __iter__ = None      # __getitem__ alone would make the view iterable by the old protocol
    __contains__ = None

    def __init__(self, metadata, arrays, *, support_reader, expected_geometry_id, budget, check=lambda: None,
                 scope=None, dependencies=(), _precomputed_stream=None):
        _budget(budget)
        require(sum(a.nbytes for a in arrays.values()) <= MAX_BYTES, 'compact arrays exceed byte bound')
        scratch = _Allocation(budget, 12*_width(metadata)+sum(a.nbytes for a in arrays.values())+65536)
        self._metadata = canonical(metadata)
        self._budget, self._reader, self._check = budget, support_reader, check
        immutable_owner = None
        if scope is not None:
            from atlas_tectonics._private.codecs.content_cache import ChargeSpec
            size = sum(a.nbytes for a in arrays.values())+8*len(self._metadata)+512*len(arrays)+65536
            immutable_owner = scope.reserve(ChargeSpec('mesh-memory-columns', size)).commit(None)
        self._arrays = MappingProxyType(_freeze(arrays, metadata, budget, owner=immutable_owner))
        self.geometry_id = expected_geometry_id
        self._header = canonical(metadata['header'])
        self.cell_count, self.face_count = metadata['cell_count'], metadata['face_count']
        self._grids = tuple(metadata['grid_fields'])
        self._tables = tuple(metadata['support_tables'])
        self._required = metadata['required_faces_present']
        self._scope, self._owner, self._segment = scope, None, None
        self._canonical_pairs = True
        if scope is not None:
            self._owner = scope.reserve(ChargeSpec('mesh-memory-view', 4096)).commit(
                None, dependencies=(immutable_owner, *dependencies))
        if _precomputed_stream is None:
            found, size = sha256(), 0
            from atlas_tectonics._private.integration import width_gate as WG
            # Unit A: inside a collect_proofs block the same stream also scans the widths (I3's rule, :1419).
            scan = WG.OptionalScan() if WG.collecting() else None
            for part in self.iter_legacy_json():
                check(); found.update(part)
                size += len(part)
                if scan is not None:
                    scan.feed(part)
            self._width_scan = None if scan is None else scan.result()
        else:
            size, self._width_scan = _precomputed_stream
        from atlas_tectonics._private.codecs.compact_contracts import LogicalIdentity
        self._logical_identity = LogicalIdentity(LEGACY, expected_geometry_id, size)
        self._sealed = True
        _ = scratch

    @property
    def budget(self):
        return self._budget

    @property
    def scope(self):
        return self._scope

    def identity(self):
        """Reuse only this process's verified immutable logical identity."""
        self._check()
        if self._segment is not None:
            self._segment.check_unchanged()
        if self._owner is not None:
            self._owner.value
        return self._logical_identity

    def close(self):
        owner = self._owner
        if self._arrays is not None:
            for column in self._arrays.values():
                # L3: a segment column's page pins carried between read batches
                # are released with the view, not when the columns are collected.
                release = getattr(getattr(column, 'columns', None), 'release', None)
                if release is not None:
                    release()
        reader, segment = self._reader, self._segment
        if segment is None:
            for name in ('_arrays', '_reader', '_metadata', '_header'):
                object.__setattr__(self, name, None)
            owner.close()
            return
        reader.arrays = None
        for name in ('_arrays', '_reader', '_segment', '_metadata', '_header'):
            object.__setattr__(self, name, None)
        owner.close()
        reader.owner.close()
        reader.source = reader.segment = reader.static = None
        segment.close()

    @property
    def nbytes(self):
        return sum(a.nbytes for a in self._arrays.values())+len(self._metadata)

    def header(self):
        owner = _view_allocation(self, _decode_charge(self._header))
        return OwnedRow(json.loads(self._header), owner)

    def support_bindings(self):
        """Authenticated (content SHA-256, byte length), without decoding blobs."""
        for ident, size in zip(self._arrays['s.blob'], self._arrays['s.size']):
            yield self.ident(int(ident)), int(size)

    def support_blobs(self):
        """Owned canonical bytes for bounded cross-store persistence, one each."""
        for index, ident in enumerate(self._arrays['s.blob']):
            raw, owner = self._support_raw(index)
            yield OwnedRow((self.ident(int(ident)), raw), owner)
            del raw, owner

    def storage_payload(self):
        """Owned (detached metadata, immutable arrays) for atomic persistence.

        Keep the returned OwnedRow through publication. Its arrays remain owned
        if independently retained; its detached metadata is borrowed from this
        wrapper, never an alias into the validated view.
        """
        owner = _view_allocation(self, _decode_charge(self._metadata)+512*len(self._arrays))
        return OwnedRow((json.loads(self._metadata), dict(self._arrays)), owner)

    def _validate(self):
        a = self._arrays
        c, f = self.cell_count, self.face_count
        def offsets(name, total, count=None):
            pass
        offsets('int.offset', len(a['int.bytes']), len(a['int.sign']))
        offsets('tag.offset', len(a['tag.bytes']))
        offsets('c.face_offset', len(a['c.face']), c)
        offsets('f.owner_offset', len(a['f.owner']), f)
        offsets('f.vertex_offset', len(a['f.vertex']), f)
        offsets('f.cart_offset', len(a['f.cart']), f)
        for name in self._grids:
            offsets(name+'.offset', len(a[name+'.q']), 3)
        ids, integers, rationals = len(a['id.bytes']), len(a['int.sign']), len(a['q.pair'])
        # Pool/lookup uniqueness needs bounded sets, never a whole decoded mesh.
        # Retain this allocation in any held error traceback as well.
        scan_owner = _Allocation(self._budget, 192*(ids+integers+rationals+c+f+len(a['tag.offset']))+65536)
        seen = set()
        for i in range(integers):
            self._check()
            start, end = map(int, a['int.offset'][i:i+2])
            sign = int(a['int.sign'][i])
            key = sign, sha256(_raw_view(a['int.bytes'][start:end])).digest()
            seen.add(key)
        seen = set()
        for at, pair in enumerate(a['q.pair']):
            number_owner = self._row_owner((at,))
            key = tuple(map(int, pair))
            seen.add(key)
            del number_owner
        for i in range(len(a['tag.offset'])-1):
            start, end = map(int, a['tag.offset'][i:i+2])
        for i in range(len(a['s.id'])):
            key = TABLES[int(a['s.table'][i])], self.ident(int(a['s.id'][i]))
        for prefix, count in (('c', c), ('f', f)):
            order = a[prefix+'.lookup']
            [self.cell_id(int(i)) if prefix == 'c' else self.face_id(int(i)) for i in order]
        for i in range(c):
            row = self.cell(i)
            support = row.value.get('physical_support')
            if support is not None:
                for field, table in zip(SUPPORT_KEYS[:4], TABLES):
                    if field in support:
                        self._support_position(table, support[field])
        for i in range(f):
            row = self.face(i)
        _ = scan_owner

    def ident(self, index):
        return self._arrays['id.bytes'][index].tobytes().hex()

    def integer(self, index):
        a = self._arrays
        start, end = map(int, a['int.offset'][index:index+2])
        return int(a['int.sign'][index])*int.from_bytes(a['int.bytes'][start:end], 'little')

    def rational(self, index):
        n, d = (self.integer(int(v)) for v in self._arrays['q.pair'][index])
        return Fraction(n, d)

    def _integer_hex_bits(self, index):
        """The original hex-token width, from the canonical magnitude only."""
        a = self._arrays
        start, stop = int(a['int.offset'][index]), int(a['int.offset'][index+1])
        length = stop-start
        digits = 1 if not length else 2*length-(int(a['int.bytes'][stop-1]) < 16)
        return 4*(digits+2+(int(a['int.sign'][index]) < 0))

    def _rational_hex_bits(self, index):
        a = self._arrays
        return tuple(self._integer_hex_bits(int(v)) for v in a['q.pair'][index])

    def _pair(self, index):
        index = int(index)
        if not self._canonical_pairs:
            q = self.rational(index)
            return [hex(q.numerator), hex(q.denominator)]
        n, d = (self.integer(int(v)) for v in self._arrays['q.pair'][index])
        return [hex(n), hex(d)]

    def _tag(self, index):
        start, end = map(int, self._arrays['tag.offset'][index:index+2])
        raw = self._arrays['tag.bytes'][start:end].tobytes()
        value = json.loads(raw)
        return value

    def _tag_charge(self, index):
        start, end = map(int, self._arrays['tag.offset'][index:index+2])
        return _decode_charge(self._arrays['tag.bytes'][start:end])+end-start

    def _range(self, name, index):
        return slice(*map(int, self._arrays[name][index:index+2]))

    def _row_charge(self, qindexes=(), extra=0, *, collector=None):
        # Hex strings plus Python exact integers/Fractions and the row's lists.
        size = 65536+extra
        pairs, offsets = self._arrays['q.pair'], self._arrays['int.offset']
        for index in qindexes:
            qi = int(index)
            if qi != NULL:
                ni, di = map(int, pairs[qi])
                ns, ne = map(int, offsets[ni:ni+2])
                ds, de = map(int, offsets[di:di+2])
                size += 32*(ne-ns+de-ds+128)
                if collector is not None:
                    collector.append((ni, ns, ne, di, ds, de))
        return size

    def _row_owner(self, qindexes=(), extra=0):
        return _view_allocation(self, self._row_charge(qindexes, extra))

    def cell_id(self, index):
        return self.ident(int(self._arrays['c.id'][index, 0]))

    def cell_logical_id(self, index):
        if int(self._arrays['c.mask'][index]) & 1:
            return self.ident(int(self._arrays['c.id'][index, 1]))
        return None

    def cell_physical_id(self, index):
        if int(self._arrays['c.mask'][index]) & 2:
            return self.ident(int(self._arrays['c.id'][index, 2]))
        return None

    def cell_ids_pair(self, index):
        a = self._arrays
        ident = self.ident(int(a['c.id'][index, 0]))
        logical = self.ident(int(a['c.id'][index, 1])) if int(a['c.mask'][index]) & 1 else None
        return ident, logical

    def cell_centroid_rationals(self, index):
        a = self._arrays
        return tuple(self.rational(int(a['c.q'][index, k])) for k in (1, 2, 3))

    def cell_support_id(self, index, slot):
        a = self._arrays
        if not (int(a['c.mask'][index]) & 32):
            return None
        value = int(a['c.support'][index, slot])
        return None if value == NULL else self.ident(value)

    def cell_support_ids(self, index):
        """The physical_support of a cell that has one, without decoding its row."""
        return {name: self.ident(int(v)) for name, v in
                zip(SUPPORT_KEYS, self._arrays['c.support'][index]) if int(v) != NULL}

    def face_id(self, index):
        return self.ident(int(self._arrays['f.id'][index]))

    def cell(self, index):
        """One exact legacy-shaped row, not a materialised cells table."""
        ident = self.cell_id(index)
        a, mask = self._arrays, int(self._arrays['c.mask'][index])
        linked = self._range('c.face_offset', index)
        owner = self._row_owner(a['c.q'][index], 512*(linked.stop-linked.start)+self._tag_charge(int(a['c.tag'][index])))
        value = self._tag(int(a['c.tag'][index]))
        value.update(cell_id=ident, volume_m3=self._pair(a['c.q'][index, 0]),
            centroid_m=[self._pair(v) for v in a['c.q'][index, 1:4]],
            faces=[[self.face_id(int(i)), int(s)] for i, s in zip(a['c.face'][linked], a['c.sign'][linked])])
        for bit, name in enumerate(('logical_cell_id', 'physical_cell_id')):
            if mask & (1 << bit):
                value[name] = self.ident(int(a['c.id'][index, bit+1]))
        for bit, name, start, count in ((2, 'physical_volume_bounds_m3', 4, 2),
                (3, 'geometry_volume_max_deviation_m3', 6, 1), (4, 'volume_centroid_m', 7, 3)):
            if mask & (1 << bit):
                values = [self._pair(v) for v in a['c.q'][index, start:start+count]]
                value[name] = values[0] if count == 1 else values
        if mask & 32:
            value['physical_support'] = self.cell_support_ids(index)
        return OwnedRow(value, owner)

    def face(self, index):
        ident = self.face_id(index)
        a, mask = self._arrays, int(self._arrays['f.mask'][index])
        vertices, cart = self._range('f.vertex_offset', index), self._range('f.cart_offset', index)
        # Visit indices without an unfunded list proportional to polygon size.
        qindexes = chain(a['f.q'][index], a['f.vertex'][vertices].flat, a['f.cart'][cart, 4])
        owner = self._row_owner(qindexes, self._tag_charge(int(a['f.tag'][index]))+
                                1024*(vertices.stop-vertices.start+cart.stop-cart.start))
        value = self._tag(int(a['f.tag'][index]))
        value.update(face_id=ident, centroid_m=[self._pair(v) for v in a['f.q'][index, :3]],
            area_vector_m2=[self._pair(v) for v in a['f.q'][index, 3:]],
            owners=[self.cell_id(int(v)) for v in a['f.owner'][self._range('f.owner_offset', index)]],
            vertices_m=[[self._pair(v) for v in point] for point in a['f.vertex'][vertices]])
        if mask & 1:
            value['cartesian_support'] = [dict(cell_id=self.ident(int(r[0])), physical_voxel_id=self.ident(int(r[1])),
                axis=int(r[2]), end=int(r[3]), local_coordinate_m=self._pair(r[4])) for r in a['f.cart'][cart]]
        if mask & 2:
            r = a['f.cut'][index]
            value['reservoir_cut'] = dict(cell_id=self.ident(int(r[0])), axis=int(r[1]), end=int(r[2]))
        return OwnedRow(value, owner)

    def face_metric_profile(self, index):
        """Bounded scalar widths/counts, without decoding a metric or ID."""
        ids = self._arrays['id.bytes']
        id_width = 64+8*math.prod(ids.shape[1:])*ids.dtype.itemsize
        return self._face_metric_profile(index, id_width)

    def _face_metric_profiles(self):
        """One scan's immutable ID width, computed only when the scan iterates."""
        ids = self._arrays['id.bytes']
        id_width = 64+8*math.prod(ids.shape[1:])*ids.dtype.itemsize
        for index in range(self.face_count):
            yield self._face_metric_profile(index, id_width)

    def _face_metric_profile(self, index, id_width):
        # The public scalar reader checks its index; the scan supplies range(F).
        a = self._arrays
        bits = tuple(self._rational_hex_bits(int(q)) for q in a['f.q'][index])
        linked = self._range('f.owner_offset', index)
        start, stop, _ = linked.indices(len(a['f.owner']))
        return index, id_width, bits[:3], bits[3:], stop-start

    def cell_metric_profile(self, index):
        """One cell's fixed widths and a scalar incidence iterator."""
        a = self._arrays
        bits = tuple(self._rational_hex_bits(int(q)) for q in a['c.q'][index, :4])
        linked = self._range('c.face_offset', index)
        start, stop, _ = linked.indices(len(a['c.face']))

        def faces():
            for at in range(start, stop):
                fi = int(a['c.face'][at])
                yield fi

        return bits[0], bits[1:], stop-start, faces()

    def face_owner_indices(self, index):
        """Stream claims; native comparison need retain only two indices."""
        a = self._arrays
        linked = self._range('f.owner_offset', index)
        start, stop, _ = linked.indices(len(a['f.owner']))
        for at in range(start, stop):
            ci = int(a['f.owner'][at])
            yield ci

    def _read_context(self):
        column = self._arrays['id.bytes']
        return column.columns.read_batch if type(column) is SegmentColumn else nullcontext

    def _admitted_metric_parts(self, indices, extra):
        a = self._arrays
        size = 65536+extra
        parts = []
        for q in indices:
            for idx in a['q.pair'][int(q)]:
                i = int(idx)
                start, stop = map(int, a['int.offset'][i:i+2])
                parts.append((i, start, stop))
                size += 32*(stop-start+64)
        return size, parts

    def _decode_metric_parts(self, parts):
        a = self._arrays
        def integer(part):
            i, start, stop = part
            return int(a['int.sign'][i])*int.from_bytes(a['int.bytes'][start:stop], 'little')
        return tuple(Fraction(integer(parts[k]), integer(parts[k+1])) for k in range(0, len(parts), 2))

    def _cell_metrics(self, index):
        """The geometry constructor owns scratch for one four-rational cell row."""
        a = self._arrays
        batch = self._read_context()
        with batch():
            ident = self.cell_id(index)
            linked = self._range('c.face_offset', index)
            size, parts = self._admitted_metric_parts(a['c.q'][index, :4], 64*(linked.stop-linked.start))
        owner = _view_allocation(self, size)
        with batch():
            values = self._decode_metric_parts(parts)
            faces, signs = tuple(map(int, a['c.face'][linked])), tuple(map(int, a['c.sign'][linked]))
        return OwnedRow(dict(cell_id=ident, volume=values[0], centre=values[1:],
            face_indices=faces, signs=signs), owner)

    def _face_metrics(self, index):
        """The geometry constructor owns scratch for one six-rational face row."""
        a = self._arrays
        batch = self._read_context()
        with batch():
            ident = self.face_id(index)
            size, parts = self._admitted_metric_parts(a['f.q'][index], 0)
        owner = _view_allocation(self, size)
        with batch():
            values = self._decode_metric_parts(parts)
        return OwnedRow(dict(face_id=ident, centre=values[:3], normal=values[3:],
            owners=None), owner)

    def _support_position(self, table, ident):
        a, low, high = self._arrays, 0, len(self._arrays['s.id'])
        wanted = table, ident
        while low < high:
            middle = (low+high)//2
            found = TABLES[int(a['s.table'][middle])], self.ident(int(a['s.id'][middle]))
            if found < wanted:
                low = middle+1
            else:
                high = middle
        require(low < len(a['s.id']) and (TABLES[int(a['s.table'][low])], self.ident(int(a['s.id'][low]))) == wanted,
                'physical support ID absent from authenticated inventory')
        return low

    def _support_raw(self, index):
        a = self._arrays
        size, ident = int(a['s.size'][index]), self.ident(int(a['s.blob'][index]))
        owner = _view_allocation(self, 2*size+65536)
        self._check()
        return self._reader(ident, size), owner

    def _support_blob(self, index):
        raw, owner = self._support_raw(index)
        decoded_owner = _view_allocation(self, _decode_charge(raw))
        value = json.loads(raw)
        return raw, OwnedRow(value, (owner, decoded_owner))

    def support(self, table, ident):
        """Decode only the named support; no retained decoded-support cache."""
        if hasattr(self._reader, 'export'):
            from atlas_tectonics._private.codecs.content_cache import ChargeSpec
            index = self._support_position(table, ident)
            held = self._reader.export(index)
            return self._scope.reserve(ChargeSpec('mesh-support-borrow', 0)).commit(
                held.value, dependencies=(held, self._owner))
        return self._support_blob(self._support_position(table, ident))[1]

    def _row_batch(self):
        # Option A: the sealed store set's file identity is checked once before and once after each streamed
        # row (segment verified_read), not once per decoded scalar; the row is yielded only after the closing check.
        return nullcontext() if self._segment is None else self._segment._sealed_read()

    def iter_legacy_json(self):
        """Explicit streamed hash/export: only one complete row/support at once."""
        header_owner = self.header()
        header = header_owner.value
        keys = set(header) | {'cells', 'faces', 'support_tables'} | set(self._grids)
        if self._required:
            keys.add('required_thermal_boundary_faces')
        yield b'{'
        for at, name in enumerate(sorted(keys)):
            self._check()
            if at:
                yield b','
            yield canonical(name)
            yield b':'
            if name in header:
                yield canonical(header[name])
            elif name in ('cells', 'faces'):
                yield b'['
                count, load = (self.cell_count, self.cell) if name == 'cells' else (self.face_count, self.face)
                for index in range(count):
                    if index:
                        yield b','
                    with self._row_batch():
                        held = load(index)
                        chunk = canonical(held.value)
                        del held
                    yield chunk
                yield b']'
            elif name == 'support_tables':
                yield b'{'
                for ti, table in enumerate(self._tables):
                    if ti:
                        yield b','
                    yield canonical(table)
                    yield b':{'
                    first = True
                    for index in range(len(self._arrays['s.id'])):
                        if TABLES[int(self._arrays['s.table'][index])] != table:
                            continue
                        if not first:
                            yield b','
                        first = False
                        yield canonical(self.ident(int(self._arrays['s.id'][index])))
                        yield b':'
                        if hasattr(self._reader, 'iter_json'):
                            with self._reader.iter_json(index) as stream:
                                for held in stream:
                                    with held:
                                        yield held.value
                        else:
                            raw, owner = self._support_raw(index)
                            try:
                                yield raw
                            finally:
                                del raw, owner
                    yield b'}'
                yield b'}'
            elif name == 'required_thermal_boundary_faces':
                yield b'['
                for index, value in enumerate(self._arrays['required.face']):
                    if index:
                        yield b','
                    yield canonical(self.face_id(int(value)))
                yield b']'
            else:
                yield b'['
                for axis in range(3):
                    if axis:
                        yield b','
                    yield b'['
                    for index, value in enumerate(self._arrays[name+'.q'][self._range(name+'.offset', axis)]):
                        self._check()
                        if index:
                            yield b','
                        with self._row_batch():
                            grid_owner = self._row_owner((value,))
                            chunk = canonical(self._pair(value))
                            del grid_owner
                        yield chunk
                    yield b']'
                yield b']'
        yield b'}'

    def legacy_record(self):
        """Explicit diagnostic export ONLY; deliberately charges full expansion."""
        size = sum(len(part) for part in self.iter_legacy_json())
        owner = _view_allocation(self, 2*size+65536)
        raw = b''.join(self.iter_legacy_json())
        decoded_owner = _view_allocation(self, _decode_charge(raw))
        return OwnedRow(json.loads(raw), (owner, decoded_owner))


    def face_geometry(self, index, *, rational):
        """Project the polygon for heat assembly. Empty rings omit both f.q vectors."""
        a = self._arrays
        ibytes, offsets, signs, pairs = a['int.bytes'], a['int.offset'], a['int.sign'], a['q.pair']
        # A published segment can still use the producer's in-memory columns.
        in_memory = all(type(col) is np.ndarray for col in (ibytes, offsets, signs, pairs))
        vertices = self._range('f.vertex_offset', index)
        nv = vertices.stop - vertices.start
        if in_memory:
            owners = self._range('f.owner_offset', index)
            tag_index = int(a['f.tag'][index])
            extra = self._tag_charge(tag_index) + 1024 * nv
            if nv:
                fq, fv = a['f.q'][index], a['f.vertex'][vertices]
                owner = self._row_owner(chain(fq, fv.flat), extra)
                buf = memoryview(ibytes)

                def integer(i):
                    start, end = int(offsets[i]), int(offsets[i + 1])
                    return int(signs[i]) * int.from_bytes(buf[start:end], 'little')

                def decode(q):
                    pair = pairs[int(q)]
                    return rational(integer(int(pair[0])), integer(int(pair[1])))

                p = tuple(map(decode, fq[:3]))
                area = tuple(map(decode, fq[3:]))
                ring = tuple(tuple(map(decode, point)) for point in fv)
            else:
                owner = self._row_owner(extra=extra)
                p = area = None
                ring = ()
            tag = self._tag(tag_index)
        else:
            batch = self._read_context()
            # Reserve scratch and the row between reads so carried pages can be reclaimed.
            scratch = _view_allocation(self, 128 + 512 * (6 + 3 * nv)) if nv else None
            parts = [] if nv else None
            with batch():
                owners = self._range('f.owner_offset', index)
                tag_index = int(a['f.tag'][index])
                extra = self._tag_charge(tag_index) + 1024 * nv
                if parts is not None:
                    fq, fv = a['f.q'][index], a['f.vertex'][vertices]
                    charge = self._row_charge(chain(fq, fv.flat), extra, collector=parts)
                    del fq, fv
                else:
                    charge = self._row_charge(extra=extra)
            owner = _view_allocation(self, charge)
            with batch():
                if parts is not None:
                    def decode_part(part):
                        ni, ns, ne, di, ds, de = part
                        n = int(signs[ni]) * int.from_bytes(ibytes[ns:ne], 'little')
                        d = int(signs[di]) * int.from_bytes(ibytes[ds:de], 'little')
                        return rational(n, d)

                    p = (decode_part(parts[0]), decode_part(parts[1]), decode_part(parts[2]))
                    area = (decode_part(parts[3]), decode_part(parts[4]), decode_part(parts[5]))
                    ring = tuple(
                        (decode_part(parts[k]), decode_part(parts[k + 1]), decode_part(parts[k + 2]))
                        for k in range(6, len(parts), 3)
                    )
                    del parts, scratch
                else:
                    p = area = None
                    ring = ()
                tag = self._tag(tag_index)
        role = tag.get('geometry_kind', 'unspecified'), tag.get('boundary_role', 'unspecified')
        return OwnedRow((p, area, ring, owners.stop - owners.start, role, tag.get('kind')), owner)


class _OwnedArray(np.ndarray):
    """A bounded slice retains its actual charged source, including escapes."""
    def __array_finalize__(self, source):
        self._held = getattr(source, '_held', None)


class SegmentColumn:
    """Numpy-shaped bounded reads, sharing WP2's authenticated page cache."""
    def __init__(self, columns, name, descriptor):
        self.columns, self.name = columns, name
        self.dtype, self.shape = np.dtype(descriptor['dtype']), tuple(descriptor['shape'])
        self.ndim = len(self.shape)
        self.size = math.prod(self.shape)
        self.nbytes = self.size*self.dtype.itemsize

    def __len__(self):
        return self.shape[0]

    def _flat_value(self, index):
        return self.columns.value(self.name, index)

    def _range_read(self, start, stop, shape):
        # Share the generic verified owned-range path for both cache hits and
        # direct reads; numpy never receives an unowned borrowed byte slice.
        held = self.columns.raw(self.name, start, stop)
        result = np.frombuffer(held.value, dtype=self.dtype).reshape(shape).view(_OwnedArray)
        result._held = held
        return result

    def __getitem__(self, key):
        if isinstance(key, tuple):
            first, second = key
            if type(first) is int and type(second) is int:
                first = first if first >= 0 else len(self)+first
                second = second if second >= 0 else self.shape[1]+second
                return self._flat_value(first*self.shape[1]+second)
            # A selected row or CSR block is bounded by its owning read.
            return self[first][(..., second)]
        if isinstance(key, (int, np.integer)):
            index = int(key)
            index = index if index >= 0 else len(self)+index
            if self.ndim == 1:
                return self._flat_value(index)
            width = math.prod(self.shape[1:])
            return self._range_read(index*width, (index+1)*width, self.shape[1:])
        start, stop, step = key.indices(len(self))
        width = math.prod(self.shape[1:])
        return self._range_read(start*width, stop*width, (max(0, stop-start), *self.shape[1:]))

    def __iter__(self):
        for index in range(len(self)):
            yield self[index]

    @property
    def flat(self):
        for index in range(self.size):
            yield self._flat_value(index)


class DerivedSupportColumn:
    """Virtual compatibility columns; differential hashes/lengths are not stored twice."""
    dtype = np.dtype('<u8')
    ndim = 1

    def __init__(self, count, read):
        self.shape, self.size, self.nbytes = (count,), count, count*8
        self._read = read

    def __len__(self):
        return self.size

    def __getitem__(self, index):
        return self._read(index)

    def __iter__(self):
        for index in range(self.size):
            yield self[index]

    @property
    def flat(self):
        return iter(self)


def mesh_from_segment(segment, metadata, arrays, reader, *, check=lambda: None):
    """Cold v3 admission: authenticate all columns and exactly one logical stream."""
    from atlas_tectonics._private.integration import width_gate as WG
    from atlas_tectonics._private.codecs.compact_contracts import LogicalIdentity
    from atlas_tectonics._private.codecs.content_cache import ChargeSpec
    scope = segment.scope
    raw = canonical(metadata)
    owner = scope.reserve(ChargeSpec('mesh-segment-view', 8*len(raw)+65536)).commit(
        raw, dependencies=(segment._owner, reader.owner))
    view = object.__new__(CompactMesh)
    view._metadata, view._scope, view._owner, view._segment = raw, scope, owner, segment
    view._canonical_pairs = False
    view._budget, view._reader, view._check = scope.run_budget, reader, check
    view._arrays = MappingProxyType(arrays)
    view.geometry_id, view._header = metadata['geometry_id'], canonical(metadata['header'])
    view.cell_count, view.face_count = metadata['cell_count'], metadata['face_count']
    view._grids, view._tables = tuple(metadata['grid_fields']), tuple(metadata['support_tables'])
    view._required = metadata['required_faces_present']
    view._sealed = False
    # Accept the completed view only after both immutable sources pass their
    # closing freshness check. Scalars keep cancellation checks within this
    # single bounded, paid internal read operation.
    from atlas_tectonics._private.codecs.compact_contracts import proving
    if proving() or WG.active(segment.resolver) is not None:    # proof mode, or unit A's width scan
        with arrays['id.bytes'].columns.read_batch(), reader.source._partition.record._read_batch():
            view._validate()
            found, length = sha256(), 0
            # Inside the reader's collect_proofs block on this store the same stream also scans the widths (I3).
            scan = WG.OptionalScan() if WG.active(segment.resolver) is not None else None
            for part in view.iter_legacy_json():
                check(); found.update(part); length += len(part)
                if scan is not None:
                    scan.feed(part)
        identity = LogicalIdentity(LEGACY, found.hexdigest(), length)
    else:
        # Decision 542: adopted from the record; an ordinary open proves nothing about the mesh.
        scan = None
        identity = segment.info.ref.identity
    view._logical_identity = identity
    view._width_scan = None if scan is None else scan.result()
    view._sealed = True
    return view


class _PublishedSupports:
    """Support reads of a produced mesh after its own v3 publication.

    Reads stay on the producer's in-memory static table and partition
    references, exactly as before publication; nothing walks the candidate.
    ``source`` is the partition support source the publication verified, and
    ``owner`` is the produced view's owner, so a close of the bound view
    releases the in-memory columns once (CompactMesh.close, segment branch).
    """
    __slots__ = ('arrays', 'owner', 'read', 'segment', 'source', 'static')

    def __init__(self, read, source, owner):
        self.read, self.source, self.owner = read, source, owner
        self.arrays = self.segment = self.static = None

    def __call__(self, ident, size):
        return self.read(ident, size)


def bind_published(view, segment, source, *, check=lambda: None):
    """The produced in-memory mesh, bound to the v3 segment it was published as.

    Same-interval reads then use the very columns that CompactMesh.__init__
    validated and streamed, never a per-scalar walk of the unsealed candidate
    (mesh_from_segment's cold admission). The caller has compared the segment
    root with this view. The stored bytes are hashed by bounded_preseal before
    the seal, and the sealed file is validated in full by the fresh reader.
    """
    from atlas_tectonics._private.codecs.content_cache import ChargeSpec
    reader = _PublishedSupports(view._reader, source, view._owner)
    owner = view._scope.reserve(ChargeSpec('mesh-published-view', 4096)).commit(
        None, dependencies=(segment._owner, view._owner))
    bound = object.__new__(CompactMesh)
    for name in ('_metadata', '_budget', '_arrays', 'geometry_id', '_header', 'cell_count', 'face_count',
                 '_grids', '_tables', '_required', '_scope', '_logical_identity', '_canonical_pairs'):
        setattr(bound, name, getattr(view, name))
    bound._owner, bound._segment, bound._reader, bound._check = owner, segment, reader, check
    bound._width_scan = getattr(view, '_width_scan', None)     # unit A: the produced mesh's scan
    bound._sealed = True
    return bound
