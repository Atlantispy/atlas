"""What the contacts of one group do to the mesh in one interval, worked out before its rock moves (#138)."""
from fractions import Fraction as Q
from functools import partial
from itertools import combinations

import numpy as np

from atlas_tectonics._private.integration.coupling.s8_layer import _STOCK_PREFIX
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from . import contact_cells, contact_origins, contact_walls
from .contact_carry import settle
from .contact_layer import HEAT_CAPACITY, Refused, birth_moving, move
from .contact_mesh import contact, read
from .contact_plan import Side, _joint, plate

CELL_BYTES, FACE_BYTES = 16000, 1600        # 41 MB on the saved mesh, where reading and building together peak at 34 MB
_HALF_MIN_J = Q(1, 2**1075)                # ties round to zero in binary64


def _coded(heats):
    return {key: _enc(heat) for key, heat in sorted(heats.items()) if heat}


def _joules(heats):
    return _coded({key: heat*HEAT_CAPACITY for key, heat in heats.items()})


def _crossing(layer, found, axis, faces, heat):
    """Contact face -> heat through it from left to right. The largest takes the rounding, so they add up exactly."""
    part = contact_cells.through(layer, found.away, axis, {face: faces[face][0] for face, _ in found.faces})
    cross = {face: sum(a*b for a, b in zip(row, heat['crossing'], strict=True)) for face, row in part.items()}
    cross[max(sorted(cross), key=lambda face: abs(cross[face]))] += heat['transfer_j']/HEAT_CAPACITY-sum(cross.values())
    return cross


def born(boundary, kelvin, ring, *, new_k, opening=None):
    """A new contact's row in ``group['layers']``, from its boundary in the plate network and the plates' temperatures.

    ``kelvin`` maps plates to K, and new rock at a ridge comes at ``new_k``. ``ring`` and ``opening`` are as
    `contact_layer.birth_moving` takes them. The axis and the speed are for the first interval to say.
    """
    if boundary.kind not in ('ridge', 'trench'):
        raise Refused(f'plates that slide along a {boundary.kind} have no moving layer')
    plates = [boundary.left_plate_id, boundary.right_plate_id]
    if boundary.subducting_side == 'right':
        plates.reverse()                                        # the layer's left plate is the one that sinks
    left, right = (kelvin[plate_id] for plate_id in plates)
    rock = [left, right]+[new_k]*(boundary.kind == 'ridge')
    layer = birth_moving(boundary.kind, left, right, low=min(rock), high=max(rock), inner_m=ring[0], outer_m=ring[1],
                         opening=opening, new_k=new_k)
    return dict(plates=plates, axis=None, turned=_enc(Q(0)), layer=layer, shares=[{}, {}])


def motion(row, graph, home, faces, duration_s):
    """How a contact's plates turn in this interval, and the contact itself on this mesh.

    Returns the axis (its length is no matter), the unit axis, the contact, the angle by which the plates near each
    other, the angle by which the right plate, and the contact with it at a trench, turns away from the left one, and
    how each plate turns, as vectors in rad.
    """
    rates = graph['trajectory']['segments'][-1]['plate_angular_velocity_rad_s']
    left, right = ([_q(v) for v in rates[plate_id]] for plate_id in row['plates'])
    turn = [a-b for a, b in zip(left, right, strict=True)]
    axis = [_q(v) for v in row['axis']] if row['axis'] else turn
    trench = row['layer']['kind'] == 'trench'
    apart = Refused('the plates no longer move '+('together' if trench else 'apart'))
    if not any(turn):
        raise apart
    if any(a*d != b*c for (a, b), (c, d) in combinations(zip(turn, axis, strict=True), 2)):
        raise Refused('the plates turn about another axis than at the start')
    unit = np.array([float(v) for v in axis])
    unit /= np.linalg.norm(unit)
    found = contact(home, faces, *row['plates'], unit)
    ahead = np.sign(np.cross(unit, found.away)@found.across)
    near, on = (Q(float(np.array([float(v*duration_s) for v in rate])@unit)*ahead) for rate in (turn, right))
    if (near > 0) != trench:
        raise apart
    return axis, unit, found, near, on, [np.array([float(v*duration_s) for v in rate]) for rate in (left, right)]


def _left_out(layers, where, sides, faces, moved, rocks, cuts):
    """Contact -> about the most of its layer, K m3, that went or came with rock whose heat nobody booked.

    Only a unique outward cut to the receiving block can narrow the estimate to the layer near that face.
    Charge the signed volume discrepancy and unlocated rock at full contrast. Also count the other contact's
    layer near the trench where a plate sinks. Net volumes alone cannot resolve opposing streams.
    """
    silent = [(key, m3) for key, m3 in rocks.items() if m3 and key not in moved]
    found = {}
    # A trench lies at the edge of its right plate, and a ridge halfway.
    drifts = {name: right if layers[name]['layer']['kind'] == 'trench' else (left+right)/2
              for name, (_, (left, right)) in where.items()}
    for name, row in layers.items():
        found[name] = 0.
        for right, plate_id in enumerate(row['plates']):
            side, turn = sides[plate_id][name], where[name][1][right]
            near = partial(contact_cells.left_out, row['layer'], where[name][0].across*(1 if right else -1))
            own, lost = side.start.keys() | side.end.keys(), 0.
            for (_, giver, taker), m3 in silent:
                m3 = float(m3)
                face = cuts.get((giver, taker))
                if giver in own and face is not None:
                    ring, owners = faces[face]
                    outward = owners[0][1]*contact_cells.carried(turn, ring)
                    if outward > 0:
                        lost += near(turn, drifts[name], [ring])+abs(outward-m3)
                        continue
                if giver in own or taker in own:
                    lost += m3
            for other, trench in layers.items():
                if other != name and trench['layer']['kind'] == 'trench' and trench['plates'][0] == plate_id:
                    lost += near(turn-drifts[other], drifts[name]-drifts[other],
                                 [faces[face][0] for face, _ in where[other][0].faces])
            found[name] += lost*max(abs(float(limit)) for limit in side.limits)
    return found


def _contrast(layer, right):
    return _q(layer['T_new'])-_q(layer['T_R' if right else 'T_L'])


def _coldest(active, state, graph, names, home, index, source, *, seeds=None):
    """A group can fold without warning. Only its positive net share can lower the floor."""
    from atlas_tectonics.integration.coupling.spatial_owner import _carried_start_cells
    previous = _carried_start_cells(state, graph)
    debit, ridge = {}, {}
    for group in active.values():
        for old, encoded in group.get('h_by_cell', {}).items():
            cell = old if names is None else names.get(old)
            heat = _q(encoded)
            if cell is not None and heat > 0:
                debit[cell] = debit.get(cell, Q(0))+heat
        for row in group.get('layers', {}).values():
            if row['layer']['kind'] == 'ridge':
                for right, plate_id in enumerate(row['plates']):
                    ridge[plate_id] = ridge.get(plate_id, Q(0))+max(Q(0), _contrast(row['layer'], right))

    collar = None
    low = None

    def take(cell, energy, volume, contrast=Q(0)):
        nonlocal low
        ordinary = energy-debit.get(cell, Q(0))-contrast*volume*HEAT_CAPACITY
        value = ordinary/(volume*HEAT_CAPACITY) if ordinary > _HALF_MIN_J else Q(0)
        if low is None or value < low:
            low = value

    for row in graph['cells']:
        cell, volume = row['cell_id'], _q(row['start_volume_m3'])
        if not volume:
            continue
        if row['kind'] == 'collar':
            if collar is None:
                collar = source.inventory.array('enthalpy_j')
            energy = Q(float(collar.flat[row['index']]))
        else:
            energy = _q(previous[cell]['exact']['enthalpy_j']) if cell in previous else Q(0)
        if seeds is not None and cell not in home:
            seeds[cell] = energy/(volume*HEAT_CAPACITY)
        take(cell, energy, volume)
    # _resolve_source_donors later carves the uniform anomaly from the entire supply,
    # even if only a fraction leaves. Reservoir shares are already in h_by_cell.
    incident = index[3]
    for stock in (state.get('finite_stock_state') or {}).get('stocks', ()):
        cell = _STOCK_PREFIX+stock['stock_id'].removeprefix(_STOCK_PREFIX)
        outlets = [to for _, donor, to in incident.get(cell, ()) if donor == cell]
        seed = seeds is not None and stock['kind'] == 'reservoir'
        if not outlets and not seed:
            continue
        volume = _q(stock['volume_m3'])
        if volume:
            energy = _q(stock['exact']['enthalpy_j'])
            if seed:
                seeds[cell] = energy/(volume*HEAT_CAPACITY)
            if not outlets:
                continue
            contrast = max(ridge.get(home.get(to), Q(0)) for to in outlets) if stock['kind'] == 'source' else Q(0)
            take(cell, energy, volume, contrast)
    return low or Q(0)


def _inside(start, names, faces, walls):
    """Book supplied interior shares and isolated crossings in J. Only open collar faces may redistribute."""
    end, crossing = walls['inner_j'], walls['I']
    middle = dict.fromkeys(end, Q(0))
    for old, heat in start.items():
        cell = old if names is None else names.get(old)
        if cell in middle:
            middle[cell] += _q(heat)
    for (_, donor, receiver), heat in walls.get('m', {}).items():
        if donor in middle:
            middle[donor] -= heat
        if receiver in middle:
            middle[receiver] += heat
    need = {cell: heat-middle[cell] for cell, heat in end.items()}
    for face, heat in crossing.items():
        (a, _), (b, _) = faces[face][1]
        need[a] += heat
        need[b] -= heat
    opened = {face: (owners[0][0], owners[1][0]) for face, (_, owners) in faces.items()
              if len(owners) == 2 and owners[0][0] in end and owners[1][0] in end and face not in crossing}
    return middle, crossing | settle(need, opened)


def build(group, graph, index, home, faces, names, coldest, walls=None, *, cuts=None, births=None, budget=None, **rock):
    """One group's proved transfers, its record after transport and what the heat step needs, for the layer plan.

    ``group['layers']`` maps each contact to its two ``plates``, left first, the ``axis`` they turn about (None before
    the first interval), how far the right plate has ``turned`` in rad, away from where the left one lay, its ``layer``
    as `contact_layer.move` takes it, and each plate's ``shares`` of it by cell, in J. ``home`` and ``faces`` come from
    `contact_mesh.read` on the end mesh, and ``index`` from `_index_transfers`. ``names`` gives start cells their names
    in ``graph``; without it they keep them. ``coldest`` is the coldest ordinary heat at the start, in K, in any cell or
    stock that rock comes from: nothing may cool a cell further than that lasts. ``rock`` is the interval's length and
    the rock's properties, for `move`.

    ``walls`` is what the collar's solve hands over, in J: ``W``, ``dX`` and ``dI`` by face, out of its first cell, and
    ``dS`` by (face, cell, sink), positive where the sink takes more. These stay in the ordinary heat, beside the
    shares. ``m``, by (face, giver, taker), is layer heat that rock carries through the collar's walls or base. It
    counts in the shares of the contact that has the opening. For a collar, supply all directed interior rock
    moves there too, and give the isolated crossing ``I`` by fixed face (even at zero) and the scaled end
    share ``inner_j`` for every collar cell, including zeros and connecting cells. All are in joules.
    With carved stocks, give the aggregate_basal result as ``basal`` and all non-stock donors in ``m``.
    For the private first-interval trial pass a BirthTrial as walls['field'] instead of precomputed moves.
    The producer supplies ``births`` once for all groups by end cell. The collar supplies only its
    ``share_bounds_k`` (low, high) for this check. Missing operands stay absent for the heat step to refuse.
    ``group['Rwall']`` holds by cell what earlier intervals left there.

    Cells without rock at both ends of the interval aren't in the mesh; the faces to them carry nothing.
    """
    _, kinds, _, beside, rocks, _ = index
    home, volume = dict(home), {row['cell_id']: _q(row['end_volume_m3']) for row in graph['cells']}
    kind = lambda node: kinds.get(node.removeprefix(_STOCK_PREFIX))

    def renamed(row):
        found = {}
        for cell, heat in row.items():
            name = cell if names is None else names.get(cell)
            if name is None or name not in volume and name not in stocks:
                raise Refused(f'start cell {cell} has no name in the graph')
            found[name] = _q(heat)
        return found

    stocks = {_STOCK_PREFIX+row['stock_id'].removeprefix(_STOCK_PREFIX): _q(row['end_volume_m3'])
              for row in graph.get('selected_finite_inventory_volumes') or ()}
    walls = walls or {}
    carried = {}
    sides, layers, contacts, moved, flows, charged, where, trenches = {}, {}, [], {}, {}, {}, {}, {}
    if (walls.get('m') or 'field' in walls or 'basal' in walls) and sum(
            bool(row['layer']['opening']) for row in group['layers'].values()) != 1:
        raise Refused('layer heat carried through the collar needs exactly one contact with an opening')
    taken = set()
    for name, row in sorted(group['layers'].items()):
        old = row['layer']
        # New rock and the sink aren't split between contacts, and `contact` takes every face between two plates.
        claims = {frozenset(row['plates']), *((old['kind'], p) for p in row['plates'][:2 if old['kind'] == 'ridge' else 1])}
        if claims & taken:
            raise Refused(f'{name} shares its {old["kind"]} or both its plates with another contact')
        taken |= claims
        axis, unit, found, near, on, turns = motion(row, graph, home, faces, rock['duration_s'])
        turned = _q(row['turned'])+on
        if old['opening'] and 'field' in walls:
            # The end mesh has turned with the right plate. The normal alone
            # cannot distinguish the two half-planes with opposite radial directions.
            a = float(turned)
            if (old['kind'] != 'trench' or any(turn[:2].any() for turn in turns) or found.away[0] <= 0
                    or not np.allclose(found.across, (-np.sin(a), np.cos(a), 0), rtol=0, atol=1e-9)):
                raise Refused('the collar field needs a trench at +X turning from +Y about Z')
        top = abs(near)*_q(old['ring'][1])
        layer, heat = move(old, top, **rock)
        if old['opening']:
            if 'field' in walls:
                walls = walls['field'].solve(old, top, on, found, graph, index, home, faces, cuts or {}, budget=budget)
            if 'basal' in walls:
                walls = dict(walls, m=walls['m'] | walls['basal'].outlet_j)
            carried = {key: value/HEAT_CAPACITY for key, value in walls.get('m', {}).items()}
            moved.update(carried)
        cross = _crossing(old, found, unit, faces, heat)
        contacts += found.faces
        where[name] = found, turns
        flows.update((face, sign*cross[face]) for face, sign in found.faces)
        layers[name] = dict(row, layer=layer, axis=[_enc(v) for v in axis], turned=_enc(turned))
        charged[name] = {key: _enc(value) for key, value in heat.items()
                         if key in ('transfer_j', 'sink_j') or key.endswith(('_error_j', '_estimate_j'))}
        charged[name]['top_m'] = _enc(top)
        if old['kind'] == 'ridge':
            charged[name]['supply_j'] = [_enc(v) for v in heat['supply_j']]
        if old['opening'] and 'stream_gap_j' in walls:
            charged[name]['stream_gap_j'] = _enc(walls['stream_gap_j'])
        gap = Q(0)
        for right, plate_id in enumerate(row['plates']):
            birth = _q(old['T_R' if right else 'T_L'])
            start = {cell: held/HEAT_CAPACITY for cell, held in renamed(row['shares'][right]).items()}
            for cell in start:
                home.setdefault(cell, plate_id)                 # a cell that keeps no rock isn't in the end mesh
            own = [(corners, mine) for corners, cells in faces.values()
                   if (mine := [(cell, sign) for cell, sign in cells if home.get(cell) == plate_id])]
            wish, end = ({cell: Q(h) for cell, h in contact_cells.heat(
                record, bool(right), found.away, found.across*(1 if right else -1), own).items() if h}
                for record in (old, layer))
            supplied, sink = {}, Q(0)
            if old['kind'] == 'ridge':
                contrast = _contrast(old, right)
                for key, m3 in rocks.items():
                    if kind(key[1]) == 'source' and home.get(key[2]) == plate_id:
                        moved[key] = m3*contrast
                        supplied[key[2]] = supplied.get(key[2], Q(0))+moved[key]
                gap += abs(sum(supplied.values())-heat['supply_j'][right]/HEAT_CAPACITY)
            elif not right:
                sink = heat['sink_j']/HEAT_CAPACITY
                trenches[plate_id] = name, heat['swallowed_m3']
            if old['opening']:
                for (_, giver, taker), held in carried.items():
                    for cell, came in ((giver, -held), (taker, held)):
                        if home.get(cell) == plate_id:
                            supplied[cell] = supplied.get(cell, Q(0))+came
            sides.setdefault(plate_id, {})[name] = Side(
                start, wish, end, supplied, sink,
                {face: (next(c for c, _ in faces[face][1] if home[c] == plate_id), heat_ if right else -heat_)
                 for face, heat_ in cross.items()}, (_q(old['T_low'])-birth, _q(old['T_high'])-birth))
        charged[name]['supply_gap_j'] = _enc(gap*HEAT_CAPACITY)

    after, changed, past, covered, final, shares = {}, {}, Q(0), [], [], {name: [None, None] for name in layers}
    for plate_id, own in sorted(sides.items()):
        mine = {cell: volume[cell] for cell, where in home.items() if where == plate_id}
        arcs = [(*key, m3) for key, m3 in rocks.items() if m3 and key[1] in mine and key[2] in mine]
        outlets = [key for key, m3 in rocks.items() if m3 and key[1] in mine and kind(key[2]) == 'sink'
                   ] if plate_id in trenches else []
        covered += outlets
        if plate_id in trenches:
            name, swallowed = trenches[plate_id]
            sent = sum(rocks[key] for key in outlets)
            charged[name]['sink_gap_j'] = _enc(max(abs(sent-m3) for m3 in swallowed)*HEAT_CAPACITY
                                               * max(abs(limit) for limit in own[name].limits))
        inner = {face: tuple(cell for cell, _ in cells) for face, (_, cells) in faces.items()
                 if len(cells) == 2 and all(home.get(cell) == plate_id for cell, _ in cells)}
        plan = plate(own, mine, arcs, [(*key[:2], rocks[key]) for key in outlets], inner)
        moved.update(zip((arc[:3] for arc in arcs), plan.moves, strict=True))
        moved.update(zip(outlets, plan.out, strict=True))
        after.update(plan.after)
        flows.update(plan.flows)
        changed.update(plan.changed)
        past += plan.past
        for name, ends in plan.ends.items():
            shares[name][group['layers'][name]['plates'].index(plate_id)] = _joules(ends)
            final.append(ends)
    for name, row in layers.items():
        row['shares'] = shares[name]

    transfers = {key: heat*HEAT_CAPACITY for key, heat in moved.items()}
    middle = {cell: heat*HEAT_CAPACITY for cell, heat in after.items()}
    layer_moves = _joules(flows)
    inside = {}
    if carried or 'I' in walls:
        inside = walls['inner_j']
        inner_mid, inner_moves = _inside(group['h_by_cell'], names, faces, walls)
        middle.update(inner_mid)
        layer_moves.update(_coded(inner_moves))
    kept, brought, short, rounding = contact_walls.mix(renamed(group.get('Rwall', {})), rocks, volume | stocks)
    extra, paid, unpaid = contact_walls.sink(walls.get('dS', {}), covered, brought, volume)
    for key, heat in extra.items():
        transfers[key] = transfers.get(key, Q(0))+heat
    ordinary = _joint(walls.get(name, {}) for name in ('W', 'dX', 'dI'))
    owed = {cell: -heat for cell, heat in paid.items()}
    kept = {cell: heat for cell, heat in kept.items() if kind(cell) != 'sink'}       # nothing comes back from there
    if any(face not in faces or not any(cell in home for cell, _ in faces[face][1])
           for face in walls.get('W', {}).keys() | walls.get('dX', {}).keys()):
        raise Refused("heat of the walls through a face that isn't the plates'")
    out = {}
    for face, heat in ordinary.items():
        for (cell, _), sign in zip(faces[face][1], (1, -1), strict=False):
            out[cell] = out.get(cell, Q(0))+sign*heat
    before = _joint((middle, owed))
    # Reuse both operands at the represented split, including collar cells outside home.
    final_j = {cell: heat*HEAT_CAPACITY for cell, heat in _joint(final).items()}
    final_j.update(inside)
    # Plate membership misses collar recipients. Every sink payment is already in before.
    capacity = {cell: HEAT_CAPACITY*size for cell, size in volume.items()
                if cell in before or cell in out or cell in final_j}
    headroom = contact_walls.check_ordinary(coldest, capacity, before, paid, out, final_j)
    reached = {key[2] for key, heat in moved.items() if heat and key[2] in volume}
    reached |= {cell for own in sides.values() for side in own.values() for cell in side.start} | paid.keys()
    reached.update(inside)
    for cell in reached:
        for key in beside.get(cell, ()):
            transfers.setdefault(key, Q(0))
    for name, heat in _left_out(layers, where, sides, faces, moved, rocks, cuts or {}).items():
        charged[name]['left_out_estimate_j'] = _enc(Q(heat)*HEAT_CAPACITY)
    coded = _coded(middle)
    held = _coded(final_j)
    births = births or {}
    limits = walls.get('share_bounds_k', {})
    post = dict(group, age=group['age']+1, h_by_cell=_coded(before) if owed else coded,
                contacts=contacts, layers=layers)
    if 'basal' in walls:
        basal = walls['basal']
        post.update(h_by_cell=post['h_by_cell'] | _coded(basal.retained_j),
                    carved_reservoirs=list(basal.retained_j), basal_by_lineage=basal.basal_by_lineage)
    return dict(transfer_anomaly_j=transfers, headroom=headroom, post_record=post,
                group_fields=dict(Hmid=coded, Hfinal=held, DP=_coded(out),
                                  capacity_j_k={c: _enc(capacity[c]) for c in held},
                                  birth_temperature_k={c: _enc(births[c]) for c in held if c in births},
                                  share_bounds_k={c: [_enc(lo), _enc(hi)] for c, (lo, hi) in limits.items()
                                                  if c in inside and c in held},
                                  k=_coded(paid), K=_coded(extra), unpaid=_coded(unpaid),
                                  A=_coded({key: heat for key, heat in brought.items() if kind(key[2]) == 'sink'}),
                                  Rpre=_coded(_joint((kept, owed))),
                                  closed_faces=sorted(walls.get('W', {}).keys() | walls.get('I', {}).keys()), P=_coded(ordinary),
                                  flows=layer_moves, changed=_joules(changed), past_j=_enc(past*HEAT_CAPACITY),
                                  short_j=_enc(short), rounding_j=_enc(rounding), contacts=charged))


def produce(layers, graph, *, mesh, cell_map, transfer_index, triggers_by_pair, lease,
            source_flow_stage, material, cancel, state, walls=None):
    """`build` for every group of moving contacts that nothing has folded back yet.

    ``walls`` maps groups to what `build` takes. The caller holds the lease through disposition.
    Return proofs, refusals and one candidate origin history. It survives only with a moving group.
    """
    from atlas_tectonics.regional.execution3d import _cancel
    triggered = set(triggers_by_pair or ())
    active = {key: row for key, row in sorted(layers['active'].items())
              if not {key, *(row.get('members') or ())} & triggered}
    groups = {key: row for key, row in active.items() if row.get('layers')}
    if not groups:
        return {}, {}, None
    view, proved, refused = mesh._compact, {}, {}
    if lease is not None:
        lease.resize(CELL_BYTES*view.cell_count+FACE_BYTES*view.face_count)
    rock = dict(duration_s=source_flow_stage.duration_s, conductivity=material.conductivity_w_m_k,
                heat_capacity=material.density_kg_m3 * material.heat_capacity_j_kg_k)
    plates, opening = set(), False
    for row in groups.values():
        for one in row['layers'].values():
            plates.update(one['plates'])
            opening = opening or bool(one['layer']['opening'])
    home, faces, basal = read(view, plates, include_collar=opening)
    at_birth = not any(row['age'] for row in groups.values())
    seeds = {} if at_birth else None
    coldest = _coldest(active, state, graph, cell_map, home, transfer_index, source_flow_stage, seeds=seeds)
    if coldest <= 0:
        return {}, {key: ["non-positive ordinary heat at start"] for key in groups}, None
    for key, row in list(groups.items()):
        if key not in (walls or {}) and any(one['layer']['opening'] for one in row['layers'].values()):
            refused[key] = ['missing collar solution']
            del groups[key]
    if not groups:
        return {}, refused, None
    if lease is not None:
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        lease.resize(lease.count + 4096*len(transfer_index[0]) + 4*_width(transfer_index[4]))
    try:
        if not at_birth and ('retained_origins' not in layers or 'next_origin_rounding_k' not in layers):
            raise Refused('missing committed origins after birth')
        inherited = Q(0) if at_birth else _q(layers['next_origin_rounding_k'])
        # Match home and the seed exclusions even for a plate whose collar is missing.
        origins = contact_origins.step_origins(
            graph, transfer_index, home, cell_map, plate_births=contact_origins.plate_birth_map(active),
            prior_origins=None if at_birth else layers['retained_origins'], initial_births=seeds,
            cancel=cancel, lease=lease)
    except Refused as error:
        refused.update({key: [str(error)] for key in groups})
        return {}, refused, None
    finite = state.get('finite_stock_state')
    nodes = {s['lineage']['physical_cell_id']: _STOCK_PREFIX + s['stock_id'].removeprefix(_STOCK_PREFIX)
             for s in (finite or {}).get('stocks', ()) if s['kind'] == 'reservoir'
             and s['lineage'].get('kind') == 'finite-basal-reservoir'} if basal else {}
    cuts = {(owner, nodes[cell]): face for (owner, cell), face in basal.items() if cell in nodes}
    if lease is not None and (cuts or any(len(row['layers']) > 1 for row in groups.values())):
        lease.resize(lease.count + contact_cells.exit_scratch(len(view._arrays['f.vertex'])))
    lease_budgets = getattr(lease, 'budgets', ()) if lease is not None else ()
    trial_budget = lease_budgets[0] if lease_budgets else None
    for key, row in groups.items():
        _cancel(cancel)
        try:
            proved[key] = build(row, graph, transfer_index, home, faces, cell_map, coldest, (walls or {}).get(key),
                                cuts=cuts, births=origins.birth_temperature_k, budget=trial_budget, **rock)
        except Refused as error:
            refused[key] = [str(error)]
    # Separate groups can cool one another through the open mesh.
    limits = {key: proof.pop('headroom') for key, proof in proved.items()}
    if len(limits) > 1:
        lowest = min(low for low, _ in limits.values())
        for key, (_, need) in limits.items():
            if lowest <= need:
                del proved[key]
                refused[key] = ['ordinary heat could run out after a neighbouring payment']
    return proved, refused, origins.history(inherited) if proved else None
