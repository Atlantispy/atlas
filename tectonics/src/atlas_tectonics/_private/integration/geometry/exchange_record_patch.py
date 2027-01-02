"""WP5 fresh exchange packaging and native holder source seams.

The numerical finish body stays unchanged. The caller must attach its existing
retained scope explicitly; this module neither creates scopes nor composes a
runtime. WP8 attaches owner._record_scope.
"""
import json
from contextlib import nullcontext
from hashlib import sha256
from typing import Any
from weakref import ref

from atlas_tectonics._private.codecs import record_tables as T
from atlas_tectonics._private.codecs.compact_contracts import LogicalIdentity
from atlas_tectonics._private.codecs.record_tables import RecordCodec, canonical
from atlas_tectonics._private.codecs.record_views import (
    EXCHANGE_RESULT_SCHEMA,
    CompactRecord,
    LogicalExchange,
    RecordRef,
    _emit_buffered,
    _emit_json_key,
    _feed_ref_json,
    _obj_field_ref,
    _ObjectRecordRef,
)
from atlas_tectonics._private.integration import live_composite as LIVE_COMPOSITE
from atlas_tectonics._private.integration import width_gate as WG
from atlas_tectonics._private.integration.geometry.spatial_record_recipes import (
    ROW_SCHEMA as EXCHANGE_ROW_SCHEMA,
)


BODY_SCHEMA = 'atlas.spatial-exchange-body.v1'
EXCHANGE_ROW_EXCLUDED = frozenset(('spatial_graph', 'transport', 'joined_heat'))
MAX_TAIL_BYTES = T.CHUNK
HEADER_FIELDS = ('result_id', 'state_id', 'schema', 'owner_id', 'parent_state_id',
    'collar_state_id', 'source_flow_stage_id', 'source_audit_id', 'spatial_graph_id',
    'global_transport_id', 'joined_heat_id', 'heat_boundary_account',
    'heat_projection_rule', 'physical_geometry')


def required_scope(owner):
    """No creation, ancestry guessing, alternate epoch or duplicate cache."""
    scope = getattr(owner, '_record_scope', None)
    return scope


class _PackWidthScan(WG.OptionalScan):
    update = WG.OptionalScan.feed


_compiled_pack_bytes: Any = None


def _pack_graph_bytes(graph, *, scope, check, budget=None):
    """Pack canonical bytes without reserving any inputs borrow."""
    pack_bytes = _compiled_pack_bytes
    if pack_bytes is not None and scope is not None and LIVE_COMPOSITE.ENABLED:
        from atlas_tectonics._private.integration.geometry import live_spatial_patch
        if live_spatial_patch.has_bytes(graph):
            with live_spatial_patch.bytes_payload(graph, budget=budget) as raw:
                return pack_bytes(
                    raw, record_schema='atlas.spatial-working-record.v1',
                    scope=scope, check=check, scan_widths=WG.collecting())
    return None


def _bind_packed_graph(packed, widths, *, graph_stack, inputs):
    """Attach a pre-packed CompactRecord root borrow onto inputs and retire the initial owner."""
    try:
        root = packed.root()
    except BaseException:
        packed.close()
        raise
    try:
        root = inputs.enter_context(root)
    except BaseException:
        root.close()
        packed._owner._retire()
        raise
    packed._owner._retire()
    root._live_seal = (packed.identity(), widths)
    graph_stack.close()
    return root


def finish_graph(graph, *, scope, check, graph_stack, inputs):
    """Release the funded native decode after packing. Compact reads own their construction context."""
    prepacked = _pack_graph_bytes(graph, scope=scope, check=check)
    if prepacked is not None:
        packed, widths, _, _ = prepacked
        return _bind_packed_graph(packed, widths, graph_stack=graph_stack, inputs=inputs)
    if type(graph) is not dict or scope is None or not LIVE_COMPOSITE.ENABLED:
        from atlas_tectonics._private.integration.geometry import live_spatial_patch
        return live_spatial_patch.reference(graph)
    scan = _PackWidthScan() if WG.collecting() else None
    packed = RecordCodec().pack_record(graph, record_schema='atlas.spatial-working-record.v1',
                                       scope=scope, check=check, also=scan)
    return _bind_packed_graph(packed, None if scan is None else scan.result(),
                              graph_stack=graph_stack, inputs=inputs)


def finish_proposal(proposal, budget, inputs, *, spatial_graph=None, origin=None):
    """Keep decoded storage funded until the exchange has consumed it."""
    chunks = getattr(proposal, '_chunks', None)
    from atlas_tectonics._private.integration import live_composite
    raw = proposal._raw
    if not live_composite.is_compact(raw):
        from atlas_tectonics._private.codecs.mesh_tables import _decode_charge_funded
        from atlas_tectonics.integration.coupling.routing_views import _decode_workspace
        from atlas_shared.execution.budgets import _workspace
        source = getattr(proposal, '_graph_origin', None)
        span = getattr(proposal, '_graph_span', None)
        spans = getattr(proposal, '_delta_spans', None)
        if (isinstance(spatial_graph, RecordRef) and origin is not None and source is not None
                and source() is origin and span is not None and spans is not None):
            from atlas_tectonics._private.integration.geometry import live_spatial_patch
            if chunks is not None:
                size = len(chunks.head) + len(chunks.tail)
            else:
                start, end = span
                # Issued proposals have fields on both sides of "graph". Keep the following comma.
                prefix = start - len(b',"graph":')
                size = prefix + len(raw) - end + sum(b-a for a, b in spans.values())
            with _workspace(budget, size, 'spatial-exchange-proposal-slices'):
                if chunks is not None:
                    outer = chunks.outer_bytes()
                    pieces = chunks.delta
                else:
                    view = memoryview(raw)
                    outer = b''.join((view[:prefix], view[end:]))
                    pieces = {key: raw[start+a:start+b] for key, (a, b) in spans.items()}
                parts = (outer, *pieces.values())
                charge = sum(_decode_charge_funded(part, budget) for part in parts)
                inputs.enter_context(_workspace(budget, charge, 'spatial-exchange-finite-proposal'))
                with _workspace(budget, max(map(_decode_workspace, parts)), 'spatial-exchange-finite-proposal-decode'):
                    overlay = live_spatial_patch.remaining(spatial_graph, spans)
                    for child in overlay.values():
                        inputs.enter_context(child)
                    overlay.update((key, json.loads(part)) for key, part in pieces.items())
                    result = {'graph': overlay}
                    result.update(json.loads(outer))
                    result['proposal_id'] = proposal.proposal_id
                    return result
        if chunks is not None:
            inputs.enter_context(_workspace(budget, chunks.total_bytes, 'spatial-exchange-proposal-join'))
        encoded = proposal._encoded
        inputs.enter_context(_workspace(budget, _decode_charge_funded(encoded, budget),
                                        'spatial-exchange-finite-proposal'))
        with _workspace(budget, _decode_workspace(encoded), 'spatial-exchange-finite-proposal-decode'):
            return dict(proposal_id=proposal.proposal_id, **json.loads(encoded))
    result = proposal.record()
    if isinstance(result, RecordRef):
        inputs.enter_context(result)
    return result


def build_advance(advance_type, state, exchange, transport, heat, *, scope, check, balance_inputs=None):
    """Pack only native fields; borrow live graph/transport/proposal records.

    The caller already owns the native producer dictionaries. A value that
    holds RecordRefs from live holders (the compact graph, transport result and
    finite proposal) is issued as a small packed skeleton plus paid borrows of
    those records, so no second copy of them is built while they stay live.
    Native-only values keep the unchanged single exact pack. Builder scratch
    and the escaping columns are separately charged. Exceptional frames retain
    their owners until released; no finally block credits live traceback data.
    """
    check()
    # The holder caches only its composite result ID, so the body identity
    # is not streamed here (a whole extra pass over graph and transport).
    packed = LIVE_COMPOSITE.compose_record(exchange, record_schema=BODY_SCHEMA, scope=scope,
                                           check=check, eager_identity=False)
    if packed is None:
        packed = _pack_with_composite(exchange, state.state_id, scope, check)
    result = advance_type(state, packed, transport, heat, balance_inputs)
    check()
    return result


class _GraphProof:
    def __init__(self):
        self.digest = sha256()
        self.length = 0
        self.index = None
        self.scan = WG.OptionalScan()

    def feed(self, data):
        self.digest.update(data)
        self.length += len(data)
        self.scan.feed(data)


def _pack_with_composite(exchange, state_id, scope, check):
    """Pack the body and hash its composite identity in the same pass, so
    initialise need not stream the body again."""
    also = sha256(b'{"exchange":')
    proofs = WG.current_proofs()
    graph = _GraphProof() if proofs is not None else None
    packed = RecordCodec().pack_record(exchange, record_schema=BODY_SCHEMA,
                                      scope=scope, check=check, also=also,
                                      observe_field=('spatial_graph', graph) if graph else None)
    if graph is not None and graph.index is not None:
        fields = graph.scan.result()
        if fields is not None:
            identity = dict(bytes=graph.length, sha256=graph.digest.hexdigest())
            proofs.packed_graph = (ref(packed), graph.index, identity, fields)
    also.update(b',"state_id":'+canonical(state_id)+b'}')
    packed._composite = (state_id, also.hexdigest())
    return packed


def _compact(record):
    return isinstance(record, CompactRecord) or LIVE_COMPOSITE.is_live(record)


def _composite_and_exchange_seal(ex_body_ref, state_id, *, check, collect_scan):
    """Compute composite_identity and (when eligible) rows['exchange'] seal + width scan in one pass."""
    ex_body_ref._live()
    check()
    with ex_body_ref.borrow() as ex_anchor:
        scratch = T.Scratch(ex_anchor.scope.run_budget,
                            4 * T.CHUNK + 65536 + T.MAX_DEPTH * 1024)
        out = bytearray()
        names = ex_anchor._owner.value[2]
        eligible = 'state_id' not in names and 'result_id' not in names

        comp_digest, comp_len = sha256(), 0
        row_digest = sha256() if eligible else None
        row_len = 0
        row_scan = WG.OptionalScan() if (eligible and collect_scan) else None
        tail_mid, tail_post = bytearray(), bytearray()
        tail_dropped = not eligible

        sg_ref = sg_view = sg_widths = None
        if row_scan is not None and 'spatial_graph' in names:
            sg_child, sg_owned = _obj_field_ref(ex_anchor, 'spatial_graph')
            with (sg_child if sg_owned else sg_child.borrow()) as held_sg:
                seal = LIVE_COMPOSITE.root_seal(held_sg)
                if (seal is not None and seal[1] is not None
                        and type(held_sg) is RecordRef and held_sg._fields is None):
                    held_sg._live()
                    view = held_sg._view
                    if view is not None:
                        with view._read_batch():
                            if view._v('node.kind', held_sg.index) == T.OBJECT:
                                sg_ref = held_sg.borrow()
                                sg_view = view
                                sg_widths = seal[1]

        def feed_comp(data):
            nonlocal comp_len
            comp_digest.update(data)
            comp_len += len(data)

        def feed_row(data):
            nonlocal row_len
            if row_digest is not None:
                row_digest.update(data)
                row_len += len(data)
            if row_scan is not None:
                row_scan.feed(data)

        def feed_digests(data):
            nonlocal row_len
            feed_comp(data)
            if row_digest is not None:
                row_digest.update(data)
                row_len += len(data)

        def feed_both(data):
            feed_comp(data)
            feed_row(data)

        def flush_out(sink):
            if out:
                check()
                sink(out)
                out.clear()

        def drop_row_seal():
            nonlocal tail_dropped, row_digest, row_scan
            if not tail_dropped:
                tail_dropped = True
                row_digest = None
                row_scan = None
                tail_mid.clear()
                tail_post.clear()

        def emit_key(name, sink):
            if row_digest is not None and len(name) > 4096:
                flush_out(sink)
                drop_row_seal()
                sink = feed_comp
            _emit_json_key(name, out, T.CHUNK, sink, check)
            return sink

        def feed_post(data, target):
            feed_comp(data)
            if not tail_dropped:
                if len(tail_mid) + len(tail_post) + len(data) > MAX_TAIL_BYTES:
                    drop_row_seal()
                else:
                    target.extend(data)

        def stream_leaf(ref, sink):
            _feed_ref_json(ref, out, sink, check, limit=T.CHUNK)
            flush_out(sink)

        def stream_finite_proposal(fp_ref):
            if type(fp_ref) is not _ObjectRecordRef:
                stream_leaf(fp_ref, feed_both)
                return

            def fp_sink(data):
                if tail_dropped:
                    feed_comp(data)
                else:
                    feed_both(data)

            fp_ref._live()
            fp_names = fp_ref._owner.value[2]
            _emit_buffered(b'{', out, T.CHUNK, fp_sink, check)
            for fp_idx, fp_key in enumerate(fp_names):
                check()
                if fp_idx:
                    _emit_buffered(b',', out, T.CHUNK, fp_sink, check)
                emit_key(fp_key, fp_sink)
                _emit_buffered(b':', out, T.CHUNK, fp_sink, check)
                fp_child, fp_owned = _obj_field_ref(fp_ref, fp_key)
                with (fp_child if fp_owned else fp_child.borrow()) as held_fp:
                    if fp_key == 'graph' and type(held_fp) is _ObjectRecordRef:
                        held_fp._live()
                        g_names = held_fp._owner.value[2]
                        _emit_buffered(b'{', out, T.CHUNK, fp_sink, check)
                        for g_idx, gn in enumerate(g_names):
                            check()
                            if g_idx:
                                _emit_buffered(b',', out, T.CHUNK, fp_sink, check)
                            emit_key(gn, fp_sink)
                            _emit_buffered(b':', out, T.CHUNK, fp_sink, check)
                            gc_ref, gc_owned = _obj_field_ref(held_fp, gn)
                            with (gc_ref if gc_owned else gc_ref.borrow()) as held_gc:
                                sg_match = False
                                if (row_scan is not None and sg_ref is not None
                                        and sg_view is not None and sg_widths is not None
                                        and type(held_gc) is RecordRef and held_gc._fields is None
                                        and held_gc._view is sg_view):
                                    try:
                                        sg_field = sg_ref.field(gn)
                                    except KeyError:
                                        sg_match = False
                                    else:
                                        with sg_field:
                                            sg_match = sg_field.index == held_gc.index
                                if sg_match and row_scan is not None and sg_widths is not None:
                                    flush_out(feed_both)
                                    row_scan.skip_value(sg_widths.get(gn))
                                    stream_leaf(held_gc, feed_digests)
                                else:
                                    _feed_ref_json(held_gc, out, fp_sink, check, limit=T.CHUNK)
                        _emit_buffered(b'}', out, T.CHUNK, fp_sink, check)
                    else:
                        _feed_ref_json(held_fp, out, fp_sink, check, limit=T.CHUNK)
            _emit_buffered(b'}', out, T.CHUNK, fp_sink, check)
            flush_out(fp_sink)

        with sg_ref if sg_ref is not None else nullcontext():
            feed_comp(b'{"exchange":{')
            if row_digest is not None:
                row_digest.update(b'{')
                row_len += 1
            if row_scan is not None:
                row_scan.feed(b'{')
            row_count = 0

            for comp_idx, name in enumerate(names):
                check()
                child, owned = _obj_field_ref(ex_anchor, name)
                with (child if owned else child.borrow()) as held:
                    if tail_dropped or name in EXCHANGE_ROW_EXCLUDED:
                        if comp_idx:
                            _emit_buffered(b',', out, T.CHUNK, feed_comp, check)
                        emit_key(name, feed_comp)
                        _emit_buffered(b':', out, T.CHUNK, feed_comp, check)
                        stream_leaf(held, feed_comp)
                    elif name < 'result_id':
                        if comp_idx and row_count:
                            _emit_buffered(b',', out, T.CHUNK, feed_both, check)
                        elif comp_idx:
                            feed_comp(b',')
                        elif row_count:
                            feed_row(b',')
                        active_sink = emit_key(name, feed_both)
                        _emit_buffered(b':', out, T.CHUNK, active_sink, check)
                        if name == 'finite_proposal' and active_sink is feed_both:
                            stream_finite_proposal(held)
                        else:
                            stream_leaf(held, active_sink)
                        row_count += 1
                    else:
                        if comp_idx:
                            feed_comp(b',')
                        target = tail_mid if name < 'state_id' else tail_post
                        if not tail_dropped:
                            if len(tail_mid) + len(tail_post) + 1 > MAX_TAIL_BYTES:
                                drop_row_seal()
                            else:
                                target.extend(b',')

                        def post_sink(data, target=target):
                            feed_post(data, target)

                        active_sink = emit_key(name, post_sink)
                        _emit_buffered(b':', out, T.CHUNK, active_sink, check)
                        stream_leaf(held, active_sink)

            state_json = canonical(state_id)
            feed_comp(b'},"state_id":' + state_json + b'}')
            res_id = comp_digest.hexdigest()
            comp_id = LogicalIdentity(EXCHANGE_RESULT_SCHEMA, res_id, comp_len)

            if tail_dropped or row_digest is None:
                del scratch
                return comp_id, None

            res_entry = (b',' if row_count else b'') + b'"result_id":' + canonical(res_id)
            feed_row(res_entry)
            if tail_mid:
                feed_row(tail_mid)
                tail_mid.clear()
            feed_row(b',"state_id":' + state_json)
            if tail_post:
                feed_row(tail_post)
                tail_post.clear()
            feed_row(b'}')

            row_id = LogicalIdentity(EXCHANGE_ROW_SCHEMA, row_digest.hexdigest(), row_len)
            width_scan = None if row_scan is None else row_scan.result()
            del scratch
            return comp_id, (row_id, width_scan)


def initialise(holder):
    """Cache the exact composite identity once, without body materialisation."""
    if _compact(holder._record):
        composite = getattr(holder._record, '_composite', None)
        if composite is not None and composite[0] == holder.state.state_id:
            object.__setattr__(holder, '_result_id', composite[1])
            return
        compact = isinstance(holder._record, CompactRecord)
        with (LogicalExchange(holder._record, holder._record._root)
              if compact else holder._record.root()) as body:
            if not compact and type(body) is _ObjectRecordRef:
                check = holder._record._stream_check or (lambda: None)
                comp_id, row_seal = _composite_and_exchange_seal(
                    body, holder.state.state_id, check=check, collect_scan=WG.collecting())
                result_id = comp_id.sha256
            else:
                result_id = body.composite_identity(holder.state.state_id).sha256
                row_seal = None
        if not compact and row_seal is not None:
            holder._record._projected_seal = (
                (holder.state.state_id, result_id, EXCHANGE_ROW_EXCLUDED), row_seal)
        object.__setattr__(holder, '_result_id', result_id)


def result_id(holder, ordinary_hash):
    if _compact(holder._record):
        holder._record._live()
        return holder._result_id
    return ordinary_hash(dict(state_id=holder.state.state_id,
                              exchange=json.loads(holder._record)))


def record(holder, ordinary_hash):
    if _compact(holder._record):
        return LogicalExchange.from_body(holder._record, state_id=holder.state.state_id,
                                         result_id=result_id(holder, ordinary_hash))
    return dict(result_id=result_id(holder, ordinary_hash), state_id=holder.state.state_id,
                **json.loads(holder._record))


def header(holder, *, fields=HEADER_FIELDS):
    """A paid export of the metadata fields only."""
    full = LogicalExchange.from_body(holder._record, state_id=holder.state.state_id,
                                     result_id=holder._result_id)
    for name in fields:
        child = full.field(name)
        child.close()
    selected = full.select(fields)
    try:
        held = selected.export()
    except BaseException:
        raise
    else:
        selected.close()
        full.close()
        return held


def close(holder):
    if _compact(holder._record):
        holder._record.close()
