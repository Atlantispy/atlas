"""One interval of the contact layers behind one plate, cell by cell and face by face, before transport starts (#138).

Heat is over capacity, K m3, above the plate's own birth temperature, and every amount is an exact fraction.
"""
from fractions import Fraction as Q
from typing import NamedTuple

from .contact_carry import carry, settle, share
from .contact_layer import Refused


class Side(NamedTuple):
    """One contact's layer in one plate."""
    start: dict             # cell -> share before the interval
    wish: dict              # cell of the end mesh -> share of the layer as it stood at the start
    end: dict               # the same for the solved layer, before it is brought to its total
    supplied: dict          # cell -> heat that comes with new rock
    sink: Q                 # heat that leaves with sinking rock
    cross: dict             # contact face -> its cell and the heat that comes in through it
    limits: tuple           # least and greatest temperature


class Plan(NamedTuple):
    moves: list             # heat with the rock through each inner face
    out: list               # and into the sink
    after: dict             # cell -> heat once the rock has moved
    ends: dict              # contact -> cell -> share after the interval
    flows: dict             # inner face -> heat through it in the heat step, out of its first cell
    past: Q                 # heat that rock carries past the limits, without signs
    changed: dict           # cell -> most that sharing out can have changed its heat


def _joint(rows):
    found = {}
    for row in rows:
        for cell, heat in row.items():
            found[cell] = found.get(cell, Q(0))+heat
    return found


def divide(shares, totals, limits, volume):
    """Bring each contact's shares to its total and every cell inside the limits of the contacts that reach it.

    What a cell has too much goes back to the contacts that brought it, by how much they brought. What a contact then
    lacks is spread by volume over its own cells, into the room that the others leave: a cell's average is right
    already, and this moves the hottest least. Returns the shares and the change in each cell, without signs.
    """
    for name, row in shares.items():
        if not totals[name] and any(row.values()):
            raise Refused('cells keep layer heat although their contact has none in all')
    ends, held = {name: dict(row) for name, row in shares.items()}, _joint(shares.values())
    changed, edges = dict.fromkeys(held, Q(0)), {}
    for cell, heat in held.items():
        reach = [limits[name] for name, row in ends.items() if cell in row]
        edges[cell] = low, high = [pick(v)*volume[cell] for pick, v in zip((min, max), zip(*reach, strict=True), strict=True)]
        over = heat-min(max(heat, low), high)
        if over:
            brought = {name: row[cell] for name, row in ends.items() if row.get(cell, 0)*over > 0}
            for name, part in brought.items():
                ends[name][cell] -= over*part/sum(brought.values())
            held[cell] -= over
            changed[cell] += abs(over)
    for name, row in sorted(ends.items()):
        change, cells = totals[name]-sum(row.values()), sorted(row)
        room = [edges[cell][change > 0] for cell in cells]
        for cell, new in zip(cells, share(change, [held[c] for c in cells], room, [volume[c] for c in cells], 1, 1),
                             strict=True):
            row[cell] += new-held[cell]
            changed[cell] += abs(new-held[cell])
            held[cell] = new
    return ends, changed


def plate(sides, volume, arcs, leaving, faces):
    """Everything the contacts' layers do in one plate in one interval.

    ``sides`` maps each contact to its `Side`. ``volume`` is the rock of every cell at the end. ``arcs`` lists the rock
    between cells as [face, from, to, volume] and ``leaving`` the rock into the sink as [face, cell, volume], both
    without the faces that carry exactly nothing. ``faces`` gives the two cells of each inner face of the plate that
    heat may cross.
    """
    limits = {name: side.limits for name, side in sides.items()}
    low, high = min(v for v, _ in limits.values()), max(v for _, v in limits.values())
    start, supplied, wish = (_joint(getattr(side, name) for side in sides.values())
                             for name in ('start', 'supplied', 'wish'))
    came = _joint({cell: heat} for side in sides.values() for cell, heat in side.cross.values())
    totals = {name: sum(side.start.values())+sum(side.supplied.values())-side.sink+sum(v for _, v in side.cross.values())
              for name, side in sides.items()}
    ends, changed = divide({name: side.end for name, side in sides.items()}, totals, limits, volume)
    cells = sorted(volume)
    at = {cell: i for i, cell in enumerate(cells)}
    lost = [Q(0)]*len(cells)
    for _, cell, rock in leaving:
        lost[at[cell]] += rock
    moves, out, after, past = carry(
        [start.get(c, 0) for c in cells], [supplied.get(c, 0) for c in cells],
        [min(max(wish.get(c, 0), low*volume[c]), high*volume[c]) for c in cells], [volume[c] for c in cells],
        [(at[a], at[b], rock) for _, a, b, rock in arcs], lost, sum(side.sink for side in sides.values()), (low, high))
    after, final = dict(zip(cells, after, strict=True)), _joint(ends.values())
    flows = settle({c: final.get(c, 0)-after[c]-came.get(c, 0) for c in cells}, faces)
    return Plan(moves, [out[at[c]]*rock/lost[at[c]] for _, c, rock in leaving], after, ends, flows, past, changed)
