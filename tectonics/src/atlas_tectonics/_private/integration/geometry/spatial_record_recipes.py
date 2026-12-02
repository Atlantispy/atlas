"""Step 8: spatial publication by reference; live records are never re-imported.

The WP5 bundle packs every sibling row into one new codec DAG. Rows that
borrow live compact records (graph, transport, finite proposal, state cells)
were imported into that DAG while their holders stayed live: a second copy in
memory and a builder pass over the whole borrowed size. Instead:

- each distinct backing CompactRecord that a row borrows beyond a small bound
  is published once, as its own direct segment, straight from its existing
  columns (no builder; the segment backend streams 64 KiB blocks);
- native fields and small borrowed pieces still go into one small bundle DAG;
- each such kind's descriptor carries a bounded recipe naming segment nodes and
  the object overlays that reassemble its exact logical record.

Publication proves each recipe by rebuilding it over the very columns it will
persist and comparing the streamed bytes with an independent stream of the
original value. Readers rebuild over authenticated segments and prove each
kind's identity before returning it. Old readers refuse the new descriptor
schema (v1 requires its three fields) and the direct segment schema.
"""
import json
from hashlib import sha256

from atlas_tectonics._private.codecs.compact_contracts import ContractError, SegmentRef
from atlas_tectonics._private.codecs.record_tables import SCHEMA as CODEC_SCHEMA
from atlas_tectonics._private.codecs.record_tables import (
    CHUNK,
    MAX_DEPTH,
    Scratch,
    _SURROGATE_PAIR,
    canonical,
    string_parts,
)
from atlas_tectonics._private.codecs.record_views import (
    CompactRecord,
    LogicalExchange,
    LogicalRecord,
    RecordRef,
    _ObjectRecordRef,
)
from atlas_tectonics._private.codecs.segment_store import SegmentBackend
from atlas_tectonics.integration.resources import require as _require

REF_V2 = 'atlas.spatial-record-ref.v2'
DIRECT_SCHEMA = 'atlas.spatial-record-direct.v1'
SMALL_IMPORT_BYTES = 4 << 20
MAX_IMPORT_BYTES = 32 << 20
MAX_RECIPE_DEPTH = 32
MAX_RECIPE_NODES = 1024
MAX_DESCRIPTOR_BYTES = 32 << 10
MAX_SEGMENTS = 64
MAX_FRAGMENTS = 1024
# One bundle key holds every native fragment as a list, so the bundle's own
# record index stays one entry larger than the plain v1 kinds it carries.
FRAGMENTS = '~fragments'
_ORDINARY = (RecordRef, LogicalRecord, LogicalExchange)


def _leaf(value):
    return value


def borrowed_bytes(value, depth=0):
    """Logical bytes of borrowed compact content inside a row value."""
    if type(value) is _ObjectRecordRef:
        base, overlay, _, _, _, overrides = value._owner.value
        return sum(borrowed_bytes(item, depth+1)
                   for item in (base, overlay, *overrides.values()) if item is not None)
    if isinstance(value, RecordRef):
        return _leaf(value)._logical_length()
    if type(value) is dict:
        return sum(borrowed_bytes(item, depth+1) for item in value.values())
    if type(value) is list:
        return sum(borrowed_bytes(item, depth+1) for item in value)
    return 0


def needs_recipe(value):
    """Rows with no large borrowed content keep the unchanged v1 bundle field."""
    return borrowed_bytes(value) > SMALL_IMPORT_BYTES


def _uses_direct(node, views):
    tag = node[0]
    if tag == 'direct':
        return True
    if tag == 'ref':
        return id(node[1]._view) in views
    if tag == 'fragval':
        return False
    if tag == 'dict':
        return any(_uses_direct(child, views) for child in node[3].values())
    _, base, _, overlay, overrides = node
    if _uses_direct(base, views):
        return True
    if overlay is not None and _uses_direct(overlay, views):
        return True
    return overrides is not None and any(_uses_direct(child, views) for child in overrides.values())


class Planner:
    """Symbolic recipes; segment slots and node numbers are fixed after publish."""

    def __init__(self, scope):
        self.scope = scope
        self.fragments = []
        self.views = {}
        self.direct = []
        self.keep = []
        self.nodes = 0
        self.imported_bytes = 0

    def close(self):
        """Release field borrows taken while planning (fragments are dropped)."""
        for child in reversed(self.keep):
            child.close()
        self.keep.clear()
        self.fragments = []

    def _fragment(self, value):
        self.imported_bytes += borrowed_bytes(value)
        self.fragments.append(value)
        return ('fragment', len(self.fragments)-1)

    def _direct(self, ref):
        view = ref._view
        slot = self.views.get(id(view))
        if slot is None:
            slot = self.views[id(view)] = len(self.direct)
            self.direct.append(view)
        return ('direct', slot, ref.index)

    def _plan(self, value, depth=0, needed=None):
        """Plan only what the selected keys need (needed=None: the whole value).

        An overlay that hides keys (an exchange body without its graph and
        transport) must not drag the hidden records into its recipe: they
        would be published, referenced and re-validated for nothing.
        """
        self.nodes += 1
        if type(value) is _ObjectRecordRef:
            base, overlay, keys, overlay_keys, _, overrides = value._owner.value
            keys = tuple(key for key in keys if needed is None or key in needed)
            overrides = {key: child for key, child in overrides.items() if key in keys}
            from_overlay = set(keys) & set(overlay_keys) if overlay is not None else set()
            from_base = set(keys) - set(overrides) - from_overlay
            return ('overlay', self._plan(base, depth+1, from_base), keys,
                    self._plan(overlay, depth+1, from_overlay) if from_overlay else None,
                    {key: self._plan(child, depth+1) for key, child in overrides.items()} or None)
        if isinstance(value, RecordRef):
            _leaf(value)
            if needed is not None and value.kind == 'object':
                with value.keys(max_owned_bytes=MAX_DESCRIPTOR_BYTES) as names:
                    all_keys = names.value
                if set(needed) != set(all_keys):
                    # Select the needed fields one by one; the rest stays out.
                    selected = {}
                    for key in sorted(needed):
                        child = value.field(key)
                        self.keep.append(child)
                        selected[key] = self._plan(child, depth+1)
                    return ('overlay', ('fragval', {}), tuple(sorted(needed)), None, selected or None)
            if getattr(value, '_fields', None) is None:
                if value._logical_length() > SMALL_IMPORT_BYTES:
                    return self._direct(value)
                return ('ref', value)
            return ('fragval', value)
        if type(value) is dict and borrowed_bytes(value) > 0:
            native, subs = {}, {}
            for key, child in value.items():
                cb = borrowed_bytes(child)
                if cb > SMALL_IMPORT_BYTES or (cb > 0 and (isinstance(child, RecordRef) or type(child) is dict)):
                    subs[key] = self._plan(child, depth+1)
                else:
                    native[key] = child
            return ('dict', value, native, subs)
        return ('fragval', value)

    def resolve(self, node):
        """Resolve small RecordRefs against the complete selected direct views."""
        tag = node[0]
        if tag == 'direct':
            return node
        if tag == 'fragval':
            return self._fragment(node[1])
        if tag == 'ref':
            ref = node[1]
            if id(ref._view) in self.views:
                return self._direct(ref)
            return self._fragment(ref)
        if tag == 'dict':
            _, value, native, subs = node
            kept = dict(native)
            large = {}
            for key, sub in subs.items():
                if borrowed_bytes(value[key]) > SMALL_IMPORT_BYTES or _uses_direct(sub, self.views):
                    large[key] = self.resolve(sub)
                else:
                    kept[key] = value[key]
            if not large:
                return self._fragment(value)
            return ('overlay', self._fragment(kept), tuple(sorted(value)), None, large)
        _, base, keys, overlay, overrides = node
        return ('overlay', self.resolve(base), keys,
                None if overlay is None else self.resolve(overlay),
                None if overrides is None else {key: self.resolve(child) for key, child in overrides.items()})

    def recipe(self, value, depth=0, needed=None):
        return self.resolve(self._plan(value, depth=depth, needed=needed))


def wire(recipe, *, bundle_slot, direct_slots, fragment_nodes):
    tag = recipe[0]
    if tag == 'fragment':
        return {'node': [bundle_slot, fragment_nodes[recipe[1]]]}
    if tag == 'direct':
        return {'node': [direct_slots[recipe[1]], recipe[2]]}
    _, base, keys, overlay, overrides = recipe
    again = lambda part: wire(part, bundle_slot=bundle_slot, direct_slots=direct_slots,
                              fragment_nodes=fragment_nodes)
    return {'base': again(base), 'keys': list(keys),
            'overlay': None if overlay is None else again(overlay),
            'overrides': None if overrides is None else {k: again(v) for k, v in overrides.items()}}


def used_segments(recipe, found=None):
    found = set() if found is None else found
    if recipe[0] == 'fragment':
        found.add(('bundle',))
    elif recipe[0] == 'direct':
        found.add(('direct', recipe[1]))
    else:
        _, base, _, overlay, overrides = recipe
        for part in (base, overlay, *(overrides or {}).values()):
            if part is not None:
                used_segments(part, found)
    return found


def check_wire(recipe, segment_count, depth=0, budget=None):
    """Strict shape, before any record is built from an untrusted descriptor."""
    budget = [MAX_RECIPE_NODES] if budget is None else budget
    budget[0] -= 1


def build(recipe, records):
    """Caller-owned RecordRef/overlay over already authenticated records.

    A recipe that names a key its parts do not supply is refused here; one
    that names the wrong but well-formed node is refused by the identity
    comparison every caller makes before the result escapes.
    """
    if set(recipe) == {'node'}:
        slot, index = recipe['node']
        return RecordRef(records[slot], index)
    base = build(recipe['base'], records)
    overlay = None if recipe['overlay'] is None else build(recipe['overlay'], records)
    overrides = (None if recipe['overrides'] is None else
                 {key: build(child, records) for key, child in recipe['overrides'].items()})
    try:
        # The overlay borrows its parts; local carriers retire by reference count.
        return _ObjectRecordRef(base, fields=tuple(recipe['keys']), overlay=overlay, overrides=overrides)
    except KeyError as error:
        raise ContractError('record recipe names a key its parts do not supply') from error


def fragment_nodes(bundle, count):
    """Node index of each native fragment inside a packed or reopened bundle."""
    with bundle.root() as root, root.field(FRAGMENTS) as fragments:
        nodes = []
        for at in range(count):
            with fragments.at(at) as item:
                nodes.append(item.index)
        return nodes


def check_direct_metadata(segment, producer=None):
    """Authenticated root metadata only; never the payload columns."""
    row = segment._owner.value
    metadata = row['metadata']
    return metadata


def stream_identity(value, check, feed=None):
    digest, length = sha256(), 0
    with value.iter_json() as stream:
        for block in stream:
            with block:
                check()
                digest.update(block.value)
                length += len(block.value)
                if feed is not None:
                    feed(block.value)
    return {'bytes': length, 'sha256': digest.hexdigest()}


def _stream_value(value, *, scope, check, feed=None):
    """Zero-pack canonical JSON stream over dict / list / RecordRef."""
    budget = getattr(scope, 'run_budget', None)
    scratch = None if budget is None else Scratch(budget, 2*CHUNK+65536)
    digest, length = sha256(), 0
    buf = bytearray()

    def emit_chunk(raw):
        nonlocal length
        check()
        digest.update(raw)
        length += len(raw)
        if feed is not None:
            feed(raw)

    def flush():
        if buf:
            chunk = bytes(buf)
            buf.clear()
            emit_chunk(chunk)

    def write(data):
        n = len(data)
        if not n:
            return
        if len(buf)+n < CHUNK:
            buf.extend(data)
            return
        if not buf and n == CHUNK:
            emit_chunk(data if type(data) is bytes else bytes(data))
            return
        view = memoryview(data)
        at = 0
        while at < n:
            if buf:
                take = min(CHUNK-len(buf), n-at)
                buf.extend(view[at:at+take])
                at += take
                if len(buf) == CHUNK:
                    flush()
            elif n-at >= CHUNK:
                emit_chunk(bytes(view[at:at+CHUNK]))
                at += CHUNK
            else:
                buf.extend(view[at:])
                at = n

    def write_str(text):
        if len(text) <= 4096:
            raw = canonical(text)
            if b'\\ud' in raw and _SURROGATE_PAIR.search(text):
                raise ContractError('string does not round-trip through JSON (surrogate pair held as two code points)')
            write(raw)
            return
        if _SURROGATE_PAIR.search(text):
            raise ContractError('string does not round-trip through JSON (surrogate pair held as two code points)')
        # 4096 chars * <=12 ASCII bytes/char = <=49,152 B per chunk, bounded inside 2*CHUNK+65536 Scratch.
        for part in string_parts(text, 49152):
            write(part)

    def walk(node, depth):
        if isinstance(node, RecordRef):
            if node.kind != 'scalar':
                _require(depth < MAX_DEPTH, 'record nesting exceeds bound', ContractError)
            check()
            with node.iter_json() as stream:
                for block in stream:
                    with block:
                        check()
                        write(block.value)
            return
        kind = type(node)
        if kind is dict:
            _require(depth < MAX_DEPTH, 'record nesting exceeds bound', ContractError)
            check()
            for k in node:
                _require(type(k) is str, 'unsupported JSON-domain type; no coercion', ContractError)
            if not node:
                write(b'{}')
                return
            key_scratch = None if budget is None else Scratch(budget, 256+16*len(node))
            keys = sorted(node)
            write(b'{')
            for i, key in enumerate(keys):
                if i:
                    write(b',')
                write_str(key)
                write(b':')
                walk(node[key], depth+1)
            write(b'}')
            del keys, key_scratch
            return
        if kind is list:
            _require(depth < MAX_DEPTH, 'record nesting exceeds bound', ContractError)
            check()
            write(b'[')
            for i, item in enumerate(node):
                if i:
                    write(b',')
                walk(item, depth+1)
            write(b']')
            return
        if node is None:
            write(b'null')
        elif kind is bool:
            write(b'true' if node else b'false')
        elif kind is int:
            try:
                write(canonical(node))
            except ValueError as exc:
                raise ContractError('integer cannot use the unchanged legacy JSON profile') from exc
        elif kind is float:
            write(canonical(node))
        elif kind is str:
            write_str(node)
        else:
            raise ContractError('unsupported JSON-domain type; no coercion')

    walk(value, 0)
    flush()
    del scratch
    return {'bytes': length, 'sha256': digest.hexdigest()}


def value_identity(value, *, scope, check, record_schema='atlas.spatial-record-row.v1', feed=None):
    """Independent identity of an original row value, by its own objects; `feed` sees its bytes once."""
    from atlas_tectonics._private.integration import live_composite as LIVE
    if isinstance(value, RecordRef):
        if feed is None:
            seal = LIVE.root_seal(value)
            if seal is not None:
                value._live()
                check()
                identity, _ = seal
                return {'bytes': identity.canonical_bytes, 'sha256': identity.sha256}
        return stream_identity(value, check, feed)
    if not LIVE.has_ref(value):
        check()
        raw = canonical(value)
        if feed is not None:
            if len(raw) <= CHUNK:
                feed(raw)
            else:
                view = memoryview(raw)
                for at in range(0, len(raw), CHUNK):
                    check()
                    feed(bytes(view[at:at+CHUNK]))
        return {'bytes': len(raw), 'sha256': sha256(raw).hexdigest()}
    return _stream_value(value, scope=scope, check=check, feed=feed)


def publish_direct(store, view, *, producer, scope, cancel):
    """One existing record's exact columns as its own segment; no builder."""
    identity = view.identity()
    with view.metadata_bytes() as held:
        metadata = canonical({'schema': DIRECT_SCHEMA, 'codec': json.loads(held.value)})
    return SegmentBackend().publish(store, record_schema=identity.record_schema, identity=identity,
        metadata=metadata, arrays=view.array_sources, producer=producer,
        representation_profile=CODEC_SCHEMA, scope=scope, cancel=cancel)


def open_direct(segment, producer=None, check=lambda: None):
    """Authenticated direct segment metadata, then the exact validated record."""
    metadata = segment._owner.value['metadata']
    return CompactRecord.from_segment(segment, canonical(metadata['codec']), check=check)


def descriptor_wire(kind, identity, segments, recipe):
    compact = {'schema': REF_V2, 'segments': [ref.to_wire() for ref in segments], 'recipe': recipe}
    result = {**identity, 'compact': compact}
    return result


def parse_descriptor(value, kind):
    """(segments, recipe) for a v2 descriptor; strict and bounded."""
    compact = value['compact']
    segments = compact['segments']
    parsed = [SegmentRef.from_wire(item) for item in segments]
    return parsed, compact['recipe']


def is_v2(value):
    return (type(value) is dict and type(value.get('compact')) is dict and
            value['compact'].get('schema') == REF_V2)
