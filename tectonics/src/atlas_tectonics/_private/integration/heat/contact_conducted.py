"""What the ordinary heat step conducts into cells of a moving group that hold no plate contact's share."""
from fractions import Fraction as Q

from . import contact_score as score


def unscored_mesh_bound(inputs, state, groups, scored, index, remaining, capacity, final, reservoir_j):
    """Worst ordinary background in K that the next interval can draw from outside the scored cells."""
    from atlas_tectonics.integration.heat.mimetic_heat import _q
    from .contact_layer import HEAT_CAPACITY

    walls, holdings = {}, {}
    for record in groups:
        for cell, heat in record['Rwall'].items():
            walls[cell] = walls.get(cell, 0) + _q(heat)
        for node in inputs['reservoirs']:
            if node in record['h_by_cell']:
                holdings[node] = holdings.get(node, 0) + _q(record['h_by_cell'][node])

    volumes = inputs['end_volume_m3']
    exact, stored = {}, {}
    hottest = worst = Q(0)
    for cell, birth in inputs['donor_births'].items():
        if cell in scored:
            continue
        i = index[cell]
        if not capacity[i]:
            continue
        wall = walls.get(cell, 0)
        exact[cell] = HEAT_CAPACITY * volumes[cell]
        stored[cell] = Q(capacity[i])
        worst = max(worst, abs((remaining[i]-wall)/stored[cell]-birth))
        hottest = max(hottest, (abs(remaining[i])+abs(wall)+abs(final.get(cell, 0)))/exact[cell])
    worst += score.capacity_gap(exact, stored, hottest) + _q(state['origin_rounding_k'])
    # Stocks skip conduction. Remove the signed holdings once and use the rounded successor origin.
    rounding = _q(state['next_origin_rounding_k'])
    for node in inputs['reservoirs']:
        heat = reservoir_j[node] - holdings.get(node, 0) - walls.get(node, 0)
        off = abs(heat/(HEAT_CAPACITY*volumes[node]) - _q(state['retained_origins'][node]))
        worst = max(worst, off + rounding)
    return worst


def conducted_terms(layers, cells, before, after, faces, moves, *, shared=None):
    """`contact_score.cells` takes this as ``terms``: heat the ordinary step conducted into each cell, J. All of it is wrong.

    Those cells are the collar's, whose own conduction is solved and booked. `heat_inputs` charges the plates' cells.
    ``d_L`` and ``d_R`` in the group's record already have this for the cells that hold a share in ``layers``, also for
    heat the walls gave. ``before`` and ``after`` are every cell's heat around the step, ``moves`` what it booked out of
    each face's first cell without conducting it (`forward_kernel.Layers`). It is exact, with the step's own rest in it.
    `native_issuer` gives that step no heating, as transport has booked it. Only cells away from the globe's surfaces.
    """
    if shared is None:
        shared = {cell for row in layers.values() for own in row['shares'] for cell in own}
    found = {cell: Q(after[cell])-Q(before[cell]) for cell in cells if cell not in shared}
    for face, heat in moves.items():
        for (cell, _), sign in zip(faces[face][1], (1, -1), strict=False):
            if cell in found:
                found[cell] += sign*heat
    return {(None, 'cell', cell): {'mesh': score.Term(abs(heat))} for cell, heat in found.items()}


def heat_inputs(record, fields, faces, moves, index, combined, enthalpy, capacity, exact_caps,
                background, loaded, remaining, rpre, plate_births):
    """Mesh terms and the uniform capacity charge for one group after the heat step.

    Count magnitudes before cancellation. Include the loaded background used by
    the solver as well as both exact backgrounds and their wall adjustments.
    Without the contacts and the collar's walls a plate keeps its birth temperature exactly. So a plate's cell without
    a share pays for all that its ordinary heat is off from it now, less what the walls gave. That has in it what the
    transport got wrong and what is left from the interval before. `contact_shares.mesh` has the cells with a share.
    """
    from atlas_tectonics.integration.heat.mimetic_heat import _q
    from . import contact_shares
    from .contact_reach import _at

    parts = {}
    for row in record['layers'].values():
        for own in row['shares']:
            for cell, heat in own.items():
                parts[cell] = parts.get(cell, 0) + abs(_q(heat))

    before, after, stored, exact = {}, {}, {}, {}
    hottest = Q(0)
    for cell in fields['capacity_j_k']:
        i = index[cell]
        before[cell], after[cell] = Q(combined[i]), Q(enthalpy[i])
        stored[cell], exact[cell] = capacity[i], exact_caps[cell]
        start = max(abs(background[i]), abs(Q(loaded[i]))) + abs(before[cell]-background[i]) + abs(rpre.get(cell, 0))
        end = abs(remaining[i]) + max(parts.get(cell, 0), abs(after[cell]-remaining[i]))
        end += abs(_at(record, 'Rwall', cell))
        hottest = max(hottest, max(start, end)/exact[cell])

    # These faces include all incidences of the group's plates and collar.
    # The heat step may also have moved heat in unrelated static pairs.
    local = {face: heat for face, heat in moves.items() if face in faces}
    terms = conducted_terms(record['layers'], exact, before, after, faces, local, shared=plate_births)
    for cell in plate_births.keys()-parts.keys():
        i = index[cell]
        off = exact[cell]*abs((remaining[i]-_at(record, 'Rwall', cell))/Q(capacity[i])-plate_births[cell])
        terms[None, 'cell', cell] = {'mesh': score.Term(off, off)}
    terms.update(contact_shares.mesh(record, exact))
    return terms, score.capacity_gap(exact, stored, hottest)
