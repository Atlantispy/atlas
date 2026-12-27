"""Birth certificates and error accounting for the private insulated contact step."""
from contextlib import contextmanager
from fractions import Fraction as Q
import math

from atlas_tectonics._private.integration.coupling.s8_layer import _STOCK_PREFIX
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q

KEY = 's8-layer-v1'
_HALF_MIN_J = Q(1, 2**1075)             # binary64 round-to-nearest-even ties to zero


def _coded(heats):
    return {key: _enc(heat) for key, heat in sorted(heats.items()) if heat}


def _is_moving(rec):
    return type(rec) is dict and bool(rec.get('layers'))


def _nonzero_q(mapping):
    out = {}
    for key, enc in mapping.items():
        val = _q(enc)
        if val:
            out[key] = val
    return out


def _side_cells(crow, side_idx, side):
    cells = set(crow['shares'][side_idx])
    for row in crow.get('cells_' + side, ()):
        cells.add(row[0] if isinstance(row, (list, tuple)) else row)
    return cells


def _moving_cells(rec, g_fields):
    cells = set(rec.get('h_by_cell', ()))
    for row in rec.get('layers', {}).values():
        for side_map in row.get('shares', ()):
            cells.update(side_map)
    if g_fields:
        for key in ('Hmid', 'Hfinal', 'DP', 'Rpre', 'k'):
            cells.update(g_fields.get(key, ()))
    return cells


def _moving_faces(rec, g_fields):
    faces = {pair[0] for pair in rec.get('contacts', ())}
    if g_fields:
        faces.update(g_fields.get('closed_faces', ()))
        faces.update(g_fields.get('flows', ()))
        faces.update(g_fields.get('P', ()))
    return faces


def source_table(case):
    """The source owner already calculated physical temperatures before allocation."""
    sphere, moving = case['source'][:2]
    exact = case['owner']._birth_temperatures
    table = {}
    # The radial producer splits the source profile at every depth knot.
    for patch in sphere.material.support.patches:
        for j, layer in enumerate(moving.cohort(patch.cohort_id).sublayers):
            key = patch.patch_id, j
            if (layer.top_temperature_k == layer.bottom_temperature_k and layer.radiogenic_w_m3 == 0
                    and exact is not None and key in exact):
                table[key] = exact[key]
    return table


def _side(table, allocated, cells):
    temperature = None
    for cell, *_ in cells:
        row = allocated.get(cell)
        if row is None:
            return None
        value = table.get(tuple(row['source_key']))
        if value is None or (temperature is not None and temperature != value):
            return None
        temperature = value
    return temperature


def birth(table, footprints, allocated, time_s):
    """Only new roots reach this function. No physical footprint means no certified pair."""
    if not footprints:
        return None
    from . import contact_layer as layer

    active, retired = {}, {}
    for foot in footprints:
        left = _side(table, allocated, foot.cells_L)
        right = _side(table, allocated, foot.cells_R)
        sides = foot.cells_L, foot.cells_R
        provenance = dict(row_L=foot.row_l, row_R=foot.row_r, cells_L=[row[0] for row in foot.cells_L],
                          cells_R=[row[0] for row in foot.cells_R])
        if (left is None or right is None or foot.cadence_s != layer.DURATION or not foot.contact
                or any(not rows or rows[-1][1] < layer.REACH for rows in sides)):
            retired[foot.pair_id] = dict(pair_id=foot.pair_id, generation=0, status='UNRESOLVED',
                                         reason='uncertified birth', provenance=provenance)
            continue
        if left == right:
            continue
        pair = layer.birth(foot.area_m2, left, right, low=min(left, right), high=max(left, right))
        pair.update(row_L=foot.row_l, row_R=foot.row_r, length_m=_enc(foot.length_m),
                    offset_m=_enc(foot.offset_m), birth_time_s=_enc(Q(time_s)), age=0,
                    cadence_s=_enc(foot.cadence_s), mixed=False, contact=list(foot.contact),
                    face_id=foot.contact[0], provenance=provenance, h_by_cell={},
                    d_L=_enc(0), d_R=_enc(0), error_j=_enc(0), reference_j=_enc(0))
        for key, rows in zip(('cells_L', 'cells_R'), sides, strict=True):
            pair[key] = [[cell, _enc(far), face, sign] for cell, far, face, sign in rows]
            pair['h_by_cell'].update((cell, _enc(0)) for cell, *_ in rows)
        active[foot.pair_id] = pair
    if not active and not retired:
        return None
    keys = {tuple(allocated[cell]['source_key']) for pair in active.values() for cell in pair['h_by_cell']}
    sources = [[p, j, _enc(table[p, j])] for p, j in sorted(keys)]
    return dict(sources=sources, active=active, retired=retired)


def committed(history, disposition_id, heat_id):
    """The heat ledger owns Etr, loaded B and delta. Keep Hmid and k in groups and Rpost in active."""
    if not history.get('groups'):
        return history
    return dict(history, exchange=dict(disposition_id=disposition_id, joined_heat_id=heat_id))


def authenticate(parent_id, plan, transport, current, heat_id):
    """Select the committed layer history before looking up the joined heat ledger."""
    if (parent_id is not None) != (KEY in plan) or plan.get(KEY) != parent_id:
        raise ValueError('Contact history differs from the committed parent before heat lookup')
    if parent_id is None:
        return
    history = current.get(KEY)
    if history is None:
        raise ValueError('Missing committed contact history')
    # Older stationary histories and fully retired PLM steps have no moving exchange.
    groups, link = history.get('groups'), history.get('exchange')
    if not groups and link is None:
        return
    disposition = plan.get('s8-disposition')
    binding = transport.get('s8_layer_binding')
    if (disposition is None or not binding or binding.get('disposition_id') != disposition
            or binding.get('parent_state_id') != parent_id):
        raise ValueError('Contact disposition differs from the selected transport')
    if (not groups or not link or link.get('disposition_id') != disposition
            or link.get('joined_heat_id') != heat_id):
        raise ValueError('Moving contact history differs from the committed exchange')


def _anomaly(active):
    total = {}
    for pair in active.values():
        for cell, value in pair['h_by_cell'].items():
            total[cell] = total.get(cell, 0) + _q(value)
    return total


def _observe(pair, side, index, background, capacity, loaded=None):
    previous, birth_k = _q(pair['d_' + side]), _q(pair['T_' + side])
    for cell, *_ in pair['cells_' + side]:
        i = index[cell]
        cap = Q(capacity[i])
        previous = max(previous, abs(background[i] / cap - birth_k))
        if loaded is not None and background[i] != loaded[i]:
            previous = max(previous, abs(Q(loaded[i]) / cap - birth_k))
    return previous


class Unresolved(ValueError):
    """All implicated pairs in a discarded heat trial, keyed by stable pair ID."""
    def __init__(self, reasons):
        self.reasons = {pid: tuple(items) for pid, items in reasons.items()}
        super().__init__('UNRESOLVED ' + '; '.join(f"{pid}: {', '.join(items)}"
                                                 for pid, items in self.reasons.items()))


def _blame(failures, active, cells, reason, groups=None):
    """Every pair or moving group whose layer reaches one of these cells is answerable for it."""
    if not cells:
        return cells
    left = set(cells)
    groups = groups or {}
    for pid, pair in active.items():
        if _is_moving(pair):
            owned = _moving_cells(pair, groups.get(pid))
        else:
            owned = {row[0] for side in ('cells_L', 'cells_R') for row in pair[side]}
        for cell in sorted(cells.intersection(owned)):
            failures.setdefault(pid, []).append(f'{reason} at {cell}')
            left.discard(cell)
    return left


@contextmanager
def naming(active, cell_ids, groups=None):
    """The mesh heat step knows cells and faces only: name the pairs or moving groups whose layers it could not take."""
    from .hho_k2_finish import LayersOutside, LayersUnplaced
    groups = groups or {}
    try:
        yield
    except LayersUnplaced as error:
        failures = {}
        for pid, pair in active.items():
            if _is_moving(pair):
                owned_faces = _moving_faces(pair, groups.get(pid))
            else:
                owned_faces = (pair['contact'][0], *(row[2] for side in ('cells_L', 'cells_R') for row in pair[side]))
            for face in owned_faces:
                if face in error.faces:
                    failures.setdefault(pid, []).append(f'face {face} is not between two cells')
        raise Unresolved(failures) from error
    except LayersOutside as error:
        failures = {}
        left = _blame(failures, active, {cell_ids[i] for i in error.cells}, 'heat out of range', groups=groups)
        # No contact's layer reaches these cells: keep them beside the contacts found, or ask all of them.
        for cell in sorted(left):
            for pid in tuple(failures) or active:
                failures.setdefault(pid, []).append(f'heat out of range beyond the layers at {cell}')
        raise Unresolved(failures) from error


def _unround(loaded, active, index, combined, capacity):
    """Undo what rounding did to the background of the layers' cells. Returns the most any was moved, in kelvin.

    Transport and heat round what they store by up to 2**-53 of the hottest cell each, and birth and this call
    round once more. That can take a background just past the range of the combined heat, where the exact range
    check would refuse it, or just off its plate's birth temperature, where the mesh step may find no answer.
    A background that close goes back to its birth temperature, kept inside the range, or to the range's edge.
    Only its change over the interval is added to the combined heat afterwards, so the account stays exact. The
    combined heat itself doesn't move, so the birth temperature may be no further away than the layers' own heat
    in the cell: otherwise that change could take a cell at the range's edge past it.
    """
    rates = [Q(e)/Q(c) for e, c in zip(combined, capacity, strict=True)]
    low, high = min(rates), max(rates)
    slack = high * (max((pair['age'] for pair in active.values()), default=0) + 1) / 2**52
    births = {cell: _q(pair['T_' + side]) for pair in active.values() for side in 'LR'
              for cell, *_ in pair['cells_' + side]}
    most = Q(0)
    for cell, birth in births.items():
        i = index[cell]
        cap = Q(capacity[i])
        rate = Q(loaded[i]) / cap
        held = abs(rate - rates[i])
        near = min(max(birth if abs(rate - birth) <= min(slack, held) else rate, low), high)
        if 0 < abs(rate - near) <= slack:
            loaded[i] = float(near * cap)
            landed = Q(loaded[i]) / cap
            if not low <= landed <= high:
                loaded[i] = math.nextafter(loaded[i], math.inf if landed < low else -math.inf)
            most = max(most, abs(Q(loaded[i]) / cap - rate))
    return most


def charge(pair, heat, unit_transfer):
    """Charge the entire inherited donor history, even when both current offsets vanish."""
    reference = heat['reference_j']
    if reference is None:
        return None, 'partner history'
    low, high = reference
    reference = max(low, -high, Q(0))
    bound = heat['error_j'] + 2 * unit_transfer * _q(pair['area_m2']) * (_q(pair['d_L']) + _q(pair['d_R']))
    total = _q(pair['error_j']) + bound
    driven = _q(pair['reference_j']) + reference
    if not reference or 1000 * bound > reference or 1000 * total > driven:
        return total, 'contact heat budget'
    pair.update(error_j=_enc(total), reference_j=_enc(driven))
    return total, None


def prepare(state, cell_ids, values, duration_s, conductivity, volumetric_capacity, *,
            boundary=None):
    """Run a detached trial only. The original enthalpy still belongs to the combined projection."""
    from . import contact_layer as layer
    from .forward_kernel import Layers

    active = state['active']
    groups = state.get('groups') or {}
    static_active = {pid: rec for pid, rec in active.items() if not _is_moving(rec)}
    moving_active = {pid: rec for pid, rec in active.items() if _is_moving(rec)}
    index = {cell: i for i, cell in enumerate(cell_ids)}
    combined = values['enthalpy_j']
    capacity = values['capacity_j_k']
    source_w = values.get('source_w') or [0.] * len(cell_ids)

    # Start anomaly for split: static pairs use h_by_cell; moving groups use group_fields['Hmid'] (never Htr).
    initial = _anomaly(static_active)
    moving_hfinal, moving_dp, moving_rpre = {}, {}, {}
    closed, moves = set(), {}
    for pid, rec in moving_active.items():
        g_fields = groups.get(pid) or {}
        hm = _nonzero_q(g_fields.get('Hmid', {}))
        hf = _nonzero_q(g_fields.get('Hfinal', {}))
        dp = _nonzero_q(g_fields.get('DP', {}))
        rp = _nonzero_q(g_fields.get('Rpre', {}))
        moving_hfinal[pid], moving_dp[pid], moving_rpre[pid] = hf, dp, rp
        for c, val in hm.items():
            initial[c] = initial.get(c, Q(0)) + val
        for pair in rec.get('contacts', ()):
            closed.add(pair[0])
        closed.update(g_fields.get('closed_faces', ()))
        for fid, enc in g_fields.get('flows', {}).items():
            moves[fid] = moves.get(fid, Q(0)) + _q(enc)
        for fid, enc in g_fields.get('P', {}).items():
            moves[fid] = moves.get(fid, Q(0)) + _q(enc)

    background = [Q(e) - initial.get(cell, Q(0)) for cell, e in zip(cell_ids, combined, strict=True)]
    loaded = list(map(float, background))
    if static_active:
        s_closed, s_moves, static_after, static_heat = layer.step(
            static_active, duration_s=duration_s, conductivity=conductivity,
            heat_capacity=volumetric_capacity)
        closed.update(s_closed)
        for fid, val in s_moves.items():
            moves[fid] = moves.get(fid, Q(0)) + val
        moved = _unround(loaded, static_active, index, combined, capacity)
        for pid, pair in static_after.items():
            for side in ('L', 'R'):
                pair['d_' + side] = _enc(_observe(static_active[pid], side, index, background, capacity, loaded))
    else:
        static_after, static_heat, moved = {}, {}, Q(0)

    delta = [Q(e) - Q(b) - initial.get(cell, Q(0))
             for cell, e, b in zip(cell_ids, combined, loaded, strict=True)]

    final_static = _anomaly(static_after)
    moving_total_hfinal, total_dp = {}, {}
    for pid in moving_active:
        for c, val in moving_hfinal[pid].items():
            moving_total_hfinal[c] = moving_total_hfinal.get(c, Q(0)) + val
        for c, val in moving_dp[pid].items():
            total_dp[c] = total_dp.get(c, Q(0)) + val
    total_hfinal = moving_total_hfinal
    if final_static and moving_active:
        total_hfinal = final_static.copy()
        for c, val in moving_total_hfinal.items():
            total_hfinal[c] = total_hfinal.get(c, 0) + val

    # Check the represented split before conduction for moving groups.
    if moving_active:
        failures = {}
        bad_zero, bad_bg, bad_floor = set(), set(), set()
        temps = []
        for i, cell in enumerate(cell_ids):
            cap_i = Q(capacity[i])
            if not cap_i:
                has_k = any(cell in (groups.get(pid) or {}).get('k', {}) for pid in moving_active)
                if initial.get(cell) or total_hfinal.get(cell) or total_dp.get(cell) or has_k:
                    bad_zero.add(cell)
                continue
            if Q(combined[i]) <= 0 or background[i] <= 0 or not (loaded[i] > 0.):
                bad_bg.add(cell)
            else:
                temps.append((Q(loaded[i]) + Q(source_w[i]) * Q(duration_s)) / cap_i)
        if boundary:
            for kind, val in boundary.values():
                if kind == 'temperature':
                    temps.append(Q(float(val)))
        if bad_zero:
            left = _blame(failures, moving_active, bad_zero, 'non-zero heat on zero-capacity cell', groups=groups)
            for cell in sorted(left):
                for pid in moving_active:
                    failures.setdefault(pid, []).append(f'non-zero heat on zero-capacity cell at {cell}')
        if bad_bg:
            left = _blame(failures, moving_active, bad_bg, 'non-positive represented background before heat', groups=groups)
            for cell in sorted(left):
                for pid in moving_active:
                    failures.setdefault(pid, []).append(f'non-positive represented background before heat at {cell}')
        if temps and not failures:
            low = min(temps)
            for i, cell in enumerate(cell_ids):
                cap_i = Q(capacity[i])
                if not cap_i:
                    continue
                floor_j = low * cap_i + delta[i] + min(Q(0), total_hfinal.get(cell, Q(0)) - total_dp.get(cell, Q(0)))
                if floor_j <= _HALF_MIN_J:
                    bad_floor.add(cell)
            if bad_floor:
                left = _blame(failures, moving_active, bad_floor, 'ordinary heat could run out at split', groups=groups)
                for cell in sorted(left):
                    for pid in moving_active:
                        failures.setdefault(pid, []).append(f'ordinary heat could run out at split at {cell}')
        if failures:
            raise Unresolved(failures)

        # Observe pre-heat offsets for moving contacts (subtracting Rpre for trench/opening only, never ridge).
        pre_offsets = {}
        for pid, rec in moving_active.items():
            rpre = moving_rpre[pid]
            pre_offsets[pid] = {}
            for cname, crow in rec['layers'].items():
                layer_rec = crow['layer']
                is_trench = layer_rec['kind'] == 'trench' or bool(layer_rec.get('opening'))
                c_off = {}
                for side_idx, side in enumerate(('L', 'R')):
                    prev = _q(crow['d_' + side]) if 'd_' + side in crow else Q(0)
                    birth_k = _q(layer_rec['T_' + side])
                    for cell in _side_cells(crow, side_idx, side):
                        i = index.get(cell)
                        if i is None or not capacity[i]:
                            continue
                        cap_i = Q(capacity[i])
                        adj = rpre.get(cell, Q(0)) if is_trench else Q(0)
                        prev = max(prev, abs((background[i] - adj) / cap_i - birth_k))
                        if background[i] != Q(loaded[i]):
                            prev = max(prev, abs((Q(loaded[i]) - adj) / cap_i - birth_k))
                    c_off[side] = prev
                pre_offsets[pid][cname] = c_off

    def finish(enthalpy):
        failures = {}
        # Static pairs (existing contract unchanged).
        if static_after:
            remaining_s = [Q(float(e)) - final_static.get(cell, Q(0))
                           for cell, e in zip(cell_ids, enthalpy, strict=True)]
            errors, limits = {}, {}
            for pid, pair in static_after.items():
                for side in ('L', 'R'):
                    pair['d_' + side] = _enc(_observe(pair, side, index, remaining_s, capacity))
                total, reason = charge(pair, static_heat[pid], layer.UNIT_TRANSFER)
                if reason:
                    failures[pid] = [reason]
                limit = min(1, abs(_q(pair['T_L']) - _q(pair['T_R'])) / 1000)
                for cell in pair['h_by_cell']:
                    if total is not None:
                        errors[cell] = errors.get(cell, 2 * moved * Q(capacity[index[cell]])) + total
                    limits[cell] = min(limits.get(cell, 1), limit)
            failed_cells = {cell for cell, error in errors.items()
                            if error > limits[cell] * Q(capacity[index[cell]])}
            _blame(failures, static_after, failed_cells, 'receiving temperature budget')

        after_active = dict(static_after)
        if moving_active:
            # The remaining background must stay positive in every positive-capacity cell.
            bad_rem = set()
            remaining_m = [Q(float(e)) - total_hfinal.get(cell, Q(0))
                           for cell, e in zip(cell_ids, enthalpy, strict=True)]
            for i, cell in enumerate(cell_ids):
                if capacity[i] and remaining_m[i] <= _HALF_MIN_J:
                    bad_rem.add(cell)
            if bad_rem:
                left = _blame(failures, moving_active, bad_rem, 'non-positive remaining background after heat', groups=groups)
                for cell in sorted(left):
                    for pid in moving_active:
                        failures.setdefault(pid, []).append(f'non-positive remaining background after heat at {cell}')

            # Check nonzero moving totals using exact producer
            # capacity_j_k, origin-weighted birth_temperature_k, and joint birth bounds
            # (plate contacts' [T_low, T_high] plus share_bounds_k for collar shares).
            plate_sum, plate_bounds = {}, {}
            exact_caps, exact_births, collar_bounds = {}, {}, {}
            for pid, rec in moving_active.items():
                g_fields = groups.get(pid) or {}
                for cell, enc in g_fields.get('capacity_j_k', {}).items():
                    exact_caps[cell] = _q(enc)
                for cell, enc in g_fields.get('birth_temperature_k', {}).items():
                    exact_births[cell] = _q(enc)
                for cell, pair in g_fields.get('share_bounds_k', {}).items():
                    collar_bounds[cell] = (_q(pair[0]), _q(pair[1]))
                for crow in rec['layers'].values():
                    lrec = crow['layer']
                    t_low, t_high = _q(lrec['T_low']), _q(lrec['T_high'])
                    for side_idx in (0, 1):
                        for cell, enc in crow['shares'][side_idx].items():
                            val = _q(enc)
                            if val:
                                plate_sum[cell] = plate_sum.get(cell, Q(0)) + val
                                plate_bounds.setdefault(cell, []).append((t_low, t_high))
            bad_share = set()
            for cell, total_share in moving_total_hfinal.items():
                if not total_share:
                    continue
                if cell not in exact_caps or cell not in exact_births:
                    bad_share.add(cell)
                    continue
                cap_exact = exact_caps[cell]
                if cap_exact <= 0:
                    bad_share.add(cell)
                    continue
                bounds = list(plate_bounds.get(cell, ()))
                uncovered = total_share != plate_sum.get(cell, Q(0))
                if cell in collar_bounds:
                    bounds.append(collar_bounds[cell])
                elif uncovered:
                    bad_share.add(cell)
                    continue
                lo = min(b[0] for b in bounds)
                hi = max(b[1] for b in bounds)
                if not (lo <= exact_births[cell] + total_share / cap_exact <= hi):
                    bad_share.add(cell)
            if bad_share:
                left = _blame(failures, moving_active, bad_share, 'layer share outside joint birth range', groups=groups)
                for cell in sorted(left):
                    for pid in moving_active:
                        failures.setdefault(pid, []).append(f'layer share outside joint birth range at {cell}')

            # Rwall = Rpre - DP, offsets less Rpost (trench only).
            for pid, rec in moving_active.items():
                rpre, dp = moving_rpre[pid], moving_dp[pid]
                rpost = {}
                for c in rpre.keys() | dp.keys():
                    val = rpre.get(c, Q(0)) - dp.get(c, Q(0))
                    if val:
                        rpost[c] = val
                updated_layers = {}
                for cname, crow in rec['layers'].items():
                    lrec = crow['layer']
                    is_trench = lrec['kind'] == 'trench' or bool(lrec.get('opening'))
                    new_crow = dict(crow)
                    for side_idx, side in enumerate(('L', 'R')):
                        prev = pre_offsets[pid][cname][side]
                        birth_k = _q(lrec['T_' + side])
                        for cell in _side_cells(crow, side_idx, side):
                            i = index.get(cell)
                            if i is None or not capacity[i]:
                                continue
                            cap_i = Q(capacity[i])
                            adj = rpost.get(cell, Q(0)) if is_trench else Q(0)
                            prev = max(prev, abs((remaining_m[i] - adj) / cap_i - birth_k))
                        new_crow['d_' + side] = _enc(prev)
                    updated_layers[cname] = new_crow
                # Hfinal replaces thermal cells only. Transport already settled signed reservoir holdings.
                holdings = _coded(moving_hfinal[pid])
                holdings.update((node, heat) for node, heat in rec['h_by_cell'].items()
                                if node.startswith(_STOCK_PREFIX))
                after_active[pid] = dict(
                    rec,
                    h_by_cell=holdings,
                    Rwall=_coded(rpost),
                    layers=updated_layers,
                )

        if failures:
            raise Unresolved(failures)
        return dict(state, active=after_active)

    layer_bg = loaded if moving_active else None
    layer_delta = delta if moving_active else None
    return loaded, Layers(frozenset(closed), combined, moves, background=layer_bg, delta=layer_delta), finish
