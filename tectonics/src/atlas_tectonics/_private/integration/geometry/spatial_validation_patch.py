"""Bounded compact inputs for the unchanged spatial acceptance equations.

Packed inputs expose their cells one charged row at a time. Larger objects
use lazy accessors while small fields can be exported whole.
"""
from collections.abc import Mapping
from contextlib import ExitStack, contextmanager, nullcontext
import gc
import json
import re

from atlas_tectonics._private.codecs.compact_contracts import ContractError
from atlas_tectonics._private.codecs.record_views import RecordRef
from atlas_tectonics._private.codecs import record_views as _RV
from atlas_shared.execution.budgets import MemoryLimitError

_GRAPH_FIELDS = frozenset(('graph', 'spatial_graph', 'finite_proposal', 'joined_heat_plan'))

# Streamed exact containers (r2). Objects named here, when their canonical
# logical width exceeds LAZY_MIN_BYTES, are never exported whole: the native
# equations read scalars, bounded small fields, single vector elements and
# one bounded vector at a time. Smaller objects keep the exact r1 whole export.
# Every decode is booked on the run's budget before it is allocated.
_LAZY_FIELDS = frozenset(('transport', 'dual_measure_audit', 'stocks'))
LAZY_MIN_BYTES = 65536
VECTOR_MIN_BYTES = 4096
VECTOR_WHOLE_BYTES = 512 << 10
KEYED_OBJECT_KEYS = 256
_STRING = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"')
_TOKEN = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"|[\[\]{},]')
_STRIP = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*"')
_NUMBER = re.compile(rb'-?[0-9][0-9.eE+-]*')


def is_state_record(value):
    if type(value) is dict:
        return True
    from atlas_tectonics._private.integration.geometry.spatial_records_patch import _OwnedDict
    from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import _LogicalRecord
    if type(value) is _OwnedDict:
        if not value._owners:
            return False
        for owner in value._owners:
            owner.value  # Closed backing must refuse before native validation.
        return True
    return type(value) is _LogicalRecord and value._allocation._guard is not None


def _reference(value):
    return value.ref if isinstance(value, _Object) else value


class _Object:
    """Validator-local, non-Mapping accessor; no keys/items/full decode API.

    Only the finite set of fields explicitly requested by the native validator
    is retained. Its scope owns every exported value until that validator ends.
    Cells use a separate row lifetime and are never cached as decoded lists.
    """
    def __init__(self, ref, stack):
        self.ref, self.stack, self.cache = ref, stack, {}

    def __contains__(self, key):
        try:
            child = self.ref.field(key)
        except KeyError:
            return False
        child.close()
        return True

    def __getitem__(self, key):
        if key in self.cache:
            return self.cache[key]
        child = self.ref.field(key)
        self.stack.enter_context(child)
        value = self._convert(key, child)
        self.cache[key] = value
        return value

    def _convert(self, key, child):
        kind = child.kind
        if key in _GRAPH_FIELDS and kind == 'object':
            return _Object(child, self.stack)
        if key == 'cells' and kind == 'array':
            return _Rows(child)
        # Subclasses outside this module (live_spatial_patch) keep the r1
        # whole-field exports their own consumers expect.
        if (type(self) is _Object and key in _LAZY_FIELDS and kind == 'object' and
                child._logical_length() > LAZY_MIN_BYTES):
            return _Lazy(child, self.stack)
        return self._export(child)

    def _export(self, child):
        owned = child.scalar() if child.kind == 'scalar' else child.export()
        self.stack.enter_context(owned)
        return owned.value

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default


class _Rows:
    """Reiterable row source with at most one decoded row in flight."""
    def __init__(self, ref):
        self.ref = ref

    def __len__(self):
        return self.ref.size

    def __iter__(self):
        with self.ref.iter_rows(max_rows=1) as stream:
            for block in stream:
                with block:
                    row = block.value[0]
                    try:
                        decoded = row.export()
                        # A caller's loop variable (including a failed
                        # traceback) owns the decoded row beyond generator
                        # resumption. Never credit that backing at yield end.
                        value = _OwnedRow(decoded.value, decoded)
                        yield value
                        value = decoded = None
                    finally:
                        row.close()


class _OwnedRow(dict):
    def __init__(self, value, owner):
        super().__init__(value)
        self._owned = owner


class _Lazy(_Object):
    """Streamed exact object (r2) for transport, dual audits and stocks.

    It answers the read protocol the unchanged native equations use on these
    containers: item access, get/in, len, iteration, keys/values/items and
    exact equality with dictionaries or other streamed objects (Python dict
    semantics, never canonical-byte shortcuts). Large child objects stay
    streamed, large arrays become _Vector, small fields are bounded exports
    owned by the validator scope. Objects with many keys are read one decoded
    entry at a time from their canonical stream.
    """
    __hash__ = None

    def __init__(self, ref, stack):
        super().__init__(ref, stack)
        self._names = None

    def _convert(self, key, child):
        kind = child.kind
        if kind == 'object' and child._logical_length() > LAZY_MIN_BYTES:
            return _Lazy(child, self.stack)
        # Two-element arrays are exact rational pairs, which native decoders
        # (_q) require as plain lists, so they are always exported.
        if kind == 'array' and child.size > 2 and child._logical_length() > VECTOR_MIN_BYTES:
            return _Vector(child)
        return self._export(child)

    def __len__(self):
        return self.ref.size

    def _keyed(self):
        return self.ref.size <= KEYED_OBJECT_KEYS

    def _key_names(self):
        if self._names is None:
            owned = self.ref.keys()
            self.stack.enter_context(owned)
            self._names = owned.value
        return self._names

    def keys(self):
        if self._keyed():
            return iter(self._key_names())
        return (key for key, _ in _object_entries(self.ref))

    __iter__ = keys

    def items(self):
        if self._keyed():
            return ((key, self[key]) for key in self._key_names())
        return _object_entries(self.ref)

    def values(self):
        return (value for _, value in self.items())

    def __eq__(self, other):
        if isinstance(other, _Lazy):
            if len(self) != len(other):
                return False
            if self._keyed():
                names = self._key_names()
                # Both inventories are canonical (sorted), so equal key sets
                # are equal tuples; values compare with dict semantics.
                return names == other._key_names() and all(_equal(self[k], other[k]) for k in names)
            # Entry streams are always consumed to their end (see _object_entries).
            result = True
            for a, b in zip(self.items(), other.items(), strict=True):
                result = result and a[0] == b[0] and _equal(a[1], b[1])
            return result
        if isinstance(other, dict):
            if len(self) != len(other):
                return False
            result = True
            for key, value in self.items():
                result = result and key in other and _equal(value, other[key])
            return result
        return NotImplemented

    def __ne__(self, other):
        result = self.__eq__(other)
        return result if result is NotImplemented else not result


class _Vector:
    """Streamed exact array (r2): len, single-element reads, bounded iteration.

    An element read decodes one element; iteration decodes the whole vector
    once (above VECTOR_WHOLE_BYTES logical bytes it reads element by element). Decoded values are plain JSON values;
    values a native equation keeps belong to that equation's own workspace.
    """
    __hash__ = None

    def __init__(self, ref):
        self.ref = ref

    def __len__(self):
        return self.ref.size

    def __getitem__(self, index):
        size = self.ref.size
        position = index+size if index < 0 else index
        if not 0 <= position < size:
            raise IndexError('list index out of range')
        child = self.ref.at(position)
        try:
            owned = child.scalar() if child.kind == 'scalar' else child.export()
        finally:
            child.close()
        value = owned.value
        owned.close()
        return value

    def __iter__(self):
        if self.ref._logical_length() > VECTOR_WHOLE_BYTES:
            for position in range(self.ref.size):
                yield self[position]
            return
        owned = self.ref.export()
        try:
            yield from owned.value
        finally:
            owned.close()

    def __eq__(self, other):
        if isinstance(other, (_Vector, list)):
            return len(self) == len(other) and all(
                _equal(a, b) for a, b in zip(self, other, strict=True))
        return NotImplemented

    def __ne__(self, other):
        result = self.__eq__(other)
        return result if result is NotImplemented else not result


def _equal(left, right):
    """Python equality where either side may be a streamed container."""
    if isinstance(left, (_Lazy, _Vector)):
        result = left.__eq__(right)
    elif isinstance(right, (_Lazy, _Vector)):
        result = right.__eq__(left)
    else:
        return left == right
    return False if result is NotImplemented else result


def _decoded_estimate(raw):
    """Admission for json.loads of one canonical ASCII entry, before decoding.

    Counted from syntax (CPython 3.12): 56 B per string plus its characters,
    16 B per escaped code unit (wider string headers), 96 B per list, 232 B per
    object plus 64 B per member, 9 B per element slot, 40 B per number plus its
    digits. Measured against tracemalloc in test_wp6_streamed_validation.
    """
    stripped, strings = _STRIP.subn(b'', raw)
    numbers = _NUMBER.findall(stripped)
    slots = stripped.count(b',')+stripped.count(b'[')+stripped.count(b'{')
    return (4096+56*strings+(len(raw)-len(stripped))+16*raw.count(b'\\u')+
            96*stripped.count(b'[')+232*stripped.count(b'{')+64*stripped.count(b':')+
            9*slots+sum(40+len(n) for n in numbers))


def _value_end(text, start):
    """Index of the ',' or '}' ending the value at start, or None if incomplete."""
    depth, last = 0, start
    for match in _TOKEN.finditer(text, start):
        if '"' in text[last:match.start()]:
            return None  # an unterminated string continues in a later chunk
        token, last = match.group(), match.end()
        if token[0] == '"':
            continue
        if token in '[{':
            depth += 1
        elif token in ']}':
            if not depth:
                return match.start()
            depth -= 1
        elif not depth:
            return match.start()
    return None


def _object_entries(ref):
    """Decoded (key, value) entries of a canonical object, one at a time.

    The text buffer holds at most one entry plus one stream chunk. Buffer and entry decode are charged to the
    run budget before allocation; an entry's charge is held while it is
    yielded and released when the consumer advances.
    """
    from atlas_tectonics._private.codecs.record_tables import Scratch
    budget = ref.scope.run_budget
    text, at, done, scratch = '', 0, False, None
    with ref.iter_json() as stream:
        blocks = iter(stream)

        def fill():
            nonlocal text, at, done, scratch
            if done:
                return False
            for block in blocks:
                with block:
                    rest = text[at:]
                    scratch = None
                    scratch = Scratch(budget, 4096+2*(len(rest)+len(block.value)))
                    text, at = rest+block.value.decode('ascii'), 0
                return True
            done = True
            return False

        while not text and fill():
            pass
        at, first = 1, True
        while True:
            while at >= len(text):
                if not fill():
                    raise ContractError('streamed object ended inside an entry')
            if first and text[at] == '}':
                return
            first = False
            while True:
                key = _STRING.match(text, at)
                end = (_value_end(text, key.end()+1) if key is not None and key.end() < len(text)
                       else None)
                if end is not None:
                    break
                if not fill():
                    raise ContractError('streamed object entry is incomplete')
            if text[key.end()] != ':' or text[end] not in ',}':
                raise ContractError('streamed object entry is not canonical')
            key_raw, value_raw, separator = key.group(), text[key.end()+1:end], text[end]
            held = Scratch(budget, _decoded_estimate((key_raw+value_raw).encode('ascii')))
            name, value = json.loads(key_raw), json.loads(value_raw)
            at = end+1
            yield name, value
            del name, value, held
            if separator == '}':
                # Finish the canonical stream so composed child streams close
                # in order (an abandoned stream is only retired by GC).
                for block in blocks:
                    with block:
                        if block.value:
                            raise ContractError('streamed object has trailing bytes')
                return


def copy_row(value, **changes):
    if type(value) is not _OwnedRow:
        return dict(value, **changes)
    from atlas_tectonics._private.codecs.content_cache import ChargeSpec
    with value._owned.scope.reserve(ChargeSpec('spatial-row-copy', 4096+256*(len(value)+len(changes))),
                                   required=True) as reservation:
        owner = reservation.commit(None, dependencies=(value._owned,))
    return _OwnedRow(dict(value, **changes), owner)


def rows(value):
    return _Rows(value) if isinstance(value, RecordRef) else value


class _AppendedRows:
    def __init__(self, original):
        self.original, self.added = rows(original), []

    def append(self, row):
        self.added.append(row)

    def __len__(self):
        return len(self.original)+len(self.added)

    def __iter__(self):
        yield from self.original
        yield from self.added


def appendable_rows(value):
    return _AppendedRows(value) if isinstance(value, RecordRef) else list(value)


# D1-B: an interval's carried start holds an index of
# its compact rows, never every decoded row at once. Interval two carries about
# 3,388 rows; held together with honest row booking (about 98 KB each) they book
# about 333 MB against the 256 MiB retained scope while real memory is about
# 60 MB, and interval three exceeds the scope even with exact booking. Index
# booking per entry (CPython 3.12, checked against tracemalloc in
# test_d1b_carried_start): the key string's object header (49 B), its integer
# position (28 B) and a string-keyed dict slot with its index bytes at their
# largest just after a resize (about 34 B measured, 48 B booked), plus the
# key's canonical length. A carried entry books only a slot: its key string
# and position are shared with the geometry mapping and the start index. Both
# indexes stay well under 1 MB at interval two.
_INDEX_FIXED = 4096
_INDEX_ROW = 128
_CARRIED_ROW = 48
_MISSING = object()


def _key_value(field):
    """The exact decoded key: a scalar, or a container that the index then refuses."""
    owned = field.scalar() if field.kind == 'scalar' else field.export()
    with owned:
        return owned.value


# S3 (backlog item 12): a carried row read by item exports only
# the fields read. The owner's close_graph reads one field of every carried row
# per pass (volume_m3; geometry_volume_error_m3; exact[name]) and its transport
# reads prior rows' volume_m3, while a whole-row export decodes every field
# (IV1: 0.253 ms a row; volume_m3 alone 0.126 ms, exact[name] 0.186 ms). get()
# keeps the whole row: transport reads a row's volume and all of its exact
# values, which one whole export serves more cheaply than single fields.
_ROW_FIELDS = frozenset(('volume_m3', 'geometry_volume_error_m3'))


def _field_value(field):
    """One field's exact decoded value; _LazyRow._field answers a budget refusal with the whole row (r3)."""
    owned = field.scalar() if field.kind == 'scalar' else field.export()
    with owned:
        return owned.value


class _LazyRow(Mapping):
    """A carried row read by item: single-field exports, else the whole row (S3).

    row['volume_m3'] and row['geometry_volume_error_m3'] export that field
    alone, and row['exact'][name] exports exact.<name> alone. Each returns the
    value the whole-row export holds there (the same canonical bytes through
    the same JSON decode). When a field is absent, exact is not an object or
    any budget of the field path refuses (r3), the whole row answers, so the
    value or error is the whole row's. A single field therefore answers wherever the whole row answers, with
    the same value. It may answer where only the whole row's own work refuses:
    its larger booking, or decoding a field this read does not touch (the packer
    refuses such values, and issue and restore export whole rows first). Every
    other read (another key, get,
    membership, iteration, length, views, equality, repr) exports the whole
    row once, exactly as before S3 (copy_row for a carried child), and later
    reads use it, so its types, booking and errors are unchanged.
    """
    __slots__ = ('_at', '_child', '_start', '_whole')

    def __init__(self, start, at, child=_MISSING):
        self._start, self._at, self._child, self._whole = start, at, child, None

    def _row(self):
        if self._whole is None:
            whole = self._start._row(self._at)
            self._whole = whole if self._child is _MISSING else copy_row(whole, cell_id=self._child)
        return self._whole

    def _field(self, name, inner=None):
        """row[name], or row[name][inner], from that field alone; _MISSING if the whole row must answer.

        r3: a budget refusal anywhere on this path (the key search's scratch, the holders, the field's own charge or export) is
        answered by the whole row. r4: the with blocks release their bookings,
        but on a sealed segment a failed chunk read keeps its leases on the
        error, in a reference cycle (integration_spatial_transport._workspace),
        until a collection. One runs once the error is unreachable, so the whole
        row then answers or refuses with exactly the base's budget
        (CompactRecord._validate's pattern). Only a budget refusal pays for it.
        """
        try:
            with self._start._cells.at(self._at) as row, ExitStack() as stack:
                try:
                    field = stack.enter_context(row.field(name))
                    if inner is not None:
                        if field.kind != 'object':
                            return _MISSING
                        field = stack.enter_context(field.field(inner))
                except KeyError:
                    return _MISSING
                return _field_value(field)
        except MemoryLimitError:
            pass  # answered below, once the error and its cycle are unreachable
        gc.collect()
        return _MISSING

    def __getitem__(self, name):
        if self._whole is None and type(name) is str:
            if name in _ROW_FIELDS:
                value = self._field(name)
                if value is not _MISSING:
                    return value
            elif name == 'exact':
                return _LazyExact(self)
        return self._row()[name]

    def get(self, name, default=None):
        return self._row().get(name, default)

    def __contains__(self, name):
        return name in self._row()

    def __iter__(self):
        return iter(self._row())

    def __reversed__(self):
        return reversed(self._row())

    def __len__(self):
        return len(self._row())

    def keys(self):
        return self._row().keys()

    def items(self):
        return self._row().items()

    def values(self):
        return self._row().values()

    def __eq__(self, other):
        return self._row() == (other._row() if type(other) is _LazyRow else other)

    def __repr__(self):
        return repr(self._row())


class _LazyExact(Mapping):
    """row['exact'] of a _LazyRow: [name] exports exact.<name> alone; any other read is the whole row's."""
    __slots__ = ('_parent',)

    def __init__(self, parent):
        self._parent = parent

    def _exact(self):
        return self._parent._row()['exact']

    def __getitem__(self, name):
        if self._parent._whole is None and type(name) is str:
            value = self._parent._field('exact', name)
            if value is not _MISSING:
                return value
        return self._exact()[name]

    def get(self, name, default=None):
        return self._exact().get(name, default)

    def __contains__(self, name):
        return name in self._exact()

    def __iter__(self):
        return iter(self._exact())

    def __reversed__(self):
        return reversed(self._exact())

    def __len__(self):
        return len(self._exact())

    def keys(self):
        return self._exact().keys()

    def items(self):
        return self._exact().items()

    def values(self):
        return self._exact().values()

    def __eq__(self, other):
        return self._exact() == (other._exact() if type(other) is _LazyExact else other)

    def __repr__(self):
        return repr(self._exact())


class _StartRows(Mapping):
    """Exact lazy mapping of compact carried rows by cell id (D1-B).

    Keys keep the native comprehension's order and duplicate rule (a key keeps
    its first position and the last row wins). A row is exported with _Rows's
    row export only when its value is read, and released when its
    reader drops it; membership, length and key iteration never decode a row.
    S3: an item read returns a _LazyRow, which exports only the fields read;
    get() returns the whole row as before.
    Only the index is held, booked on the retained scope before it is built.
    """
    __slots__ = ('_cells', '_index', '_owned')

    def __init__(self, cells):
        from atlas_tectonics._private.codecs.content_cache import ChargeSpec
        size, text = cells.size, 0
        for at in range(size):
            with cells.at(at) as row, row.field('cell_id') as field:
                text += field._logical_length()
        with cells.scope.reserve(ChargeSpec('spatial-start-index', _INDEX_FIXED+_INDEX_ROW*size+text),
                                 required=True) as reservation:
            self._owned = reservation.commit(None)
        index = {}
        for at in range(size):
            with cells.at(at) as row, row.field('cell_id') as field:
                index[_key_value(field)] = at
        self._cells, self._index = cells, index

    def _row(self, at):
        with self._cells.at(at) as row:
            decoded = row.export()
        return _OwnedRow(decoded.value, decoded)

    def __getitem__(self, key):
        return _LazyRow(self, self._index[key])

    def get(self, key, default=None):
        # Never Mapping.get: a KeyError raised while decoding a present row must
        # propagate, not read as an absent carried cell.
        at = self._index.get(key, _MISSING)
        return default if at is _MISSING else self._row(at)

    def __contains__(self, key):
        return key in self._index

    def __iter__(self):
        return iter(self._index)

    def __len__(self):
        return len(self._index)


class _CarriedRows(Mapping):
    """Exact identity transfer: child cell id -> its parent row renamed (D1-B).

    Only the child's parent position is recorded; each read exports the parent
    row and returns copy_row(row, cell_id=child), equal to the native
    dict(old, cell_id=child). Insertion order is the native carried order.
    S3: an item read returns a _LazyRow of the parent's position; its whole
    row (any read other than a single field) is that copy_row.
    """
    __slots__ = ('_owned', '_parents', '_start')

    def __init__(self, start):
        from atlas_tectonics._private.codecs.content_cache import ChargeSpec
        # A one-to-one identity carries each parent at most once.
        with start._cells.scope.reserve(ChargeSpec('spatial-carried-index',
                                                   _INDEX_FIXED+_CARRIED_ROW*len(start)),
                                        required=True) as reservation:
            self._owned = reservation.commit(None)
        self._start, self._parents = start, {}

    def _carry(self, child, parent):
        self._parents[child] = self._start._index[parent]

    def __getitem__(self, child):
        return _LazyRow(self._start, self._parents[child], child)

    def get(self, child, default=None):
        at = self._parents.get(child, _MISSING)
        return default if at is _MISSING else copy_row(self._start._row(at), cell_id=child)

    def __contains__(self, child):
        return child in self._parents

    def __iter__(self):
        return iter(self._parents)

    def __len__(self):
        return len(self._parents)


class _LineageRow:
    """A carried parent as the identity check reads it: one exported field (D1-B).

    _carried_start_cells reads only a parent's source_key before carry() keeps
    the parent's position, so a compact start exports that field alone instead
    of the whole row (a whole-row export rebuilds every node's canonical bytes,
    about 1 ms for an interval-1 row).
    """
    __slots__ = ('_at', '_cells')

    def __init__(self, cells, at):
        self._cells, self._at = cells, at

    def __getitem__(self, name):
        with self._cells.at(self._at) as row, row.field(name) as field:
            return _key_value(field)


def lineage_row(previous, parent):
    """The carried parent for the lineage check (None when absent)."""
    if type(previous) is _StartRows:
        at = previous._index.get(parent, _MISSING)
        return None if at is _MISSING else _LineageRow(previous._cells, at)
    return previous.get(parent)


def start_rows(cells):
    """Carried start rows: an index over compact cells (D1-B), else the native comprehension."""
    ref = cells.ref if type(cells) is _Rows else cells
    if isinstance(ref, RecordRef):
        return _StartRows(ref)
    return {row['cell_id']: row for row in cells}


def carried_rows(previous):
    return _CarriedRows(previous) if type(previous) is _StartRows else {}


def carry(carried, child, parent, old):
    """One exact identity child; a compact start keeps only its parent's position."""
    if type(carried) is _CarriedRows:
        carried._carry(child, parent)
    else:
        carried[child] = copy_row(old, cell_id=child)


@contextmanager
def access(*values):
    """Explicit lifetime for requested scalars/fields, never a whole graph."""
    stack = ExitStack()
    converted = tuple(_Object(v, stack) if isinstance(v, RecordRef) else v for v in values)
    try:
        yield converted[0] if len(converted) == 1 else converted
    except BaseException:
        # The failing validation frame can retain raw decoded fields. Keep
        # callbacks/owners reachable through its accessor and this traceback;
        # GC retires them only once the exception is no longer retained.
        raise
    else:
        for value in converted:
            if isinstance(value, _Object) and value.stack is stack:
                value.cache.clear()
        stack.close()


@contextmanager
def transport_access(graph, result):
    """The sole native transport boundary, charged before decoding."""
    ref = _reference(result)
    stack = ExitStack()
    try:
        if isinstance(result, _Lazy):
            pass  # Already streamed and owned by the caller's validator scope.
        elif isinstance(ref, RecordRef) and ref.kind == 'object' and ref._logical_length() > LAZY_MIN_BYTES:
            result = _Lazy(ref, stack)
        elif isinstance(ref, RecordRef):
            owned = stack.enter_context(ref.export())
            result = owned.value
        graph = stack.enter_context(access(graph))
        yield graph, result
    except BaseException:
        raise
    else:
        stack.close()


def identity(value, ordinary_hash):
    ref = _reference(value)
    return ref.identity().sha256 if isinstance(ref, RecordRef) else ordinary_hash(value)


_CONTENT_IDS = {}  # byte identity -> content identity of a packed record; the content form is a function of the bytes


def content_identity(value, ordinary_hash):
    """E-22: a quoted spatial identifier from the record's content form (reuse.content_record). A packed record is
    streamed (record_views.feed_without), same bytes and refusals, once per byte identity; ordinary_hash hashes a
    plain content record."""
    from hashlib import sha256
    from atlas_tectonics.integration.reuse import _CODE_FIELDS, content_record
    ref = _reference(value)
    if not isinstance(ref, RecordRef):
        return ordinary_hash(content_record(value))
    key = ref.identity().sha256
    known = _CONTENT_IDS.get(key)
    if known is None:
        digest = sha256()
        with ref.borrow() as root:
            _RV.feed_without((digest,), root, {}, code=_CODE_FIELDS)
        if len(_CONTENT_IDS) >= 256:  # bounded: a few graphs per interval are live at once
            _CONTENT_IDS.pop(next(iter(_CONTENT_IDS)))
        known = _CONTENT_IDS[key] = digest.hexdigest()
    return known


def codec_scope(value, budget, cancel, ordinary_codec):
    return nullcontext() if isinstance(_reference(value), RecordRef) else ordinary_codec(
        value, budget=budget, cancel=cancel)
