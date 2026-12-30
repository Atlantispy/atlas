"""Exact origin-weighted birth temperatures for moving contact groups (#138).

Propagates exact rational origin baselines across one interval's mapped directed
rock transfers and finite stocks without a
second transport solve. Reuses `spatial_ale._tarjan_scc`, `s8_layer._as_q`, and
the producer's exact GCL (`index[1]` kinds, `index[2]` stock starts, `index[4]`
rocks). Retained successor means are rounded to nearest 2^-60 K to prevent
unbounded fraction growth across intervals, returning the exact max rounding
shift in `rounding_k` (<= 2^-61 K; 0 for integer/dyadic unmixed plates).
"""
from fractions import Fraction as Q
from typing import NamedTuple

from atlas_tectonics._private.integration.coupling.s8_layer import _STOCK_PREFIX, _as_q
from atlas_tectonics.integration.coupling.spatial_ale import _tarjan_scc
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from atlas_tectonics.regional.execution3d import _cancel
from .contact_layer import Refused

_ORIGIN_SCALE = 1 << 60


class OriginStep(NamedTuple):
    birth_temperature_k: dict       # logical end cell_id (V_end > 0) -> exact Q (K)
    retained_origins: dict          # encoded 2^-60 K mean per surviving cell or finite-stock:<id> reservoir (V_end > 0)
    rounding_k: Q                   # this interval's largest retention shift, affects only later intervals
    stock_outlet_k: dict            # supplying reservoir node -> exact mixed birth baseline (K), all outlets
    end_volume_m3: dict             # exact volumes already decoded for the origin solve, transient

    def history(self, inherited):
        # Mixing is convex. Round the increment up to a half grid unit so the bound stays compact too.
        extra = Q(1, 2*_ORIGIN_SCALE) if self.rounding_k else Q(0)
        return dict(origin_rounding_k=_enc(inherited), retained_origins=self.retained_origins,
                    next_origin_rounding_k=_enc(inherited + extra))


def plate_birth_map(groups):
    """Extract consistent {plate_id: Q(T_birth_K)} from active moving groups."""
    births = {}
    for rec in groups.values():
        for crow in rec.get('layers', {}).values():
            lrec = crow['layer']
            for side_idx, side in enumerate(('L', 'R')):
                plate_id = crow['plates'][side_idx]
                temp = _q(lrec['T_' + side])
                prev = births.get(plate_id)
                if prev is not None and prev != temp:
                    raise Refused(f'conflicting birth temperature for plate {plate_id}')
                births[plate_id] = temp
    return births


def _solve_augmented(aug, cancel):
    """Exact rational Gaussian elimination on a single in-place n x (n+1) augmented matrix."""
    n = len(aug)
    for col in range(n):
        _cancel(cancel)
        pivot = next((r for r in range(col, n) if aug[r][col]), None)
        if pivot is None:
            raise Refused('singular closed non-draining origin cycle')
        if pivot != col:
            aug[col], aug[pivot] = aug[pivot], aug[col]
        diag = aug[col][col]
        piv_row = aug[col]
        for r in range(col + 1, n):
            factor = aug[r][col]
            if not factor:
                continue
            scale = factor / diag
            row = aug[r]
            row[col] = Q(0)
            for c in range(col + 1, n + 1):
                if piv_row[c]:
                    row[c] -= scale * piv_row[c]
    sol = [Q(0)] * n
    for r in range(n - 1, -1, -1):
        _cancel(cancel)
        row = aug[r]
        total = row[n]
        for c in range(r + 1, n):
            if row[c]:
                total -= row[c] * sol[c]
        sol[r] = total / row[r]
    return sol


def step_origins(graph, index, home, names, *, plate_births, prior_origins=None,
                 initial_births=None, cancel=None, lease=None):
    """Advance exact origin-weighted birth temperatures across one interval's rock transfers.

    Reuses the producer's exact GCL and `index` (`kinds = index[1]`, `stock_starts = index[2]`,
    `rocks = index[4]`). When `prior_origins` is supplied (post-birth), positive-start-volume
    nodes must be present in `prior_origins` and are never reseeded from `plate_births`.
    """
    kinds, stock_starts, rocks = index[1], index[2], index[4]
    kind_of = lambda node: kinds.get(node.removeprefix(_STOCK_PREFIX))

    v_start, v_end, cell_nodes = {}, {}, set()
    for row in graph.get('cells', ()):
        cid = row['cell_id']
        v_start[cid], v_end[cid] = _q(row['start_volume_m3']), _q(row['end_volume_m3'])
        cell_nodes.add(cid)

    for srow in graph.get('selected_finite_inventory_volumes') or ():
        if srow['stock_kind'] != 'reservoir':
            continue
        snode = _STOCK_PREFIX + srow['stock_id'].removeprefix(_STOCK_PREFIX)
        v_start[snode] = stock_starts[snode]
        v_end[snode] = _q(srow['end_volume_m3'])

    active_nodes = list(v_start)
    node_idx = {node: i for i, node in enumerate(active_nodes)}
    n_nodes = len(active_nodes)

    out_sum = [Q(0)] * n_nodes
    source_rhs = [Q(0)] * n_nodes
    source_temps = [set() for _ in range(n_nodes)]
    edge_vol = {}
    adj = [[] for _ in range(n_nodes)]
    in_edges = [[] for _ in range(n_nodes)]

    for (_, donor, receiver), vol in rocks.items():
        if not vol:
            continue
        dk, rk = kind_of(donor), kind_of(receiver)
        if rk == 'source':
            raise Refused(f'inflow into ridge source stock {receiver} is unsupported')
        if dk == 'sink':
            raise Refused(f'outflow from trench sink stock {donor} is unsupported')
        if dk == 'source':
            if receiver not in cell_nodes or receiver not in home or home[receiver] not in plate_births:
                raise Refused(f'ridge source supply to {receiver} lacks a receiving plate baseline')
            ri = node_idx[receiver]
            t_recv = plate_births[home[receiver]]
            source_rhs[ri] += vol * t_recv
            source_temps[ri].add(t_recv)
            continue
        di = node_idx[donor]
        out_sum[di] += vol
        if rk == 'sink':
            continue
        ri = node_idx[receiver]
        pair = (di, ri)
        if pair not in edge_vol:
            edge_vol[pair] = vol
            adj[di].append(ri)
            in_edges[ri].append(di)
        else:
            edge_vol[pair] += vol

    diag = [v_end[node] + out_sum[i] for i, node in enumerate(active_nodes)]

    renamed_prior = {}
    if prior_origins is not None:
        for old_id, enc in prior_origins.items():
            mapped = old_id if (names is None or old_id.startswith(_STOCK_PREFIX)) else names.get(old_id)
            if mapped is not None:
                renamed_prior[mapped] = _as_q(enc)
    init_map = initial_births or {}

    start_temp = {}
    for i, node in enumerate(active_nodes):
        if not v_start[node]:
            continue
        if prior_origins is not None:
            if node in renamed_prior:
                start_temp[i] = renamed_prior[node]
            else:
                raise Refused(f'missing prior origin baseline for positive-start-volume node {node}')
        elif node in home and home[node] in plate_births:
            start_temp[i] = plate_births[home[node]]
        elif node in init_map:
            start_temp[i] = _as_q(init_map[node])
        else:
            raise Refused(f'missing origin baseline for positive-start-volume node {node}')

    scc_ids = _tarjan_scc(n_nodes, adj)
    comps = {}
    for i, cid in enumerate(scc_ids):
        comps.setdefault(cid, []).append(i)

    conc = {}
    for cid in range(len(comps) - 1, -1, -1):
        _cancel(cancel)
        comp = comps[cid]
        if len(comp) == 1:
            u = comp[0]
            d = diag[u]
            if not d:
                continue
            eff_d = d - edge_vol.get((u, u), Q(0))
            if eff_d <= 0:
                raise Refused(f'closed non-draining self-cycle at {active_nodes[u]}')
            vs = v_start[active_nodes[u]]
            num = (vs * start_temp[u] if vs else Q(0)) + source_rhs[u]
            for prev in in_edges[u]:
                if prev != u:
                    num += edge_vol[(prev, u)] * conc[prev]
            conc[u] = num / eff_d
            continue

        comp_set = set(comp)
        has_exit = any(
            v_end[active_nodes[u]] > 0 or any(v not in comp_set for v in adj[u])
            or out_sum[u] > sum((edge_vol[(u, v)] for v in adj[u]), Q(0))
            for u in comp
        )
        if not has_exit or any(diag[u] <= 0 for u in comp):
            raise Refused('closed non-draining origin cycle')

        ext_temps = set()
        rhs_vec = []
        for u in comp:
            val = source_rhs[u]
            ext_temps.update(source_temps[u])
            vs = v_start[active_nodes[u]]
            if vs:
                val += vs * start_temp[u]
                ext_temps.add(start_temp[u])
            for prev in in_edges[u]:
                if prev not in comp_set:
                    val += edge_vol[(prev, u)] * conc[prev]
                    ext_temps.add(conc[prev])
            rhs_vec.append(val)
        if len(ext_temps) == 1:
            t0 = next(iter(ext_temps))
            for u in comp:
                conc[u] = t0
            continue

        m = len(comp)
        if lease is not None:
            from atlas_tectonics.integration.coupling.regional_inventory import _width
            before = lease.count
            # Price fill-in by the component's input widths, including the accumulated RHS.
            inputs = sum(_width(diag[u]) + _width(rhs_vec[i]) +
                         sum(_width(edge_vol[p, u]) for p in in_edges[u] if p in comp_set)
                         for i, u in enumerate(comp))
            lease.resize(before + (m*(m+1)+m+8)*(128+4*inputs))
        pos = {u: idx for idx, u in enumerate(comp)}
        aug = [[Q(0)] * (m + 1) for _ in range(m)]
        for row_i, u in enumerate(comp):
            row = aug[row_i]
            row[row_i] = diag[u]
            for prev in in_edges[u]:
                if prev in pos:
                    row[pos[prev]] -= edge_vol[(prev, u)]
            row[m] = rhs_vec[row_i]
        sol = _solve_augmented(aug, cancel)
        del row, aug
        for u, val in zip(comp, sol, strict=True):
            conc[u] = val
        if lease is not None:
            lease.resize(before + sum(map(_width, sol)))
        del sol

    birth_k, retained, max_round = {}, {}, Q(0)
    stock_outlet_k = {}
    for i, node in enumerate(active_nodes):
        # A draining reservoir still supplies the mixed value on each directed outlet.
        if node not in cell_nodes and out_sum[i] > 0:
            stock_outlet_k[node] = conc[i]
        if v_end[node] > 0:
            exact_val = conc[i]
            if node in cell_nodes:
                birth_k[node] = exact_val
            rounded = Q(round(exact_val * _ORIGIN_SCALE), _ORIGIN_SCALE)
            err = abs(rounded - exact_val)
            if err > max_round:
                max_round = err
            retained[node] = _enc(rounded)
    return OriginStep(birth_temperature_k=birth_k, retained_origins=retained, rounding_k=max_round,
                      stock_outlet_k=stock_outlet_k, end_volume_m3=v_end)
