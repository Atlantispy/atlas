"""How far a finite stock under the collar strays from its once-per-interval mix (#138).

`contact_streams.mix_basal` mixes everything that comes into a stock in an interval before anything leaves. Really it
comes and goes all the time. Here is the most that can matter, whenever in the interval the rock comes or goes.

Take the heat that a stock has above what its own first concentration would give. It grows only by what comes in above
that concentration, and shrinks as rock leaves. So it never is more than all that came in above it, and is spread over
at least the rock that stays when everything leaves first. Below it is the same.
"""
from fractions import Fraction as Q

from .contact_layer import Refused


def _rows(streams, index, node):
    incident = index[3].get(node, ())
    sizes = [(key, streams.ports[key].volume_m3) for key in incident]
    return index[2][node], [r for r in sizes if r[0][2] == node], [r for r in sizes if r[0][1] == node]


def stray(streams, index, held_j, incoming_j, limits, *, held_error_j, incoming_error_j):
    """Return mix_basal's ``mixing_error_j`` for one lineage, J, and by stock the lowest and highest it can be, J/m3.

    The arguments are as mix_basal takes them. ``held_error_j`` must include the earlier mixing errors. ``limits`` holds
    for each inlet the lowest and highest J/m3 that any of its rock can have, and they must be certain. The birth
    temperatures make a lineage of their own, times the heat capacity. What isn't known is None.
    """
    error, swing = {}, {}
    for node in streams.basal:
        start, inlets, outlets = _rows(streams, index, node)
        unsure = [held_error_j.get(node) if start else Q(0), *(incoming_error_j.get(key) for key, _ in inlets)]
        if None in unsure:
            error.update(dict.fromkeys((node, *(key for key, _ in outlets))))
            swing[node] = None
            continue
        came, gone, unsure = (sum(v, Q(0)) for v in ((s for _, s in inlets), (s for _, s in outlets), unsure))
        if not start+came:
            continue
        mean = (held_j.get(node, Q(0))+sum((incoming_j[key] for key, _ in inlets), Q(0)))/(start+came)
        ends = [limits[key] for key, _ in inlets]
        if start:
            first, off = held_j[node]/start, held_error_j[node]/start
            ends.append((first-off, first+off))
        low, high = min(v for v, _ in ends), max(v for _, v in ends)
        if start > gone:
            above = below = unsure
            for key, size in inlets:
                net, least, most = incoming_j[key]-size*first, *(size*(v-first) for v in limits[key])
                if not least <= net <= most:
                    raise Refused(f'heat outside its limits in {key}')
                more = min(max(most, 0), net+max(-least, 0))
                above, below = above+more, below+more-net
            low, high = max(low, first-below/(start-gone)), min(high, first+above/(start-gone))
        swing[node] = low, high
        spread = unsure/(start+came)                # mix_basal charges this much itself
        most = max(Q(0), high-mean-spread, mean-low-spread)
        error.update((key, size*most) for key, size in outlets)
        error[node] = min((start+came-gone)*most, gone*(most+2*spread))
    return error, swing


def echo(streams, index, swing, used):
    """The most by which rock that came out of a stock is wrong, J/m3, if the collar was solved with ``used`` by stock,
    and the most heat, J, that this can make each inlet wrong.

    Some of it goes back into a stock and makes that wrong too. Heat only spreads. So what goes back is nowhere more
    wrong than what came out, and all together no more than all that came out. ``swing`` is of the whole temperature: add
    up the lineages first. The second result belongs to ``incoming_error_j``.
    """
    rows = {node: _rows(streams, index, node) for node in swing}
    risen = sum((size for _, _, outlets in rows.values() for _, size in outlets), Q(0))
    first = again = Q(0)
    for node, (start, inlets, outlets) in rows.items():
        if not outlets:                             # nothing of it is in the collar
            continue
        if swing[node] is None:
            return None, dict.fromkeys(key for _, inlets, _ in rows.values() for key, _ in inlets)
        first = max(first, swing[node][1]-used[node], used[node]-swing[node][0])
        least, back = start-sum(size for _, size in outlets), min(risen, sum(size for _, size in inlets))
        if least <= back:
            raise Refused(f'too much rock goes through {node} in one interval')
        again = max(again, Q(back)/least)
    most = first/(1-again)
    return most, {key: min(size, risen)*most for _, inlets, _ in rows.values() for key, size in inlets}
