"""The ordinary heat that a contact's shared walls have given the mesh: where rock takes it, and what the sink owes (#138)."""
from fractions import Fraction as Q

from atlas_tectonics.integration.coupling.regional_inventory import _width
from atlas_tectonics.integration.coupling.spatial_transport import _short
from atlas_tectonics.regional.execution3d import _cancel
from .contact_layer import Refused
from .contact_origins import _ZERO, _envelope, _ulp_j


def mix(held, rocks, volume, *, explicit=False, donor_partition=None, max_bg_j=None, start_mass_kg=None,
        rho_sup=None, cancel=None, lease=None):
    """Move the walls' part of each cell's ordinary heat with one interval's rock, as well mixed as transport takes it.

    ``held`` maps cells and stocks to signed heat, ``rocks`` maps (face, giver, taker) to the rock between them, over the
    whole graph, and ``volume`` gives every cell's and stock's rock at the end. Each passes on in proportion to volume
    whatever it held or was given, however often rock comes round. Every amount leaves one place and enters another, so
    the total is exact. Returns the heat kept, the heat with each piece of rock, and how far the heat kept can be from
    exact mixing, all cells' differences added up without signs: because the last rest stays where it is, and by rounding.
    What a sink is given is no further out than the two together.
    """
    if explicit:
        if not held:
            return {}, {}, _ZERO, _ZERO, {}, {}
        if lease is not None:
            before = lease.count
        result = _explicit_mix(held, donor_partition, max_bg_j, start_mass_kg, rho_sup, cancel, lease)
        if lease is not None:
            lease.resize(before + 2*_width(result))
        return result
    out, passed = {}, dict(volume)
    for key, rock in rocks.items():
        if rock:
            out.setdefault(key[1], []).append((key, rock))
            passed[key[1]] = passed.get(key[1], Q(0))+rock
    kept, moved, waiting = {}, {}, {node: heat for node, heat in held.items() if heat}
    before = rest = sum(map(abs, waiting.values()))
    enough, rounds, rounded = rest/2**60, 0, Q(0)
    while rest > enough or any(not volume.get(node) for node in waiting):
        coming = {}
        for node, heat in waiting.items():
            if not passed.get(node):
                raise Refused(f'heat of the walls in {node}, which has no rock')
            left, last = heat, None if volume.get(node) else out[node][-1][0]      # an emptied cell keeps nothing
            for key, rock in out.get(node, ()):
                part = left
                if key != last:
                    share = heat*rock/passed[node]
                    part = Q(float(share))
                    rounded += abs(part-share)
                moved[key] = moved.get(key, Q(0))+part
                coming[key[2]] = coming.get(key[2], Q(0))+part
                left -= part
            kept[node] = kept.get(node, Q(0))+left
        waiting = {node: heat for node, heat in coming.items() if heat}
        rest, rounds = sum(map(abs, waiting.values())), rounds+1
        if rounds % (len(passed)+1) == 0:           # by now all heat that can has met a place that keeps some
            if rest >= before:
                raise Refused('rock circles without leaving the heat of the walls anywhere')
            before = rest
    for node, heat in waiting.items():
        kept[node] = kept.get(node, Q(0))+heat
    return kept, moved, 2*rest, 2*rounded               # misplaced heat is missing in one place and too much in another


def _explicit_mix(held, p, energy, mass, rho_sup, cancel, lease):
    """Split signed wall heat exactly once. Bound shifts of cells and of rock leaving the graph separately, in joules.

    Error bounds round up and stay short. Heat stays exact.
    """
    if lease is not None:
        lease.resize(lease.count + 1536*len(p.end) + 1024*sum(map(len, p.out.values())) + 8*_width(held))
    face, pool, end = _envelope(p, energy, mass, rho_sup, held, cancel, lease)
    kept, moved, cell_eps, face_eps = {}, {}, {}, {}
    received, incoming_eps, retained_eps = {}, {}, {}

    def split(u, heat, size, shift):
        if not size:
            raise Refused(f'heat of the walls in {u}, which has no rock')
        left = heat
        last = None if p.end[u] else p.out[u][-1][0]
        if lease is not None:
            lease.resize(lease.count + (8+4*len(p.out[u]))*_width((heat, size, shift)))
        for key, vol in p.out[u]:
            _cancel(cancel)
            share = heat*vol/size
            part = left if key == last else Q(float(share))
            left -= part
            if part:
                moved[key] = part
            before_short = _short(vol*shift/size + abs(part-share), True)
            r = key[2]
            if r in p.end:
                received[r] = received.get(r, _ZERO) + part
                incoming_eps[r] = _short(incoming_eps.get(r, _ZERO) + before_short, True)
            else:
                face_eps[key] = _short(before_short + face[u]*vol/(1 << 127), True)
        remainder = size-p.sent[u]
        if p.end[u] and (remainder or left):
            if left:
                kept[u] = left
            retained_eps[u] = _short(shift*remainder/size + abs(left-heat*remainder/size), True)

    # Non-transit donors send from start only. A receiver's new heat cannot leave
    # again unless the receiver is transit, even if its own outflow is positive.
    for u, heat in held.items():
        _cancel(cancel)
        if not heat or u in p.available:
            continue
        if p.sent[u]:
            split(u, heat, p.start[u], 2*_ulp_j(energy[u]+abs(heat), p.start[u]))
        elif p.end[u]:
            kept[u] = heat
            retained_eps[u] = _ZERO
        else:
            raise Refused(f'heat of the walls in {u}, which has no rock')
    for u in p.topo:
        _cancel(cancel)
        if held.get(u) or u in incoming_eps:
            # Even exact cancellation can leave a nonzero discrepancy between runs.
            shift = incoming_eps.get(u, _ZERO) + 2*_ulp_j(pool[u], p.available[u])
            split(u, held.get(u, _ZERO)+received.get(u, _ZERO), p.available[u], shift)

    for key, vol in p.sinks:
        _cancel(cancel)
        if key not in face_eps:
            # Up/down choices in _short are independent even off the wall path.
            face_eps[key] = _short(face[key[1]]*vol/(1 << 127), True)
    for u in p.end:
        _cancel(cancel)
        if not p.end[u] or (u not in retained_eps and u not in incoming_eps):
            continue
        shift = retained_eps.get(u, _ZERO)
        if u not in p.available:
            total = kept.get(u, _ZERO) + received.get(u, _ZERO)
            if total:
                kept[u] = total
            else:
                kept.pop(u, None)
            shift += incoming_eps.get(u, _ZERO)
        cell_eps[u] = _short(shift + 2*_ulp_j(end[u], p.end[u]), True)
    return kept, moved, _ZERO, sum(cell_eps.values(), sum(face_eps.values(), _ZERO)), cell_eps, face_eps


def sink(owed, outlets, moved, volume):
    """What each piece of rock takes into the sink besides the solved layer heat, for the walls' effect on it.

    ``outlets`` are all (face, cell, sink) of the trench. ``owed`` maps them to how much more the sink takes there than
    without the walls, if that isn't zero. ``moved`` is from `mix` and already holds what the walls' part of the ordinary
    heat brings. A cell that keeps no rock can't pay. Returns the correction for each piece, what each cell pays in all,
    and what emptied cells leave owing.
    """
    if owed.keys()-set(outlets):
        raise Refused("the walls change what the sink takes at outlets that aren't the trench's")
    taken, paid, unpaid = {}, {}, {}
    for key in sorted(outlets):
        change = owed.get(key, Q(0))-moved.get(key, Q(0))
        if not change:
            continue
        if not volume[key[1]]:
            unpaid[key] = change
        else:
            taken[key] = change
            paid[key[1]] = paid.get(key[1], Q(0))+change
    return taken, paid, unpaid


def check_ordinary(coldest, capacity, before, paid, out, final, *, cell_wall_eps=None):
    """Refuse the interval if some cell's ordinary heat could run out, before any rock moves. All in J by cell.

    ``coldest`` is the fold-independent floor in K before transport. Numerical losses are assessed on actual stored
    values. ``capacity`` is in J/K. The rest is what will be booked, so it is exact here; how well it was
    solved is scored elsewhere. ``before`` is the layers' heat after transport, ``paid`` what the cell pays for the sink,
    ``out`` the ordinary heat that leaves through closed faces and ``final`` the layers' heat at the end.
    """
    if cell_wall_eps:
        paid = paid.copy()
        for cell, error in cell_wall_eps.items():
            if cell in capacity:
                paid[cell] = paid.get(cell, _ZERO) + error
    lowest = min([coldest, *(coldest-heat/capacity[cell] for cell, heat in paid.items() if capacity[cell])])
    need = Q(0)
    for cell, size in capacity.items():
        came, pays, leaves, end = (row.get(cell, Q(0)) for row in (before, paid, out, final))
        if not size:
            if came or pays or leaves or end:
                raise Refused(f'heat in {cell}, which has no rock')
        # Once a cell has paid, conduction can cool the others as far as that one.
        else:
            if leaves > end:
                need = max(need, (leaves-end)/size)
            if cell_wall_eps:
                came -= cell_wall_eps.get(cell, _ZERO)
            if coldest*size+came <= 0 or lowest <= need:
                raise Refused(f'the ordinary heat of {cell} could run out')
    return lowest, need
