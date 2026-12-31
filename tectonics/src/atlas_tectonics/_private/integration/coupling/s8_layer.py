"""Private S8 thin-front v1 (g = 0) layer state and disposition helpers.

Operates directly on raw s8-layer-v1 dicts to decide pre-transport fold-backs,
closed faces, exact conservation of proved per-pair transfers, and transport
alignment bindings without duplicating layer layout or grid constants.
SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from fractions import Fraction as Q
from typing import Any

from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from atlas_tectonics.integration.resources import canonical_json as _json, json_sha256

STATE_KEY = 's8-layer-v1'
_TOP_KEYS = frozenset(('sources', 'active', 'retired'))
_PAIR_CORE = frozenset(('h_by_cell', 'age', 'row_L', 'row_R', 'birth_time_s', 'provenance'))
_GROUP_CORE = frozenset(('h_by_cell', 'age', 'birth_time_s', 'provenance'))
_STOCK_PREFIX = 'finite-stock:'


def _as_q(value: Any) -> Q:
    if type(value) is Q:
        return value
    if type(value) is list and len(value) == 2 and type(value[0]) is str and type(value[1]) is str:
        return _q(value, Q)
    if type(value) is int:
        return Q(value)
    if type(value) is not bool and hasattr(value, 'numerator') and hasattr(value, 'denominator'):
        return Q(int(value.numerator), int(value.denominator))
    raise TectonicsError(f'invalid exact scalar: {value!r}')


def _plain_json(value: Any) -> Any:
    """Normalise exact rationals and containers into plain JSON-compatible types for _width/hashing."""
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) is Q or (hasattr(value, 'numerator') and hasattr(value, 'denominator') and type(value) is not bool):
        return _enc(_as_q(value))
    if type(value) in (list, tuple):
        return [_plain_json(item) for item in value]
    if type(value) is dict:
        out: dict[str, Any] = {}
        for k, v in sorted(value.items(), key=lambda kv: str(kv[0])):
            if type(k) is tuple:
                sk = _json([str(part) for part in k]).decode('ascii')
            elif type(k) is str:
                sk = k
            else:
                raise TectonicsError(f'group_fields dict key must be str or tuple: {k!r}')
            out[sk] = _plain_json(v)
        return out
    raise TectonicsError(f'unsupported non-JSON value in group_fields: {type(value).__name__}')


def start_cell_map(geometry: dict[str, Any], finite_exchanges: Any = None) -> dict[str, str | None] | None:
    """Build 1-to-1 parent_cell_id -> cell_id map from identity_start_cells (None when absent).

    Collar cells and finite-stock nodes keep their names. Split or merged parent IDs map to None.
    """
    identity_cells = geometry.get('identity_start_cells')
    if identity_cells is None:
        return None
    geom_cells: set[str] = set()
    keep_names: set[str] = set()
    for row in geometry.get('cells', ()):
        cid = row['cell_id']
        geom_cells.add(cid)
        if row.get('kind') == 'collar':
            keep_names.add(cid)
    for row in geometry.get('selected_finite_inventory_volumes') or ():
        node = _STOCK_PREFIX + row['stock_id'].removeprefix(_STOCK_PREFIX)
        geom_cells.add(node)
        keep_names.add(node)
    for ex in finite_exchanges or ():
        node = _STOCK_PREFIX + ex['stock_id'].removeprefix(_STOCK_PREFIX)
        geom_cells.add(node)
        keep_names.add(node)

    parent_to_child: dict[str, str | None] = {}
    child_to_parent: dict[str, str] = {}
    for item in identity_cells:
        parent_id, child_id = item['parent_cell_id'], item['cell_id']
        if parent_id in parent_to_child and parent_to_child[parent_id] != child_id:
            parent_to_child[parent_id] = None
            continue
        prev_parent = child_to_parent.get(child_id)
        if prev_parent is not None and prev_parent != parent_id:
            parent_to_child[prev_parent] = None
            parent_to_child[parent_id] = None
            continue
        child_to_parent[child_id] = parent_id
        parent_to_child[parent_id] = child_id if child_id in geom_cells else None
    for cid in keep_names:
        parent_to_child.setdefault(cid, cid)
    return parent_to_child


def _rename_pair_start(
    pair: dict[str, Any], h0: dict[str, Q], cell_map: dict[str, str | None] | None, *, need_copy: bool = True,
) -> tuple[dict[str, Q], dict[str, Any], set[str]] | None:
    """Rename start-of-interval cell IDs via start_cell_map; returns None if any cell cannot rename."""
    if cell_map is None:
        return h0, (copy.deepcopy(pair) if need_copy else pair), _pair_cells(pair, h0)

    def _m(cid: str) -> str | None:
        return cell_map.get(cid)

    new_h0: dict[str, Q] = {}
    for cid, val in h0.items():
        ncid = _m(cid)
        if ncid is None:
            return None
        new_h0[ncid] = new_h0.get(ncid, Q(0)) + val
    cells_out = set(new_h0)
    if not need_copy:
        for side in ('cells_L', 'cells_R'):
            for item in pair.get(side) or ():
                ncid = _m(item[0])
                if ncid is None:
                    return None
                cells_out.add(ncid)
        for cid in pair.get('cell_shares') or ():
            ncid = _m(cid)
            if ncid is None:
                return None
            cells_out.add(ncid)
        for cid in pair.get('cells') or ():
            ncid = _m(cid)
            if ncid is None:
                return None
            cells_out.add(ncid)
        return new_h0, pair, cells_out
    new_pair = copy.deepcopy(pair)
    new_pair['h_by_cell'] = {k: _enc(v) for k, v in sorted(new_h0.items())}
    for side in ('cells_L', 'cells_R'):
        if pair.get(side):
            renamed_side = []
            for item in pair[side]:
                ncid = _m(item[0])
                if ncid is None:
                    return None
                renamed_side.append([ncid, *item[1:]])
            new_pair[side] = renamed_side
    if pair.get('cell_shares'):
        renamed_shares = {}
        for cid, share_val in pair['cell_shares'].items():
            ncid = _m(cid)
            if ncid is None:
                return None
            renamed_shares[ncid] = share_val
        new_pair['cell_shares'] = renamed_shares
    if pair.get('cells'):
        renamed_cells = []
        for cid in pair['cells']:
            ncid = _m(cid)
            if ncid is None:
                return None
            renamed_cells.append(ncid)
        new_pair['cells'] = renamed_cells
    return new_h0, new_pair, _pair_cells(new_pair, new_h0)


def _decode_h(raw: Any, *, strict: bool = True) -> dict[str, Q] | None:
    if type(raw) is not dict:
        if strict:
            raise TectonicsError('h_by_cell must be a dict')
        return None
    return {k: _as_q(v) for k, v in sorted(raw.items())}


def _contact_faces(pair: dict[str, Any]) -> tuple[bool, tuple[str, ...]]:
    contacts = pair.get('contacts')
    faces: list[str] = []
    has_contact = False
    if contacts is not None:
        if type(contacts) not in (list, tuple) or not contacts:
            raise TectonicsError('layer contacts requires a non-empty sequence of [face_id, sign]')
        for item in contacts:
            if (type(item) not in (list, tuple) or len(item) != 2 or not item[0]
                    or type(item[1]) is not int or item[1] not in (-1, 1)):
                raise TectonicsError('layer contact requires [face_id, sign] with sign in (-1, 1)')
            faces.append(str(item[0]))
        has_contact = True
    elif pair.get('contact') is not None:
        contact = pair['contact']
        if (type(contact) not in (list, tuple) or len(contact) != 2 or not contact[0]
                or type(contact[1]) is not int or contact[1] not in (-1, 1)):
            raise TectonicsError('layer contact requires [face_id, sign] with sign in (-1, 1)')
        faces.append(str(contact[0]))
        has_contact = True
    extra_closed = pair.get('closed_faces')
    if extra_closed is not None:
        if type(extra_closed) not in (list, tuple) or any(type(f) is not str or not f for f in extra_closed):
            raise TectonicsError('closed_faces must be a sequence of non-empty face_id strings')
        faces.extend(extra_closed)
    if has_contact:
        return True, tuple(dict.fromkeys(faces))
    prov = pair.get('provenance')
    fid = pair.get('face_id') if pair.get('face_id') is not None else (
        prov.get('face_id') if type(prov) is dict else None)
    return False, (() if fid is None else (str(fid),))


def _pair_cells(pair: dict[str, Any], h_by_cell: dict[str, Q]) -> set[str]:
    cells = set(h_by_cell)
    for side in ('cells_L', 'cells_R'):
        cells.update(item[0] for item in (pair.get(side) or ()))
    if pair.get('cell_shares'):
        cells.update(pair['cell_shares'])
    if pair.get('cells'):
        cells.update(pair['cells'])
    return cells


def _is_moving_record(pair: dict[str, Any]) -> bool:
    return bool(
        pair.get('group_id')
        or pair.get('members')
        or pair.get('contacts')
        or str(pair.get('kind', '')).startswith(('collar-moving', 'moving'))
    )


def _is_valid_record_shape(rec: Any) -> bool:
    if type(rec) is not dict or type(rec.get('age')) is not int or rec['age'] < 0:
        return False
    core = _GROUP_CORE if (rec.get('members') or rec.get('contacts')) else _PAIR_CORE
    return core.issubset(rec)


_HAS_TRANSFER = ((None, None, None),)


def _index_transfers(geometry: dict[str, Any], finite_exchanges: Any, *, need_proofs: bool = True):
    geom_cells: set[str] = set()
    geom_kinds: dict[str, str] = {}
    geom_start_vols: dict[str, Q] = {}
    for row in geometry.get('cells', ()):
        geom_cells.add(row['cell_id'])
    for row in geometry.get('selected_finite_inventory_volumes') or ():
        norm = row['stock_id'].removeprefix(_STOCK_PREFIX)
        node = _STOCK_PREFIX + norm
        geom_cells.add(node)
        if need_proofs:
            if row.get('stock_kind'):
                geom_kinds[norm] = row['stock_kind']
            if row.get('start_volume_m3') is not None:
                geom_start_vols[node] = _as_q(row['start_volume_m3'])

    incident: dict[str, Any] = {}
    valid_keys: dict[tuple[str, str, str], Q | None] = {}
    dup_keys: set[tuple[str, str, str]] = set()

    def _record(fid: Any, donor: Any, recv: Any, raw_vol: Any) -> None:
        if not need_proofs:
            if donor:
                incident[donor] = _HAS_TRANSFER
            if recv and recv != donor:
                incident[recv] = _HAS_TRANSFER
            return
        key = (fid, donor, recv)
        vol = None if raw_vol is None else _as_q(raw_vol)
        if fid and donor and recv:
            if key in valid_keys:
                dup_keys.add(key)
                return
            valid_keys[key] = vol
        if donor:
            incident.setdefault(donor, []).append(key)
        if recv and recv != donor:
            incident.setdefault(recv, []).append(key)

    for trow in geometry.get('transfers', ()):
        _record(trow.get('face_id'), trow.get('donor'), trow.get('receiver'),
                trow.get('volume_m3') if need_proofs else None)
    for ex in finite_exchanges or ():
        node = _STOCK_PREFIX + ex['stock_id'].removeprefix(_STOCK_PREFIX)
        cell, direction = ex['physical_cell_id'], ex['direction']
        if direction == 'export':
            donor, recv = cell, node
        elif direction == 'supply':
            donor, recv = node, cell
        else:
            raise TectonicsError(f'unsupported finite_exchanges direction: {direction}')
        geom_cells.add(node)
        _record(ex['face_id'], donor, recv, ex.get('volume_m3') if need_proofs else None)
    return geom_cells, geom_kinds, geom_start_vols, incident, valid_keys, dup_keys


def _validate_proved_pair(
    h0: dict[str, Q], entry: Any, *,
    valid_keys: dict[tuple[str, str, str], Q | None], dup_keys: set[tuple[str, str, str]], geom_kinds: dict[str, str],
) -> tuple[
    dict[str, Any], tuple[str, ...], dict[tuple[str, str, str], Q],
    set[str], set[str], set[str], set[str], dict[str, Any],
] | str:
    if type(entry) is not dict or type(entry.get('transfer_anomaly_j')) is not dict:
        return 'invalid_proved_transfers'
    raw_post_rec = entry.get('post_record')
    if not _is_valid_record_shape(raw_post_rec):
        return 'invalid_proved_transfers'
    post_h = _decode_h(raw_post_rec['h_by_cell'], strict=False)
    if post_h is None:
        return 'invalid_proved_transfers'
    has_contact, post_face_ids = _contact_faces(raw_post_rec)
    if not has_contact:
        return 'missing_contact'

    raw_group_fields = entry.get('group_fields')
    if raw_group_fields is None:
        group_fields: dict[str, Any] = {}
    elif type(raw_group_fields) is dict:
        try:
            group_fields = _plain_json(raw_group_fields)
        except TectonicsError:
            return 'invalid_proved_transfers'
    else:
        return 'invalid_proved_transfers'

    extra_closed = group_fields.get('closed_faces')
    if extra_closed is not None:
        if type(extra_closed) is not list or any(type(f) is not str or not f for f in extra_closed):
            return 'invalid_proved_transfers'
        post_face_ids = tuple(dict.fromkeys((*post_face_ids, *extra_closed)))

    raw_carved = entry.get('carved_reservoirs')
    if raw_carved is None:
        raw_carved = raw_post_rec.get('carved_reservoirs')
    if raw_carved is None:
        carved_reservoirs: set[str] = set()
    elif type(raw_carved) in (list, tuple, set, frozenset) and all(type(s) is str and s for s in raw_carved):
        carved_reservoirs = {s.removeprefix(_STOCK_PREFIX) for s in raw_carved}
    else:
        return 'invalid_proved_transfers'

    proved_m: dict[tuple[str, str, str], Q] = {}
    div_m: dict[str, Q] = {}
    receivers, sink_receivers, source_donors, reservoir_nodes = set(), set(), set(), set()
    for key, raw_val in entry['transfer_anomaly_j'].items():
        if type(key) is not tuple or len(key) != 3 or any(type(v) is not str or not v for v in key):
            return 'invalid_proved_transfers'
        if key in dup_keys:
            return 'duplicate_transfer_key'
        if key not in valid_keys:
            return 'phantom_transfer'
        m_val = _as_q(raw_val)
        _, donor, recv = key
        donor_norm = donor.removeprefix(_STOCK_PREFIX)
        donor_kind = geom_kinds.get(donor_norm)
        is_stock_donor = donor.startswith(_STOCK_PREFIX) or donor in geom_kinds
        is_source_donor = is_stock_donor and donor_kind == 'source'
        is_reservoir_donor = is_stock_donor and donor_kind == 'reservoir' and donor_norm in carved_reservoirs
        if is_stock_donor and m_val and not (is_source_donor or is_reservoir_donor):
            return 'finite_stock_donor'
        if is_source_donor and (h0.get(donor, Q(0)) or post_h.get(donor, Q(0))):
            return 'finite_stock_donor'
        recv_norm = recv.removeprefix(_STOCK_PREFIX)
        recv_kind = geom_kinds.get(recv_norm)
        is_sink = recv_kind == 'sink'
        is_reservoir_recv = recv_kind == 'reservoir' and recv_norm in carved_reservoirs
        if m_val and (recv_kind is not None or recv.startswith(_STOCK_PREFIX)) and not (is_sink or is_reservoir_recv):
            return f'unsupported_stock_kind:{recv_kind}' if recv_kind is not None else 'unclassified_finite_stock'
        proved_m[key] = m_val
        if is_source_donor:
            source_donors.add(donor)
        elif is_reservoir_donor:
            reservoir_nodes.add(donor)
        else:
            div_m[donor] = div_m.get(donor, Q(0)) + m_val
        if is_sink:
            sink_receivers.add(recv)
        elif is_reservoir_recv:
            reservoir_nodes.add(recv)
        else:
            div_m[recv] = div_m.get(recv, Q(0)) - m_val
            if m_val:
                receivers.add(recv)

    # Named proved carved reservoir endpoints are deferred to _resolve_reservoir_stocks.
    for node in set(h0) | set(post_h):
        norm = node.removeprefix(_STOCK_PREFIX)
        if node.startswith(_STOCK_PREFIX) and geom_kinds.get(norm) == 'reservoir' and norm in carved_reservoirs:
            reservoir_nodes.add(node)
    ordinary_cells = (set(h0) | set(post_h) | set(div_m)) - reservoir_nodes
    if any(h0.get(c, Q(0)) - post_h.get(c, Q(0)) != div_m.get(c, Q(0)) for c in ordinary_cells):
        return 'conservation_mismatch'
    updated_rec = copy.deepcopy(raw_post_rec)
    updated_rec['h_by_cell'] = {k: _enc(v) for k, v in sorted(post_h.items())}
    return updated_rec, post_face_ids, proved_m, receivers, sink_receivers, source_donors, reservoir_nodes, group_fields


def _resolve_source_donors(candidates, *, incident, valid_keys, dup_keys, geom_start_vols):
    """Validate uniform-concentration signed M!=0 kind=='source' donors to a fixed point."""
    folded: list[tuple[str, Any]] = []
    while candidates:
        combined_m: dict[tuple[str, str, str], Q] = {}
        donors_active: dict[str, list[str]] = {}
        for pid, cand in candidates.items():
            for key, mv in cand[5].items():
                combined_m[key] = combined_m.get(key, Q(0)) + mv
            for donor in cand[6]:
                donors_active.setdefault(donor, []).append(pid)
        bad_pids: set[str] = set()
        source_cell_h: dict[str, Q] = {}
        for donor, pids in sorted(donors_active.items()):
            outgoing = [r for r in incident.get(donor, ()) if r[1] == donor]
            if not any(combined_m.get(r, Q(0)) for r in outgoing):
                continue
            v_start = geom_start_vols.get(donor)
            ok = (v_start is not None and v_start > 0
                  and not any(c[1].get(donor, Q(0)) for c in candidates.values())
                  and not any(r[2] == donor for r in incident.get(donor, ())))
            concs: set[Q] = set()
            vol_sum = Q(0)
            if ok:
                for row in outgoing:
                    vol = valid_keys.get(row)
                    if not row[0] or row in dup_keys or row not in combined_m or vol is None or vol <= 0:
                        ok = False
                        break
                    concs.add(combined_m[row] / vol)
                    vol_sum += vol
            if not ok or len(concs) != 1 or vol_sum > v_start:
                bad_pids.update(pids)
            else:
                source_cell_h[donor] = next(iter(concs)) * v_start
        if not bad_pids:
            return source_cell_h, folded
        for pid in sorted(bad_pids):
            folded.append((pid, candidates.pop(pid)))
    return {}, folded


def _resolve_reservoir_stocks(candidates, *, incident, valid_keys, dup_keys, geom_start_vols):
    """Validate carved basal kind=='reservoir' post-incoming mixing c=(H+A)/(V+I) to a fixed point."""
    folded: list[tuple[str, Any]] = []
    while candidates:
        combined_m: dict[tuple[str, str, str], Q] = {}
        reservoirs_active: dict[str, list[str]] = {}
        for pid, cand in candidates.items():
            for key, mv in cand[5].items():
                combined_m[key] = combined_m.get(key, Q(0)) + mv
            for rnode in cand[8]:
                reservoirs_active.setdefault(rnode, []).append(pid)
        bad_pids: set[str] = set()
        for rnode, pids in sorted(reservoirs_active.items()):
            rows = incident.get(rnode, ())
            incoming = [r for r in rows if r[2] == rnode]
            outgoing = [r for r in rows if r[1] == rnode]
            v_start = geom_start_vols.get(rnode)
            h_start = sum((candidates[pid][1].get(rnode, Q(0)) for pid in pids), Q(0))
            h_post = sum((_as_q(candidates[pid][7]['h_by_cell'][rnode])
                          for pid in pids if rnode in candidates[pid][7]['h_by_cell']), Q(0))
            ok = v_start is not None and v_start >= 0 and (v_start > 0 or h_start == 0)
            vol_in, anom_in = Q(0), Q(0)
            vol_out = Q(0)
            if ok:
                for row in incoming:
                    vol = valid_keys.get(row)
                    if not row[0] or row in dup_keys or row not in combined_m or vol is None or vol <= 0:
                        ok = False
                        break
                    vol_in += vol
                    anom_in += combined_m[row]
            if ok:
                v_avail = v_start + vol_in
                if v_avail == 0:
                    if h_start != 0 or anom_in != 0 or h_post != 0 or outgoing:
                        ok = False
                else:
                    for row in outgoing:
                        vol = valid_keys.get(row)
                        if not row[0] or row in dup_keys or row not in combined_m or vol is None or vol <= 0:
                            ok = False
                            break
                        vol_out += vol
                    if ok and vol_out > v_avail:
                        ok = False
                    if ok:
                        conc = (h_start + anom_in) / v_avail
                        if any(combined_m[row] != valid_keys[row] * conc for row in outgoing):
                            ok = False
                        elif h_post != (v_avail - vol_out) * conc:
                            ok = False
            if not ok:
                bad_pids.update(pids)
        if not bad_pids:
            return folded
        for pid in sorted(bad_pids):
            folded.append((pid, candidates.pop(pid)))
    return folded


def _encode_anomalies(cell_anomaly_j: dict[str, Q], transfer_anomaly_j: dict[tuple[str, str, str], Q]):
    return (
        {k: _enc(v) for k, v in sorted(cell_anomaly_j.items())},
        [dict(face_id=fid, donor=d, receiver=r, anomaly_j=_enc(v))
         for (fid, d, r), v in sorted(transfer_anomaly_j.items())],
    )


def _make_tombstone(pid: str, pair: dict[str, Any], birth_enc: list[str], face_id: str | None, reason: str):
    row: dict[str, Any] = dict(
        pair_id=pid, generation=pair['age'], reason=reason, status='UNRESOLVED',
        birth_time_s=birth_enc, provenance=copy.deepcopy(pair['provenance']),
    )
    if 'row_L' in pair:
        row['row_L'] = pair['row_L']
    if 'row_R' in pair:
        row['row_R'] = pair['row_R']
    if pair.get('members'):
        row['members'] = list(pair['members'])
    if face_id is not None:
        row['face_id'] = face_id
    return row


def _gl3_binding(method, contact_sides, rwall_cells, mixed_receiver_donors, origin_start_sha256):
    from atlas_tectonics.integration.coupling.spatial_transport import GL3_METHODS
    if method not in GL3_METHODS:
        return {}
    return dict(contact_sides=contact_sides, rwall_cells=rwall_cells,
                mixed_receiver_donors=mixed_receiver_donors, origin_start_sha256=origin_start_sha256)


def _make_disposition_id(*, parent_state_id, method, field_name, active_pairs, retired_pairs,
                         closed_faces, cell_anomaly_j, transfer_anomaly_j, post_transport_state,
                         contact_sides=(), rwall_cells=(), mixed_receiver_donors=(), origin_start_sha256=None) -> str:
    enc_cells, enc_transfers = _encode_anomalies(cell_anomaly_j, transfer_anomaly_j)
    return json_sha256(dict(
        parent_state_id=parent_state_id, method=method, field_name=field_name,
        active_pairs=list(active_pairs), retired_pairs=list(retired_pairs), closed_faces=list(closed_faces),
        cell_anomaly_j=enc_cells, transfer_anomaly_j=enc_transfers, post_transport_state=post_transport_state,
        **_gl3_binding(method, contact_sides, rwall_cells, mixed_receiver_donors, origin_start_sha256),
    ))


@dataclass(frozen=True, slots=True, weakref_slot=True)
class LayerTransportPlan:
    """Immutable pre-transport disposition binding and post-transport s8-layer-v1 state."""
    disposition_id: str
    parent_state_id: str | None
    method: str
    field_name: str
    active_pairs: tuple[str, ...]
    retired_pairs: tuple[dict[str, Any], ...]
    closed_faces: tuple[str, ...]
    cell_anomaly_j: dict[str, Q]
    transfer_anomaly_j: dict[tuple[str, str, str], Q]
    post_transport_state: dict[str, Any]
    # Live scoring operands only. The heat successor owns the encoded prefix.
    pending_scores: dict = field(default_factory=dict, repr=False, compare=False)
    contact_sides: tuple = ()
    rwall_cells: tuple[str, ...] = ()
    mixed_receiver_donors: tuple[str, ...] = ()
    origin_start_sha256: str | None = None
    origin_start_k: dict | None = field(default=None, repr=False, compare=False)

    @property
    def group_fields(self) -> dict[str, Any]:
        return self.post_transport_state.get('groups', {})

    def refuse_endpoint(self, at, keys, transfers, background, reason):
        """Blame only moving groups that could affect this endpoint. No work on successful solves."""
        from atlas_tectonics._private.integration.heat.contact_history import Unresolved
        cell = keys[at]
        if background:
            # Only a start debit can lower ordinary heat. Follow the implicit upwind dependencies.
            incoming = {}
            for donor, receiver, volume in transfers:
                if volume:
                    incoming.setdefault(receiver, []).append(donor)
            seen, pending = {at}, [at]
            while pending:
                for donor in incoming.get(pending.pop(), ()):
                    if donor not in seen:
                        seen.add(donor)
                        pending.append(donor)
            responsible = {keys[i] for i in seen if self.cell_anomaly_j.get(keys[i], 0) > 0}
            groups = [pid for pid, fields in self.group_fields.items()
                      if not responsible.isdisjoint(fields.get('debits', ()))]
        else:
            groups = [pid for pid, fields in self.group_fields.items()
                      if cell in fields.get('stock_nodes', ()) or
                      _as_q(self.post_transport_state['active'][pid]['h_by_cell'].get(cell, 0)) < 0]
        if groups:
            raise Unresolved({pid: (reason,) for pid in groups})

    def binding_record(self) -> dict[str, Any]:
        enc_cells, enc_transfers = _encode_anomalies(self.cell_anomaly_j, self.transfer_anomaly_j)
        return dict(
            disposition_id=self.disposition_id, parent_state_id=self.parent_state_id, method=self.method,
            field_name=self.field_name, active_pairs=list(self.active_pairs),
            retired_pairs=copy.deepcopy(list(self.retired_pairs)), closed_faces=list(self.closed_faces),
            cell_anomaly_j=enc_cells, transfer_anomaly_j=enc_transfers,
            **_gl3_binding(self.method, self.contact_sides, self.rwall_cells,
                           self.mixed_receiver_donors, self.origin_start_sha256),
        )

    def align_indexed(self, cell_ids, face_ids, transfers) -> tuple[tuple[Q, ...], tuple[Q, ...]]:
        cell_index = {cid: i for i, cid in enumerate(cell_ids)}
        cell_h = [Q(0)] * len(cell_ids)
        for cid, val in self.cell_anomaly_j.items():
            idx = cell_index.get(cid)
            if idx is None:
                if val:
                    raise TectonicsError(f'layer anomaly references missing cell {cid}')
                continue
            cell_h[idx] = val
        face_m = [Q(0)] * len(transfers)
        if not self.transfer_anomaly_j:
            return tuple(cell_h), tuple(face_m)
        if face_ids is None:
            raise TectonicsError('transport operator lacks face_ids for transfer anomaly alignment')
        transfer_index: dict[tuple[str, str, str], int] = {}
        for fi, (fid, (i, j, _)) in enumerate(zip(face_ids, transfers, strict=True)):
            if fid is None:
                continue
            key = (str(fid), cell_ids[i], cell_ids[j])
            if key in transfer_index:
                if key in self.transfer_anomaly_j:
                    raise TectonicsError(f'ambiguous duplicate transfer key {key} in transport geometry')
                continue
            transfer_index[key] = fi
        for key, val in self.transfer_anomaly_j.items():
            fi = transfer_index.get(key)
            if fi is None:
                raise TectonicsError(f'layer transfer anomaly references missing transfer {key}')
            face_m[fi] = val
        return tuple(cell_h), tuple(face_m)


def _moving_group_components(active_meta: dict[str, tuple[bool, str | None, set[str], tuple[str, ...]]]) -> dict[str, set[str]]:
    """Build connected components among moving records sharing group_id, cell, stock, or face."""
    moving_ids = [pid for pid, (is_mov, _, _, _) in active_meta.items() if is_mov]
    if len(moving_ids) < 2:
        return {pid: {pid} for pid in moving_ids}
    parent = {pid: pid for pid in moving_ids}

    def _find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: str, b: str) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    seen_token: dict[tuple[str, str], str] = {}
    for pid in moving_ids:
        _, gid, cells, faces = active_meta[pid]
        tokens = [('cell', c) for c in cells] + [('face', f) for f in faces]
        if gid:
            tokens.append(('group', gid))
        for tok in tokens:
            prev = seen_token.get(tok)
            if prev is None:
                seen_token[tok] = pid
            else:
                _union(prev, pid)
    groups: dict[str, set[str]] = {}
    for pid in moving_ids:
        groups.setdefault(_find(pid), set()).add(pid)
    return {pid: groups[_find(pid)] for pid in moving_ids}


def prepare_transport_disposition(
    layer_state: Any, geometry: dict[str, Any], *, method: str = 'implicit-upwind',
    parent_state_id: str | None = None, proved_transfers_by_pair: dict[str, dict[str, Any]] | None = None,
    triggers_by_pair: dict[str, list[str] | tuple[str, ...]] | None = None,
    finite_exchanges: Any = None, field_name: str = 'enthalpy_j',
    cell_map: dict[str, str | None] | None = None, transfer_index=None, origin_state=None, origin_runtime=None,
) -> LayerTransportPlan:
    """Decide v1/moving fold-backs, closed faces, and proved transfer anomalies before transport."""
    from atlas_tectonics.integration.coupling.spatial_transport import GL3_METHODS, PLM_METHODS

    if layer_state is None:
        sources, active, retired = {}, {}, {}
    elif type(layer_state) is not dict or not _TOP_KEYS.issubset(layer_state):
        raise TectonicsError(f'{STATE_KEY} state must be None or a dict containing {sorted(_TOP_KEYS)}')
    else:
        sources, active, retired = copy.deepcopy(layer_state['sources']), layer_state['active'], copy.deepcopy(layer_state['retired'])
    proved_map, triggers_map = proved_transfers_by_pair or {}, triggers_by_pair or {}
    explicit = method in GL3_METHODS
    excluded = method in PLM_METHODS and not explicit
    # A moving producer passes both indices, including None for an identity map.
    if transfer_index is None:
        transfer_index = (_index_transfers(geometry, finite_exchanges, need_proofs=bool(proved_map))
                          if active and not excluded else (set(), {}, {}, {}, {}, set()))
        cell_map = start_cell_map(geometry, finite_exchanges) if active and not excluded else None
    geom_cells, geom_kinds, geom_start_vols, incident, valid_keys, dup_keys = transfer_index
    post_retired: dict[str, dict[str, Any]] = dict(retired)
    candidates: dict[str, tuple[Any, ...]] = {}
    active_meta: dict[str, tuple[bool, str | None, set[str], tuple[str, ...]]] = {}
    failed_moving: dict[str, str] = {}

    for pid in sorted(active):
        pair = active[pid]
        if not _is_valid_record_shape(pair):
            raise TectonicsError(f'layer pair {pid} requires core fields {sorted(_PAIR_CORE)} and non-negative int age')
        raw_h0 = _decode_h(pair['h_by_cell'])
        birth_enc = _enc(_as_q(pair['birth_time_s']))
        has_contact, face_ids = _contact_faces(pair)
        face_id = face_ids[0] if face_ids else None
        is_moving = _is_moving_record(pair)
        gid = pair.get('group_id') if type(pair.get('group_id')) is str and pair.get('group_id') else None
        has_proof = pid in proved_map
        renamed = (
            _rename_pair_start(pair, raw_h0, cell_map, need_copy=not has_proof)
            if not excluded else (raw_h0, pair, _pair_cells(pair, raw_h0))
        )
        if renamed is None:
            raw_cells = _pair_cells(pair, raw_h0)
            pair_cells = (
                {cell_map.get(c) or f'unmapped:{c}' for c in raw_cells}
                if cell_map is not None else raw_cells
            )
            h0, renamed_pair = raw_h0, pair
            rename_failed = True
        else:
            h0, renamed_pair, pair_cells = renamed
            rename_failed = False

        member_triggers = list(triggers_map.get(pid) or ())
        for mid in pair.get('members') or ():
            if triggers_map.get(mid):
                member_triggers.extend(triggers_map[mid])
        fold_reason = (
            'plm_v2_excluded' if excluded else 'missing_contact' if not has_contact else
            'unrenamed_start_cell' if rename_failed else
            'missing_graph_cell' if not pair_cells.issubset(geom_cells) else
            '; '.join(str(item) for item in member_triggers) if member_triggers else None
        )
        updated_rec, post_face_ids, proved_m, receivers, sink_receivers, source_donors, reservoir_nodes, g_fields = (
            None, face_ids, {}, set(), set(), set(), set(), {})
        if fold_reason is None and has_proof:
            checked = _validate_proved_pair(
                h0, proved_map[pid], valid_keys=valid_keys, dup_keys=dup_keys, geom_kinds=geom_kinds)
            if type(checked) is str:
                fold_reason = checked
            else:
                (updated_rec, post_face_ids, proved_m, receivers,
                 sink_receivers, source_donors, reservoir_nodes, g_fields) = checked
        # Include end-of-interval cells/faces/receivers in a common namespace so contacts first meeting at end fold jointly.
        meta_cells = set(pair_cells) | receivers | reservoir_nodes
        meta_faces = tuple(dict.fromkeys((*face_ids, *post_face_ids)))
        if updated_rec is not None:
            meta_cells.update(_pair_cells(updated_rec, updated_rec['h_by_cell']))
        elif has_proof and type(proved_map[pid]) is dict:
            raw_pr = proved_map[pid].get('post_record')
            if type(raw_pr) is dict:
                if type(raw_pr.get('h_by_cell')) is dict:
                    meta_cells.update(raw_pr['h_by_cell'])
                for side in ('cells_L', 'cells_R'):
                    meta_cells.update(item[0] for item in (raw_pr.get(side) or ()) if item)
                if type(raw_pr.get('cell_shares')) is dict:
                    meta_cells.update(raw_pr['cell_shares'])
                if raw_pr.get('cells'):
                    meta_cells.update(raw_pr['cells'])
                try:
                    _, pr_faces = _contact_faces(raw_pr)
                    meta_faces = tuple(dict.fromkeys((*meta_faces, *pr_faces)))
                except TectonicsError:
                    pass
            raw_gf = proved_map[pid].get('group_fields')
            if type(raw_gf) is dict and type(raw_gf.get('closed_faces')) in (list, tuple):
                meta_faces = tuple(dict.fromkeys((
                    *meta_faces, *(f for f in raw_gf['closed_faces'] if type(f) is str and f))))
        active_meta[pid] = (is_moving, gid, meta_cells, meta_faces)

        if fold_reason is None and (
            any(not r[0] or r not in proved_m for c in (pair_cells | receivers | reservoir_nodes) for r in incident.get(c, ()))
            or any(r[1] == s for s in sink_receivers for r in incident.get(s, ()))
        ):
            fold_reason = 'unproved_graph_transfer'
        if fold_reason is not None:
            post_retired[pid] = _make_tombstone(pid, pair, birth_enc, face_id, fold_reason)
            if is_moving:
                failed_moving[pid] = fold_reason
            continue
        if updated_rec is None:
            updated_rec = renamed_pair
            if cell_map is None:
                updated_rec['h_by_cell'] = {k: _enc(v) for k, v in sorted(h0.items())}
        candidates[pid] = (
            pair, h0, birth_enc, face_id, post_face_ids, proved_m, source_donors, updated_rec,
            reservoir_nodes, g_fields,
        )

    moving_components = _moving_group_components(active_meta)

    def _fold_moving_siblings(seed_pids: set[str], reason_prefix: str) -> bool:
        folded_any = False
        for spid in sorted(seed_pids):
            for peer in sorted(moving_components.get(spid, ())):
                if peer in candidates:
                    pair, _, birth_enc, face_id, *_ = candidates.pop(peer)
                    post_retired[peer] = _make_tombstone(peer, pair, birth_enc, face_id, f'{reason_prefix}:{spid}')
                    folded_any = True
        return folded_any

    if failed_moving:
        _fold_moving_siblings(set(failed_moving), 'group_foldback')

    source_cell_h: dict[str, Q] = {}
    if proved_map:
        while True:
            folded_res = _resolve_reservoir_stocks(
                candidates, incident=incident, valid_keys=valid_keys, dup_keys=dup_keys,
                geom_start_vols=geom_start_vols)
            res_seeds: set[str] = set()
            for pid, (pair, _, birth_enc, face_id, *_) in folded_res:
                post_retired[pid] = _make_tombstone(pid, pair, birth_enc, face_id, 'reservoir_stock_mismatch')
                res_seeds.add(pid)
            source_cell_h, folded_src = _resolve_source_donors(
                candidates, incident=incident, valid_keys=valid_keys, dup_keys=dup_keys,
                geom_start_vols=geom_start_vols)
            src_seeds: set[str] = set()
            for pid, (pair, _, birth_enc, face_id, *_) in folded_src:
                post_retired[pid] = _make_tombstone(pid, pair, birth_enc, face_id, 'finite_stock_donor')
                src_seeds.add(pid)
            cascaded = _fold_moving_siblings(res_seeds | src_seeds, 'group_foldback')
            if not (res_seeds or src_seeds or cascaded):
                break

    post_active, active_ids, closed_faces, cell_h, transfer_m, group_fields_map = {}, [], set(), {}, {}, {}
    sides, wall_cells = set(), set()
    for pid, (start, h0, _, _, post_face_ids, proved_m, donors, updated_rec, _, g_fields) in sorted(candidates.items()):
        active_ids.append(pid)
        for fid in post_face_ids:
            closed_faces.add(fid)
        for cid, val in h0.items():
            cell_h[cid] = cell_h.get(cid, Q(0)) + val
        for key, m_val in proved_m.items():
            transfer_m[key] = transfer_m.get(key, Q(0)) + m_val
        post_active[pid] = updated_rec
        if explicit:
            # Bind only surviving contacts. Static start rows still carry the old mesh names.
            if g_fields:
                for name, row in updated_rec['layers'].items():
                    half = g_fields['contacts'][name].get('collar_y_half', False)
                    sides.add(('plates', *row['plates'], half))
                wall_cells.update(c if cell_map is None or c.startswith(_STOCK_PREFIX) else cell_map[c]
                                  for c, value in start.get('Rwall', {}).items() if _q(value))
            else:
                sides.add(('cells', *(tuple(sorted(cell_map[item[0]] if cell_map is not None else item[0]
                                                   for item in start.get(side, ())))
                                      for side in ('cells_L', 'cells_R'))))
        if g_fields:
            debits = {c for c, value in h0.items() if value > 0}
            debits.update(c for c in donors if source_cell_h.get(c, 0) > 0)
            if debits:
                g_fields['debits'] = sorted(debits)
            stocks = {node for (_, a, b), v in proved_m.items() if v for node in (a, b) if node.startswith(_STOCK_PREFIX)}
            if stocks:
                g_fields['stock_nodes'] = sorted(stocks)
            group_fields_map[pid] = g_fields
    for donor, val in source_cell_h.items():
        cell_h[donor] = cell_h.get(donor, Q(0)) + val

    post_state: dict[str, Any] = dict(sources=sources, active=post_active, retired=post_retired)
    if group_fields_map:
        post_state['groups'] = group_fields_map
        if origin_state is not None:
            post_state.update(origin_state)
    active_t, closed_t = tuple(active_ids), tuple(sorted(closed_faces))
    retired_t = tuple(post_retired[pid] for pid in sorted(post_retired))
    origins = digest = None
    donors = ()
    if explicit and group_fields_map and origin_runtime:
        origins = origin_runtime['start_origins']
        digest = json_sha256({c: _enc(v) for c, v in origins.items()})
        donors = tuple(sorted(origin_runtime['mixed_origin_donors']))
    binding = _gl3_binding(method, tuple(sorted(sides)), tuple(sorted(wall_cells)), donors, digest)
    did = _make_disposition_id(
        parent_state_id=parent_state_id, method=method, field_name=field_name,
        active_pairs=active_t, retired_pairs=retired_t, closed_faces=closed_t,
        cell_anomaly_j=cell_h, transfer_anomaly_j=transfer_m, post_transport_state=post_state,
        **binding,
    )
    return LayerTransportPlan(
        disposition_id=did, parent_state_id=parent_state_id, method=method, field_name=field_name,
        active_pairs=active_t, retired_pairs=retired_t, closed_faces=closed_t,
        cell_anomaly_j=cell_h, transfer_anomaly_j=transfer_m, post_transport_state=post_state,
        pending_scores={pid: proved_map[pid]['pending_score'] for pid in group_fields_map
                        if 'pending_score' in proved_map[pid]},
        origin_start_k=origins, **binding,
    )
