"""What the contacts of one group do to the mesh in one interval, worked out before its rock moves (#138)."""
from contextlib import ExitStack, contextmanager, nullcontext
from fractions import Fraction as Q
from itertools import combinations
import math

import numpy as np

from atlas_shared.execution import profiling

from atlas_tectonics._private.integration.coupling.s8_layer import _STOCK_PREFIX
from atlas_tectonics.integration.geometry.cone_intervals import _cone_dot_bounds
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from atlas_tectonics.integration.resources import select_budget
from atlas_tectonics.regional.execution3d import _cancel
from . import contact_background, contact_cells, contact_origins, contact_walls
from .contact_carry import settle
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused, birth_moving, move
from .contact_mesh import _between, contact, meridian, partition_contact_faces, read
from .contact_plan import Side, _joint, plate
from .contact_shares import strain

CELL_BYTES, FACE_BYTES = 16000, 1600        # 41 MB on the saved mesh, where reading and building together peak at 34 MB
_HALF_MIN_J = Q(1, 2**1075)                # ties round to zero in binary64


def _coded(heats):
    return {key: _enc(heat) for key, heat in sorted(heats.items()) if heat}


def _joules(heats):
    return _coded({key: heat*HEAT_CAPACITY for key, heat in heats.items()})


class _EndFaces(dict):
    """Attempt-local partitions and their temporary geometry lease."""


@contextmanager
def _end_faces(trial, budget):
    if trial is None or trial.end_faces is None:
        yield None
        return
    from atlas_shared.execution.budgets import _ResizableLease

    # The workflow shallow-copies trials. Never mutate the shared retry seed.
    active = trial.budget if trial.budget is not None else budget
    trial.end_faces = parts = _EndFaces()
    owner = nullcontext() if active is None else _ResizableLease(active, category='s8-contact-sections')
    with owner as lease:
        parts.lease = lease
        try:
            yield parts
        finally:
            parts.clear()
            trial.end_faces = {}


def _crossing(layer, found, axis, faces, heat, partitions=None):
    """Contact face -> heat through it from left to right. The largest takes the rounding, so they add up exactly."""
    part = contact_cells.through(layer, found.away, axis, {face: faces[face][0] for face, _ in found.faces},
                                 partitions=partitions)
    cross = {face: sum(a*b for a, b in zip(row, heat['crossing'], strict=True)) for face, row in part.items()}
    cross[max(sorted(cross), key=lambda face: abs(cross[face]))] += heat['transfer_j']/HEAT_CAPACITY-sum(cross.values())
    return cross


def born(boundary, kelvin, ring, *, new_k, opening=None, birth_ray=None):
    """A new contact's row in ``group['layers']``, from its boundary in the plate network and the plates' temperatures.

    ``kelvin`` maps plates to K, and new rock at a ridge comes at ``new_k``. ``ring`` and ``opening`` are as
    `contact_layer.birth_moving` takes them. The axis and the speed are for the first interval to say. ``birth_ray``
    is a point of the boundary, for `shares_certification`.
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
    row = dict(plates=plates, axis=None, turned=_enc(Q(0)), layer=layer, shares=[{}, {}])
    return row if birth_ray is None else dict(row, birth_ray=[_enc(v) for v in birth_ray])


def _turn(row, graph):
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
    return axis, unit, left, right, turn, trench, apart


def _motion(turns, found, duration_s):
    axis, unit, left, right, turn, trench, apart = turns
    ahead = np.sign(np.cross(unit, found.away)@found.across)
    near, on = (Q(float(np.array([float(v*duration_s) for v in rate])@unit)*ahead) for rate in (turn, right))
    if (near > 0) != trench:
        raise apart
    return axis, unit, found, near, on, [np.array([v*Q(duration_s) for v in rate]) for rate in (left, right)]


def motion(row, graph, home, faces, duration_s, *, pair_faces=None):
    """How a contact's plates turn in this interval, and the contact itself on this mesh.

    Returns the axis (its length is no matter), the unit axis, the contact, the angle by which the plates near each
    other, the angle by which the right plate, and the contact with it at a trench, turns away from the left one, and
    how each plate turns, as exact vectors in rad.
    """
    turns = _turn(row, graph)
    found = contact(home, faces, *row['plates'], turns[1], pair_faces=pair_faces)
    return _motion(turns, found, duration_s)


def _motions(group, retired, graph, home, faces, duration_s, ledger, cancel):
    pairs, sinking, result = {}, set(), {}
    for name, row in sorted(group['layers'].items()):
        if row['layer']['kind'] == 'trench':
            plate_id = row['plates'][0]
            if plate_id in sinking:
                raise Refused(f'{name} shares its sinking plate with another trench')
            sinking.add(plate_id)
        pairs.setdefault(frozenset(row['plates']), {})[name] = row
    inactive = {frozenset(p) for p in group.get('equal_joins', ())}
    inactive.update(frozenset(rec.get('provenance', {}).get('plates', ())) for rec in retired.values())
    count = len(group['layers'])
    optional = (ledger.try_reserve(128*len(faces)+256*count, category='s8-contact-index')
                if count > 1 or inactive.intersection(pairs) else nullcontext(False))
    with optional as admitted:
        pair_faces = {} if admitted else None
        branches, segments = {}, None
        try:
            if admitted:
                for face, data in sorted(faces.items()):
                    if len(data[1]) == 2:
                        pair = frozenset(home.get(cell) for cell, _ in data[1])
                        if pair in pairs:
                            pair_faces.setdefault(pair, []).append((face, data))
            for pair, rows in pairs.items():
                if len(rows) == 1 and pair not in inactive:
                    _cancel(cancel)
                    name, row = next(iter(rows.items()))
                    result[name] = motion(row, graph, home, faces, duration_s, pair_faces=pair_faces)
                    continue
                if segments is None:
                    birth = _q(group['birth_time_s'])
                    segments = []
                    for segment in graph['trajectory']['segments']:
                        start = _q(segment['start_time_s'])
                        if start >= birth:
                            segments.append((segment['boundary_angular_velocity_rad_s'], _q(segment['end_time_s'])-start))
                turns, first_axis = {}, None
                for name, row in rows.items():
                    _cancel(cancel)
                    turns[name] = _turn(row, graph)
                    axis, unit = turns[name][:2]
                    if first_axis is not None and any(a*d != b*c for (a, b), (c, d) in
                                        combinations(zip(axis, first_axis, strict=True), 2)):
                        raise Refused('contacts on the same pair turn about different axes')
                    first_axis = axis
                    total = [sum(_q(rates[name][k])*dt for rates, dt in segments) for k in range(3)]
                    theta = float(np.array(total, dtype=float) @ unit)
                    ray = meridian([_q(v) for v in row['birth_ray']], unit)
                    branches[name] = row['plates'][0], unit, math.cos(theta)*ray + math.sin(theta)*np.cross(unit, ray)
                    del ray
                found = partition_contact_faces(_between(home, faces, pair, pair_faces), branches, home=home,
                                                allow_unmatched=pair in inactive)
                branches.clear()
                for name, branch in found.items():
                    result[name] = _motion(turns[name], branch, duration_s)
        finally:
            branches.clear()
            if admitted:
                pair_faces.clear()
    return result


_SPARE = 1+1e-10                          # more than all rounding of such sums and chances
_NOW = math.sqrt(4*float(DIFFUSED))      # how far heat spreads in one interval, m
_ALL = np.array([[-1e9]*3, [1e9]*3])       # m, more than the planet


def _chance(far, wide):
    """An estimate of the chance that heat comes so far, m, in a shell whose walls send it back: a rule of thumb that counts
    both ways along three axes. It never rounds to nothing."""
    return min(1., contact_cells.WAYS*math.erfc(max(0., far-1e-6)/wide)*_SPARE+1e-300)


def _hull(*places):
    return np.array((np.min([at.min(0) for at in places], 0), np.max([at.max(0) for at in places], 0)))


def _opening_crossing(layer, outside, tilt, most, lost, spans):
    """An estimate of what heat that nobody booked changes a trench's crossing by outside its opening, K m3, for each of
    ``spans``: how many intervals, how far the collar's rock moved, m, and what turned, rad. None if the trench comes too
    near to the block's walls.

    ``lost`` is all such heat, and at most ``most`` K at a place. The weight falls evenly round the axis from the trench,
    less the solid angle under which a sheet is seen that fills the opening and ends inside the block, where there is no
    rock. So it jumps by one at the trench below and beside the opening and not in it. ``tilt`` is the most that the trench
    has turned from +X, rad. What heat does at the shells and the block's walls hardly depends on ``lost``: a small number
    says that the walls are far, not that little is missing.
    """
    (inner, outer), (low, top) = (map(float, map(_q, ends)) for ends in (layer['ring'], layer['opening'][:2]))
    base = float(outside.interior.middle[0]-outside.interior.step[0])
    half_y, half_z = map(float, outside.interior.step[1:])
    deep, tan, sec = base-low, math.tan(tilt), 1/math.cos(tilt)
    slant, shift, far = deep/2, top*tan, math.hypot(top*sec, half_z)            # the sheet's lower corners are cut off
    near = low+slant
    if not (0 < slant < half_z and shift < half_y and far < outer and near > inner):
        return None
    area = (2*half_z*(top-base)+slant*(2*half_z-slant))*sec
    rim = 4*half_z-2*slant+2*(top-base)*sec+2*slant*math.hypot(sec, 1)
    shells = 2*area*(outer/(outer**2-far**2)+inner**2/(near*(near**2-inner**2)))
    side_y, side_z, wide = 2*half_z*deep, 2*half_y*deep, half_y+shift
    walls = (2*half_z*(1/math.pi+math.sin(tilt))*sec*math.log((top-low)/slant)                  # below
             + side_y*area/(math.pi*(half_y-shift)**3)                                          # Y walls
             + half_z/math.pi*(math.log1p((wide/slant)**2)+math.log1p((wide/(top-base))**2))    # the collar's base
             + (sec+tan)*math.hypot(wide, 2*half_z)
             + ((sec+tan)/2+sec)*math.hypot(deep, wide)+side_z/math.pi*(1/(2*half_z-slant)+1/(2*half_z))        # Z walls
             + (side_y+4*half_y*half_z)/(math.pi*low))                                          # round the axis
    found = []
    for intervals, moved_m, turned in spans:
        edge = 0.
        if lost and most:                       # as much of it as fits may lie round the sheet's six edges
            reach = math.sqrt(6*lost/(2*math.pi*most*rim))
            edge = (moved_m+outer*turned+top*sec**2*tan*turned)*(most*(rim*reach+6*reach**2)+6*lost/(2*math.pi*reach))
        found.append(_SPARE*((2+(turned+moved_m/near)/(2*math.pi))*lost+edge
                             + float(DIFFUSED)*intervals*most*(shells+walls)))
    return tuple(found)


def _left_out(layers, where, faces, home, booked, rocks, cuts, strayed_m, stretch, opening=None):
    """An estimate of each contact's layer that went or came since birth with rock whose heat nobody booked: what sinks
    and what crosses can be off by, K m3, and how much of all that each cell can feel now, as a function of the cell and
    its volume. Also adds this interval to what each layer's row keeps of it in ``left_out``.

    ``booked`` has the routes whose heat is in each contact's own layer, and under None those that need no charge here for
    any of them: inside a plate, into the sink and out of a ridge. Heat that a route takes is missing where it was and
    where it went, so it counts twice for the contact. It is felt only where it went.

    A cut to the block takes the layer near it, whichever way the rock turns through it there, and the volume that this
    doesn't explain, each way by itself, at full contrast. Between cells heat only comes on a path from the contact. A
    reservoir mixes: what it returns holds no more than all that it ever got, and may come out anywhere. Such heat can
    leave again from any cell into another reservoir, so all that came into any is added once more to each. This counts
    a cut's own heat twice, but needs no order. Also count this layer where the plate ends at another contact: rock sinks
    there with it, or new rock comes in without.

    A crossing also changes as rock turns about the axis, and as heat meets the block's walls, for a weight that falls
    evenly round the axis. For a trench with an ``opening``, which is its walls and the most that it has turned from +X in
    rad, it is a pair: now, and since birth (`_opening_crossing`). At any other opening nobody knows, and it is None. All is
    None after interval 2, for collar walls from elsewhere (``strayed_m`` is None), if a cut is in pieces or so skew that the
    contact sweeps too much of it, or if that was so in an earlier interval.

    ``strayed_m`` is the most that the collar's rock moved along any axis since birth, and exp(``stretch``) what its
    volume changes can make of heat. The boxes stay in space, so a turn that all plates share counts for them, too.
    """
    kept = {name: row.pop('left_out', None if row['layer']['age'] > 1 else {}) for name, row in layers.items()}
    if (strayed_m is None or None in kept.values() or None in cuts.values()
            or any(row['layer']['age'] not in (1, 2) for row in layers.values())):
        return None, None
    corners = {}
    for ring, owners in faces.values():
        for cell, _ in owners:
            corners.setdefault(cell, []).append(ring)
    corners = {cell: np.concatenate(rings) for cell, rings in corners.items()}
    # Nothing in reach of a contact moves past a face further than ``fast`` in the interval, or ``passed`` past the contact
    # since birth. Later ``far_m`` adds up all intervals.
    radius = max(float(_q(row['layer']['ring'][1])) for row in layers.values())
    far_m = 2*radius*sum(np.linalg.norm(turn.astype(float)) for _, turns in where.values() for turn in turns)
    before_m = {name: float(_q(old['turned_m'])) if old else 0. for name, old in kept.items()}
    turned_m, strayed_m = max(before_m.values())+far_m, math.sqrt(3)*strayed_m
    fast = strayed_m+far_m
    passed = 2*fast+2*max(before_m.values())+2*sum(abs(float(_q(row['layer']['travel_m']))) for row in layers.values())
    ever = {name: math.sqrt(4*float(DIFFUSED)*row['layer']['age']) for name, row in layers.items()}

    def met(name, cell):
        """The chance that heat in this cell has met the contact. One without rock at the end has no place."""
        if cell not in corners:
            return 1.
        depth = corners[cell]@where[name][0].across
        return _chance(max(depth.min(), -depth.max())-passed, ever[name])
    # A trench lies at the edge of its right plate, and a ridge halfway.
    drifts = {name: right if layers[name]['layer']['kind'] == 'trench' else (left+right)/2
              for name, (_, (left, right)) in where.items()}
    stock = lambda node: node.startswith(_STOCK_PREFIX)
    issued = {}
    for key, m3 in rocks.items():
        issued[key[1:]] = issued.get(key[1:], Q(0))+m3
    # The block's walls, m2: heat that spreads along them changes a crossing by its contrast, times two to be generous.
    walls_m2 = math.fsum(np.linalg.norm(contact_cells.areas([faces[face][0] for face in cuts.values()]), axis=1)) if cuts else 0.
    opened = [float(_q(row['layer']['opening'][0])) for row in layers.values() if row['layer']['opening']]
    found, felt, grown = {}, [], math.exp(stretch)
    for name, row in layers.items():
        layer, plates, old, total, new = row['layer'], row['plates'], kept[name], 0., {}
        most = float(_q(layer['T_high'])-_q(layer['T_low']))
        stocks = {node: float(_q(heat)/HEAT_CAPACITY) for node, heat in old.get('stocks', {}).items()}
        rest, known = {}, booked[None] | booked.get(name, set())
        for key, m3 in rocks.items():
            if m3 and key not in known:
                rest[key[1:]] = rest.get(key[1:], 0.)+float(m3)
        side = lambda cell: 'L' if home.get(cell) == plates[0] else 'R'

        def near(right, turn, drift, ring, out=1):
            return contact_cells.left_out(layer, where[name][0].across*(1 if right else -1), turn.astype(float),
                                          drift.astype(float), [ring], out)

        def charge(label, heat, box, path):
            """``box`` holds all places where this went. Only heat on a ``path`` from the contact is less far from it."""
            if heat:
                felt.append((name, most, heat, box, _NOW, fast, path))
                if label in new:
                    was, at, _ = new[label]
                    new[label] = was+heat, _hull(at, box), path
                else:
                    new[label] = heat, box, path
        again, boxes = [], {}                                   # volumes into reservoirs, and where they return by a cut
        try:
            for (cell, node), face in cuts.items():
                ring, owners = faces[face]
                box = boxes[node, cell] = _hull(ring)
                if home.get(cell) not in plates:
                    continue
                right = plates.index(home[cell])
                turn = where[name][1][right]
                out, gap = contact_cells.carried_with_error(turn.astype(float), ring)
                out = Q(owners[0][1]*out)
                gap = _SPARE*float(gap+sum(abs(max(way, 0)-issued.get(ends, 0))
                                           for way, ends in ((out, (cell, node)), (-out, (node, cell)))))
                lost, back = near(right, turn, drifts[name], ring, owners[0][1])
                flat = int(np.ptp(ring, 0).argmin())
                at = f'{flat} {round(box[0, flat]/1e3)}'
                charge(f'{side(cell)} cut {at}', most*back, box, True)
                charge(f'{side(cell)} gap {at}', most*gap, box, False)
                total += 2*most*(lost+gap)
                stocks[node] = stocks.get(node, 0.)+most*(lost+gap)
                again.append((node, float(issued.get((cell, node), 0))))
                rest.pop((cell, node), None)
            for other, end in layers.items():
                for right, plate_id in enumerate(plates):
                    if other == name or plate_id not in end['plates'][:1 if end['layer']['kind'] == 'trench' else 2]:
                        continue
                    # The plates turn rigidly, and no volume issued there holds any of this layer in the books.
                    for face, _ in where[other][0].faces:
                        ring = faces[face][0]
                        lost, _ = near(right, where[name][1][right]-drifts[other], drifts[name]-drifts[other], ring)
                        charge(' '.join(['LR'[right], other, *(str(round(x/1e6)) for x in ring.mean(0))]), most*lost,
                               _hull(ring), True)
                        total += most*lost
        except contact_cells.StripDomainRefused:
            for each in layers.values():
                each.pop('left_out', None)
            return None, None
        for (a, b), m3 in rest.items():
            if stock(b):
                heat = most*m3*(1 if stock(a) else met(name, a))
                stocks[b] = stocks.get(b, 0.)+heat
                if stock(a):
                    charge('L stocks', heat, _ALL, False)
                else:
                    again.append((b, m3))
                total += heat if stock(a) else 2*heat
        pool = sum(stocks.values())
        for node, m3 in again:
            heat = min(pool, most*m3)
            stocks[node] += heat
            total += 2*heat
        for (a, b), m3 in rest.items():
            if stock(b):
                continue
            box = boxes.get((a, b), corners.get(b))
            if stock(a):
                supply = b in home and (b, a) not in cuts
                heat = most*m3 if supply else min(stocks.get(a, math.inf), most*m3)
                charge(f'{side(b)} {"supply" if supply else "return "+a} {b}', heat, _ALL if box is None else _hull(box), False)
                total += heat if supply else 0.
            else:
                path = a in corners and b in corners
                heat = most*m3*max(met(name, a), met(name, b))
                charge(f'{side(b)} astray{"" if path else " anywhere"}', heat,
                       _hull(corners[a], corners[b]) if path else _ALL, path)
                total += 2*heat
        total = total*_SPARE+(float(_q(old['all_j'])/HEAT_CAPACITY)*_SPARE if old else 0.)
        kept_m2 = walls_m2+(float(_q(old['walls_m2'])) if old else 0.)
        sides = {label: (float(_q(heat)/HEAT_CAPACITY), np.array(box), path)
                 for label, (heat, box, path) in old.get('sides', {}).items()}
        for heat, box, path in sides.values():
            felt.append((name, most, heat, box, ever[name], fast+before_m[name], path))
        for label, (heat, box, path) in new.items():
            if label in sides:
                was, at, _ = sides[label]
                heat, box = was+heat, _hull(at, box)
            sides[label] = heat*_SPARE, box, path
        row['left_out'] = dict(
            all_j=_enc(Q(total)*HEAT_CAPACITY), turned_m=_enc(Q(before_m[name]+far_m)), walls_m2=_enc(Q(kept_m2)),
            stocks={node: _enc(Q(heat)*HEAT_CAPACITY) for node, heat in stocks.items()},       # nought is known, too
            sides={label: [_enc(Q(heat)*HEAT_CAPACITY), box.tolist(), path] for label, (heat, box, path) in sides.items()})
        crossed, inner = None, opened[0] if opened else float(_q(layer['ring'][0]))
        if not layer['opening']:
            round_ = (turned_m/float(_q(layer['ring'][1]))+strayed_m/inner)/(2*math.pi)
            crossed = _SPARE*(total*(2*grown-1+round_*grown)+2*float(DIFFUSED)*most*kept_m2/(2*math.pi*inner))
        elif opening is not None and layer['kind'] == 'trench':
            outside, tilt = opening
            outer = float(_q(layer['ring'][1]))
            crossed = _opening_crossing(layer, outside, tilt, most, total*grown, (
                (1, math.sqrt(3)*outside.moves, far_m/outer), (layer['age'], strayed_m, turned_m/outer)))
        found[name] = total*grown*_SPARE, crossed

    def feels(cell, volume):
        if cell not in corners:
            return sum(heat for _, _, heat, *_ in felt)*_SPARE*grown
        low, high = _hull(corners[cell])
        total, chances = 0., {}
        for name, most, heat, box, wide, gone, path in felt:
            chance = _chance(max(0., *(low-box[1]-gone), *(box[0]-high-gone)), wide)
            if path:
                if name not in chances:
                    chances[name] = met(name, cell)
                chance = min(chance, chances[name])
            total += min(heat, most*volume*chance)
        return total*_SPARE*grown
    return found, feels


def _contrast(layer, right):
    return _q(layer['T_new'])-_q(layer['T_R' if right else 'T_L'])


def _source_boundaries(graph):
    return {_STOCK_PREFIX + row['stock_id'].removeprefix(_STOCK_PREFIX): row['stock_lineage']['supply']['boundary_id']
            for row in graph.get('selected_finite_inventory_volumes') or () if row.get('stock_kind') == 'source'}


def _coldest(active, state, graph, names, home, index, source, *, seeds=None, explicit=False, source_boundary=None):
    """Positive shares lower the floor. GL3 also needs the opposite envelope before any folds."""
    from atlas_tectonics.integration.coupling.spatial_owner import _carried_start_cells
    if source_boundary is None:
        source_boundary = _source_boundaries(graph)
    previous = _carried_start_cells(state, graph)
    debit, ridge = {}, {}
    if explicit:
        from atlas_tectonics.integration.coupling.spatial_transport import _COMPONENT_PREFIX
        max_bg_j, start_mass_kg, density, cold_ridge, credit = {}, {}, {}, {}, {}
        components = None

        def collect(node, energy, volume, masses):
            max_bg_j[node] = credit.get(node, 0) + energy
            total = Q(0)
            for key, mass in masses:
                total += mass
                density[key] = max(density.get(key, 0), mass/volume)
            start_mass_kg[node] = total

        def collect_exact(node, volume, fields, extra=0):
            # Request the compact row once, before looking up its enthalpy.
            entries = fields.items()
            energy = _q(fields['enthalpy_j'])
            collect(node, energy+extra, volume, ((k, _q(v)) for k, v in entries if k.startswith(_COMPONENT_PREFIX)))
            return energy

    for group in active.values():
        for old, encoded in group.get('h_by_cell', {}).items():
            cell = old if names is None or (explicit and old.startswith(_STOCK_PREFIX)) else names.get(old)
            heat = _q(encoded)
            if cell is not None and heat > 0:
                debit[cell] = debit.get(cell, Q(0))+heat
            elif explicit and cell is not None and heat < 0:
                credit[cell] = credit.get(cell, 0)-heat
        for name, row in group.get('layers', {}).items():
            if row['layer']['kind'] == 'ridge':
                for right, plate_id in enumerate(row['plates']):
                    jump = _contrast(row['layer'], right)
                    if jump > 0:
                        ridge[name, plate_id] = jump
                    elif explicit and jump < 0:
                        cold_ridge[name, plate_id] = -jump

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
                if explicit:
                    components = source.inventory.array('component_mass_kg')
            energy = Q(float(collar.flat[row['index']]))
            if explicit:
                collect(cell, energy, volume, ((_COMPONENT_PREFIX+str(i), Q(float(values.flat[row['index']])))
                                               for i, values in enumerate(components)))
        else:
            before = previous.get(cell)
            if explicit:
                if before is None:
                    energy = Q(0)
                    collect(cell, energy, volume, ())
                else:
                    energy = collect_exact(cell, volume, before['exact'])
            else:
                energy = _q(before['exact']['enthalpy_j']) if before is not None else Q(0)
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
        collect_stock = explicit and stock['kind'] in ('source', 'reservoir')
        if not outlets and not seed and not collect_stock:
            continue
        volume = _q(stock['volume_m3'])
        if volume:
            bid = source_boundary.get(cell)
            if collect_stock:
                extra = (max((cold_ridge.get((bid, home.get(to)), 0) for to in outlets), default=0)
                         if stock['kind'] == 'source' else 0)
                energy = collect_exact(cell, volume, stock['exact'], extra*volume*HEAT_CAPACITY)
            else:
                energy = _q(stock['exact']['enthalpy_j'])
            if seed:
                seeds[cell] = energy/(volume*HEAT_CAPACITY)
            if not outlets:
                continue
            contrast = max(ridge.get((bid, home.get(to)), Q(0)) for to in outlets) if stock['kind'] == 'source' else Q(0)
            take(cell, energy, volume, contrast)
    if explicit:
        return low or Q(0), max_bg_j, start_mass_kg, sum(density.values(), Q(0))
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


def _unit(normal, limit):
    """An exact plane with a unit normal, in floats, and the length of the normal it had."""
    most = max(map(abs, normal))
    unit = np.array([float(v/most) for v in normal])
    size = np.linalg.norm(unit)
    return unit/size, float(limit/most)/size, float(most)*size


def _solid(rings, planes):
    """Exact faces with their planes, given as (normal outwards, offset), in floats. Each corner is rounded once."""
    units, numbers, faces = [unit for _, _, unit in planes], {}, []
    for ring in rings:
        near = np.array([[float(v) for v in p] for p in ring])
        faces.append(next(units[i] for i in np.argsort([np.abs(near@unit-limit).max() for unit, limit in units])
                          if all(sum(a*b for a, b in zip(planes[i][0], p, strict=True)) == planes[i][1] for p in ring)))
    index = [[numbers.setdefault(p, len(numbers)) for p in ring] for ring in rings]
    return contact_cells.Solid(np.array([[float(v) for v in p] for p in numbers]), index, faces)


def _rounded(layers, motions, graph, home, volume, supports, budget, lease):
    """The plates' cells between the globe's spheres: cell -> `contact_cells.rounded`, how far its planes can be off
    together, m, and its booked, least and greatest volume, m3. One whose shape rounding hides is left out."""
    from atlas_tectonics._private.integration.geometry.partition_routing_patch import _interface_operand
    from atlas_tectonics.integration.geometry import differential_geometry as D, differential_mesh
    from .contact_tiles import support_lookup

    contacts, by_support, lookup = {}, {}, support_lookup(supports)
    for name, row in layers.items():
        found = motions[name][2]
        for plate_id, into in zip(row['plates'], (-found.across, found.across), strict=True):
            contacts.setdefault(plate_id, []).append((into, found.away))
    for row in graph['cells']:
        if home.get(row['cell_id']) in contacts:
            by_support.setdefault(row['support_id'], []).append(row)
    booked = {row['cell_id']: volume[row['cell_id']] for rows in by_support.values() for row in rows}
    inner, outer = (float(_q(v)) for v in next(iter(layers.values()))['layer']['ring'])
    result, turns, kernel, budget = {}, {}, D.B._resident(), select_budget(budget)
    with D.B._Arena(budget) as arena, budget.reserve(1 << 24, category='s8-shell-scratch'):
        for identity, rows in by_support.items():
            with ExitStack() as held:
                support = _interface_operand(lookup(identity), held)
                record, components = D._support_kept(support)
                voxel = D.V.CartesianCell.from_record(record['voxel'], budget=budget)
                posed = D._mesh_posed_support_data(support, record, endpoint='end', booked=booked, budget=budget,
                                                   pose_memo=turns, arena=arena, _raw=True)['constraints']
                planes = {name: (normal, offset) for name, (normal, _, offset) in posed.items()}
                units = {name: _unit(*plane) for name, plane in planes.items()}
                box = [(tuple(map(Q, plane[:3])), Q(plane[3])) for plane in D.O._box_planes(voxel)]
                box = [(n, d, _unit(n, d)[:2]) for n, d in box]
                for row in rows:
                    cell, sides, moved = row['cell_id'], box.copy(), 0.
                    for name, sign in components[row['cell_id']]['constraints']:
                        normal, offset = planes[name]
                        unit, limit, length = units[name]
                        sides.append((tuple(-sign*v for v in normal), -sign*offset, (-sign*unit, -sign*limit)))
                        # The true plane is off by no more than its error times |x|+|y|+|z|.
                        moved += float(posed[name][1])/length*outer*math.sqrt(3)
                    with nullcontext(arena) if kernel is D.B else D.B._ChildArena(arena) as owner:
                        poly = differential_mesh._angular(voxel, components[cell], planes, kernel, owner)
                        rings = [[tuple(map(kernel._exact, p)) for p in ring] for ring in poly]
                        del poly                        # native values go before their owner
                    part = contact_cells.rounded(_solid(rings, sides), contacts[home[cell]], inner, outer)
                    if part is None:
                        continue
                    if lease is not None:
                        lease.resize(lease.count + 64*(sum(len(ring) for ring, _ in part.faces)+2*len(part.chords))
                                     + 1024*(len(part.faces)+len(part.discs)+len(part.solid.rings)))
                    result[cell] = part, moved, (booked[cell], *map(_q, row['end_volume_bounds_m3']))
    return result


def build(group, graph, index, home, faces, names, coldest, walls=None, *, cuts=None, births=None,
          stock_outlet_k=None, budget=None, collect_shares=False, supports=None, lease=None,
          explicit=False, donor_partition=None, max_bg_j=None, start_mass_kg=None, rho_sup=None,
          origin_err=None, cancel=None, source_boundary=None, retired_contacts=None, **rock):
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
    ``collect_shares`` also hands over what `contact_shares.shares` reads: by contact, its away vector, its normal and the
    oriented faces of the left and the right plate. Under None it has the cells that ``supports`` gives a round top and
    floor. Their shares count between the globe's spheres, and all others' between their flat faces. ``lease`` grows by
    what these cells keep.

    Cells without rock at the end of the interval aren't in the end mesh; only those with a start share or a
    trench export enter a plate's plan.
    """
    _cancel(cancel)
    ledger = select_budget(budget)
    if source_boundary is None:
        source_boundary = _source_boundaries(graph)
    retired_contacts = retired_contacts or {}
    retired_ridges = {name for name, rec in retired_contacts.items() if rec.get('provenance', {}).get('kind') == 'ridge'}
    _, kinds, _, beside, rocks, _ = index
    home, volume = dict(home), {row['cell_id']: _q(row['end_volume_m3']) for row in graph['cells']}
    kind = lambda node: kinds.get(node.removeprefix(_STOCK_PREFIX))

    def renamed(row):
        found = {}
        for cell, heat in row.items():
            name = cell if names is None or (explicit and cell.startswith(_STOCK_PREFIX)) else names.get(cell)
            if name is None or name not in volume and name not in stocks:
                raise Refused(f'start cell {cell} has no name in the graph')
            found[name] = _q(heat)
        return found

    stocks, sink_rows = {}, []
    for row in graph.get('selected_finite_inventory_volumes') or ():
        node = _STOCK_PREFIX + row['stock_id'].removeprefix(_STOCK_PREFIX)
        stocks[node] = _q(row['end_volume_m3'])
        if row.get('stock_kind') == 'sink':
            sink_rows.append((node, row))
    walls, strayed, stretch, opening = walls or {}, 0., 0., None
    carried, booked = {}, {None: set()}       # the second one's routes by contact, for `_left_out`
    sides, layers, contacts, moved, flows, charged, where, trenches = {}, {}, [], {}, {}, {}, {}, {}
    if (walls.get('m') or 'field' in walls or 'basal' in walls) and sum(
            bool(row['layer']['opening']) for row in group['layers'].values()) != 1:
        raise Refused('layer heat carried through the collar needs exactly one contact with an opening')
    share_inputs, step_results = {}, {}
    motions = _motions(group, retired_contacts, graph, home, faces, rock['duration_s'], ledger, cancel)
    rounds = {} if supports is None else _rounded(group['layers'], motions, graph, home, volume, supports, budget, lease)
    if collect_shares:
        profiling.checkpoint('s8-build-rounded')
    for name, row in sorted(group['layers'].items()):
        _cancel(cancel)
        old = row['layer']
        axis, unit, found, near, on, turns = motions[name]
        turned = _q(row['turned'])+on
        collar_y_half = False
        if old['opening'] and ('field' in walls or explicit):
            # The end mesh has turned with the right plate. The normal alone
            # cannot distinguish the two half-planes with opposite radial directions.
            a = float(turned)
            collar_y_half = bool(old['kind'] == 'trench' and not any(turn[:2].any() for turn in turns)
                                 and found.away[0] > 0
                                 and np.allclose(found.across, (-np.sin(a), np.cos(a), 0), rtol=0, atol=1e-9))
            if 'field' in walls and not collar_y_half:
                raise Refused('the collar field needs a trench at +X turning from +Y about Z')
        top = abs(near)*_q(old['ring'][1])
        layer, heat = move(old, top, **rock)
        trial = walls.get('field') if old['opening'] else None
        with _end_faces(trial, budget) as partitions:
            cross = _crossing(old, found, unit, faces, heat, partitions)
            if trial is not None:
                if collect_shares:
                    profiling.checkpoint('s8-build-trial-start')
                if explicit:
                    trial.origin_err = origin_err
                try:
                    walls = trial.solve(old, top, on, found, graph, index, home, faces, cuts or {},
                                        group=group, opening=name, births=births, names=names,
                                        stock_outlet_k=stock_outlet_k, budget=budget)
                finally:
                    if explicit:
                        trial.origin_err = None
                if collect_shares:
                    profiling.checkpoint('s8-build-trial-solved')
                strayed = trial.outside.total_moves
                opening = trial.outside, float(max(abs(_q(row['turned'])), abs(turned)))
                stretch = math.sqrt(3)*sum(map(strain, trial.outside.stages))       # more than its volume changes
            elif old['opening']:
                strayed = None                  # walls from elsewhere don't say
        if old['opening']:
            if trial is None and 'basal' in walls:
                walls = dict(walls, m=walls['m'] | walls['basal'].outlet_j)
            carried = {key: value/HEAT_CAPACITY for key, value in walls.get('m', {}).items()}
            moved.update(carried)
            booked[name] = set(carried)
        contacts += found.faces
        where[name] = found, turns
        flows.update((face, sign*cross[face]) for face, sign in found.faces)
        del cross
        layers[name] = dict(row, layer=layer, axis=[_enc(v) for v in axis], turned=_enc(turned))
        for key in contact_background.KEPT:                     # it was for an earlier interval
            layers[name].pop(key, None)
        travel = _enc(top)
        # What `contact_score.reference` has still to solve. A save from before this list can't start one.
        tops = layers[name].pop('top_history', None if old['age'] else ())
        if tops is not None and ('score_ref' in row or len(tops) < 2):      # without a state, `contact_shares` covers no more
            layers[name]['top_history'] = [*tops, travel]
        charged[name] = {key: _enc(value) for key, value in heat.items()
                         if key in ('transfer_j', 'sink_j') or key.endswith(('_error_j', '_estimate_j'))}
        charged[name]['top_m'] = travel
        if explicit:
            charged[name]['collar_y_half'] = collar_y_half
        if old['kind'] == 'ridge':
            charged[name]['supply_j'] = [_enc(v) for v in heat['supply_j']]
        if old['opening'] and 'stream_gap_j' in walls:
            charged[name]['stream_gap_j'] = _enc(walls['stream_gap_j'])
        starts = []
        for right, plate_id in enumerate(row['plates']):
            start = {cell: held/HEAT_CAPACITY for cell, held in renamed(row['shares'][right]).items()}
            starts.append(start)
            for cell in start:
                home.setdefault(cell, plate_id)                 # a cell that keeps no rock isn't in the end mesh
            if old['kind'] == 'trench' and not right:
                for stock, item in sink_rows:
                    donors = [key[1] for key in beside.get(stock, ())
                              if key[2] == stock and rocks.get(key) and key[1] not in home and volume.get(key[1]) == 0]
                    if donors:
                        line = item['stock_lineage']
                        if line['kind'] == 'declared-finite-trench-export' and line['source_context']['plate_id'] == plate_id:
                            for cell in donors:
                                home[cell] = plate_id
        step_results[name] = heat, starts

    group_plates = {p for row in layers.values() for p in row['plates']}
    # Only the scored plate lists already have a retained booking in produce.
    index_bytes = ((32 if collect_shares else 512)*len(faces) + 128*(len(rounds)+len(rocks))
                   + 512*len(group['layers']))
    shell_unit = 512*(len(contact_cells._DEPTHS)+1)
    shell_bound = shell_unit*contact_cells._BATCH if rounds else 0
    faces_by_plate, rounds_by_plate, sources, retired_supply = {}, {}, {}, {}
    phase2 = ExitStack()
    indexed = False

    def release_index():
        nonlocal indexed
        faces_by_plate.clear()
        rounds_by_plate.clear()
        sources.clear()
        retired_supply.clear()
        phase2.close()
        indexed = False

    try:
        if ledger.available_bytes >= index_bytes + shell_bound:
            indexed = phase2.enter_context(ledger.try_reserve(index_bytes, category='s8-contact-index'))
        if indexed:
            for corners, cells in faces.values():
                owners = {}
                for item in cells:
                    plate_id = home.get(item[0])
                    if plate_id in group_plates:
                        owners.setdefault(plate_id, []).append(item)
                for plate_id, members in owners.items():
                    faces_by_plate.setdefault(plate_id, []).append((corners, members))
            owners = members = None
            for cell, (part, *_) in rounds.items():
                rounds_by_plate.setdefault(home[cell], []).append((cell, part))
            for key, m3 in rocks.items():
                bid = source_boundary.get(key[1])
                if bid is not None:
                    plate_id = home.get(key[2])
                    if m3 > 0 and bid in retired_ridges:
                        retired_supply[plate_id] = bid
                    sources.setdefault((bid, plate_id), []).append((key, m3))
        for name, row in layers.items():
            _cancel(cancel)
            heat, starts = step_results.pop(name)
            old, layer = group['layers'][name]['layer'], row['layer']
            found = where[name][0]
            gap, oriented = Q(0), []
            for right, plate_id in enumerate(row['plates']):
                birth = _q(old['T_R' if right else 'T_L'])
                start = starts[right]
                if indexed:
                    own = faces_by_plate.get(plate_id, [])
                else:
                    own = [(corners, mine) for corners, cells in faces.values()
                           if (mine := [(cell, sign) for cell, sign in cells if home.get(cell) == plate_id])]
                if collect_shares:
                    oriented.append(own)
                if rounds:
                    own = [(corners, flat) for corners, cells in own if (flat := [row_ for row_ in cells if row_[0] not in rounds])]
                    parts = (rounds_by_plate.get(plate_id, ()) if indexed else
                             ((cell, part) for cell, (part, *_) in rounds.items() if home[cell] == plate_id))
                    own.extend((corners, [(cell, sign)]) for cell, part in parts for corners, sign in part.faces)
                    del parts
                with ExitStack() as scratch:
                    if rounds:
                        batch = min(contact_cells._BATCH, sum(len(ring)-2 for ring, _ in own))
                        size = shell_unit*batch
                        if indexed and not scratch.enter_context(ledger.try_reserve(size, category='s8-shell-scratch')):
                            release_index()
                        if not indexed:
                            scratch.enter_context(ledger.reserve(size, category='s8-shell-scratch'))
                    wish, end = ({cell: Q(h) for cell, h in held.items() if h} for held in contact_cells.heat(
                        (old, layer), bool(right), found.away, found.across*(1 if right else -1), own))
                own = None
                supplied, sink = {}, Q(0)
                if old['kind'] == 'ridge':
                    contrast = _contrast(old, right)
                    if indexed:
                        if plate_id in retired_supply:
                            raise Refused(f'retired ridge {retired_supply[plate_id]} supplies rock to active ridge plate {plate_id}')
                        supply = sources.get((name, plate_id), ())
                    else:
                        supply = rocks.items()
                    for key, m3 in supply:
                        if not indexed:
                            bid = source_boundary.get(key[1])
                            if bid is None or home.get(key[2]) != plate_id:
                                continue
                            if m3 > 0 and bid in retired_ridges:
                                raise Refused(f'retired ridge {bid} supplies rock to active ridge plate {plate_id}')
                            if bid != name:
                                continue
                        moved[key] = m3*contrast
                        booked[None].add(key)
                        supplied[key[2]] = supplied.get(key[2], Q(0))+moved[key]
                    supply = None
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
                    {face: (next(c for c, _ in faces[face][1] if home[c] == plate_id),
                            flows[face] if (sign == 1) == bool(right) else -flows[face])
                     for face, sign in found.faces}, (_q(old['T_low'])-birth, _q(old['T_high'])-birth))
            charged[name]['supply_gap_j'] = _enc(gap*HEAT_CAPACITY)
            if collect_shares:
                share_inputs[name] = found.away, found.across, oriented
                share_inputs[None] = rounds
    finally:
        own = owners = members = parts = supply = None
        release_index()

    after, changed, past, covered, final, shares = {}, {}, Q(0), [], [], {name: [None, None] for name in layers}
    size = 128*(len(home)+len(rocks)+len(faces))
    with ledger.try_reserve(size, category='s8-contact-index') as indexed:
        buckets = {}
        try:
            if indexed:
                buckets = {p: ({}, [], [], {}) for p in sides}
                for cell, p in home.items():
                    if p in buckets:
                        buckets[p][0][cell] = volume[cell]
                for key, m3 in rocks.items():
                    p = home.get(key[1])
                    if m3 and p in buckets:
                        if home.get(key[2]) == p:
                            buckets[p][1].append((*key, m3))
                        elif p in trenches and kind(key[2]) == 'sink':
                            buckets[p][2].append(key)
                for face, (_, cells) in faces.items():
                    if len(cells) == 2:
                        a, b = cells[0][0], cells[1][0]
                        p = home.get(a)
                        if p in buckets and home.get(b) == p:
                            buckets[p][3][face] = a, b
            for plate_id, own in sorted(sides.items()):
                _cancel(cancel)
                if indexed:
                    mine, arcs, outlets, inner = buckets[plate_id]
                else:
                    mine = {cell: volume[cell] for cell, where in home.items() if where == plate_id}
                    arcs = [(*key, m3) for key, m3 in rocks.items() if m3 and key[1] in mine and key[2] in mine]
                    outlets = [key for key, m3 in rocks.items() if m3 and key[1] in mine and kind(key[2]) == 'sink'
                               ] if plate_id in trenches else []
                    inner = {face: tuple(cell for cell, _ in cells) for face, (_, cells) in faces.items()
                             if len(cells) == 2 and all(home.get(cell) == plate_id for cell, _ in cells)}
                covered += outlets
                if plate_id in trenches:
                    name, swallowed = trenches[plate_id]
                    sent = sum(rocks[key] for key in outlets)
                    charged[name]['sink_gap_j'] = _enc(max(abs(sent-m3) for m3 in swallowed)*HEAT_CAPACITY
                                                       * max(abs(limit) for limit in own[name].limits))
                plan = plate(own, mine, arcs, [(*key[:2], rocks[key]) for key in outlets], inner)
                moved.update(zip((arc[:3] for arc in arcs), plan.moves, strict=True))
                moved.update(zip(outlets, plan.out, strict=True))
                booked[None].update((arc[:3] for arc in arcs), outlets)
                if indexed:
                    del buckets[plate_id]
                mine = arcs = outlets = inner = None
                after.update(plan.after)
                flows.update(plan.flows)
                changed.update(plan.changed)
                past += plan.past
                for name, ends in plan.ends.items():
                    shares[name][group['layers'][name]['plates'].index(plate_id)] = _joules(ends)
                    final.append(ends)
        finally:
            mine = arcs = outlets = inner = None
            buckets.clear()
    if collect_shares:
        profiling.checkpoint('s8-build-plates')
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
    start_wall = renamed(group.get('Rwall', {}))
    outlet_mixing = {}
    cell_wall_eps = None
    if explicit:
        kept, brought, short, rounding, cell_wall_eps, eps_f = contact_walls.mix(
            start_wall, rocks, volume | stocks, explicit=True, donor_partition=donor_partition,
            max_bg_j=max_bg_j, start_mass_kg=start_mass_kg, rho_sup=rho_sup, lease=lease, cancel=cancel)
        for key in covered:
            cell = key[1]
            if volume[cell] and eps_f.get(key):
                outlet_mixing[key] = eps_f[key]
                cell_wall_eps[cell] = cell_wall_eps.get(cell, 0)+eps_f[key]
    else:
        kept, brought, short, rounding = contact_walls.mix(start_wall, rocks, volume | stocks)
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
                if cell in before or cell in out or cell in final_j or (explicit and cell in cell_wall_eps)}
    headroom = contact_walls.check_ordinary(coldest, capacity, before, paid, out, final_j, cell_wall_eps=cell_wall_eps)
    reached = {key[2] for key, heat in moved.items() if heat and key[2] in volume}
    reached |= {cell for own in sides.values() for side in own.values() for cell in side.start} | paid.keys()
    reached.update(inside)
    for cell in reached:
        for key in beside.get(cell, ()):
            transfers.setdefault(key, Q(0))
    # Wall recipients and sink payers need scores even without an end share.
    scored = {cell: size for cell, size in capacity.items() if cell in final_j or cell in out or cell in paid}
    lost, feels = _left_out(layers, where, faces, home, booked, rocks, cuts or {}, strayed, stretch, opening)
    left_out = {} if lost is None else dict(left_out_cells_j=_joules({
        cell: Q(feels(cell, float(size/HEAT_CAPACITY))) for cell, size in scored.items()}))
    for name, (heat, crossed) in (lost or {}).items():
        charged[name].update(left_out_j=_enc(Q(heat)*HEAT_CAPACITY),
                             crossing_left_out_j=[_enc(Q(v)*HEAT_CAPACITY) for v in crossed] if isinstance(crossed, tuple)
                             else None if crossed is None else _enc(Q(crossed)*HEAT_CAPACITY))
    coded = _coded(middle)
    held = _coded(final_j)
    births = births or {}
    limits = walls.get('share_bounds_k', {})
    post = dict(group, age=group['age']+1, h_by_cell=_coded(before) if owed else coded,
                contacts=contacts, layers=layers)
    post.pop('shares_certified', None)                          # it was for an earlier interval
    if 'basal' in walls:
        basal = walls['basal']
        post.update(h_by_cell=post['h_by_cell'] | _coded(basal.retained_j),
                    carved_reservoirs=list(basal.retained_j), basal_by_lineage=basal.basal_by_lineage)
    if outlet_mixing:
        left_out['outlet_mixing_j'] = _coded(outlet_mixing)
    if cell_wall_eps is not None:
        left_out['cell_mixing_j'] = _coded({cell: eps for cell, eps in cell_wall_eps.items() if cell in scored})
    return dict({'share_inputs': share_inputs} if collect_shares else {},
                transfer_anomaly_j=transfers, headroom=headroom, post_record=post,
                group_fields=dict(left_out, Hmid=coded, Hfinal=held, DP=_coded(out),
                                  capacity_j_k={cell: _enc(size) for cell, size in scored.items()},
                                  # Zero collar anomaly still leaves the mixed birth temperature to score.
                                  birth_temperature_k={c: _enc(births[c]) for c, heat in final_j.items()
                                                       if (heat or c in inside) and c in births},
                                  share_bounds_k={c: [_enc(lo), _enc(hi)] for c, (lo, hi) in limits.items()
                                                  if c in inside and c in held},
                                  k=_coded(paid), K=_coded(extra), unpaid=_coded(unpaid),
                                  A=_coded({key: heat for key, heat in brought.items() if kind(key[2]) == 'sink'}),
                                  Rpre=_coded(_joint((kept, owed))),
                                  closed_faces=sorted(walls.get('W', {}).keys() | walls.get('I', {}).keys()), P=_coded(ordinary),
                                  flows=layer_moves, changed=_joules(changed), past_j=_enc(past*HEAT_CAPACITY),
                                  short_j=_enc(short), rounding_j=_enc(rounding), contacts=charged))


def shares_certification(layers, group, contacts, rates):
    """Whether `contact_shares.shares` can say something about a group, and whether that is a bound.

    ``group`` is the group's record before the interval and ``contacts`` its layers after it. ``rates`` are the plates'.

    The bound needs every place round the axis where the motion or the temperature changes, and no more than 270 degrees
    from one to the next. `contact_history` puts every boundary of the start world into a group, or into ``retired`` or
    ``equal_joins``. So with one group, nothing retired and plates that move alike at every equal join, the group's
    contacts are all there are. With two of them, both angles between them are within 270 degrees if the dot product of
    their directions across the axis isn't positive.

    All plates turn about one axis, and both contacts bound one plate, which sinks at the trench of the start world. The
    plates on their other sides move alike. Seen from those, the trench stands still and the ridge turns half as far as
    the plates part: half of ``fastest_m`` an interval at the outer shell. All of it is allowed for, which also holds its
    rounding. What all plates turn together changes no angle, and isn't in ``fastest_m``. The directions are the start
    world's own corners. 1e-12 holds the rounding by which the corners of one boundary may be off its meridian.
    """
    rows = list(contacts.values())
    age, axes = rows[0]['layer']['age'], [row['axis'] and list(map(_q, row['axis'])) for row in rows]
    if (age not in (1, 2) or not all(axes)
            or any('top_history' not in row or tuple(map(_q, row['layer']['ring'])) != (5711000, 6371000) for row in rows)
            or any(a*d != b*c for other in axes[1:] for (a, b), (c, d) in combinations(zip(axes[0], other, strict=True), 2))):
        return False, False
    if (len(rows) != 2 or layers['retired'] or len(layers['active']) != 1 or 'equal_joins' not in group
            or any('birth_ray' not in row for row in rows)
            or any(rates[left] != rates[right] for left, right in group['equal_joins'])
            or (age == 2 and not group.get('shares_certified'))):
        return True, False
    axis, boxes = axes[0], []
    square = sum(v*v for v in axis)
    for row in rows:
        ray = list(map(_q, row['birth_ray']))
        along = sum(a*b for a, b in zip(ray, axis, strict=True))
        across = [square*a-along*b for a, b in zip(ray, axis, strict=True)]
        if not any(across):
            return True, False
        turn = _q(row['layer']['fastest_m'])*age/_q(row['layer']['ring'][1])
        spare = 4*square*Q(1, 10**12)+sum(map(abs, across))*turn
        boxes.append([(v-spare, v+spare) for v in across])
    return True, _cone_dot_bounds(*boxes)[1] <= 0


def background_gate(layers, triggers, graph, index, home, faces, trial, opened):
    """The logarithm of the most K that the rest of the world changes the rock within `contact_background.MARGIN_M` of
    the collar since birth, and the opening's fields for the next interval. (None, {}) where this argument says nothing.

    ``opened`` is the opening's row before the interval, ``trial`` its solved field. Rock there feels only what conducts
    to it: another contact's contrast, or rock that came out of a reservoir below the blocks. Heat has to get there from
    outside a box ``clear`` larger, or for such rock from below the blocks to the collar's base. The chance of a random
    path with the rock's motion bounds how much does. Everything moves by ``speed`` an interval at most.
    - No path meets either shell before it leaves the larger box, by one of six faces, twice for each coordinate.
    - Another contact is a half plane through the axis. Even moved, and with a metre for the rounding of its direction,
      it stays outside the larger box.
    - A stock's rock comes in below its cell's highest corner. Its temperature and what it replaces are both within
      the range of all rock and outlets. The rock that a ridge or the collar's base takes in is booked elsewhere.
    """
    layer = opened['layer']
    n = layer['age']+1
    if n > 2 or n == 2 and 'collar_bg_certified' not in opened or triggers or layers['retired']:
        return None, {}
    rates = [list(map(_q, rate)) for rate in graph['trajectory']['segments'][-1]['plate_angular_velocity_rad_s'].values()]
    if any(x or y for x, y, _ in rates):
        return None, {}
    up = lambda v: math.nextafter(math.nextafter(v, math.inf), math.inf)
    (inner, outer), (under, far, _) = map(_q, layer['ring']), map(_q, layer['opening'])
    base, (_, dy, dz) = Q(trial.interior.middle[0])-Q(trial.interior.step[0]), map(Q, trial.interior.step)
    speed = max(max(abs(z) for _, _, z in rates)*DURATION*outer,
                Q(up(math.hypot(*contact_background.collar_speed(trial.interior)[1]))))
    warm, top, returned = Q(0), Q(0), contact_background.KEPT[4]
    total = _q(opened[returned]) if n == 2 and returned in opened else Q(0)
    if n == 2:
        speed, warm, top = max(speed, _q(opened['collar_bg_speed_m'])), *(_q(opened[key]) for key in contact_background.KEPT[2:4])

    clear, near = Q(100000), Q(contact_background.MARGIN_M)
    grown, jumps = clear+speed*n+1, []
    for group in layers['active'].values():
        if not group.get('layers'):
            return None, {}
        for name, row in group['layers'].items():
            jump = _q(row['layer']['T_high'])-_q(row['layer']['T_low'])
            if name == trial.opening or not jump:
                continue
            if 'birth_ray' not in row:
                return None, {}
            x, y, _ = map(_q, row['birth_ray'])
            if x > 0 and abs(y)*(under-grown) <= x*(dy+grown):
                return None, {}
            jumps.append(jump)

    takers, (rock, outlets) = {}, (trial.limits.rock, trial.limits.outlets)
    for row in graph['selected_face_representatives']:
        giver, taker = row['donor'], row['receiver']
        if (row.get('partition_total') or taker in trial.collar or index[1].get(giver.removeprefix(_STOCK_PREFIX)) != 'reservoir'
                or not _q(row['volume_bounds_m3'][1])):
            continue
        low, high = outlets.get(giver, rock)
        contrast = max(high, rock[1])-min(low, rock[0])
        takers[taker] = max(takers.get(taker, Q(0)), contrast)
        total += _q(row['volume_bounds_m3'][1])*contrast
    # Union in the common frame. Apply the worst motion across both intervals at consumption.
    prior_box = opened.get('collar_bg_taker_box') if n == 2 else None
    complete = prior_box is not None or not warm
    points = list(prior_box or ())
    heights = {}
    for corners, owners in faces.values() if takers else ():
        for cell, _ in owners:
            if cell in takers:
                if takers[cell]:
                    points.extend(corners)
                heights[cell] = max(heights.get(cell, 0.), *(up(math.hypot(*point)) for point in corners))
    for taker, contrast in takers.items():
        if taker not in home or taker not in heights:
            return None, {}
        if contrast:
            warm, top = max(warm, contrast), max(top, Q(heights[taker]))

    kept = dict(zip(contact_background.KEPT[:5], (True, _enc(speed), _enc(warm), _enc(top), _enc(total)), strict=True))
    if complete and points:
        kept['collar_bg_taker_box'] = [[math.floor(x)-1 for x in np.min(points, 0)],
                                       [math.ceil(x)+1 for x in np.max(points, 0)]]
    if n == 2 and returned not in opened:                       # only the plates' cells need the whole sum
        del kept[returned]
    if not jumps and not warm:
        return -math.inf, kept
    room = clear-near-2*speed*n
    if room <= 0 or under-clear <= inner or (far+clear)**2+(dy+clear)**2+(dz+clear)**2 >= outer**2:
        return None, {}
    past = room**2/(16*DIFFUSED*n)
    ln_k = [Q(contact_background._log(12*jump))-past for jump in jumps]
    if warm:
        room = base-max(top+speed*n, under)-near-2*speed*n
        if room <= 0:
            return None, {}
        ln_k += Q(contact_background._log(warm))-room**2/(4*DIFFUSED*n), Q(contact_background._log(12*warm))-past
    return up(float(Q(contact_background._log(len(ln_k)))+max(ln_k))), kept


def _open_jump_cache(trial_budget, trial, stack):
    """Optionally fund and attach the far-wall jump cache, revocable on any mandatory shortfall, and the walls with it."""
    if trial_budget is None:
        cache = {}
        trial.jump_cache = cache

        def _detach():
            cache.clear()
            trial.jump_cache = None
            outside = getattr(trial, 'outside', None)
            if outside is not None:
                outside._jump_cache = None

        stack.callback(_detach)
        return
    from atlas_shared.execution.budgets import WorkBudget
    from atlas_shared.execution.owner import RevocableOwner
    from .contact_later_far_walls import JUMP_CACHE_BYTES
    if not isinstance(trial_budget, WorkBudget):
        trial.jump_cache = None
        return
    cache, ctx = None, None

    def _release():
        nonlocal cache, ctx
        if cache is not None:
            cache.clear()
            cache = None
        trial.jump_cache = None
        outside = getattr(trial, 'outside', None)
        if outside is not None:
            outside._jump_cache = None
        if ctx is not None:
            held_ctx, ctx = ctx, None
            held_ctx.__exit__(None, None, None)
        if getattr(trial, 'wall_session', None) is not None:
            trial.wall_session.drop()

    owner = RevocableOwner((trial_budget,), _release)
    try:
        owner.__enter__()
    except RuntimeError:
        trial.jump_cache = None
        return
    try:
        ctx = trial_budget.try_reserve(JUMP_CACHE_BYTES, category='s8-far-wall-jump-cache')
        admitted = ctx.__enter__()
    except BaseException:
        ctx = None
        owner.__exit__(None, None, None)
        raise
    if not admitted:
        held_ctx, ctx = ctx, None
        held_ctx.__exit__(None, None, None)
        owner.__exit__(None, None, None)
        trial.jump_cache = None
        return
    cache = {}
    trial.jump_cache = cache
    stack.push(owner)


def produce(layers, graph, *, mesh, cell_map, transfer_index, triggers_by_pair, lease,
            source_flow_stage, material, cancel, state, walls=None, partition=None, exchanges=(),
            method=None, runtime_out=None):
    """`build` for every group of moving contacts that nothing has folded back yet.

    ``walls`` maps groups to what `build` takes. The caller holds the lease through disposition.
    Return proofs, refusals and one candidate origin history. It survives only with a moving group.
    """
    from atlas_tectonics.integration.coupling.spatial_transport import GL3_METHODS
    explicit = method in GL3_METHODS
    triggered = set(triggers_by_pair or ())
    active = {key: row for key, row in sorted(layers['active'].items())
              if not {key, *(row.get('members') or ())} & triggered}
    groups = {key: row for key, row in active.items() if row.get('layers')}
    if not groups:
        return {}, {}, None
    view, proved, refused = mesh._compact, {}, {}
    if lease is not None:
        # GL3 collects its per-node start fields during the floor calculation.
        start_bytes = 4096*len(transfer_index[0]) if explicit else 0
        lease.resize(CELL_BYTES*view.cell_count+FACE_BYTES*view.face_count+start_bytes)
    rock = dict(duration_s=source_flow_stage.duration_s, conductivity=material.conductivity_w_m_k,
                heat_capacity=material.density_kg_m3 * material.heat_capacity_j_kg_k)
    plates, openings = set(), 0
    for row in groups.values():
        for one in row['layers'].values():
            plates.update(one['plates'])
            openings += bool(one['layer']['opening'])
    home, faces, basal = read(view, plates, include_collar=bool(openings))
    at_birth = not any(row['age'] for row in groups.values())
    seeds = {} if at_birth else None
    source_boundary = _source_boundaries(graph)
    coldest = _coldest(active, state, graph, cell_map, home, transfer_index, source_flow_stage,
                       seeds=seeds, explicit=explicit, source_boundary=source_boundary)
    if explicit:
        coldest, max_bg_j, start_mass_kg, rho_sup = coldest
    if coldest <= 0:
        return {}, {key: ["non-positive ordinary heat at start"] for key in groups}, None
    for key, row in list(groups.items()):
        if key not in (walls or {}) and any(one['layer']['opening'] for one in row['layers'].values()):
            refused[key] = ['missing collar solution']
            del groups[key]
    if not groups:
        return {}, refused, None
    if lease is not None and not explicit:
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        lease.resize(lease.count + 4096*len(transfer_index[0]) + 4*_width(transfer_index[4]))
    try:
        if not at_birth and ('retained_origins' not in layers or 'next_origin_rounding_k' not in layers):
            raise Refused('missing committed origins after birth')
        inherited = Q(0) if at_birth else _q(layers['next_origin_rounding_k'])
        # Match home and the seed exclusions even for a plate whose collar is missing.
        plate_births = contact_origins.plate_birth_map(active)
        transport, errors = {}, {}
        if explicit:
            donors = contact_origins._explicit_donor_transit(graph, transfer_index, cancel=cancel, lease=lease)
            donors = donors._replace(peak=contact_origins._peaks(donors, max_bg_j, start_mass_kg, cancel))
            transport = dict(explicit=True, donor_partition=donors, max_bg_j=max_bg_j,
                             start_mass_kg=start_mass_kg, rho_sup=rho_sup)
            prior = None if at_birth else layers.get('retained_origin_error_k')
            errors = dict(prior_origin_errors=None if prior is None else contact_origins._rename(prior, cell_map),
                          inherited_error_k=inherited, cp=Q(material.heat_capacity_j_kg_k))
        origins = contact_origins.step_origins(
            graph, transfer_index, home, cell_map, plate_births=plate_births,
            prior_origins=None if at_birth else layers['retained_origins'], initial_births=seeds,
            cancel=cancel, lease=lease, **transport, **errors)
        if explicit:
            transport['origin_err'] = origins
    except Refused as error:
        refused.update({key: [str(error)] for key in groups})
        return {}, refused, None
    finite = state.get('finite_stock_state')
    nodes, sides = {}, {}
    moving_birth = at_birth and any(w and ('field' in w or 'donor_contrast_k' in w) for w in (walls or {}).values())
    if basal or moving_birth:
        for s in (finite or {}).get('stocks', ()):
            if s['kind'] == 'reservoir' and s['lineage'].get('kind') == 'finite-basal-reservoir':
                node = _STOCK_PREFIX + s['stock_id'].removeprefix(_STOCK_PREFIX)
                nodes[s['lineage']['physical_cell_id']] = node
                if moving_birth:
                    # Native z0 face indices are (Y,Z), even for cut-only or idle stocks.
                    sides[node] = s['lineage']['reservoir']['face_index'][0]
    cuts = {(owner, nodes[cell]): face for (owner, cell), face in basal.items() if cell in nodes}
    if lease is not None and (cuts or any(len(row['layers']) > 1 for row in groups.values())):
        lease.resize(lease.count + contact_cells.exit_scratch(len(view._arrays['f.vertex'])))
    lease_budgets = getattr(lease, 'budgets', ()) if lease is not None else ()
    trial_budget = lease_budgets[0] if lease_budgets else None
    fresh = None
    for key, row in groups.items():
        _cancel(cancel)
        held, share_inputs, wall_session = None if lease is None else lease.count, None, None
        jump_cache_stack = ExitStack()
        try:
            wall = (walls or {}).get(key)
            scored = bool(wall and 'donor_contrast_k' in wall)
            if scored:
                from .contact_tiles import from_stage
                profiling.checkpoint('s8-contact-setup-start')
                opened = [one for one in row['layers'].values() if one['layer']['opening']]
                if len(opened) != 1:
                    raise Refused('the collar field needs exactly one opening in its group')
                profiling.checkpoint('s8-from-stage-start')
                wall['field'] = from_stage(opened[0], source_flow_stage, wall['donor_contrast_k'],
                                           trial_budget, cancel, graph=graph, exchanges=exchanges or (),
                                           supports=partition.supports)
                if trial_budget is not None:
                    from .contact_wall_bound import _WallSession
                    wall_session = _WallSession(trial_budget, cancel)
                    wall['field'].wall_session = wall_session
                if opened[0]['layer']['age']:
                    _open_jump_cache(trial_budget, wall['field'], jump_cache_stack)
                profiling.checkpoint('s8-from-stage')
            if wall and 'field' in wall:
                wall['field'].single_opening = openings == 1
            if at_birth and wall and 'field' in wall:
                if fresh is None:
                    values = list(plate_births.values())
                    plate_range = min(values), max(values)
                    values.extend(seeds.values())
                    values.extend(_q(one['layer']['T_new']) for group in active.values()
                                  for one in group.get('layers', {}).values() if one['layer']['kind'] == 'ridge')
                    fresh = seeds, plate_range, (min(values), max(values)), sides
                wall['field'].fresh = fresh
            if scored and lease is not None:
                lease.resize(lease.count + 256*2*len(row['layers'])*len(faces))    # each plate's list of faces and owners
            if scored:
                profiling.checkpoint('s8-build-start')
            proof = build(row, graph, transfer_index, home, faces, cell_map, coldest, wall,
                          cuts=cuts, births=origins.birth_temperature_k, stock_outlet_k=origins.stock_outlet_k,
                          budget=trial_budget, collect_shares=scored, lease=lease, cancel=cancel,
                          source_boundary=source_boundary, retired_contacts=layers.get('retired'),
                          supports=None if partition is None else partition.supports, **transport, **rock)
            if scored:
                profiling.checkpoint('s8-build')
            previous = proof['post_record'].pop('score_prefix', ())
            prior_mesh = proof['post_record'].pop('unscored_mesh_k', None)
            if scored:
                from . import contact_prefix
                share_inputs = proof.pop('share_inputs')
                trial = wall['field']
                if not trial.single_opening or trial.limits is None:
                    raise Refused('the moving prefix needs one opening and its physical inlet limits')
                post = proof['post_record']
                certification = shares_certification(layers, row, post['layers'],
                                                     graph['trajectory']['segments'][-1]['plate_angular_velocity_rad_s'])
                if certification[1]:
                    post['shares_certified'] = True
                background_ln_k, kept = background_gate(layers, triggers_by_pair, graph, transfer_index, home, faces, trial, opened[0])
                post['layers'][trial.opening].update(kept)
                births = {cell: plate_births[home[cell]] for cell in proof['group_fields']['capacity_j_k']
                          if home.get(cell) in plate_births}
                profiling.checkpoint('s8-contact-setup')
                scored_at = None if lease is None else lease.count
                proof['pending_score'] = contact_prefix.prepare(
                    proof, trial, transfer_index[4], cell_map, terms={}, previous=previous,
                    cell_contrast_k=wall['cell_contrast_k'],
                    origin_rounding_k=origins.cell_err_k if explicit else inherited,
                    share_inputs=share_inputs, certification=certification, plate_births=births,
                    budget=trial_budget, graph=graph, background_ln_k=background_ln_k, lease=lease)
                profiling.checkpoint('s8-contact-prepare-rest')
                for name, state in proof['pending_score'].pop('score_refs').items():
                    post['layers'][name].update(score_ref=state, top_history=[])
                # One opening owns the score. Keep exact inputs only through the heat step.
                proof['pending_score'].update(
                    prior_unscored_mesh_k=None if prior_mesh is None else _q(prior_mesh),
                    donor_births=origins.birth_temperature_k, end_volume_m3=origins.end_volume_m3,
                    reservoirs=tuple(c for c in origins.retained_origins if c not in origins.birth_temperature_k))
                if lease is not None:
                    held += lease.count-scored_at       # the states stay in the proof. The workflow prices that next
            proved[key] = proof
        except Refused as error:
            refused[key] = [str(error)]
        finally:
            share_inputs = None
            jump_cache_stack.close()
            if wall_session is not None:
                wall_session.close()
            if lease is not None:
                lease.resize(held)
    # Separate groups can cool one another through the open mesh.
    limits = {key: proof.pop('headroom') for key, proof in proved.items()}
    if len(limits) > 1:
        lowest = min(low for low, _ in limits.values())
        for key, (_, need) in limits.items():
            if lowest <= need:
                del proved[key]
                refused[key] = ['ordinary heat could run out after a neighbouring payment']
    if explicit and proved and runtime_out is not None:
        runtime_out.update(start_origins=origins.start_origins, mixed_origin_donors=origins.mixed_origin_donors)
    return proved, refused, origins.history(inherited) if proved else None


def for_disposition(layers, graph, *, walls, lease, cancel, **inputs):
    """Only the workflow hands off birth profiles and restart state. Direct produce callers own their trials."""
    attempts = {}
    if walls:
        from copy import copy

        # Each retry borrows the inputs but owns its solve outputs. Dropping
        # copies releases even refused profiles via BirthTrial's finalizer.
        attempts = {key: (dict(row) if 'donor_contrast_k' in row else dict(row, field=copy(row['field'])))
                    for key, row in walls.items() if row and ('field' in row or 'donor_contrast_k' in row)}
        if attempts:
            walls = {**walls, **attempts}
    result = produce(layers, graph, walls=walls, lease=lease, cancel=cancel, **inputs)
    proved = result[0]
    if proved:
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        from . import contact_basal_entry, contact_field, contact_history, contact_motion, contact_profile

        for key, proof in proved.items():
            rows = proof['post_record']['layers'].values()
            opening = next((r for r in rows if r['layer']['opening']), None)
            if opening is None:
                continue
            if key not in attempts:
                if opening['layer']['age'] != 1:
                    opening.pop('wall_restart', None)
                    opening.pop('birth_entry', None)
                continue
            _cancel(cancel)
            trial = attempts[key]['field']
            restart = entry = None
            if opening['layer']['age'] == 1:
                rock = trial.rock
                restart = contact_history.encode_wall_restart(
                    prior_interiors=(trial.interior,),
                    turns=(0., rock.turned(1.)),
                    prior_travel=abs(rock.top),
                    prior_limits=trial.limits,
                    prior_stock=trial.stock_history,
                    before=contact_motion.gap(trial),
                )
                entry = contact_basal_entry.encode_birth_entry(rock.sheet.incoming)
            else:
                opening.pop('wall_restart', None)
                opening.pop('birth_entry', None)
            if lease is not None:
                # One contiguous f64 copy plus Base64 bytes, ASCII text, and birth restart state.
                # The workflow reprices all surviving proofs immediately after return.
                extra = 4 * contact_field.profile_bytes(trial.solved.profile)
                if restart is not None:
                    extra += _width(restart) + (_width(entry) if entry is not None else 0)
                lease.resize(lease.count + extra)
            opening['profile'] = contact_profile.encode(trial.solved.profile)
            if restart is not None:
                opening['wall_restart'] = restart
                opening['birth_entry'] = entry
            del trial.solved
    return result
