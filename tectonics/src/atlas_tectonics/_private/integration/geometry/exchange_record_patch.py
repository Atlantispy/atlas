"""WP5 fresh exchange packaging and native holder source seams.

The numerical finish body stays unchanged. The caller must attach its existing
retained scope explicitly; this module neither creates scopes nor composes a
runtime. WP8 attaches owner._record_scope.
"""
from hashlib import sha256
import json
from weakref import ref

from atlas_tectonics._private.integration import live_composite as LIVE_COMPOSITE, width_gate as WG
from atlas_tectonics._private.codecs.record_tables import RecordCodec, canonical
from atlas_tectonics._private.codecs.record_views import CompactRecord, LogicalExchange, RecordRef


BODY_SCHEMA = 'atlas.spatial-exchange-body.v1'
MAX_HEADER_BYTES = 4 << 20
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


def finish_graph(graph, *, scope, check, graph_stack, inputs):
    """Release the funded native decode after packing. Compact reads own their construction context."""
    if type(graph) is not dict or scope is None or not LIVE_COMPOSITE.ENABLED:
        from atlas_tectonics._private.integration.geometry import live_spatial_patch
        return live_spatial_patch.reference(graph)
    scan = _PackWidthScan() if WG.collecting() else None
    packed = RecordCodec().pack_record(graph, record_schema='atlas.spatial-working-record.v1',
                                       scope=scope, check=check, also=scan)
    root = inputs.enter_context(packed.root())
    root._live_seal = (packed.identity(), None if scan is None else scan.result())
    packed._owner._retire()
    graph_stack.close()
    return root


def finish_proposal(proposal, budget, inputs, *, spatial_graph=None, origin=None):
    """Keep decoded storage funded until the exchange has consumed it."""
    encoded = proposal._encoded
    if type(encoded) is bytes:
        from atlas_tectonics._private.codecs.mesh_tables import _decode_charge_funded
        from atlas_tectonics.integration.coupling.routing_views import _decode_workspace
        from atlas_tectonics.integration.coupling.spatial_transport import _workspace
        source = getattr(proposal, '_graph_origin', None)
        span = getattr(proposal, '_graph_span', None)
        spans = getattr(proposal, '_delta_spans', None)
        if (isinstance(spatial_graph, RecordRef) and origin is not None and source is not None
                and source() is origin and span is not None and spans is not None):
            from atlas_tectonics._private.integration.geometry import live_spatial_patch
            start, end = span
            # Issued proposals have fields on both sides of "graph". Keep the following comma.
            prefix = start - len(b',"graph":')
            size = prefix + len(encoded) - end + sum(b-a for a, b in spans.values())
            with _workspace(budget, size, 'spatial-exchange-proposal-slices'):
                view = memoryview(encoded)
                outer = b''.join((view[:prefix], view[end:]))
                pieces = {key: encoded[start+a:start+b] for key, (a, b) in spans.items()}
                parts = (outer, *pieces.values())
                charge = sum(_decode_charge_funded(part, budget) for part in parts)
                inputs.enter_context(budget.reserve(charge, category='spatial-exchange-finite-proposal'))
                with _workspace(budget, max(map(_decode_workspace, parts)), 'spatial-exchange-finite-proposal-decode'):
                    overlay = live_spatial_patch.remaining(spatial_graph, spans)
                    for child in overlay.values():
                        inputs.enter_context(child)
                    overlay.update((key, json.loads(part)) for key, part in pieces.items())
                    result = {'graph': overlay}
                    result.update(json.loads(outer))
                    result['proposal_id'] = proposal.proposal_id
                    return result
        inputs.enter_context(budget.reserve(_decode_charge_funded(encoded, budget),
                                            category='spatial-exchange-finite-proposal'))
        with _workspace(budget, _decode_workspace(encoded), 'spatial-exchange-finite-proposal-decode'):
            return proposal.record()
    result = proposal.record()
    if isinstance(result, RecordRef):
        inputs.enter_context(result)
    return result


def build_advance(advance_type, state, exchange, transport, heat, *, scope, check):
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
    result = advance_type(state, packed, transport, heat)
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


def initialise(holder):
    """Cache the exact composite identity once, without body materialisation."""
    if _compact(holder._record):
        composite = getattr(holder._record, '_composite', None)
        if composite is not None and composite[0] == holder.state.state_id:
            object.__setattr__(holder, '_result_id', composite[1])
            return
        body = (LogicalExchange(holder._record, holder._record._root)
                if isinstance(holder._record, CompactRecord) else holder._record.root())
        try:
            result_id = body.composite_identity(holder.state.state_id).sha256
        except BaseException:
            # Keep the charged body borrow in the traceback that still owns it.
            raise
        else:
            body.close()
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
    """A paid bounded metadata export; large children cannot sneak through."""
    full = LogicalExchange.from_body(holder._record, state_id=holder.state.state_id,
                                     result_id=holder._result_id)
    for name in fields:
        child = full.field(name)
        child.close()
    selected = full.select(fields)
    try:
        held = selected.export(max_logical_bytes=MAX_HEADER_BYTES,
                               max_owned_bytes=MAX_HEADER_BYTES)
    except BaseException:
        raise
    else:
        selected.close()
        full.close()
        return held


def close(holder):
    if _compact(holder._record):
        holder._record.close()
