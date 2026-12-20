"""R2 option A (D3): bounded pre-seal checks of one unsealed interval candidate.

Revision 2 (16 Oct 2026, after the refuter; see DESIGN-rev2-changes.md). New module for
the Step 8 chat. Runs after the driver and _successor_checks, immediately before
store.seal_and_promote. It reads manifests and raw stored chunk rows of THIS interval only.
Revision 3 (16 Oct 2026, fixes/r3/final/DESIGN-r3-final.md): rebased on the live hotfix
(G8 term and digest delegated to interval_store_set); an accumulator offered without the
storage layer's recomputation functions is refused; the mesh docstring below follows the
publish-and-keep route.
Revision 4 (16 Oct 2026, docstring only): the mesh docstring follows (b') and the accepted
trace (published by persist_mesh inside _publish, not bound afterwards). No code changes.

- every chunk row the candidate wrote: read-and-hash of (descriptor, codec, payload)
  against its stored_sha, NO decode; counts and bytes equal the candidate's in-process
  counters. The row hash does not cover the chunk id (gap G8): when the storage layer
  offers local_chunk_binding_digest() (an order-independent (id, stored_sha) digest kept
  by put_chunk), the same binding is recomputed here, with the storage layer's own term
  and digest functions, over the rows just read and hashed, and the two must be equal;
  otherwise ('unavailable') only a decoding read binds an id to its content, which is the
  fresh reader's;
- every manifest the candidate wrote: native manifest validation (resolve_manifest), and by
  schema: segment roots' leaf counts taken from root ``index.leaf_count`` (falling back to a
  ``SegmentView`` page walk via ``_walk`` only when historical roots lack ``leaf_count``), restart
  aliases reconstructed to their native manifest against the alias identity, and native
  manifest counts;
- the head: its compact record descriptors classified by schema and its array names;
- the store change token is unchanged across the whole check.

The production record identities handed to the fresh reader come from that head: the
record descriptors, the partition v2 descriptor identity and the v3 mesh identity. No live
partition or mesh stream runs before the seal. Nothing here calls resolve_chunk, a codec
decode, CompactRecord.from_segment, export_record, restore_records, restore_checkpoint or
a partition restore. Per-scalar re-decoding and the streamed identity recomputation
belong to the mandatory independent fresh-process reader, which reads the SEALED files.
"""
from atlas_shared.errors import AtlasError
import json

PRESEAL_SCHEMA = 'atlas.r2-bounded-preseal.v2'
# Fixed transient booking under the run budget (category below); nothing here scales
# with record size: one chunk row (<= 64 KiB payload + 4 KiB) is held at a time.
PRESEAL_WORK_BYTES = 4 << 20
CHECK_EVERY = 256
REFERENCE_SCHEMA = 'atlas.spatial-record-ref.v1'
# Gap G8: optional storage-side accumulator, feature-detected on the candidate. The term
# and digest are the storage module's own (interval_store_set.chunk_binding_term and
# chunk_binding_digest); this module keeps no private formula.
CHUNK_BINDING_API = 'local_chunk_binding_digest'
# The storage functions this module's recomputation delegates to. interval_store_set
# defines them in the same file as the accumulator method (8888fcaa), so a real candidate
# offers all three or none; one offered without the others is refused, never trusted.
CHUNK_BINDING_RECOMPUTE_FUNCTIONS = ('chunk_binding_term', 'chunk_binding_digest')
CHUNK_BINDING_ABSENT = 'unavailable: chunk id/content binding is checked only by a decoding read (G8)'


class PresealRefused(ValueError, AtlasError):
    pass


def require(ok, message):
    if not ok:
        raise PresealRefused(message)


class _Throttle:
    """Event-like cancel for store APIs; calls the caller's check every N polls.

    The runner's check is guard.check(force=True), which raises on a guard stop; a
    callable returning True, or an Event that is set, also cancels. Inside this
    module's own loops that raises PresealRefused('... cancelled'); inside a store API
    the API's own cancellation error is raised (segment_store: CancelledError)."""

    def __init__(self, cancel, every):
        self.cancel, self.every, self.polls = cancel, every, 0

    def is_set(self):
        self.polls += 1
        if self.cancel is None or (self.polls - 1) % self.every:
            return False
        if hasattr(self.cancel, 'is_set'):
            return bool(self.cancel.is_set())
        return bool(self.cancel())


def chunk_binding_term(cid, stored_sha):
    """One term of the G8 binding sum: exactly interval_store_set.chunk_binding_term."""
    from atlas_tectonics._private.codecs import interval_store_set as I
    return I.chunk_binding_term(cid, stored_sha)


def chunk_binding_digest(total, count):
    """The text local_chunk_binding_digest() returns for `count` inserted rows:
    exactly interval_store_set.chunk_binding_digest(count, total)."""
    from atlas_tectonics._private.codecs import interval_store_set as I
    return I.chunk_binding_digest(count, total)


def head_record_descriptors(head):
    """The successor head's compact record descriptors, selected exactly as
    endpoint_record_identities selects them (RO 242-252): every header is required."""
    try:
        refs = dict(head['exterior_state']['record_blobs'])
        exchange = head['exterior_advance']['record_blobs']
        refs.update(exchange)
        for header, kind in (('differential_certification', 'certification'), ('differential_geometry', 'differential')):
            refs[kind] = head[header]['record_blob']
    except (KeyError, TypeError) as error:
        raise PresealRefused('complete compact successor record headers required: ' + repr(error)) from error
    return refs


def _open_root(store, candidate, ref, cancel, leaves):
    """Historical fallback counting page-walk entries when ``index.leaf_count`` is absent."""
    from atlas_tectonics._private.codecs.segment_store import SegmentBackend
    view = SegmentBackend().open(candidate, ref, scope=store.scope, cancel=cancel)
    try:
        leaves[0] += sum(1 for _ in view._entries())
    finally:
        view.close()


def _verify_local_manifests(store, candidate, cancel, head_key):
    from atlas_tectonics._private.codecs.compact_contracts import SegmentRef, SnapshotLocator
    from atlas_tectonics._private.codecs.segment_store import PAGE_SCHEMA, ROOT_SCHEMA
    # The store's own module (R); imported apart from the C modules above.
    from atlas_tectonics._private.codecs import compact_restart_store as CRS
    aliases, leaves = [], [0]
    counts = {'manifests': 0, 'roots': 0, 'pages': 0, 'aliases': 0, 'native': 0, 'manifest_bytes': 0}
    head = None
    with candidate._lock:
        keys = [k for (k,) in candidate._db.execute('SELECT id FROM snapshots ORDER BY id')]
    # Only ids are held (64 hex chars each); bodies are verified one at a time.
    for key in keys:
        require(not cancel.is_set(), 'bounded pre-seal check cancelled')
        locator = SnapshotLocator(candidate.workflow_id, candidate.interval, key)
        with candidate.resolve_manifest(locator, cancel=cancel) as held:
            body = held.value
            manifest = json.loads(body)
        counts['manifests'] += 1
        counts['manifest_bytes'] += len(body)
        meta = manifest['metadata']
        schema = meta.get('schema') if type(meta) is dict else None
        if schema == ROOT_SCHEMA:
            leaf_count = meta['index'].get('leaf_count')
            if leaf_count is not None:
                leaves[0] += leaf_count
            else:
                ref = SegmentRef.from_wire(meta['reference'])
                _open_root(store, candidate, ref, cancel, leaves)
            counts['roots'] += 1
        elif schema == PAGE_SCHEMA:
            counts['pages'] += 1
        elif schema == CRS.ALIAS_SCHEMA:
            aliases.append(key)
            counts['aliases'] += 1
        else:
            counts['native'] += 1
        del manifest, meta, body
    for key in aliases:
        require(not cancel.is_set(), 'bounded pre-seal check cancelled')
        # Reconstructs the exact native v1 manifest from the segment index (names, shapes,
        # dtypes, chunk ids, metadata) and requires sha256/bytes == the alias identity.
        # store._segment takes no cancel: each walk is one segment index (at most
        # SEGMENT_CHUNK_REFERENCES leaves); the poll above runs between aliases.
        with store._read_scope(), store._workspace(8 * store.limits.max_manifest_bytes,
                                                   category='r2-preseal-alias'), store._segment(key) as view:
            native_manifest = store._manifest_from_segment(key, view)
        if key == head_key:
            head = {'metadata': native_manifest['metadata'], 'array_names': sorted(native_manifest['arrays'])}
        del native_manifest
    counts['leaves'] = leaves[0]
    return counts, head


def _descriptor_bound(descriptor):
    """Classify a compact descriptor schema as bundle reference or recipe."""
    compact = descriptor['compact']
    return 'bundle' if compact.get('schema') == REFERENCE_SCHEMA else 'recipe'


def check_candidate(store, *, head_key, budget,
                    record_descriptors=None, cancel=None, check_every=CHECK_EVERY):
    """Store-level bounded pre-seal check; returns bounded evidence or raises PresealRefused.

    store: the CompactRestartStore whose current resolver is this interval's UnlistedCandidate.
    head_key: the successor head invocation (after['head']).
    record_descriptors: optional {kind: descriptor}; default head_record_descriptors(head).
    """
    candidate = getattr(store, 'candidate', None)
    cancel = _Throttle(cancel, check_every)
    token = store.change_token()
    with store._workspace(PRESEAL_WORK_BYTES, budget, category='r2-preseal-bounded-check'):
        counts, head = _verify_local_manifests(store, candidate, cancel, head_key)
        metadata = head['metadata']
        descriptors = head_record_descriptors(metadata) if record_descriptors is None else record_descriptors
        kinds = {kind: _descriptor_bound(d) for kind, d in sorted(descriptors.items())}
    require(store.change_token() == token, 'store changed during bounded pre-seal checks')
    return {'schema': PRESEAL_SCHEMA, 'interval': candidate.interval, 'head_key': head_key,
            'decoded_chunks': 0, 'whole_record_exports': 0,
            'record_bindings': kinds, 'head_array_names': head['array_names'], **counts}


def head_partition_identity(head):
    """The successor's partition v2 logical identity, bound by the head hash.

    Equal to partition_workflow_patch.descriptor_stats(view) on the v2 route: that streams
    view.iter_json() = CompactRecord._stream(root), exactly the bytes of _parts(root);
    CompactRecord._validate (run by every from_segment open, the fresh reader's included)
    requires their sha256 and length to equal record.identity(); publish_partition_v2
    publishes identity=view.identity() and bind_segment requires ref.identity ==
    view.identity(); payload() writes ref.to_wire() as the header's compact_partition."""
    from atlas_tectonics._private.codecs.compact_contracts import SegmentRef
    header = head.get('differential_partition')
    ref = SegmentRef.from_wire(header['compact_partition'])
    return {'sha256': ref.identity.sha256, 'nbytes': ref.identity.canonical_bytes}


def head_mesh_identity(head):
    """The successor's v3 mesh logical identity (a LogicalIdentity), bound by the head hash.

    Equal to the iter_logical_json stream of the mesh: a CompactMesh is sealed only after
    its legacy JSON has been streamed into its identity (CompactMesh.__init__,
    mesh_from_segment), and v3 publication puts view.identity() (or, for a reopened view,
    its segment ref whose identity mesh_from_segment proved equal) into the reference."""
    from atlas_tectonics._private.codecs.compact_contracts import SegmentRef
    header = head['exterior_state'].get('compact_mesh')
    ref = SegmentRef.from_wire(header['segment'])
    return ref.identity


def production_record_identities(head, descriptors):
    """record['record_identities'] extracted from the persisted head without streaming."""
    result = {k: {'sha256': v['sha256'], 'nbytes': v['bytes']} for k, v in descriptors.items()}
    result['partition'] = head_partition_identity(head)
    identity = head_mesh_identity(head)
    result['mesh'] = {'sha256': identity.sha256, 'nbytes': identity.canonical_bytes}
    return result


def bounded_preseal(workflow, *, store, after, budget, cancel=None,
                    live_identities=production_record_identities):
    """Runner-level wrapper: replaces reader.endpoint_record_identities before the seal.

    Returns the evidence dict; evidence['record_identities'] is what the runner records for
    the fresh reader's 'compact_record_identities_identical' comparison, closed by the
    reader's own canonical_record_identities(successor=True)."""
    from atlas_tectonics._private.integration import reopen_prepared_restart as reader
    published = getattr(workflow, '_published_identity', None)
    chain_head = store.metadata(after['head'])
    descriptors = head_record_descriptors(chain_head)
    evidence = check_candidate(store, head_key=after['head'], budget=budget,
                               record_descriptors=descriptors, cancel=cancel)
    evidence['token_adopted'] = published['token_adopted']
    identities = live_identities(chain_head, descriptors)
    try:
        evidence['record_identities'] = reader.canonical_record_identities(identities, successor=True)
    except reader.ReopenRefused as error:
        raise PresealRefused('production record identities are incomplete: ' + str(error)) from error
    return evidence
