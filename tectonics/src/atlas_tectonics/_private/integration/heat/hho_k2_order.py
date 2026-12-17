"""Private #14865 ordering. Face ordinals, never physical IDs, are returned."""
from collections import defaultdict
import numpy as np
from atlas_shared.formulas.graph_order import dissect_edge_order
from atlas_tectonics._private.integration.heat.low_geometry_kernel import _check

def region_order(a, cancel):
    pairs = defaultdict(list)
    weight = [0]*len(a.cells)
    count = 0
    for j, (i,k) in enumerate(zip(a.first,a.last,strict=True)):
        if j%1024 == 0:
            _check(cancel)
        if i == k:
            continue
        u,v = sorted((int(i),int(k)))
        pairs[u,v].append(count)
        count += 1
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
