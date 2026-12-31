"""Reference-only spatial records; bounded explicit legacy-consumer exports.

One authenticated bundle owns the codec DAG. Per-kind references bind its
manifest index and keep the exact original canonical byte count and digest.
Publication checks authenticate manifests only; reopen also proves each used
logical child. Neither authentication stage silently substitutes for the other.
"""
from contextlib import contextmanager
from hashlib import sha256
import json


from atlas_shared.execution.budgets import MemoryLimitError
from atlas_tectonics._private.codecs.compact_contracts import ContractError, SegmentRef
from atlas_tectonics._private.codecs.content_cache import ChargeSpec
from atlas_tectonics._private.codecs.record_tables import RecordCodec, SCHEMA as CODEC_SCHEMA, canonical, Scratch
from atlas_tectonics._private.codecs.record_views import (CompactRecord, RecordRef, LogicalExchange, _metadata as codec_metadata,
                          _owned)
from atlas_tectonics._private.codecs.segment_store import SegmentBackend
from atlas_tectonics._private.integration.geometry import spatial_record_recipes as RECIPES
from atlas_tectonics._private.integration import width_gate as WG
from atlas_tectonics.integration.resources import require as _require


BUNDLE_SCHEMA = 'atlas.spatial-record-bundle.v1'
REFERENCE_SCHEMA = 'atlas.spatial-record-ref.v1'
# A recipe stores node numbers, so an equal bundle is only reused from the same packer.
COMPILED_PROFILE = CODEC_SCHEMA+'+compiled-order'
STATE_NAMES = ('schema', 'state_id', 'owner_id', 'funding_id', 'time_s', 'intervals',
               'parent_state_id', 'collar_state_id', 'support_id', 'trajectory_id',
               'grid_id', 'thermal_mesh_id')
EXCHANGE_NAMES = ('schema', 'result_id', 'state_id', 'owner_id', 'parent_state_id',
                  'collar_state_id', 'source_flow_stage_id', 'source_audit_id',
                  'spatial_graph_id', 'global_transport_id', 'joined_heat_id')
DIFFERENTIAL_NAMES = ('interval_id', 'parent_network_id', 'endpoint_network_id',
                      'start_time_s', 'end_time_s', 'trajectory_id', 'prior_trajectory_id')


def _scope(store, budget, scope=None):
    scope = getattr(store, 'scope', None) if scope is None else scope
    return scope


def _check(cancel):
    if cancel is not None:
        stopped = cancel.is_set() if hasattr(cancel, 'is_set') else cancel()
        _require(not stopped, 'compact record operation cancelled', ContractError)


def _producer(source_producer):
    return sha256(canonical(source_producer)).hexdigest()


def _descriptor(value, kind):
    compact = value['compact']
    return SegmentRef.from_wire(compact['segment'])


class _Text:
    """One bundle's growing canonical text and the reservations paying for it, dropped together."""
    def __init__(self, budget):
        self.budget, self.raw, self.leases, self.held = budget, bytearray(), [], 0

    def add(self, part):
        # The grown buffer with its spare room, beside the old one while it is copied.
        need = 9*(len(self.raw)+len(part))//4+1024
        if need > self.held:
            size = max(need-self.held, self.held//4, 1 << 20)
            self.leases.append((size, Scratch(self.budget, size)))
            self.held += size
        self.raw.extend(part)

    def trim(self):
        while self.held-self.leases[-1][0] >= 9*len(self.raw)//8+1024:
            self.held -= self.leases.pop()[0]

    def drop(self):
        self.raw = None
        self.leases.clear()


def _pack_text(rows, scanned, *, budget, scope, check):
    """Compiled pack of the rows' own canonical JSON, with the identities and widths read on the way.

    None without the compiled packer or without room for the text. Same logical record as pack_record;
    the packers number its nodes differently.
    """
    from atlas_tectonics._private.integration.geometry import exchange_record_patch as XP
    if XP._compiled_pack_bytes is None or scope is None:
        return None
    text = _Text(budget)
    identities, scans, packed = {}, {kind: WG.OptionalScan() for kind in scanned}, None
    try:
        for at, kind in enumerate(sorted(rows)):
            text.add((b',' if at else b'{')+canonical(kind)+b':')
            scan, row = scans.get(kind), rows[kind]

            def feed(part, scan=scan):
                text.add(part)
                if scan is not None:
                    scan.feed(part)
            # The bounded writers, not value_identity: that encodes a native row whole before it is paid for.
            identities[kind] = (RECIPES.stream_identity(row, check, feed) if isinstance(row, RecordRef) else
                                RECIPES._stream_value(row, scope=scope, check=check, feed=feed))
        text.add(b'}')
        text.trim()
        packed = XP._compiled_pack_bytes(text.raw, record_schema=BUNDLE_SCHEMA, scope=scope, check=check)[0]
    except MemoryLimitError:
        pass
    # The writer's frames form a cycle holding feed: empty the text now, not at the next collection.
    # Any other error keeps it paid for as long as its traceback lives.
    text.drop()
    return None if packed is None else (packed, identities, scans)


def publish_records(store, rows, *, budget, source_producer, scope=None, cancel=None):
    """Native rows share one bundle DAG; live compact records are not re-imported.

    Rows without large borrowed content keep the unchanged v1 bundle field, so
    their repeated subtrees still share nodes. A row borrowing a large live
    record (graph, transport, proposal, state cells) gets a v2 recipe: each
    distinct backing record is published once from its own columns, and only
    native fragments and small borrowed pieces enter the bundle builder. Each
    recipe is proved over the persisted columns against an independent stream
    of the original row before any descriptor is returned.
    """
    scope = _scope(store, budget, scope)
    check = lambda: _check(cancel)
    producer = _producer(source_producer)
    planner = RECIPES.Planner(scope)
    plain, planned = {}, {}
    for kind in sorted(rows):
        if RECIPES.needs_recipe(rows[kind]):
            planned[kind] = planner._plan(rows[kind])
        else:
            plain[kind] = rows[kind]
    recipes = {kind: planner.resolve(tree) for kind, tree in planned.items()}
    # Small borrowed rows still share one bundle with the natives.
    bundle_rows = dict(plain)
    if planner.fragments:
        bundle_rows[RECIPES.FRAGMENTS] = planner.fragments
    # Unit A: inside the producer's collect_proofs block on this store, each render also scans the widths.
    result, packed, bundle_ref, proofs = {}, None, None, WG.active(store)
    if bundle_rows:
        made = _pack_text(bundle_rows, () if proofs is None else plain, budget=budget, scope=scope, check=check)
        if made is not None:
            packed, identities, scans = made
        else:
            packed = RecordCodec().pack_record(bundle_rows, record_schema=BUNDLE_SCHEMA, scope=scope,
                                              check=check)
            root = packed.root()
            identities, scans = {}, {}
            for kind in sorted(bundle_rows):
                child = root.field(kind)
                if proofs is not None and kind in plain:
                    # The read path's feeding stream (open_records); the fragments row gets no scan.
                    scans[kind] = WG.OptionalScan()
                    identities[kind] = RECIPES.stream_identity(child, check, feed=scans[kind].feed)
                else:
                    identity = child.identity()
                    identities[kind] = dict(bytes=identity.canonical_bytes, sha256=identity.sha256)
                child.close()
            root.close()
        with packed.metadata_bytes() as held:
            metadata = canonical(dict(schema=BUNDLE_SCHEMA, codec=json.loads(held.value), records=identities))
            bundle_ref = SegmentBackend().publish(store, record_schema=BUNDLE_SCHEMA, identity=packed.identity(),
                metadata=metadata, arrays=packed.array_sources, producer=producer,
                representation_profile=CODEC_SCHEMA if made is None else COMPILED_PROFILE, scope=scope, cancel=cancel)
        result = {kind: dict(identities[kind], compact=dict(schema=REFERENCE_SCHEMA,
                  segment=bundle_ref.to_wire(), field=kind)) for kind in plain}
        for kind, scan in scans.items():
            proofs.enter(result[kind], identities[kind], scan)     # the descriptor the head stores
    direct_refs = [RECIPES.publish_direct(store, view, producer=producer, scope=scope, cancel=cancel)
                   for view in planner.direct]
    nodes = RECIPES.fragment_nodes(packed, len(planner.fragments)) if planner.fragments else []
    for kind, recipe in recipes.items():
        used = RECIPES.used_segments(recipe)
        order = ([('bundle',)] if ('bundle',) in used else []) + [
            ('direct', slot) for slot in range(len(direct_refs)) if ('direct', slot) in used]
        slots = {key: at for at, key in enumerate(order)}
        wire = RECIPES.wire(recipe, bundle_slot=slots.get(('bundle',)),
            direct_slots={key[1]: at for key, at in slots.items() if key[0] == 'direct'},
            fragment_nodes=nodes)
        segments = [bundle_ref if key == ('bundle',) else direct_refs[key[1]] for key in order]
        from atlas_tectonics._private.integration import live_composite as LIVE
        seal = None if proofs is None else LIVE.root_seal(rows[kind])
        row = rows[kind]
        graph = proofs.packed_graph if kind == 'graph' and proofs is not None else None
        if (graph is not None and type(row) is RecordRef and row._fields is None
                and graph[0]() is row._view and graph[1] == row.index):
            row._live()
            got, scan = graph[2:]
        elif seal is not None and seal[1] is not None:
            # Reuse the identity and widths of an exact sealed LiveRecord root.
            got = RECIPES.value_identity(row, scope=scope, check=check, feed=None)
            scan = seal[1]
        else:
            scan = None if proofs is None else WG.OptionalScan()
            got = RECIPES.value_identity(row, scope=scope, check=check, feed=None if scan is None else scan.feed)
        result[kind] = RECIPES.descriptor_wire(kind, got, segments, wire)
        if scan is not None:
            proofs.enter(result[kind], got, scan)
    planner.close()
    if packed is not None:
        packed.close()
    return result


def primary_segment(refs):
    """One published SegmentRef from a descriptor set, for sealing a fixture."""
    for kind in sorted(refs):
        compact = refs[kind]['compact']
        if compact.get('schema') == REFERENCE_SCHEMA:
            return SegmentRef.from_wire(compact['segment'])
    first = min(refs)
    return SegmentRef.from_wire(refs[first]['compact']['segments'][0])


def _bundle_metadata(segment, refs, source_producer=None):
    # The authenticated root owner already pays for the decoded manifest.
    # Borrow its bounded metadata rather than manufacture an unowned copy.
    metadata = segment._owner.value['metadata']
    scratch = Scratch(segment.scope.run_budget, 2 << 20)
    codec, _ = codec_metadata(canonical(metadata['codec']))
    for name in codec['arrays']:
        with segment.info.array(name):
            pass
    del scratch
    return metadata


def _split_refs(refs):
    """v1 bundle-field groups, and v2 (segments, recipe) per kind; both strict."""
    groups, recipes = {}, {}
    for kind, descriptor in refs.items():
        if RECIPES.is_v2(descriptor):
            recipes[kind] = RECIPES.parse_descriptor(descriptor, kind)
        else:
            ref = _descriptor(descriptor, kind)
            groups.setdefault(ref.to_json(), (ref, {}))[1][kind] = descriptor
    return groups, recipes


def verify_records(store, refs, *, budget, scope=None, cancel=None, source_producer=None):
    """Check descriptors, index and root bindings without opening payload arrays."""
    scope = _scope(store, budget, scope)
    groups, recipes = _split_refs(refs)
    for ref, selected in groups.values():
        segment = SegmentBackend().open(store, ref, scope=scope, cancel=cancel)
        _bundle_metadata(segment, selected, source_producer)
        segment.close()
    seen = set()
    for segments, _ in recipes.values():
        for ref in segments:
            if ref.to_json() in seen:
                continue
            seen.add(ref.to_json())
            segment = SegmentBackend().open(store, ref, scope=scope, cancel=cancel)
            if ref.identity.record_schema == BUNDLE_SCHEMA:
                _bundle_metadata(segment, {}, source_producer)
            segment.close()
    return True


class _Opened:
    """Each authenticated segment record is opened and validated once."""

    def __init__(self, store, scope, cancel, source_producer):
        self.store, self.scope, self.cancel = store, scope, cancel
        self.source_producer = source_producer
        self.records, self.metadata = {}, {}

    def record(self, ref, selected=None):
        """selected: v1 descriptors checked once against this bundle's index."""
        key = ref.to_json()
        if key in self.records and selected:
            _bundle_metadata(self.records[key]._columns.segment, selected, self.source_producer)
        if key not in self.records:
            segment = SegmentBackend().open(self.store, ref, scope=self.scope, cancel=self.cancel)
            check = lambda cancel=self.cancel: _check(cancel)
            if ref.identity.record_schema == BUNDLE_SCHEMA:
                metadata = _bundle_metadata(segment, selected or {}, self.source_producer)
                record = CompactRecord.from_segment(segment, canonical(metadata['codec']), check=check)
                with record.root() as root, root.keys():
                    pass
                self.metadata[key] = metadata
            else:
                producer = None if self.source_producer is None else _producer(self.source_producer)
                record = RECIPES.open_direct(segment, producer, check=check)
            # The record holds the segment as a paid dependency; the local
            # SegmentView carrier retires with this frame, as before.
            self.records[key] = record
        return self.records[key]


def _children(store, refs, *, budget, scope, cancel, source_producer, prove):
    """Authenticated children; prove=False leaves the logical proof to the caller.

    export_record and reopen_fresh_restart._proved_records pass prove=False:
    each one's single stream proves the same exact bytes and length against
    the same authenticated descriptor before any decoded value escapes
    (x-mesh-cert, M17; repeat fix K12).

    Inside the reader's collect_proofs block on this store, prove=True streams
    scan the widths and enter each record's identity for the identity pass to
    adopt instead of decoding it a second time (I1). Outside a collector,
    neither groups nor recipes stream or scan here.
    """
    scope = _scope(store, budget, scope)
    groups, recipes = _split_refs(refs)
    opened = _Opened(store, scope, cancel, source_producer)
    roots, children = [], {}
    proofs = WG.active(store) if prove else None
    for ref, selected in groups.values():
        record = opened.record(ref, selected)
        # Children borrow from this root, so it stays open with them.
        root = record.root()
        roots.append(root)
        for kind, descriptor in selected.items():
            child = root.field(kind)
            if proofs is not None:
                scan = WG.OptionalScan()
                identity = RECIPES.stream_identity(child, lambda: _check(cancel), feed=scan.feed)
                proofs.enter(descriptor, identity, scan)
            children[kind] = child
    for kind, (segments, recipe) in recipes.items():
        child = RECIPES.build(recipe, [opened.record(ref) for ref in segments])
        if proofs is not None:
            scan = WG.OptionalScan()
            identity = RECIPES.stream_identity(child, lambda: _check(cancel), feed=scan.feed)
            proofs.enter(refs[kind], identity, scan)
        children[kind] = child
    return roots, children


@contextmanager
def open_records(store, refs, *, budget, scope=None, cancel=None, source_producer=None, prove=True):
    """Yield owned references. prove=False leaves each logical proof to the caller, as in _children."""
    _roots, children = _children(store, refs, budget=budget, scope=scope, cancel=cancel,
                                 source_producer=source_producer, prove=prove)
    # Tracebacks and intentionally retained native-state borrows keep their
    # paid owners. Dropping the local carriers retires backing through GC;
    # forcing close would invalidate an adopted cells child.
    yield children
    # Native state adoption may retain cells by borrow. Its view keeps both
    # CompactRecord and SegmentView alive and paid; forced close here would
    # invalidate a deliberately retained successor state.


def _decode_charge(raw):
    """Upper bound of json.loads(raw) objects and buffers (CPython 3.12, 64-bit).

    Counted with C-speed byte counts over the authenticated canonical bytes
    (characters inside strings only over-count). Every value or key follows
    the document start or one of '[', '{', ',', ':'. Per structure: str
    header <= 64 B (41 ASCII, 57+kind wide, allocator rounding) plus its
    characters (<= 1 B per raw byte without \\u escapes, else <= 4 B); any
    other scalar <= 32 B plus <= 1 B per digit; a list <= 128 B plus 9 B per
    slot (append over-allocation); a dict <= 232 B plus 60 B per entry, 30 B
    per entry for the one transient resize table and 70 B per entry for the
    decoder's key memo. Buffers: the raw bytearray and json's str copy (2n),
    and one escaped-string writer (<= the string payload). 64 KiB fixed slack.
    """
    n = len(raw)
    strings = raw.count(b'"')//2
    objects, arrays = raw.count(b'{'), raw.count(b'[')
    commas, colons = raw.count(b','), raw.count(b':')
    values = 1+arrays+objects+commas+colons
    payload = n if b'\\u' not in raw else 4*n
    escaped = payload if b'\\' in raw else 0
    return (65536+2*n+payload+escaped+64*strings+32*values+128*arrays+9*(arrays+commas)+
            232*(objects+1)+160*colons)


def _export_once(child, descriptor, check):
    """Stream the record once into a paid buffer and decode those bytes (M17).

    A structural export would walk the compact DAG through per-node paid references.
    """
    size = descriptor['bytes']
    scratch = Scratch(child.scope.run_budget, 65536+size)
    raw = bytearray(size)
    length = 0
    with child.iter_json() as stream:
        for block in stream:
            with block:
                check()
                part = block.value
                raw[length:length+len(part)] = part
                length += len(part)
    charge = _decode_charge(raw)
    owned = _owned(child.scope, charge, lambda data=raw: json.loads(data), 'record-export')
    del raw, scratch
    return owned


@contextmanager
def export_record(store, descriptor, kind, *, budget, scope=None, cancel=None, source_producer=None):
    _roots, records = _children(store, {kind: descriptor}, budget=budget, scope=scope, cancel=cancel,
                                source_producer=source_producer, prove=False)
    with _export_once(records[kind], descriptor, lambda: _check(cancel)) as owned:
        yield owned.value


class _OwnedDict(dict):
    """Small native compatibility dictionary retaining every exported owner."""
    def __init__(self, value, owners):
        super().__init__(value)
        self._owners = owners


def _owned_header(value, budget):
    """Transfer only the small published header before releasing decode work."""
    owner = Scratch(budget, 65536 + 10 * len(canonical(value)))
    return _OwnedDict(value, [owner])


def _header(value, names):
    if isinstance(value, RecordRef):
        with value.select(names) as selected:
            held = selected.export()
        overhead = value.scope.reserve(ChargeSpec('compact-record-header', 65536), required=True).commit(None)
        return _OwnedDict(held.value, [held, overhead])
    return {name: value[name] for name in names}


def headers(state, exchange, refs, *, mesh_reference=None):
    result = _header(state, STATE_NAMES)
    result['record_blobs'] = {k: refs[k] for k in ('state',) if k in refs}
    if mesh_reference is not None:
        result['compact_mesh'] = mesh_reference
    elif 'mesh' in refs:
        result['record_blobs']['mesh'] = refs['mesh']
    other = None
    if exchange is not None:
        other = _header(exchange, EXCHANGE_NAMES)
        graph = exchange.field('spatial_graph') if isinstance(exchange, RecordRef) else exchange['spatial_graph']
        other['parent_collar_state_id'] = _header(graph, ('parent_state_id',))['parent_state_id']
        if isinstance(graph, RecordRef):
            graph.close()
        other['record_blobs'] = {k: refs[k] for k in ('exchange', 'graph', 'transport', 'heat')}
    return result, other


@contextmanager
def records(cls, state, exchange, budget, *, store, source_producer=None, persist=True,
            cancel=None, aliases=None, scope=None, support_source=None):
    from atlas_tectonics._private.integration.geometry import spatial_workflow_patch as Y
    scope = _scope(store, budget, scope)
    owner = state.indexed_record() if hasattr(state, 'indexed_record') else None
    saved = owner.value if owner is not None else state
    mesh = saved['thermal_mesh']
    # V3 mesh publication verifies an existing immutable reference or persists
    # only columns owned here; partition-owned supports stay external.
    mesh_ref = Y.persist_mesh(store, mesh, source_producer, budget=budget, cancel=cancel,
                              scope=scope, support_source=support_source)
    rows = {'state': {k: v for k, v in saved.items() if k != 'thermal_mesh'}}
    borrowed = []
    if exchange is not None:
        if isinstance(exchange, RecordRef):
            body = exchange.without(('spatial_graph', 'transport', 'joined_heat'))
            graph, transport, heat = (exchange.field(k) for k in ('spatial_graph', 'transport', 'joined_heat'))
            borrowed.extend((body, graph, transport, heat))
        else:
            body = {k: v for k, v in exchange.items() if k not in ('spatial_graph', 'transport', 'joined_heat')}
            graph, transport, heat = (exchange[k] for k in ('spatial_graph', 'transport', 'joined_heat'))
        rows.update(exchange=body, graph=graph, transport=transport, heat=heat)
    refs = publish_records(store, rows, budget=budget, source_producer=source_producer,
                           scope=scope, cancel=cancel)
    a, b = headers(saved, exchange, refs, mesh_reference=mesh_ref)
    for child in borrowed:
        child.close()
    # Publication is complete. Do not retain the full state/record wrappers
    # in this suspended generator while its caller commits the small headers.
    del rows, saved, owner, mesh, borrowed
    if exchange is not None:
        del body, graph, transport, heat
    yield a, b, {}


@contextmanager
def restore_records(cls, state_header, exchange_header, arrays, budget, *, store,
                    scope=None, support_source=None):
    from atlas_tectonics._private.codecs.compact_store import CompactMeshStoreV3
    from atlas_tectonics._private.codecs.compact_contracts import proving
    scope = _scope(store, budget, scope)
    expected = state_header['compact_mesh']
    mesh = CompactMeshStoreV3(store, scope=scope, support_source=support_source).open(
        SegmentRef.from_wire(expected['segment']), expected_geometry_id=expected['geometry_id'])
    refs = dict(state_header['record_blobs'])
    if exchange_header is not None:
        other = exchange_header['record_blobs']
        refs.update(other)
    with open_records(store, refs, budget=budget, scope=scope,
                      source_producer=expected.get('source_producer'),
                      prove=proving() or WG.active(store) is not None) as opened:    # unit A's width feed
        state_ref = opened['state']
        selected = state_ref.without(('cells',))
        metadata = selected.export()
        selected.close()
        cells = state_ref.field('cells')
        state = _OwnedDict(dict(metadata.value, cells=cells, thermal_mesh=mesh), [metadata])
        exchange = None
        if exchange_header is not None:
            exchange = LogicalExchange.from_records(opened['exchange'],
                spatial_graph=opened['graph'], transport=opened['transport'], joined_heat=opened['heat'])
        yield state, exchange
        if exchange is not None:
            exchange.close()
        # The caller must have completed native state adoption before releasing
        # this context; owned metadata remains charged if deliberately retained.


def restore_state(owner, saved, arrays):
    from atlas_tectonics._private.integration.geometry.spatial_indexed_patch import restore_reopened
    restored = restore_reopened(owner, saved, arrays)
    if restored is not None:
        return restored
    return owner.restore(saved, arrays)


@contextmanager
def certification_payload(cls, solution, budget, *, store, source_producer, cancel=None):
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    force = solution.proposal.force_exchange
    width = len(solution._json)+len(solution.proposal._json)+_width(solution.proposal._owner._definition)+force.nbytes
    # Keep the native descriptor-decode reservation; compact persistence alone
    # does not remove the producer's separately owned Python dictionaries.
    workspace = Scratch(budget, 65536+10*width)
    records = cls._certification_records(solution)
    ref = publish_records(store, {'certification': records}, budget=budget,
                          source_producer=source_producer, cancel=cancel)['certification']
    arrays = {'certification-force:'+k: force.array(k) for k in force.array_names}
    header = _owned_header(cls._certification_header(records, ref), budget)
    del records, workspace
    yield header, arrays


def restore_certification(cls, header, arrays, budget, *, store, graph=None, interval=None, expected=None,
                          source_audit=None, cancel=None, source_producer=None):
    from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
    fields = {k.removeprefix('certification-force:'): v for k, v in arrays.items()}
    ref = header['record_blob']
    with export_record(store, ref, 'certification', budget=budget, cancel=cancel,
                       source_producer=source_producer) as records:
        workspace = Scratch(budget, 65536+3*sum(a.nbytes for a in fields.values()))
        force = RegionalMechanicalSnapshot(records['force'], fields)
        del force, workspace


@contextmanager
def differential_payload(interval, budget, *, store, source_producer, cancel=None):
    network = interval.endpoint_network
    workspace = Scratch(budget, 65536+8*len(interval._json)+8*network.nbytes)
    record = dict(interval=interval.descriptor(), endpoint_network=network.descriptor())
    ref = publish_records(store, {'differential': record}, budget=budget,
                          source_producer=source_producer, cancel=cancel)['differential']
    header = {k: record['interval'][k] for k in DIFFERENTIAL_NAMES}
    header['record_blob'] = ref
    header = _owned_header(header, budget)
    del record, workspace
    yield header, {'differential-network:'+k: v for k, v in network.arrays().items()}


def restore_differential(header, arrays, budget, *, store, cancel=None, source_producer=None):
    from atlas_tectonics.integration.geometry.differential_geometry import DifferentialInterval
    from atlas_tectonics.integration.geometry import sphere as S
    ref = header['record_blob']
    with export_record(store, ref, 'differential', budget=budget, cancel=cancel,
                       source_producer=source_producer) as record:
        fields = {k.removeprefix('differential-network:'): v for k, v in arrays.items()}
        network = S.restore_network(record['endpoint_network'], fields, budget=budget)
        interval = DifferentialInterval.restore(record['interval'], network, budget=budget)
        return interval


def publication_check(check, store, row, *, budget, cancel=None, source_producer=None):
    def checked():
        check()
    return checked


def advance_header(advance):
    if hasattr(advance, 'header'):
        owner = advance.header(fields=EXCHANGE_NAMES)
        return _OwnedDict(owner.value, [owner])
    return advance.record()


@contextmanager
def advance_record(advance):
    record = advance.record()
    yield record
    if isinstance(record, RecordRef):
        record.close()


def holder_bytes(holder):
    """Logical record width of a native (bytes) or compact/live holder.

    The differential certification booking measured len(holder._json), which a
    live compact graph does not support; this keeps the same width for byte
    holders and uses the canonical byte count for compact ones (Step 8).
    """
    from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE
    return LIVE.holder_bytes(holder)
