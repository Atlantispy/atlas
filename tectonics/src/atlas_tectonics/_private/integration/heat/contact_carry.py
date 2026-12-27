"""The layer heat that moving rock carries, so that every cell ends transport near the heat its layer gives it (#138).

Heat is over capacity, K m3, above the plate's own birth temperature. Any choice of amounts balances exactly; the rule
picks amounts that keep each cell and each piece of rock inside the birth range where it can. They say where the solved
layer puts the heat, not what physically flows through a single face.
"""
from fractions import Fraction as Q
from graphlib import CycleError, TopologicalSorter
import math

import numpy as np
from scipy.sparse import csc_matrix
from scipy.sparse.linalg import splu
from threadpoolctl import threadpool_limits

from .contact_layer import Refused


def _solve(factor, load, way):
    found = factor.solve(np.array([float(v) for v in load]), way)
    if not all(map(math.isfinite, found)):
        raise Refused('the layer heat of moving rock has no finite solution')
    return [Q(float(v)) for v in found]


def share(change, heat, volume, weight, low, high):
    """Spread a change over cells by the size of their weight. No cell passes low or high times its volume on the way:
    it stops there and the others take the rest. All weights have one sign, and all amounts must be fractions."""
    if min(weight, default=0) < 0 < max(weight, default=0):
        raise Refused('layer heat of both signs in one plate')
    heat, limit = list(heat), high if change > 0 else low
    free = {i: w for i, w in enumerate(weight) if w}
    while change:
        if not free:
            raise Refused('the cells have no room for the layer heat')
        each = change/sum(free.values())
        full = [i for i, w in free.items() if (heat[i]+each*w-limit*volume[i])*change > 0]
        for i in full or list(free):
            new = limit*volume[i] if full else heat[i]+each*free[i]
            change -= new-heat[i]
            heat[i] = new
            del free[i]
    return heat


def carry(start, supplied, wanted, volume, arcs, leaving, sink, limits):
    """The heat with each piece of moving rock, for one plate and at most one sink.

    ``start``, ``supplied`` (with new rock) and ``wanted`` are heats per cell and ``volume`` its rock at the end.
    ``arcs`` lists [from, to, volume] between cells, ``leaving`` the volume each cell sends into the sink and ``sink``
    the heat that must go there. The caller leaves out faces that carry exactly nothing.

    Returns the heat with each arc, the heat from each cell into the sink, each cell's heat after transport, and the
    heat that rock carries past the range, without signs. A cell that keeps rock can end past the range too: the heat
    step puts that right.
    """
    count, (low, high) = len(start), map(Q, limits)
    start, supplied, wanted, volume, leaving = ([Q(v) for v in row] for row in (start, supplied, wanted, volume, leaving))
    arcs = [(i, j, Q(v)) for i, j, v in arcs]
    if any(h and not v for h, v in zip(wanted, volume, strict=True)):
        raise Refused('layer heat in a cell that keeps no rock')
    passed, came = [a+b for a, b in zip(volume, leaving, strict=True)], [Q(0)]*count
    into = {i: [] for i, v in enumerate(volume) if not v}
    for i, j, v in arcs:
        passed[i] += v
        came[j] += v
        if j in into:
            into[j].append((i, v))
    try:                                            # cells that keep nothing, feeders first
        emptied = list(TopologicalSorter({i: [g for g, _ in rows if g in into] for i, rows in into.items()}).static_order())
    except CycleError as error:
        raise Refused('rock circles among cells that keep none') from error
    if any((a or b) and not v for a, b, v in zip(start, supplied, passed, strict=True)):
        raise Refused('layer heat in a cell that has no rock')
    rows = [*range(count), *(i for i, *_ in arcs)], [*range(count), *(j for _, j, _ in arcs)]
    matrix = csc_matrix(([float(v) or 1. for v in passed]+[-float(v) for *_, v in arcs], rows), (count, count))
    with threadpool_limits(1):                      # more threads change the last bits
        try:
            factor = splu(matrix)
        except RuntimeError as error:
            raise Refused('the layer heat of moving rock has no finite solution') from error
        # Rock brings what its receiver wants, worked back from the end. What a cell is then out by travels on, spread
        # over all it keeps and passes on.
        brings = _solve(factor, wanted, 'N')
        own = [a+b+c*v-o*v-w for a, b, c, v, o, w in zip(start, supplied, came, brings, leaving, wanted, strict=True)]
        for i, j, v in arcs:
            own[i] -= brings[j]*v
        extra = _solve(factor, own, 'T')
    for i in emptied:                               # these must end with exactly nothing
        if passed[i]:
            extra[i] = (own[i]+sum((v*extra[j] for j, v in into[i]), Q(0)))/passed[i]
    moved = [v*(brings[j]+extra[i]) for i, j, v in arcs]
    out = [v*(a+b) for v, a, b in zip(leaving, brings, extra, strict=True)]
    if any(leaving):
        keep = [a if b else Q(0) for a, b in zip(volume, leaving, strict=True)]
        out = [min(max(h, low*v), high*v) if k else h for h, v, k in zip(out, leaving, keep, strict=True)]
        out = share(Q(sink)-sum(out), out, leaving, keep, low, high)
    elif sink:
        raise Refused('layer heat for a sink that takes no rock')
    after = [a+b-c for a, b, c in zip(start, supplied, out, strict=True)]
    for (i, j, _), heat in zip(arcs, moved, strict=True):
        after[i] -= heat
        after[j] += heat
    if any(h and not v for h, v in zip(after, volume, strict=True)):
        raise Refused('layer heat left in a cell that keeps no rock')
    pieces = [*zip(moved, (v for *_, v in arcs), strict=True), *zip(out, leaving, strict=True)]
    return moved, out, after, sum((max(low*v-h, h-high*v, Q(0)) for h, v in pieces), Q(0))


def settle(need, faces):
    """Move heat between a plate's own cells until each has what it needs. Returns face -> heat out of its first cell.

    ``need`` lists every cell that may take part with the heat it still lacks, and ``faces`` gives each open face's two
    cells. The heat runs along one tree per connected piece, taken in the order of the names, so it can be repeated.
    """
    need, moves, beside = dict(need), {}, {cell: [] for cell in sorted(need)}
    for face, (first, second) in sorted(faces.items()):
        if first in beside and second in beside:
            beside[first].append((second, face, 1))
            beside[second].append((first, face, -1))
    seen = set()
    for root in beside:
        if root in seen:
            continue
        seen.add(root)
        tree = [(root, None, None, 0)]
        for cell, *_ in tree:
            for other, face, sign in beside[cell]:
                if other not in seen:
                    seen.add(other)
                    tree.append((other, cell, face, sign))
        for cell, giver, face, sign in reversed(tree[1:]):
            if need[cell]:
                moves[face] = sign*need[cell]
                need[giver] += need[cell]
        if need[root]:
            raise Refused('connected cells whose layer heat does not balance')
    return moves
