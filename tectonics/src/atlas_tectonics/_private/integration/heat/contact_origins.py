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
import math
from typing import NamedTuple

from atlas_tectonics._private.integration.coupling.s8_layer import _STOCK_PREFIX, _as_q
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.coupling.regional_inventory import _width
from atlas_tectonics.integration.coupling.spatial_ale import _tarjan_scc
from atlas_tectonics.integration.coupling.spatial_transport import _short
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from atlas_tectonics.regional.execution3d import _cancel
from .contact_layer import HEAT_CAPACITY, Refused

_ORIGIN_SCALE = 1 << 60
_ZERO = Q(0)
_TINY = Q(1, 1 << 1074)
_UP = 1 + Q(1, 1 << 52)


class OriginStep(NamedTuple):
    birth_temperature_k: dict       # logical end cell_id (V_end > 0) -> exact Q (K)
    retained_origins: dict          # encoded 2^-60 K mean per surviving cell or finite-stock:<id> reservoir (V_end > 0)
    rounding_k: Q                   # this interval's largest retention shift, affects only later intervals
    stock_outlet_k: dict            # supplying reservoir node -> exact mixed birth baseline (K), all outlets
    end_volume_m3: dict             # exact volumes already decoded for the origin solve, transient
    start_origins: dict | None = None
    mixed_origin_donors: tuple = ()
    cell_err_k: dict | None = None
    next_err_k: dict | None = None
    outlet_err_k: dict | None = None
    held_err_k: dict | None = None
    donor_out_err_k: dict | None = None
    delta_out_cur_k: dict | None = None
    delta_end_cur_k: dict | None = None

    def history(self, inherited):
        if self.cell_err_k is not None:
            return dict(origin_rounding_k=_enc(max(self.cell_err_k.values(), default=_ZERO)),
                        retained_origins=self.retained_origins,
                        next_origin_rounding_k=_enc(max(self.next_err_k.values(), default=_ZERO)),
                        retained_origin_error_k={u: _enc(v) for u, v in self.next_err_k.items() if v},
                        origin_range_margin_k={u: _enc(v) for u, v in self.cell_err_k.items() if v})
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


def _solve_augmented(aug, cancel, *, lease=None, live=0):
    """Exact rational Gaussian elimination on a single in-place n x (n+1) augmented matrix."""
    n = len(aug)
    before = lease.count - live if lease is not None else 0
    # Logical fill and working space, including overlap with the old row.
    def q_bytes(v):
        return 2 * _width(v) if v else 0
    for col in range(n):
        _cancel(cancel)
        pivot = next((r for r in range(col, n) if aug[r][col]), None)
        if pivot is None:
            raise Refused('singular closed non-draining origin cycle')
        if pivot != col:
            aug[col], aug[pivot] = aug[pivot], aug[col]
        diag = aug[col][col]
        piv_row = aug[col]
        if lease is not None:
            w_diag = q_bytes(diag)
            piv_count = piv_sum = 0
            for c in range(col + 1, n + 1):
                if piv_row[c]:
                    piv_count += 1
                    piv_sum += q_bytes(piv_row[c])
        for r in range(col + 1, n):
            factor = aug[r][col]
            if not factor:
                continue
            row = aug[r]
            if lease is not None:
                w_factor = q_bytes(factor)
                w_scale = w_factor + w_diag
                old = sum(q_bytes(row[c]) for c in range(col + 1, n + 1) if piv_row[c])
                # Each denominator can contribute to both integers of the new entry.
                growth = w_scale + piv_count * (2 * w_scale + 128) + 2 * (piv_sum + old)
                lease.resize(before + live + growth)
                live -= w_factor + old
            scale = factor / diag
            row[col] = _ZERO
            for c in range(col + 1, n + 1):
                if piv_row[c]:
                    row[c] -= scale * piv_row[c]
                    if lease is not None and row[c]:
                        live += q_bytes(row[c])
            del scale, factor
        if lease is not None:
            lease.resize(before + live)
    if lease is not None:
        live += 64 + 8 * n
        lease.resize(before + live)
    sol = [_ZERO] * n
    for r in range(n - 1, -1, -1):
        _cancel(cancel)
        row = aug[r]
        if lease is not None:
            w_est = q_bytes(row[n]) + q_bytes(row[r]) + 128
            for c in range(r + 1, n):
                if row[c]:
                    w_est += q_bytes(row[c]) + q_bytes(sol[c])
            lease.resize(before + live + 2 * w_est)
        total = row[n]
        for c in range(r + 1, n):
            if row[c]:
                total -= row[c] * sol[c]
        sol[r] = total / row[r]
        del total
        if lease is not None:
            if sol[r]:
                live += q_bytes(sol[r])
            lease.resize(before + live)
    return sol


def _rename(raw, names):
    result = {}
    for old, enc in raw.items():
        node = old if names is None or old.startswith(_STOCK_PREFIX) else names.get(old)
        if node is not None:
            result[node] = _as_q(enc)
    return result


def step_origins(graph, index, home, names, *, plate_births, prior_origins=None,
                 initial_births=None, cancel=None, lease=None, explicit=False, donor_partition=None,
                 prior_origin_errors=None, inherited_error_k=_ZERO, max_bg_j=None, start_mass_kg=None,
                 rho_sup=None, cp=None):
    """Advance exact origin-weighted birth temperatures across one interval's rock transfers.

    Reuses the producer's exact GCL and `index` (`kinds = index[1]`, `stock_starts = index[2]`,
    `rocks = index[4]`). When `prior_origins` is supplied (post-birth), positive-start-volume
    nodes must be present in `prior_origins` and are never reseeded from `plate_births`.
    """
    if explicit:
        if lease is not None:
            before = lease.count
        result = _explicit_origins(donor_partition, home, names, plate_births, prior_origins, initial_births,
                                   prior_origin_errors, inherited_error_k, max_bg_j, start_mass_kg, rho_sup,
                                   cp, cancel, lease)
        if lease is not None:
            # Only the result and its encoded history survive into the group trials.
            lease.resize(before + 3*_width(result))
        return result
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

    renamed_prior = _rename(prior_origins, names) if prior_origins is not None else {}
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
        live = 0
        if lease is not None:
            before = lease.count
            # Price fill-in by the component's input widths, including the accumulated RHS.
            inputs = sum(_width(diag[u]) + _width(rhs_vec[i]) +
                         sum(_width(edge_vol[p, u]) for p in in_edges[u] if p in comp_set)
                         for i, u in enumerate(comp))
            container = 64 + 8 * m + m * (64 + 8 * (m + 1))
            lease.resize(before + container + 64 * m + 2 * inputs)
        pos = {u: idx for idx, u in enumerate(comp)}
        aug = [[_ZERO] * (m + 1) for _ in range(m)]
        for row_i, u in enumerate(comp):
            row = aug[row_i]
            row[row_i] = diag[u]
            for prev in in_edges[u]:
                if prev in pos:
                    row[pos[prev]] -= edge_vol[(prev, u)]
            row[m] = rhs_vec[row_i]
        del pos
        if lease is not None:
            # A self-loop changes the diagonal during assembly.
            live = container + sum(2 * _width(v) for row in aug for v in row if v)
            lease.resize(before + live)
        sol = _solve_augmented(aug, cancel, lease=lease, live=live)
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


class _DonorTransit(NamedTuple):
    start: dict              # includes ridge sources
    end: dict                # active cells and reservoirs only
    cells: set
    sent: dict
    out: dict                # individual faces for wall shares
    incoming: dict           # donor -> combined rock, including ridge supply once
    sources: set
    topo: tuple
    available: dict          # only transit nodes pool before sending
    settlement: tuple        # pool each transit, then settle other positive ends
    sinks: tuple             # (face, volume) of rock leaving the graph
    peak: tuple | None = None    # graph-wide energy density and specific energy, before any group's wall heat


def _explicit_donor_transit(graph, index, cancel=None, lease=None):
    """Use PLM's partition once for the origin step and every moving wall group."""
    kinds, stock_starts, rocks = index[1], index[2], index[4]
    if lease is not None:
        # Node maps, transit adjacency and Tarjan stacks, face references and exact volume sums.
        lease.resize(lease.count + 2048*len(index[0]) + 256*len(rocks) + 4*_width(rocks))
    start, end, sources = {}, {}, set()
    for row in graph['cells']:
        _cancel(cancel)
        u = row['cell_id']
        start[u], end[u] = _q(row['start_volume_m3']), _q(row['end_volume_m3'])
    cells = set(start)
    for row in graph.get('selected_finite_inventory_volumes') or ():
        u = _STOCK_PREFIX + row['stock_id'].removeprefix(_STOCK_PREFIX)
        if row['stock_kind'] == 'reservoir':
            start[u], end[u] = stock_starts[u], _q(row['end_volume_m3'])
        elif row['stock_kind'] == 'source':
            start[u] = stock_starts[u]
            sources.add(u)
    sent = dict.fromkeys(start, _ZERO)
    incoming = {u: {} for u in end}
    out = {}
    for key, vol in rocks.items():
        _cancel(cancel)
        if not vol:
            continue
        _, d, r = key
        if kinds.get(r.removeprefix(_STOCK_PREFIX)) == 'source':
            raise Refused(f'inflow into ridge source stock {r} is unsupported')
        if kinds.get(d.removeprefix(_STOCK_PREFIX)) == 'sink':
            raise Refused(f'outflow from trench sink stock {d} is unsupported')
        sent[d] += vol
        out.setdefault(d, []).append((key, vol))
        if r in incoming:
            incoming[r][d] = incoming[r].get(d, _ZERO) + vol

    # By exact geometric conservation, V0 + inflow = Vend + outflow.
    available = {u: end[u]+sent[u] for u in end if sent[u] > start[u]}
    ids = {u: i for i, u in enumerate(available)}
    adj = [[ids[key[2]] for key, _ in out[u] if key[2] in ids] for u in ids]
    components = _tarjan_scc(len(ids), adj)
    # Tarjan numbers components in reverse topological order.
    topo = [None]*len(ids)
    for u, i in ids.items():
        pos = -1-components[i]
        if topo[pos] is not None or i in adj[i]:
            raise TectonicsError('positive-volume cycle in transit subgraph')
        topo[pos] = u
    settlement = (*topo, *(u for u in end if end[u] and u not in available))
    sinks = tuple(edge for edges in out.values() for edge in edges if edge[0][2] not in end)
    return _DonorTransit(start, end, cells, sent, out, incoming, sources, tuple(topo), available, settlement, sinks)


def _ulp_j(energy, scale):
    """Binary64 normal and subnormal allowance after multiplying back by volume or mass."""
    return energy/(1 << 53) + scale*_TINY


def _peaks(p, energy, mass, cancel, wall=None):
    """Greatest energy per volume and per mass over all starts, or over ``wall``'s starts with its heat added."""
    density = specific = _ZERO
    for u in energy if wall is None else wall:
        _cancel(cancel)
        if u not in energy:
            continue
        upper = energy[u] if wall is None else energy[u]+abs(wall[u])
        density = max(density, upper/p.start[u])
        if mass[u]:
            specific = max(specific, upper/mass[u])
    return density, specific


def _envelope(p, energy, mass, rho_sup, wall, cancel, lease):
    """Bound face concentrations, whole transit pools and retained energies before reconstruction."""
    if lease is not None:
        # Three node maps, projection floors, per-edge products and live input widths.
        lease.resize(lease.count + 2048*len(p.start) + 8*_width((energy, mass, wall, p.incoming)))
    base = p.peak or _peaks(p, energy, mass, cancel)
    density, specific = map(max, base, _peaks(p, energy, mass, cancel, wall))
    # These bounds feed one another down each chain, so round each up to keep its fraction short.
    ceiling = _short(max(_UP*density + _TINY, rho_sup*(_UP*specific + _TINY)), True)
    face, pool, end = dict.fromkeys(p.start, ceiling), {}, {}
    for u in p.settlement:
        _cancel(cancel)
        incoming = p.incoming[u]
        if lease is not None and incoming:
            lease.resize(lease.count + 4*sum(_width(face[d]) for d in incoming))
        received = sum((vol*face[d] for d, vol in incoming.items()), _ZERO)
        if u in p.available:
            face[u] = _short(_UP*max((face[d] for d in incoming), default=ceiling) + _TINY, True)
            pool[u] = _short(energy.get(u, _ZERO) + abs(wall.get(u, _ZERO)) + received, True)
            end[u] = _short(face[u]*p.end[u], True)
        else:
            end[u] = _short(ceiling*(p.start[u]-p.sent[u]) + received, True)
    return face, pool, end


def _origin_means(p, start, ridge, cancel, lease):
    """Volume means first. Only mixed ends and their transit ancestors require a mass solve."""
    sent = {u: start[u] for u in p.out if u not in p.available and u not in p.sources}
    means, mixed = {}, set()
    for u in p.settlement:
        _cancel(cancel)
        pool = u in p.available
        own = p.start[u] if pool else p.start[u]-p.sent[u]
        incoming = p.incoming[u]
        if lease is not None:
            # Sum of operand widths bounds growth of the product denominator in the numerator.
            width = sum(_width(vol) + _width(ridge[u] if d in p.sources else sent[d])
                        for d, vol in incoming.items())
            lease.resize(lease.count + 4*(width + _width(own) + _width(start.get(u))))
        first = start[u] if own else None
        total = first*own if own else _ZERO
        for d, vol in incoming.items():
            t = ridge[u] if d in p.sources else sent[d]
            if first is None:
                first = t
            if t != first or (d in p.available and d in mixed):
                mixed.add(u)
            total += vol*t
        means[u] = total/p.available.get(u, p.end[u]) if u in mixed else first
        if pool:
            sent[u] = means[u]

    reached, todo = set(mixed), list(mixed)
    while todo:
        _cancel(cancel)
        for d in p.incoming[todo.pop()]:
            if d in reached or d in p.sources:
                continue
            reached.add(d)
            if d in p.available:
                todo.append(d)
    # The disposition owner sorts surviving runtime donors for the restore key.
    flat = tuple(u for u in start if u in reached and u in p.cells)
    return sent, means, mixed, reached, flat


def _explicit_origins(p, home, names, plate_births, prior, seeds, prior_errors, inherited,
                      energy, mass, rho_sup, cp, cancel, lease):
    if lease is not None:
        # Per-node temperature/error maps, class maxima, exact retention and encoded history.
        lease.resize(lease.count + 6144*len(p.start) + 4*_width((prior, prior_errors, seeds)))
    start, ridge = {}, {}
    renamed = _rename(prior, names) if prior is not None else {}
    for u in p.end:
        _cancel(cancel)
        if not p.start[u]:
            continue
        if prior is not None:
            if u not in renamed:
                raise Refused(f'missing prior origin baseline for positive-start-volume node {u}')
            start[u] = renamed[u]
        elif u in home and home[u] in plate_births:
            start[u] = plate_births[home[u]]
        elif seeds is not None and u in seeds:
            start[u] = _as_q(seeds[u])
        else:
            raise Refused(f'missing origin baseline for positive-start-volume node {u}')
    for s in p.sources:
        for key, _ in p.out.get(s, ()):
            r = key[2]
            if r not in p.cells or r not in home or home[r] not in plate_births:
                raise Refused(f'ridge source supply to {r} lacks a receiving plate baseline')
            ridge[r] = plate_births[home[r]]

    sent, means, mixed, reached, flat = _origin_means(p, start, ridge, cancel, lease)
    pool_energy, end_energy = _envelope(p, energy, mass, rho_sup, {}, cancel, lease)[1:]
    inh, rnd, class_inh, class_rnd = {}, {}, {}, {}
    for u, t in start.items():
        _cancel(cancel)
        inh[u] = prior_errors.get(u, _ZERO) if prior_errors is not None else inherited
        vol, kg = p.start[u], mass[u]
        cap = min(HEAT_CAPACITY*vol, kg*cp) if kg else HEAT_CAPACITY*vol
        rnd[u] = _short(_ulp_j(energy[u], max(vol, kg))/cap, True)
        if u in p.cells:
            class_inh[t] = max(class_inh.get(t, _ZERO), inh[u])
            class_rnd[t] = max(class_rnd.get(t, _ZERO), rnd[u])

    donor, outlet, delta_out, delta_end, held = {}, {}, {}, {}, {}
    for u in p.end:
        if u not in p.cells:
            held[u] = inh.get(u, _ZERO)
            outlet[u] = delta_out[u] = delta_end[u] = _ZERO
    for u in p.out:
        if u in p.sources:
            donor[u] = _short(_ulp_j(energy[u], p.start[u])/(HEAT_CAPACITY*p.start[u]), True)
        elif u not in p.available:
            if u in p.cells:
                donor[u] = _short(class_inh[start[u]] + class_rnd[start[u]], True)
            else:
                donor[u] = outlet[u] = _short(inh[u] + rnd[u], True)
                delta_out[u] = rnd[u]

    births, cell_err, retained, next_err = {}, {}, {}, {}
    max_round = _ZERO
    pool_mass, pool_temp = {}, {}
    for u in p.settlement:
        _cancel(cancel)
        pool = u in p.available
        size = p.available.get(u, p.end[u])
        own = p.start[u] if pool else p.start[u]-p.sent[u]
        weighted = u in reached if pool else u in mixed
        incoming = p.incoming[u]
        if lease is not None:
            # Price rational sums before accumulation, including propagated errors and mass moments.
            widths = sum(_width(vol) + _width(donor[d]) for d, vol in incoming.items())
            if weighted:
                widths += sum(_width(pool_mass.get(d, mass.get(d))) + _width(pool_temp.get(d, start.get(d)))
                              + _width(p.available.get(d, p.start[d])) for d in incoming)
            lease.resize(lease.count + 8*(widths + _width(means[u]) + _width(end_energy[u])))
        worst = (donor[u] if p.sent[u] and not pool else inh[u]) if own else _ZERO
        if weighted:
            kg = mass[u]*own/p.start[u] if own else _ZERO
            moment = kg*start[u] if own else _ZERO
            vol_err, kg_err = own*worst, kg*worst
        for d, vol in incoming.items():
            err = donor[d]
            worst = max(worst, err)
            if weighted:
                if d in p.available:
                    amount, temp = pool_mass[d]*vol/p.available[d], pool_temp[d]
                else:
                    amount = mass[d]*vol/p.start[d]
                    temp = ridge[u] if d in p.sources else start[d]
                kg += amount
                moment += amount*temp
                vol_err += vol*err
                kg_err += amount*err
        conversion = _ZERO
        if weighted:
            temp = moment/kg if kg else means[u]
            if pool:
                pool_mass[u], pool_temp[u] = kg, temp
            if kg:
                worst = max(vol_err/size, kg_err/kg)
                conversion = abs(temp-means[u])

        if pool:
            shift = _ulp_j(pool_energy[u], size)/(HEAT_CAPACITY*size) + conversion
            worst = donor[u] = _short(worst + shift, True)
            if u in held:
                outlet[u], delta_out[u] = worst, shift
            conversion = _ZERO      # the pooled shift also follows the retained fraction
        if not p.end[u]:
            continue
        projection = _ulp_j(end_energy[u], p.end[u])/(HEAT_CAPACITY*p.end[u])
        end_err = _short(worst + projection + conversion, True)
        exact = means[u]
        rounded = Q(round(exact*_ORIGIN_SCALE), _ORIGIN_SCALE)
        shift = abs(rounded-exact)
        max_round = max(max_round, shift)
        retained[u] = _enc(rounded)
        next_err[u] = Q(math.ceil((end_err+shift)*_ORIGIN_SCALE), _ORIGIN_SCALE)
        if u in p.cells:
            births[u], cell_err[u] = exact, end_err
        else:
            if not p.sent[u]:
                outlet[u] = end_err
            delta_end[u] = delta_out[u] + conversion + projection + shift
    stock_out = {u: sent[u] for u in held if p.sent[u]}
    return OriginStep(birth_temperature_k=births, retained_origins=retained, rounding_k=max_round,
                      stock_outlet_k=stock_out, end_volume_m3=p.end, start_origins=start, mixed_origin_donors=flat,
                      cell_err_k=cell_err, next_err_k=next_err, outlet_err_k=outlet, held_err_k=held,
                      donor_out_err_k=donor, delta_out_cur_k=delta_out, delta_end_cur_k=delta_end)
