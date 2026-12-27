"""Private #14865 ordering. Face ordinals, never physical IDs, are returned."""
from collections import defaultdict
import numpy as np
from atlas_shared.formulas.graph_order import dissect_edge_order
from atlas_tectonics._private.integration.heat.low_geometry_kernel import _check

def region_order(a, faces, cancel):
    """Order these faces, each between two cells, by their positions in ``faces``."""
    pairs = defaultdict(list)
    weight = [0]*len(a.cells)
    for j, face in enumerate(faces):
        if j%1024 == 0:
            _check(cancel)
        u,v = sorted((int(a.first[face]),int(a.last[face])))
        pairs[u,v].append(j)
        weight[u] += 6
        weight[v] += 6
    edges = {}
    for j, (pair, faces) in enumerate(pairs.items()):
        if j % 1024 == 0:
            _check(cancel)
        edges[pair] = 6 * len(faces)
    order = []
    for pair in dissect_edge_order(weight, edges, check=lambda: _check(cancel)):
        for face in pairs[pair]:
            if len(order) % 1024 == 0:
                _check(cancel)
            order.append(face)
    return np.asarray(order, dtype=np.int32)


def factor_entries(cells, left, right, widths, order, check):
    """Entries of L and U together for a matrix with one block for each pair of cells, eliminated in this order.

    Each pair joins two different cells, and the factorisation must not swap rows.

    Two pairs are coupled when they share a cell. Eliminating a pair therefore joins its two cells into one group, and
    the pair couples to every pair still touching that group. So counting needs only the groups, not the factor.
    """
    left, right, widths = left.tolist(), right.tolist(), widths.tolist()
    group, touching, load = list(range(cells)), [[] for _ in range(cells)], [0]*cells
    for j, ends in enumerate(zip(left, right, strict=True)):
        for c in ends:
            touching[c].append(j)
            load[c] += widths[j]

    def find(c):
        while group[c] != c:
            group[c] = c = group[group[c]]
        return c

    total = 0
    for step, j in enumerate(order.tolist()):
        if step % 1024 == 0:
            check()
        u, v, width = find(left[j]), find(right[j]), widths[j]
        widths[j] = 0
        load[u] -= width
        if u != v:
            load[v] -= width
            if len(touching[u]) < len(touching[v]):
                u, v = v, u
            rest = [k for k in touching[v] if widths[k]]
            # A pair that joins the two groups is in both loads.
            load[u] += load[v]-sum(widths[k] for k in rest if find(left[k]) == u or find(right[k]) == u)
            group[v] = u
            touching[u] += rest
            touching[v] = None
        total += width*(width+1+2*load[u])
    return total
