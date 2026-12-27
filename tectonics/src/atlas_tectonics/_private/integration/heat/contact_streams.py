"""Directed rock crossing the fixed collar and the carved base (#138)."""
from fractions import Fraction as Q
from typing import NamedTuple

from atlas_tectonics._private.integration.coupling.s8_layer import _STOCK_PREFIX
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from .contact_layer import HEAT_CAPACITY, Refused
from .contact_plan import _joint


class Port(NamedTuple):
    volume_m3: Q
    donor: tuple             # donor compartment, not a claim about its mixed ancestry
    native: dict | None      # issued directed face, including the projected Q2 trace
    sign: int | None         # along the native increasing normal
    port: str | None         # algebraic wall port before collapse
    patches: tuple           # (end face, sign out of first owner), no fitted volume split


class Streams(NamedTuple):
    m: dict
    charge_j: dict
    ports: dict
    basal: tuple             # all selected basal nodes, including idle stock


def extract(graph, index, home, faces, cuts, collar_index, contrast_k):
    """Read one interval's (face, giver, taker) keys from the transport index.

    The caller supplies the full donor contrast in K. Until there is a swept
    anomaly history, book explicit zero J and charge each issued volume in
    full, including each return from a stock. This covers the missing anomaly
    on selected rock only. Physical volume and trajectory errors remain separate.
    Borrow native rows only while the graph view is live.
    """
    rocks = index[4]
    base = {_STOCK_PREFIX + row['stock_id'].removeprefix(_STOCK_PREFIX): row['stock_lineage']['physical_cell_id']
            for row in graph.get('selected_finite_inventory_volumes') or ()
            if row['stock_kind'] == 'reservoir' and row['stock_lineage']['kind'] == 'finite-basal-reservoir'}
    keys = {key for cell in (*collar_index, *base) for key in index[3].get(cell, ())}
    native = graph.get('native_directed_volumes')
    if not native:
        raise Refused('the collar needs issued native directed volumes')
    by_id, inside, bottom = {}, {}, {}
    for row in native['faces']:
        by_id[row['face_id']] = row
        if row['side'] is None:
            inside[row['lower'], row['upper']] = row
        elif row['side'] == 'z0':  # native Y,Z,X order
            bottom[row['upper']] = row

    # The selected wall pieces still name their ports. The partition rows
    # attach those ports to native faces, including a common bypass when
    # both lower totals vanish. None of these totals is itself moving rock.
    walls = {fid: giver in collar_index for fid, giver, taker in keys
             if giver not in base and taker not in base and (giver in collar_index) != (taker in collar_index)}
    port_face, wall_port = {}, {}
    if walls:
        for row in graph['selected_face_representatives']:
            if row.get('partition_total'):
                for cell in (row['donor'], row['receiver']):
                    if cell not in collar_index:
                        port_face[cell] = row['native_face_id']
            elif row['face_id'] in walls:
                wall_port[row['face_id']] = row['donor' if walls[row['face_id']] else 'receiver']

    patches = {}
    for face, (_, owners) in faces.items():
        if len(owners) == 2:
            (a, _), (b, _) = owners
            if a in collar_index or b in collar_index:
                patches.setdefault((a, b), []).append((face, 1))
                patches.setdefault((b, a), []).append((face, -1))

    ports, charge = {}, {}
    unit = HEAT_CAPACITY * abs(contrast_k)
    for key in sorted(keys):
        fid, giver, taker = key
        if giver in collar_index:
            label = ('collar', collar_index[giver])
        elif giver in base:
            label = ('reservoir', base[giver])
        elif giver in home:
            label = ('plate', home[giver])
        elif giver.startswith(_STOCK_PREFIX):
            raise Refused('unsupported stock supplying the collar')
        else:
            label = ('cell', giver)  # a swept donor may have no end patch
        a, b = collar_index.get(giver), collar_index.get(taker)
        port = face = sign = None
        ends = tuple(patches.get((giver, taker), ()))
        if giver in base or taker in base:
            supply = giver in base
            cell, stock = (taker, giver) if supply else (giver, taker)
            cut = cuts.get((cell, stock))
            ends = ((cut, -1 if supply else 1),) if cut is not None else ()
            if cell in collar_index:
                face = bottom.get(collar_index[cell])
                sign = 1 if supply else -1
        elif a is not None and b is not None:
            face = inside.get((min(a, b), max(a, b)))
            sign = 1 if a < b else -1
        else:
            port = wall_port.get(fid)
            face = by_id.get(port_face.get(port))
            if face is not None:
                sign = 1 if (a is not None) == (face['side'][1] == '1') else -1
        if face is None and (a is not None or b is not None):
            raise Refused('no issued native face for a collar stream')
        ports[key] = Port(rocks[key], label, face, sign, port, ends)
        charge[key] = unit * rocks[key]
    return Streams(dict.fromkeys(ports, Q(0)), charge, ports, tuple(base))


class BasalMix(NamedTuple):
    outlet_j: dict
    retained_j: dict
    outlet_error_j: dict
    retained_error_j: dict
    mixing_error_j: dict


def _plus(a, b):
    return None if a is None or b is None else a+b


def mix_basal(streams, index, held_j, incoming_j, *, held_error_j, incoming_error_j, mixing_error_j=None,
              held_mixing_error_j=None):
    """Mix one lineage once across all contacts using the selected rock volumes.

    Pass exact signed J by finite-stock node for every positive starting stock
    of this lineage (including disconnected holdings), and by directed key
    for non-stock donors. Explicit zeros are required on stock inlets. Other
    transfers stay with their owner. The caller combines the lineages before
    disposition and commits their separate holdings only with the successor.

    Absolute input errors in J follow the same nonnegative volume fractions.
    Missing bounds stay unknown. Continuous versus interval mixing needs
    separate history-based bounds by outlet key and retained node, also in J.
    Earlier mixing errors in the stock travel with its volume fractions.
    """
    starts, incident = index[2], index[3]
    sent, kept, sent_error, kept_error = {}, {}, {}, {}
    timing = {}
    supplied = mixing_error_j or {}
    zero = Q(0)
    for node in streams.basal:
        rows = incident.get(node, ())
        volume = starts[node]
        heat = held_j.get(node)
        if volume and heat is None:
            raise Refused(f'missing basal anomaly history for {node}')
        if not volume and heat:
            raise Refused(f'basal anomaly in empty stock {node}')
        earlier = held_mixing_error_j.get(node) if volume and held_mixing_error_j is not None else zero
        if not rows:
            if volume:
                kept[node] = heat
                kept_error[node] = held_error_j.get(node)
                timing[node] = earlier
            continue
        error = held_error_j.get(node) if volume else zero
        if not volume:
            heat = zero
        outlets = []
        for key in rows:
            size = streams.ports[key].volume_m3
            if key[1] == node:
                outlets.append((key, size))
                continue
            if key not in incoming_j:
                raise Refused(f'missing incoming basal anomaly for {key}')
            volume += size
            heat += incoming_j[key]
            error = _plus(error, incoming_error_j.get(key))
        if not volume:
            raise Refused(f'no rock available for supply from {node}')
        concentration = heat / volume
        uncertainty = None if error is None else error / volume
        inherited = None if earlier is None else earlier / volume
        remaining = volume
        for key, size in outlets:
            sent[key] = size * concentration
            sent_error[key] = None if uncertainty is None else size * uncertainty
            timing[key] = _plus(supplied.get(key), None if inherited is None else size * inherited)
            remaining -= size
        kept[node] = remaining * concentration
        kept_error[node] = zero if not remaining else None if uncertainty is None else remaining * uncertainty
        timing[node] = _plus(supplied.get(node), None if inherited is None else remaining * inherited)
    return BasalMix(sent, kept, sent_error, kept_error, timing)


class BasalAggregate(NamedTuple):
    outlet_j: dict
    retained_j: dict
    outlet_error_j: dict
    mixing_error_j: dict
    by_lineage: dict          # exact BasalMix per lineage for this trial
    basal_by_lineage: dict    # encoded holdings only, for the accepted post_record


def aggregate_basal(streams, index, group, incoming_j, *, incoming_error_j, mixing_error_j=None):
    """Combine a group's lineages without cancelling their absolute errors.

    Each input maps a stable lineage name to mix_basal's directed J maps.
    Give every lineage, even when all its inlets are zero. Only group age
    zero starts with known zero stock anomaly. Keep mixing bounds separate
    from the uncertainty in incoming amounts, including across intervals.
    """
    previous = group.get('basal_by_lineage')
    if not incoming_j or (group['age'] and (previous is None or previous.keys() != incoming_j.keys())):
        raise Refused('missing basal anomaly lineage history')
    initial = dict.fromkeys(streams.basal, Q(0))
    by_lineage, encoded, errors, timing = {}, {}, {}, {}
    for name, incoming in incoming_j.items():
        held = bounds = earlier = initial
        if group['age']:
            held, bounds, earlier = {}, {}, {}
            for node, row in previous[name].items():
                held[node] = _q(row['retained_j'])
                bounds[node] = None if row['retained_error_j'] is None else _q(row['retained_error_j'])
                earlier[node] = None if row['mixing_error_j'] is None else _q(row['mixing_error_j'])
        part = mix_basal(streams, index, held, incoming, held_error_j=bounds,
                         incoming_error_j=incoming_error_j.get(name, {}),
                         held_mixing_error_j=earlier, mixing_error_j=(mixing_error_j or {}).get(name))
        by_lineage[name] = part
        for total, amounts in ((errors, part.outlet_error_j), (timing, part.mixing_error_j)):
            for key, value in amounts.items():
                total[key] = _plus(total.get(key, Q(0)), value)
        encoded[name] = {}
        for node, heat in part.retained_j.items():
            bound, delay = part.retained_error_j[node], part.mixing_error_j[node]
            encoded[name][node] = dict(retained_j=_enc(heat),
                                       retained_error_j=None if bound is None else _enc(bound),
                                       mixing_error_j=None if delay is None else _enc(delay))
    return BasalAggregate(_joint(part.outlet_j for part in by_lineage.values()),
                          _joint(part.retained_j for part in by_lineage.values()),
                          errors, timing, by_lineage, encoded)
