"""Finite supply/export inventories in the ONE joined spatial transport solve.

Inventory nodes are not thermal cells or a geometric mantle model. Their
directed exchanges must come from the caller's physical interval certificate.
This module checks finite stock, exact volume closure and actual result binding;
it does not manufacture geometry or independently publish/commit anything.
SPDX-License-Identifier: AGPL-3.0-only
"""
from atlas_shared.execution.profiling import inclusive_timing
from contextlib import ExitStack
from dataclasses import dataclass, field
from fractions import Fraction as Q
import hashlib
import json
import weakref
from atlas_tectonics._private.integration.geometry import live_finite_patch as LIVE_FINITE
from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
from atlas_tectonics._private.codecs.compact_restart_patch import member_span

from atlas_tectonics._exact_runtime import selected as _exact_selected
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q

_EXACT_LIB = _exact_selected.library()
_MPQ = None if _EXACT_LIB is None else _EXACT_LIB.mpq
from atlas_tectonics.integration.coupling.regional_inventory import _width
from atlas_tectonics.integration.coupling.spatial_transport import _json_encoding_capacity
from atlas_shared.execution.budgets import _workspace, _preserve_workspace, _ResizableLease
from atlas_tectonics.integration.resources import canonical_json as _json, json_sha256
from atlas_tectonics.integration.reuse import content_record
from atlas_tectonics.integration.coupling.routing_views import _decoded_json_capacity, _decode_workspace

_MATERIAL_QUADRATURE = 'material_quadrature_m3'


def _hash(value):
    return LIVE_FINITE.graph_hash(value, json_sha256)


def _name(value):
    return value



def _clone_graph(record, budget, owned):
    return LIVE_FINITE.clone_graph(record, budget, owned, _legacy_clone_graph)


@inclusive_timing('finite-prepare>detached-clone')
def _legacy_clone_graph(record, budget, owned):
    """Fund the actual complete mutable graph and release finished codec work."""
    capacity, scratch = _json_encoding_capacity(record, budget)
    with _workspace(budget, capacity, 'finite-stock-graph-bytes'):
        with _workspace(budget, scratch, 'finite-stock-graph-encode'):
            encoded = _json(record)
        owned.enter_context(budget.reserve(_decoded_json_capacity(encoded),
                                           category='finite-stock-live-graph-copy'))
        with _workspace(budget, _decode_workspace(encoded), 'finite-stock-graph-decode'):
            return json.loads(encoded)


def _borrowed_graph(record, stocks, exchanges, budget, owned):
    """The graph a joined proposal adds to: a new record with new ``cells`` and ``transfers`` lists.

    Only for a decoded graph its caller holds open until the proposal is issued (the joined route).
    The proposal appends at most one cell a stock and one transfer an exchange and sets one field, so
    those two lists and the record are its own; the rows and every other field are the caller's, read
    and never changed. The containers are reserved before they are made, with room for the appends.
    """
    cells, transfers = record['cells'], record['transfers']
    # A list slot is 8 bytes and append over-allocates by an eighth; a dict entry is under 104.
    owned.enter_context(budget.reserve(
        65536+16*(len(cells)+stocks+len(transfers)+exchanges)+104*(len(record)+1),
        category='finite-stock-live-graph-copy'))
    graph = dict(record)
    graph['cells'], graph['transfers'] = list(cells), list(transfers)
    return graph


def _proposal_work(physical_graph, physical_stocks, exchanges, state):
    """Additional numeric tables and new rows, excluding copied provenance."""
    # Keep the preceding generous arithmetic allowance for every consumed
    # numeric/identity field. Complete copied geometry is separately charged.
    size = _width(physical_stocks)+_width(exchanges)
    for row in physical_graph['cells']:
        size += sum(_width(row[key]) for key in ('cell_id', 'start_volume_m3', 'end_volume_m3'))
    for row in physical_graph['transfers']:
        size += sum(_width(row[key]) for key in ('face_id', 'donor', 'receiver', 'volume_m3'))
    # The existing state wrapper plus stock arithmetic/new inventory rows.
    size += _decoded_json_capacity(state._encoded)
    return 131072+12*size+_decode_workspace(state._encoded)


def _issue(cls, record, owner, *, base_graph=None):
    if base_graph is not None:
        def issue_joined(cls, record, owner):
            return _legacy_issue(cls, record, owner, base_graph=base_graph)
        return LIVE_FINITE.issue(cls, record, owner, issue_joined)
    return LIVE_FINITE.issue(cls, record, owner, _legacy_issue)


_CHANGED = ('cells', 'finite_inventory', 'transfers')


class _ProposalChunks:
    """Zero-copy joined FiniteStockProposal payload backed by base_graph._json."""
    __slots__ = ('head', 'graph_chunks', 'tail', 'parent_span_in_tail',
                 'delta', 'base_graph', 'total_bytes', 'own_bytes')

    def __init__(self, head, graph_chunks, tail, parent_span_in_tail,
                 delta, base_graph, total_bytes, own_bytes):
        self.head = head
        self.graph_chunks = graph_chunks
        self.tail = tail
        self.parent_span_in_tail = parent_span_in_tail
        self.delta = delta
        self.base_graph = base_graph
        self.total_bytes = total_bytes
        self.own_bytes = own_bytes

    @property
    def parent_bytes(self):
        first, last = self.parent_span_in_tail
        return self.tail[first:last]

    def outer_bytes(self):
        # Issued proposals have fields on both sides of "graph".
        return self.head[:-len(b',"graph":')] + self.tail

    def parts(self):
        view = memoryview(self.base_graph._json)
        return (self.head, *(p if type(p) is bytes else view[p[0]:p[1]] for p in self.graph_chunks), self.tail)

    def join(self):
        if self.base_graph._json is not None:
            return b''.join(self.parts())
        with LIVE_SPATIAL.bytes_payload(self.base_graph) as raw:
            view = memoryview(raw)
            return b''.join((self.head, *(p if type(p) is bytes else view[p[0]:p[1]] for p in self.graph_chunks), self.tail))


def _graph_parts(graph, base):
    """Borrow spans of unchanged canonical members. Ambiguous nested labels use the full codec."""
    # The joined owner supplied the bytes whose decode _borrowed_graph extended.
    # Cells and transfers replace existing members. Finite inventory is inserted.
    keys = sorted(graph)
    parts = []
    positions = {}
    for i, key in enumerate(keys):
        if key in _CHANGED:
            parts.append(key)
            continue
        if i and keys[i-1] not in _CHANGED:
            continue
        end = i+1
        while end < len(keys) and keys[end] not in _CHANGED:
            end += 1
        # Each boundary key is known to be top-level. A unique spelling therefore
        # identifies that member without parsing the intervening values.
        following = next((name for name in keys[end:] if name != 'finite_inventory'), None)
        if not i:
            positions[key] = 1
        for name in (key, following):
            if name is None or name in positions:
                continue
            label = _json(name)+b':'
            at = base.find(label)
            if at < 0 or base.find(label, at+len(label)) >= 0:
                return None
            positions[name] = at
        stop = len(base)-1 if following is None else positions[following]-1
        parts.append((positions[key], stop))
    return parts


@inclusive_timing('finite-prepare>proposal-sizing')
def _proposal_capacity(record, budget, parts):
    if parts is None:
        return _json_encoding_capacity(record, budget)
    # The graph pays for borrowed spans. Only changed fields enter the encoder.
    delta = {key: record['graph'][key] for key in _CHANGED}
    return _json_encoding_capacity(dict(record, graph=delta), budget)


def _legacy_issue(cls, record, owner, *, base_graph=None):
    parts = _graph_parts(record['graph'], base_graph._json) if base_graph is not None else None
    chunked = parts is not None
    if cls is FiniteStockProposal and not chunked:
        mat_graph = LIVE_SPATIAL.materialize_receipts_record(record['graph'])
        if mat_graph is not record['graph']:
            record = dict(record, graph=mat_graph)
    capacity, scratch = (_proposal_capacity(record, owner._budget, parts if chunked else None)
                         if cls is FiniteStockProposal
                         else _json_encoding_capacity(record, owner._budget))
    # Only newly encoded bytes are reserved on the proposal lease; borrowed base_graph slices keep their own lease.
    retained = ExitStack()
    live = retained.enter_context(_ResizableLease(owner._budget, category='finite-spatial-stock-record'))
    live.resize(8192+capacity)
    committed = False
    try:
        with _workspace(owner._budget, scratch, 'finite-stock-issue-encode'):
            if chunked:
                delta_spans = {}
                chunks, prop_id, graph_id, graph_span, parent_span = _proposal_chunks(
                    record, delta_spans, parts, base_graph)
                live.resize(8192+chunks.own_bytes)
                obj = object.__new__(cls)
                object.__setattr__(obj, '_raw', None)
                object.__setattr__(obj, '_chunks', chunks)
                object.__setattr__(obj, '_proposal_id', prop_id)
            elif cls is FiniteStockProposal:
                delta_spans = {} if base_graph is not None else None
                encoded, graph_id, graph_span, parent_span = _proposal_bytes(record, delta_spans)
                live.resize(8192+len(encoded))
                obj = object.__new__(cls)
                object.__setattr__(obj, '_raw', encoded)
                object.__setattr__(obj, '_chunks', None)
            else:
                encoded, graph_id, graph_span = _json(record), None, None
                live.resize(8192+len(encoded))
                obj = object.__new__(cls)
                object.__setattr__(obj, '_encoded', encoded)
            object.__setattr__(obj, '_owner', owner)
            if graph_id is not None:
                object.__setattr__(obj, '_graph_content_id', graph_id)
            if graph_span is not None:
                object.__setattr__(obj, '_graph_span', graph_span)
                object.__setattr__(obj, '_parent_span', parent_span)
                if base_graph is not None:
                    object.__setattr__(obj, '_graph_origin', weakref.ref(base_graph))
                    object.__setattr__(obj, '_delta_spans', delta_spans)
            weakref.finalize(obj, retained.close)
            committed = True
            return obj
    except BaseException as error:
        _failure_owner = _preserve_workspace(error, retained)
        raise
    finally:
        if not committed:
            retained.close()


@inclusive_timing('finite-prepare>proposal-encode')
def _proposal_chunks(record, delta_spans, layout, base_graph):
    """Stream-hashed chunks of a joined FiniteStockProposal without allocating a contiguous copy."""
    graph = record['graph']
    base = base_graph._json
    prop_hash = hashlib.sha256()
    graph_hash = hashlib.sha256()
    before = _json({key: value for key, value in record.items() if key < 'graph'})
    after = _json({key: value for key, value in record.items() if key > 'graph'})
    head = before[:-1] + (b',' if len(before) > 2 else b'') + b'"graph":'
    tail = (b',' if len(after) > 2 else b'') + after[1:]
    first, last = member_span(after, 'parent')
    del before, after

    prop_hash.update(head)
    graph_chunks = [b'{']
    graph_hash.update(b'{')
    prop_hash.update(b'{')
    offset = 1
    own_bytes = len(head) + len(tail) + 1
    delta = {}
    has_code = False

    with memoryview(base) as base_view:
        last_idx = len(layout) - 1
        for idx, item in enumerate(layout):
            sep = b'}' if idx == last_idx else b','
            if type(item) is tuple:
                s, e = item
                slice_len = e - s
                with base_view[s:e] as chunk_view:
                    if not has_code and LIVE_SPATIAL.may_have_code_fields(chunk_view):
                        has_code = True
                    graph_hash.update(chunk_view)
                    prop_hash.update(chunk_view)
                graph_chunks.append(item)
                graph_chunks.append(sep)
                offset += slice_len + 1
            else:
                label = _json(item) + b':'
                value = _json(graph[item])
                offset += len(label)
                if item in _CHANGED:
                    delta_spans[item] = (offset, offset + len(value))
                    delta[item] = value
                if not has_code and (LIVE_SPATIAL.may_have_code_fields(label) or LIVE_SPATIAL.may_have_code_fields(value)):
                    has_code = True
                graph_hash.update(label)
                graph_hash.update(value)
                prop_hash.update(label)
                prop_hash.update(value)
                graph_chunks.extend((label, value, sep))
                offset += len(value) + 1
                own_bytes += len(label) + len(value)
            graph_hash.update(sep)
            prop_hash.update(sep)
            own_bytes += 1

    prop_hash.update(tail)
    start = len(head)
    end = start + offset
    if not has_code:
        graph_id = graph_hash.hexdigest()
    else:
        mat_graph = LIVE_SPATIAL.materialize_receipts_record(graph)
        unchanged = content_record(mat_graph) is mat_graph
        graph_id = graph_hash.hexdigest() if unchanged else None
    chunks = _ProposalChunks(
        head=head, graph_chunks=tuple(graph_chunks), tail=tail,
        parent_span_in_tail=(first, last), delta=delta, base_graph=base_graph,
        total_bytes=start + offset + len(tail), own_bytes=own_bytes,
    )
    return chunks, prop_hash.hexdigest(), graph_id, (start, end), (end + first, end + last)


def _restore_proposal_chunks(proposal_view, gspan, pspan, dspans, base_graph):
    """Slice restored canonical proposal bytes into _ProposalChunks borrowing base_graph._json."""
    base = getattr(base_graph, '_json', None)
    if type(base) is not bytes or not dspans:
        return None
    total = len(proposal_view)
    g_start, g_end = gspan
    p_start, p_end = pspan
    if not (0 < g_start < g_end < total and g_end <= p_start <= p_end <= total):
        return None
    head = bytes(proposal_view[:g_start])
    if not head.endswith(b',"graph":'):
        return None
    tail = bytes(proposal_view[g_end:])
    graph_view = proposal_view[g_start:g_end]
    g_len = g_end - g_start
    if g_len < 2 or graph_view[:1] != b'{' or graph_view[-1:] != b'}':
        return None

    ordered = sorted(dspans.items(), key=lambda item: item[1][0])
    graph_chunks = [b'{']
    delta = {}
    own_bytes = len(head) + len(tail) + 1
    pos = 1
    base_pos = 1
    with memoryview(base) as base_view:
        def match_span(gap_start, gap_end, expected_sep):
            nonlocal base_pos, own_bytes
            sep = bytes(graph_view[gap_end - 1:gap_end])
            if sep != expected_sep:
                return False
            span_len = (gap_end - 1) - gap_start
            target = graph_view[gap_start:gap_end - 1]
            if gap_start == 1:
                s = 1
                if s + span_len > len(base) or base_view[s:s + span_len] != target:
                    return False
            else:
                probe = bytes(graph_view[gap_start:min(gap_start + 64, gap_end - 1)])
                colon = probe.find(b':')
                if colon < 0:
                    return False
                prefix = probe[:colon + 1]
                s = base.find(prefix, base_pos)
                while s >= 0:
                    if s + span_len <= len(base) and base_view[s:s + span_len] == target:
                        break
                    s = base.find(prefix, s + 1)
                if s < 0:
                    return False
            e = s + span_len
            graph_chunks.append((s, e))
            graph_chunks.append(sep)
            own_bytes += 1
            base_pos = e
            return True

        for key, (d_start, d_end) in ordered:
            label = _json(key) + b':'
            m_start = d_start - len(label)
            if m_start < pos or d_end >= g_len or graph_view[m_start:d_start] != label:
                return None
            if m_start > pos and not match_span(pos, m_start, b','):
                return None
            val = bytes(graph_view[d_start:d_end])
            sep = bytes(graph_view[d_end:d_end + 1])
            if sep not in (b',', b'}'):
                return None
            delta[key] = val
            graph_chunks.extend((label, val, sep))
            own_bytes += len(label) + len(val) + 1
            pos = d_end + 1
        if pos < g_len and not match_span(pos, g_len, b'}'):
            return None
    return _ProposalChunks(
        head=head, graph_chunks=tuple(graph_chunks), tail=tail,
        parent_span_in_tail=(p_start - g_end, p_end - g_end), delta=delta,
        base_graph=base_graph, total_bytes=total, own_bytes=own_bytes,
    )


@inclusive_timing('finite-prepare>proposal-encode')
def _proposal_bytes(record, delta_spans=None):
    """_json(record) of a proposal, the content identifier of its graph taken as those bytes are made, and where
    the graph and parent lie in them (start, end).

    The graph is encoded once, on its own, between one encoding of the fields that sort before its
    key and one of those after, which is the same bytes _json(record) gives. Its digest is the one a transport operator
    would reach by encoding the proposal's graph again; None when the graph holds fields a content
    identifier leaves out, and the operator then makes its own.
    """
    graph = record['graph']
    if delta_spans is None or not graph:
        parts = [_json(graph)]
        offset = len(parts[0])
    else:
        parts = [b'{']
        offset = 1
        for key in sorted(graph):
            label = _json(key) + b':'
            value = _json(graph[key])
            offset += len(label)
            if key in _CHANGED:
                delta_spans[key] = (offset, offset + len(value))
            parts.extend((label, value, b','))
            offset += len(value) + 1
        parts[-1] = b'}'
    before = _json({key: value for key, value in record.items() if key < 'graph'})
    after = _json({key: value for key, value in record.items() if key > 'graph'})
    start = len(before)-1+(len(before) > 2)+len(b'"graph":')
    end = start + offset
    first, last = member_span(after, 'parent')
    encoded = b''.join((memoryview(before)[:-1], b',' if len(before) > 2 else b'', b'"graph":', *parts,
                        b',' if len(after) > 2 else b'', memoryview(after)[1:]))
    del parts
    body = memoryview(encoded)[start:end]
    unchanged = not LIVE_SPATIAL.may_have_code_fields(body) or content_record(graph) is graph
    graph_id = hashlib.sha256(body).hexdigest() if unchanged else None
    return encoded, graph_id, (start, end), (end+first, end+last)


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class FiniteStockState:
    _encoded: bytes = field(repr=False)
    _owner: object = field(repr=False, compare=False)

    def __init__(self, *args, **kwargs):
        raise TypeError('finite states are issued by their prepared owner')

    @property
    def state_id(self):
        return hashlib.sha256(self._encoded).hexdigest()

    def record(self):
        return dict(state_id=self.state_id, **json.loads(self._encoded))


@dataclass(frozen=True, slots=True, weakref_slot=True, init=False)
class FiniteStockProposal:
    _raw: object = field(repr=False)
    _owner: object = field(repr=False, compare=False)
    # The content identifier of the graph these bytes hold, where issuance took it (unset otherwise).
    _graph_content_id: object = field(default=None, repr=False, compare=False)
    # Where the graph lies in the bytes as issuance joined them (unset otherwise).
    _graph_span: object = field(default=None, repr=False, compare=False)

    _parent_span: object = field(default=None, repr=False, compare=False)
    _graph_origin: object = field(default=None, repr=False, compare=False)
    _delta_spans: object = field(default=None, repr=False, compare=False)
    _proposal_id: str = field(repr=False, compare=False)
    _chunks: object = field(default=None, repr=False, compare=False)

    def __eq__(self, other):
        if type(other) is not type(self):
            return NotImplemented
        return self.proposal_id == other.proposal_id

    def __hash__(self):
        return hash(self.proposal_id)

    def __init__(self, *args, **kwargs):
        raise TypeError('finite proposals are issued from retained stock')

    @property
    def _encoded(self):
        return self._raw if self._chunks is None else self._chunks.join()

    @property
    def proposal_id(self):
        return LIVE_FINITE.identity(self)

    def record(self):
        return LIVE_FINITE.record(self)

    def graph(self):
        return LIVE_FINITE.graph(self)

    def stocks(self):
        return LIVE_FINITE.stocks(self, _q)

    def _transport_inputs(self):
        return LIVE_FINITE.transport_inputs(self, _q)

    def _transport_operator(self, construct):
        """(graph, stocks, operator): _transport_inputs() and the operator ``construct`` makes of that graph."""
        return LIVE_FINITE.transport_operator(self, _q, construct)


class PreparedFiniteStocks:
    """Frozen registry and finite stocks, advanced by an existing joined solve.

    A source only exports; a sink only receives. An explicitly declared
    reservoir receives and exports through the same well-mixed unknown in the
    joint implicit solve. Both directed streams are retained, not netted away.
    For a source with no incoming
    flux, BE gives c=old/V_start, so depletion is exact in the discrete model.
    Export reservoirs retain the actual solved donor mix, including signed
    enthalpy and history. Empty exhausted stocks remain in the retained record
    but are omitted from the matrix until they participate again. No mutable
    head exists here: the workflow's existing compare-and-swap publishes both
    physical and reservoir successors, or neither.

    volume_m3 is the geometric measure G used by the transport graph. An
    optional exact material_quadrature_m3 field declares an independent material
    measure B, carried once through the same solve and numerical accounts as
    every other extensive stock. Neither admission nor restoration infers B
    from G, component densities or masses. Omission preserves the legacy schema.
    """
    def __init__(self, registry_id, rows: list[dict], *, field_names, nonnegative_fields, budget):
        self._closed, self._guard, self._initial = False, None, None
        self._budget = budget
        self._names = tuple(field_names)
        self._positive = tuple(nonnegative_fields)
        self._guard = budget.reserve(65536+8*_width(rows), category='finite-spatial-stock-admission')
        self._guard.__enter__()
        try:
            seen = set()
            for row in rows:
                ident = row['stock_id']
                seen.add(ident)
                self._check_fields(row)
            self._definition = dict(schema='atlas.finite-spatial-stocks.v1', registry_id=registry_id,
                field_names=list(self._names), nonnegative_fields=list(self._positive),
                initial_stocks=json.loads(_json(sorted(rows, key=lambda r: r['stock_id']))))
            self.owner_id = _hash(content_record(self._definition))
            self._initial = self._state(dict(schema='atlas.finite-spatial-stock-state.v1', owner_id=self.owner_id,
                intervals=0, parent_state_id=None, transport_id=None, stocks=self._definition['initial_stocks'],
                projection_accounts={r['stock_id']: {k: _enc(0) for k in self._names} for r in rows}))
        except BaseException:
            self.close(); raise

    def _check_fields(self, row):
        _q(row['volume_m3'])
        for v in row['exact'].values():
            _q(v)

    def _check_values(self, volume, values):
        if (_MATERIAL_QUADRATURE in values and not values[_MATERIAL_QUADRATURE] and
                any(v for k, v in values.items() if k != _MATERIAL_QUADRATURE)):
            raise TectonicsError('zero material quadrature cannot contain other extensive stocks')

    def _verify(self):
        if self._closed:
            raise TectonicsError('closed or changed finite spatial stock owner')

    def definition(self):
        self._verify()
        return dict(owner_id=self.owner_id, **json.loads(_json(self._definition)))

    def _checked_registry_id(self):
        self._verify()
        return json.loads(_json(self._definition['registry_id']))

    def initial(self):
        self._verify()
        return self._initial

    def _state(self, record):
        return _issue(FiniteStockState, record, self)

    def restore(self, record):
        """Immutable saved state validation, no transport or source reconstruction."""
        self._verify()
        with self._budget.reserve(65536+8*_width(record), category='finite-spatial-stock-restore'):
            for row, original in zip(record['stocks'], self._definition['initial_stocks']):
                self._check_fields(row)
            for account in record['projection_accounts'].values():
                tuple(map(_q, account.values()))
            if not record['intervals']:
                if record != self.initial().record():
                    raise TectonicsError('saved finite root differs from its declared funding')
                return self.initial()
            record.get('parent_state_id'); record.get('transport_id')
            body = {k: v for k, v in record.items() if k != 'state_id'}
            return self._state(body)

    def prepare(self, state, physical_graph, physical_stocks, exchanges, *, source_stage_id,
                transport_parent_id=None):
        with LIVE_FINITE.graph_input(physical_graph, budget=self._budget) as graph:
            return self._prepare_live(state, graph, physical_stocks, exchanges,
                source_stage_id=source_stage_id, transport_parent_id=transport_parent_id)

    def _prepare_joined(self, state, physical_graph, physical_stocks, exchanges, *, source_stage_id,
                        transport_parent_id, inputs, base_graph=None):
        if inputs is None:
            raise TypeError('joined handoff requires inputs stack')
        with LIVE_FINITE.graph_input(physical_graph, budget=self._budget) as graph:
            return self._prepare_live(state, graph, physical_stocks, exchanges,
                source_stage_id=source_stage_id, transport_parent_id=transport_parent_id, borrow_exact=True, inputs=inputs,
                base_graph=base_graph if type(graph) is dict and 'finite_inventory' not in graph else None)

    @inclusive_timing('finite-prepare')
    def _prepare_live(self, state, physical_graph, physical_stocks, exchanges, *, source_stage_id,
                transport_parent_id=None, borrow_exact=False, inputs=None, base_graph=None):
        """Attach certified positive physical exchange volumes before transport.

        Each exchange has one stock_id, physical_cell_id, direction ('supply'
        or 'export'), unique face_id, volume_m3 and physical_certificate_id.
        The physical graph may be open before augmentation; its start/end
        volumes cannot be changed by this helper to hide a missing exchange.
        """
        self._verify()
        transport_parent_id = state.state_id if transport_parent_id is None else transport_parent_id
        size = _proposal_work(physical_graph, physical_stocks, exchanges, state)
        with _workspace(self._budget, size, 'finite-spatial-stock-proposal') as owned:
            old = state.record()
            # Encoding copies exact declared geometry, not caller-owned mutable lists.
            if borrow_exact and type(physical_graph) is dict:
                graph = _borrowed_graph(physical_graph, len(old['stocks']), len(exchanges), self._budget, owned)
            else:
                graph = _clone_graph(physical_graph, self._budget, owned)
            cells, transfers = graph['cells'], graph['transfers']
            ids = [r['cell_id'] for r in cells]
            q_type = Q if _MPQ is None else _MPQ
            if borrow_exact:
                stocks = {k: [v if type(v) is q_type or type(v) is Q else q_type(v) for v in physical_stocks[k]]
                          for k in self._names}
            else:
                stocks = {k: [q_type(v) for v in physical_stocks[k]] for k in self._names}
            by_id = {r['stock_id']: r for r in old['stocks']}
            nodes = {key: 'finite-stock:'+key for key in by_id}
            delta = dict.fromkeys(by_id, Q(0))
            used = set()
            for row in exchanges:
                key, cell, fid = row['stock_id'], row['physical_cell_id'], row['face_id']
                row['physical_certificate_id']
                volume = _q(row['volume_m3'])
                if row['direction'] == 'supply' and by_id[key]['kind'] in ('source', 'reservoir'):
                    donor, receiver = nodes[key], cell
                    delta[key] -= volume
                elif row['direction'] == 'export' and by_id[key]['kind'] in ('sink', 'reservoir'):
                    donor, receiver = cell, nodes[key]
                    delta[key] += volume
                else:
                    raise TectonicsError('supply/export direction disagrees with declared finite owner')
                used.add(key)
                transfers.append(dict(face_id=fid, donor=donor, receiver=receiver, volume_m3=_enc(volume),
                                      physical_certificate_id=row['physical_certificate_id']))
            active = []
            for key, row in by_id.items():
                before = _q(row['volume_m3']); after = before+delta[key]
                if not before and key not in used:
                    continue
                active.append(key)
                cells.append(dict(cell_id=nodes[key], kind='inventory', stock_id=key,
                                  start_volume_m3=_enc(before), end_volume_m3=_enc(after)))
                for name in stocks:
                    stocks[name].append(_q(row['exact'][name], q_type))
            volume_balance = {r['cell_id']: _q(r['start_volume_m3'])-_q(r['end_volume_m3']) for r in cells}
            for row in transfers:
                if row['donor'] not in volume_balance or row['receiver'] not in volume_balance:
                    raise TectonicsError('unowned physical transfer in finite graph')
                amount = _q(row['volume_m3'])
                volume_balance[row['donor']] -= amount
                volume_balance[row['receiver']] += amount
            if any(volume_balance.values()):
                raise TectonicsError('physical plus finite-stock graph violates exact GCL')
            graph['finite_inventory'] = dict(owner_id=self.owner_id, state_id=state.state_id,
                registry_id=self._definition['registry_id'], exchanges=exchanges)
            proposal = _issue(FiniteStockProposal, dict(schema='atlas.finite-spatial-stock-proposal.v1',
                owner_id=self.owner_id, parent=old, source_stage_id=source_stage_id,
                transport_parent_id=transport_parent_id,
                graph=graph, physical_cell_ids=ids, active_stock_ids=active,
                stocks={k: list(map(_enc, v)) for k, v in stocks.items()}), self, base_graph=base_graph)
            if inputs is None:
                return proposal
            if not LIVE_FINITE.LIVE_COMPOSITE.is_compact(proposal._raw):
                # The caller holds the physical graph open through the measure audit.
                # Carry the existing leases for its augmented lists, rows and exact stocks.
                inputs.enter_context(owned.pop_all())
                return proposal, graph, {key: tuple(stocks[key]) for key in sorted(stocks)}
            return proposal, None, None

    def finish_record(self, proposal, result, *, _result_record=None):
        """Read actual joined face transfers; return the uncommitted successor's record.

        ``_result_record``: the result's record as its caller already holds it open (the caller closes it).
        """
        self._verify()
        budget = self._budget
        chunks = getattr(proposal, '_chunks', None)
        raw = getattr(proposal, '_raw', None)
        is_bytes = not LIVE_FINITE.LIVE_COMPOSITE.is_compact(raw)
        with ExitStack() as held:
            r = (held.enter_context(LIVE_SPATIAL.transport_access(result)) if _result_record is None
                 else _result_record)
            span = getattr(proposal, '_graph_span', None) if is_bytes else None
            if span is not None:
                # Decode only the parent and the cells holding the end volumes.
                if chunks is not None:
                    first, last = chunks.parent_span_in_tail
                    size = last - first
                else:
                    deltas = getattr(proposal, '_delta_spans', None)
                    if deltas is None:
                        cells = member_span(raw, 'cells', start=span[0])
                    else:
                        first, last = deltas['cells']
                        cells = (span[0] + first, span[0] + last)
                    parent = proposal._parent_span
                    size = parent[1] - parent[0] + cells[1] - cells[0]
                with _workspace(budget, size, 'finite-spatial-stock-finish-slices'):
                    parts = ((chunks.parent_bytes, chunks.delta['cells']) if chunks is not None
                             else (raw[slice(*parent)], raw[slice(*cells)]))
                    held.enter_context(budget.reserve(sum(map(_decoded_json_capacity, parts)),
                                                      category='finite-spatial-stock-finish-proposal'))
                    with _workspace(budget, sum(map(_decode_workspace, parts)), 'finite-spatial-stock-finish-decode'):
                        record = dict(parent=json.loads(parts[0]), graph=dict(cells=json.loads(parts[1])))
                    del parts
            elif is_bytes:
                if chunks is not None:
                    held.enter_context(_workspace(budget, chunks.total_bytes, 'finite-stock-fallback-join'))
                encoded = proposal._encoded
                # The decoded proposal is this call's alone: funded for as long as it lives.
                held.enter_context(budget.reserve(_decoded_json_capacity(encoded),
                                                  category='finite-spatial-stock-finish-proposal'))
                with _workspace(budget, _decode_workspace(encoded), 'finite-spatial-stock-finish-decode'):
                    record = dict(proposal_id=proposal.proposal_id, **json.loads(encoded))
                del encoded
            else:
                record = proposal.record()
                held.callback(record.close)
            with LIVE_SPATIAL.access(record) as p:
                with budget.reserve(131072+self._finish_width(p, r), category='finite-spatial-stock-finish'):
                    new = self._finished_record(p, r, in_place=True)
                    return dict(state_id=_hash(new), **new)

    def _finish_width(self, p, r):
        """What finishing allocates: the parent's copy, hash encoding and output; the cell position and end
        volume tables; and the solved rationals read at the finite stocks' own cells (not the whole mesh table)."""
        parent, names = p['parent'], self._names
        nodes = {'finite-stock:'+row['stock_id'] for row in parent['stocks']}
        tables = [r[key][name] for key in ('exact_stocks', 'exact_projection_accounts') for name in names]
        read = sum(_width(table[at]) for at, key in enumerate(r['cell_ids']) if key in nodes for table in tables)
        return (12*LIVE_FINITE.width(parent, _width)+8*_width(r['cell_ids'])+512*len(p['graph']['cells'])+8*read)

    def _finished_record(self, p, r, *, in_place=False):
        positions = {key: i for i, key in enumerate(r['cell_ids'])}
        endvol = {row['cell_id']: row['end_volume_m3'] for row in p['graph']['cells']}
        parent = p['parent']
        parent_state_id = parent['state_id']
        # ``in_place``: finish_record decoded a bytes-held proposal for that call alone, so its parent record is
        # that call's own to finish. Any other caller's record, and a packed one (a view), is copied out.
        new = parent if in_place and type(p) is dict and type(parent) is dict else json.loads(_json(parent))
        for row in new['stocks']:
            node = 'finite-stock:'+row['stock_id']
            if node not in positions:
                continue
            at = positions[node]
            # G follows geometric face-volume debits; B below is read from
            # the actual joined solve, never recomputed from this endpoint G.
            row['volume_m3'] = endvol[node]
            for name in self._names:
                row['exact'][name] = r['exact_stocks'][name][at]
                account = new['projection_accounts'][row['stock_id']]
                account[name] = _enc(_q(account[name])+_q(r['exact_projection_accounts'][name][at]))
            self._check_fields(row)
        new.pop('state_id')
        new.update(intervals=new['intervals']+1, parent_state_id=parent_state_id, transport_id=r['result_id'])
        return new

    def validate_saved(self, state_record, proposal_record, transport_record):
        """Bind saved stock to the caller-authenticated actual numerical audit.

        No solve or replay. Caller must first authenticate the saved transport
        arrays against its result_id, as SpatialOwner.validate_exchange does.
        """
        self._verify()
        with self._budget.reserve(131072+8*sum(map(_width, (state_record, proposal_record, transport_record))),
                                  category='finite-spatial-stock-audit'):
            self.restore(proposal_record['parent'])
            self._finished_record(proposal_record, transport_record)

    def close(self):
        if not self._closed:
            self._closed = True
            self._initial = None
            if self._guard is not None:
                self._guard.__exit__(None, None, None)
                self._guard = None

    def __enter__(self):
        self._verify()
        return self

    def __exit__(self, *_):
        self.close()
