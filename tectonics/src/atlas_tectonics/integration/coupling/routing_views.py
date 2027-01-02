"""Operation-local routing projections; no issued record is modified.

The caller owns/charges decoded input and must treat returned views as read-only
and scoped to this context. Only selected descendants survive, never the full
record. Exact interning preserves canonical values; nested dictionary insertion
order follows the first representative (issued JSON is already key-sorted).
Diagnostic workspace and exception ownership belong to the enclosing operation.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import ExitStack, nullcontext
import re
import sys

from atlas_tectonics.integration.geometry.volume_bounds import _Arena
from atlas_tectonics.integration.coupling.regional_inventory import _width
from atlas_shared.execution.budgets import _GrowingLease
from atlas_tectonics.integration.resources import _retain_failure, canonical_json


_ROW = frozenset(('voxel_index', 'source_chart_id', 'material_angular_velocity_rad_s',
    'plate_id', 'source_key', 'radial_band', 'chart', 'finite_stock_id',
    'constraints', 'components'))
_PART = frozenset(('logical_cell_id', 'parent_cell_id', 'partition_path', 'constraints'))
_STRING_SPECIAL = re.compile(rb'["\\]')
_JSON_NUMBER = re.compile(rb'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?')


def _walked_json_capacity(encoded):
    """Count a conservative decoded graph capacity without decoding a record.

    Issued JSON has already passed its canonical codec. This is an allocation
    counter, not a replacement validator. It walks bytes with constant-sized
    state, including escaped Unicode, and never builds a token list or graph.
    Strings allow four bytes per character plus an 80-byte header; containers
    include table/list growth and references separately from their children.
    Integers allow four bits per decimal digit and runtime-sized integer limbs.
    Counts also dominate the existing recursive _width convention. Repeated
    values/keys are counted separately, without assuming decoder interning.
    """
    if type(encoded) is not bytes:
        raise TypeError('issued canonical JSON bytes required')
    size, pos, capacity = len(encoded), 0, 0
    while pos < size:
        token = encoded[pos]
        if token == 34:  # string, including dictionary keys
            pos += 1
            characters = 0
            while True:
                special = _STRING_SPECIAL.search(encoded, pos)
                if special is None:
                    raise ValueError('unterminated issued JSON string')
                end = special.start()
                # A raw UTF-8 sequence has no more characters than bytes.
                characters += end-pos
                if encoded[end] == 34:
                    pos = end+1
                    break
                if end+1 >= size:
                    raise ValueError('unterminated issued JSON escape')
                if encoded[end+1] == 117:  # \uXXXX, possibly a surrogate pair
                    if end+6 > size:
                        raise ValueError('short issued JSON Unicode escape')
                    code = int(encoded[end+2:end+6], 16)
                    pos = end+6
                    if (0xd800 <= code <= 0xdbff and
                            encoded.startswith(b'\\u', pos) and pos+6 <= size and
                            0xdc00 <= int(encoded[pos+2:pos+6], 16) <= 0xdfff):
                        pos += 6
                else:
                    if encoded[end+1] not in b'"\\/bfnrt':
                        raise ValueError('invalid issued JSON escape')
                    pos = end+2
                characters += 1
            capacity += 80+4*characters
        elif token in b'{[':
            capacity += 192 if token == 123 else 128
            pos += 1
        elif token == 58:  # dictionary entry/table capacity
            capacity += 96
            pos += 1
        elif token == 44:  # list growth/reference capacity (also safe for maps)
            capacity += 16
            pos += 1
        elif token in b'}] \r\n\t':
            pos += 1
        elif token == 45 or 48 <= token <= 57:
            number = _JSON_NUMBER.match(encoded, pos)
            if number is None:
                raise ValueError('invalid issued JSON number')
            end = number.end()
            if any(encoded.find(mark, pos, end) >= 0 for mark in (b'.', b'e', b'E')):
                capacity += 64
            else:
                capacity += _integer_json_capacity(end-pos-(token == 45))
            pos = end
        else:
            for literal in (b'true', b'false', b'null'):
                if encoded.startswith(literal, pos):
                    capacity += 64
                    pos += len(literal)
                    break
            else:
                raise ValueError('invalid issued JSON token')
    return capacity


# U-4: the same count as the walk, in C, for bytes shaped as the canonical codec issues them.
_PLAIN_STRING = re.compile(rb'"[^"]*+"')
_PLAIN_TOKENS = re.compile(
    rb'(?:[{}\[\]:, \r\n\t]*+(?:true|false|null|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)'
    rb'(?![^{}\[\]:, \r\n\t]))*+[{}\[\]:, \r\n\t]*+')
_DIGIT_MARKS = bytes(48 if 48 <= c <= 57 else 32 for c in range(256))   # a digit to 0, all else to a space
_TOKEN_MARKS = bytes(32 if c in b'{}[]:, \r\n\t' else 120 for c in range(256))   # a separator to a space, else x


def _integer_bytes(digits):
    limbs = (4*digits+sys.int_info.bits_per_digit-1)//sys.int_info.bits_per_digit
    return sys.getsizeof(0)+limbs*sys.int_info.sizeof_digit


def _floor_digits():
    """The fewest decimal digits whose integer costs the walk more than its 64-byte floor."""
    digits = 1
    while _integer_bytes(digits) <= 64:
        digits += 1
    return digits


_FLOOR_DIGITS_COUNT = _floor_digits()
_LONG_DIGITS = b'0'*_FLOOR_DIGITS_COUNT


def _integer_json_capacity(digits):
    return 64 if digits < _FLOOR_DIGITS_COUNT else _integer_bytes(digits)


def _counted_json_capacity(encoded):
    """The walk's number, or None where the bytes are not plainly shaped (the walk then counts or refuses).
    Strings: 80 + 4 per content byte; { 192, [ 128, : 96, , 16; each number or literal 64. Transient copies of
    at most len(encoded) bytes each, two at once (not booked: the reserved figures do not move, design s5)."""
    if b'\\' in encoded:
        return None   # shortcut: an escape goes to the walk; issued graph records carry none in practice
    rest, strings = _PLAIN_STRING.subn(b' ', encoded)
    # a quote left (an unterminated string) fails the grammar: the walk refuses
    if _LONG_DIGITS in rest.translate(_DIGIT_MARKS) or _PLAIN_TOKENS.fullmatch(rest) is None:
        return None
    content = len(encoded)-len(rest)-strings   # each string of n+2 bytes became one space
    marks = rest.translate(_TOKEN_MARKS)
    return (80*strings+4*content+192*rest.count(b'{')+128*rest.count(b'[')+96*rest.count(b':')
            + 16*rest.count(b',')+64*(marks.count(b' x')+marks.startswith(b'x')))


def _decoded_json_capacity(encoded):
    """Count a conservative decoded graph capacity without decoding a record (the walk's number; see
    _walked_json_capacity for the convention)."""
    if type(encoded) is not bytes:
        raise TypeError('issued canonical JSON bytes required')
    counted = _counted_json_capacity(encoded)
    return _walked_json_capacity(encoded) if counted is None else counted


def _measure_decode_size(measure):
    size = getattr(measure, '_received_decode_size', None)
    return _decoded_json_capacity(measure._json) if size is None else size


def _decode_workspace(encoded):
    # json.loads(bytes) first makes a Unicode input. Four bytes per input byte
    # covers its widest representation; the fixed allowance covers codec state.
    return 65536+4*len(encoded)


def _json_definition(value):
    """Avoid tuple/list or non-string-key collisions in canonical JSON keys."""
    if type(value) is dict:
        for child in value.values():
            _json_definition(child)
    elif type(value) is list:
        for child in value:
            _json_definition(child)
    elif type(value) not in (str, int, float, bool, type(None)):
        raise TypeError('constraint definitions require plain JSON values')


class RoutingViews:
    """One explicit owner for compact views and optional exact-definition pool."""
    def __init__(self, budget, *, intern=False):
        self._budget, self._intern = budget, intern
        self._stack, self._pool = ExitStack(), {}
        self._lease = _GrowingLease(budget)
        self._active = self._closed = False
        self._stats = dict(view_bytes=0, pool_bytes=0, unique_definitions=0,
                          projected_supports=0, base_bytes=4096)

    @property
    def stats(self):
        return dict(self._stats, closed=self._closed)

    def __enter__(self):
        try:
            self._stack.enter_context(self._budget.reserve(4096, category='routing-view-owner'))
            self._stack.enter_context(self._lease)
            self._active = True
            return self
        except BaseException:
            self.close()
            raise

    def _close(self, *args):
        if not self._closed:
            self._active = False
            self._closed = True
            self._pool.clear()
            if args and args[0] is not None:
                self._stack.__exit__(*args)
            else:
                self._stack.close()

    def close(self):
        self._close()

    def __exit__(self, *args):
        self._close(*args)
        return False

    def project(self, record):
        source, parts = record['constraints'], record['components']
        used = set()
        for part in parts:
            for name, _sign in part['constraints']:
                used.add(name)
        # Caller-owned input is not recharged. This covers canonical-key codec,
        # pending pool/index containers and projection construction only.
        scratch = 65536 + 4*sum(_width(source[name]) for name in used)
        scratch += 128*(len(source)+len(parts)+len(record)+1)
        with self._budget.reserve(scratch, category='routing-view-project'):
            definitions, pending, pool_bytes = {}, {}, 0
            for name, value in source.items():
                if name not in used:
                    continue
                _json_definition(value)
                if self._intern:
                    key = canonical_json(value)
                    shared = self._pool.get(key, pending.get(key))
                    if shared is None:
                        pending[key] = shared = value
                        # Exact bytes key + definition graph + table/reference slots.
                        pool_bytes += 128 + len(key) + _width(value)
                    definitions[name] = shared
                else:
                    definitions[name] = value
            projected_parts = [{k: v for k, v in part.items() if k in _PART} for part in parts]
            view = {k: (definitions if k == 'constraints' else projected_parts if k == 'components' else v)
                    for k, v in record.items() if k in _ROW}
            slots = 16*(len(view)+len(projected_parts)+sum(len(p) for p in projected_parts))
            if self._intern:
                # Count definition references, not their already pool-owned values.
                shell = {k: v for k, v in view.items() if k != 'constraints'}
                view_bytes = 128 + _width(shell) + _width('constraints') + 128 + slots
                view_bytes += sum(_width(name)+16 for name in definitions)
            else:
                view_bytes = 128 + _width(view) + slots + 16*len(definitions)
            # Admission failure is atomic: no pool/stat mutation has happened.
            self._lease.add(view_bytes+pool_bytes, category='routing-view-retained')
            try:
                self._pool.update(pending)
            except BaseException:
                # Disable reuse, but let the enclosing owner retain charges
                # for partially updated objects reachable through a traceback.
                self._active = False
                raise
            self._stats['view_bytes'] += view_bytes
            self._stats['pool_bytes'] += pool_bytes
            self._stats['unique_definitions'] = len(self._pool)
            self._stats['projected_supports'] += 1
            return view


class _FailureOwner:
    """Keep arena charges until both an error and its complete payloads die.

    The finalizer owns only an ExitStack of resource callbacks, never the
    exception/traceback or this owner. Thus traceback cycles remain collectable.
    """
    __init__ = _retain_failure


class _OwnedPayload(dict):
    """Same JSON contract, with an out-of-band resource lifetime."""
    def __init__(self, value, owner):
        super().__init__(value)
        self._resource_owner = owner


class RoutingArena(_Arena):
    """An escaping traceback still owns this operation's decoded objects."""
    def __init__(self, budget):
        super().__init__(budget)
        self._failure_owner = _FailureOwner(self.stack)

    def __exit__(self, kind, error, tb):
        if error is None:
            self._failure_owner.release()
        else:
            # No new reservation on failure. Traceback frames can retain the
            # routing views, cells and receipts, not just the diagnostic rows.
            error._differential_ale_owner = self._failure_owner
            for name in ('physical_measure_failure', 'physical_stream_failure',
                         'component_moment_failure', 'component_volume_failure'):
                payload = getattr(error, name, None)
                if type(payload) is dict:
                    setattr(error, name, _OwnedPayload(payload, self._failure_owner))
        self._failure_owner = None
        return False


class SupportRoutingRows:
    """Small routing views; complete support records only for a failed query.

    Prepay the two largest structurally counted support graphs before decoding.
    A separate decoder allowance is also prepaid, because failure capture must
    never make a new admission after the original refusal. Projection reuses
    that same workspace; its complete input dies before numerical work starts.
    These are capacity reservations, not allocated byte buffers. At most two
    distinct operands belong to one failed physical query.
    Original issued bytes/identities and every numerical query are unchanged.
    """
    def __init__(self, supports, budget, arena):
        self._budget, self._arena = budget, arena
        # Admit the scanner and handle/index containers before scanning bytes.
        arena.stack.enter_context(budget.reserve(65536+256*len(supports),
            category='routing-diagnostic-metadata'))
        largest = second = workspace = 0
        from array import array
        from atlas_tectonics._private.integration.geometry import partition_native_patch as P
        self._compact_view = supports.view if type(supports) is P._Supports else None
        if self._compact_view is not None:
            self._compact_lengths = array('Q')
            view = self._compact_view
            is_v2 = P._is_v2(view)
            capacities = P.v2_support_capacities(view, budget) if is_v2 else None
            identities = view._index.value[2] if is_v2 else ()
            if capacities is not None:
                self._compact_capacities = capacities
                live = view._record._live
                for poll, (capacity, identity) in enumerate(zip(capacities, identities, strict=False), 1):
                    if (poll & P._POLL_MASK) == 0:
                        live()
                    length = identity.canonical_bytes
                    self._compact_lengths.append(length)
                    size = 4096 + capacity
                    if size > largest:
                        largest, second = size, largest
                    elif size > second:
                        second = size
                    workspace = max(workspace, 65536 + 4 * length)
                live()
            else:
                self._compact_capacities = array('Q')
                from atlas_tectonics._private.codecs.record_views import RecordRef
                from atlas_tectonics._private.integration.geometry.partition_routing_patch import _iter_ref
                batch_ctx = view.record._read_batch() if is_v2 and hasattr(view, 'record') else nullcontext()
                with _GrowingLease(budget) as scan_lease, batch_ctx:
                    scan_reserved = 0
                    buf = bytearray()
                    def ensure_scan(need):
                        nonlocal scan_reserved
                        if need > scan_reserved:
                            scan_lease.add(need - scan_reserved, category='routing-diagnostic-decoder')
                            scan_reserved = need
                    def write(piece):
                        if not is_v2:
                            ensure_scan(65536 + 3 * (len(buf) + len(piece)))
                        buf.extend(piece)
                    for index in range(len(supports)):
                        if is_v2:
                            expected_len = int(identities[index].canonical_bytes)
                            ensure_scan(65536 + 3 * expected_len)
                        ref = view.support(index)
                        buf.clear()
                        ctx = ref if isinstance(ref, RecordRef) else nullcontext(ref)
                        with ctx:
                            if isinstance(ref, RecordRef):
                                ref._feed_json(write, raw=True, limit=expected_len if is_v2 else None)
                            else:
                                parts = _iter_ref(ref)
                                try:
                                    for piece in parts:
                                        write(piece)
                                finally:
                                    parts.close()
                        raw = bytes(buf)
                        buf.clear()
                        length = len(raw)
                        capacity = _decoded_json_capacity(raw)
                        del raw
                        self._compact_capacities.append(capacity)
                        self._compact_lengths.append(length)
                        size = 4096 + capacity
                        if size > largest:
                            largest, second = size, largest
                        elif size > second:
                            second = size
                        workspace = max(workspace, 65536 + 4 * length)
                    del buf
        else:
            for support in supports:
                # record() also inserts its issued identity outside the encoded body.
                capacity = support.decoded_capacity
                size = 4096+capacity
                if size > largest:
                    largest, second = size, largest
                elif size > second:
                    second = size
                workspace = max(workspace, _decode_workspace(support._json))
        arena.stack.enter_context(budget.reserve(largest+second,
            category='routing-diagnostic-graphs'))
        arena.stack.enter_context(budget.reserve(workspace,
            category='routing-diagnostic-decoder'))
        self._views = arena.stack.enter_context(RoutingViews(budget, intern=True))
        self._measure_lease = arena.stack.enter_context(_GrowingLease(budget))
        self._measure_capacity = 0
        self._handles, self._diagnostics = {}, {}

    def close(self):
        self._views.close()

    def project(self, support):
        # Full input dies in this helper before numerical integration starts;
        # the caller never keeps its frame-local reference alongside the view.
        if getattr(support, '_compact_ref', None) is not None:
            # Issued from a compact partition: retain DAG references and a handle.
            from atlas_tectonics._private.integration.geometry.partition_routing_patch import project_compact
            return project_compact(self, support)
        view = self._views.project(support.record())
        self._handles[support.support_id] = support
        return view

    def operands(self, supports):
        if self._compact_view is None:
            yield from supports
            return
        from atlas_tectonics._private.integration.geometry.partition_routing_patch import issue_compact_operand
        for index in range(len(supports)):
            yield issue_compact_operand(self._compact_view, index,
                self._compact_lengths[index],
                self._compact_capacities[index])

    def hold_measure(self, size):
        if size > self._measure_capacity:
            self._measure_lease.add(size-self._measure_capacity,
                category='routing-measure-decode')
            self._measure_capacity = size

    def measure_record(self, measure):
        self.hold_measure(4096+_measure_decode_size(measure))
        # Only one decoded row is current at a time: its caller packs what it
        # keeps, so this high-water capacity covers it. Decoder input is scoped
        # to this call on success; an escaping traceback retains its lease.
        decoder = ExitStack()
        try:
            decoder.enter_context(self._budget.reserve(_decode_workspace(measure._json),
                category='routing-measure-decoder'))
            value = measure.record()
        except BaseException:
            self._arena.stack.callback(decoder.close)
            raise
        else:
            decoder.close()
            return value

    def __contains__(self, key):
        return key in self._handles

    def __getitem__(self, key):
        compact = sys.modules.get('atlas_tectonics._private.integration.geometry.partition_routing_patch')
        if compact is not None and type(self._handles.get(key)) is compact.CompactSupport:
            return compact.diagnostic(self, key)
        if key not in self._diagnostics:
            self._diagnostics[key] = self._handles[key].record()
        return self._diagnostics[key]
