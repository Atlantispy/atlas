"""Exact dual geometry/material arithmetic for differential physical closure.

These helpers never issue physical bounds, stocks or acceptance. Only the typed
geometry entry point may turn a selected graph into a SpatialALEGraph. Geometric
G, carried material quadrature B and true-minus-G errors remain separate.
SPDX-License-Identifier: AGPL-3.0-only
"""
from copy import deepcopy
from atlas_tectonics._private.integration.geometry import live_finite_patch as LIVE_FINITE
from fractions import Fraction as Q
import heapq
from atlas_tectonics.integration.resources import _integer_storage as _selection_int_bytes
from atlas_tectonics.integration.resources import _difference_bits as _selection_difference_bits
from atlas_tectonics.integration.geometry.volume import _encoded as _enc


def _pair(encoded):
    return Q(int(encoded[0], 16), int(encoded[1], 16))


def physical_record(record, booked, errors, finite, *, geometric_starts=None,
                    finite_measures=None):
    """Intersect carried true geometry; attach COMPLETE, fixed finite stocks.

    Legacy calls explicitly convert B to the selected-G reference (including
    finite volume_m3). Dual calls require complete physical geometric_starts
    and finite_measures[stock_id] with exact geometric_start_m3 and
    material_quadrature_m3. Retained errors then mean true-minus-G, NOT
    true-minus-B. Native G remains exact even when its transported B differs.

    A dual finite row may omit legacy volume_m3; if present it still declares
    geometric volume and must equal geometric_start_m3. It is never redefined
    as B. Physical exhaustion caps use G only; the returned material uses B.
    This conversion/selection is not physical-density or debit acceptance.
    """
    dual = geometric_starts is not None or finite_measures is not None

    def measure(value, label):
        return Q(value)

    result = LIVE_FINITE.dual_copy(record)
    result.pop('schema', None)
    rows = result['cells']
    physical = {r['cell_id'] for r in rows if r['kind'] != 'algebraic-port'}
    material = {key: (measure(booked[key], 'material quadrature') if dual else Q(booked.get(key, 0)))
                for key in physical}
    reference = {key: (measure(geometric_starts[key], 'geometric start') if dual else material[key])
                 for key in physical}
    for row in rows:
        key = row['cell_id']
        lo, hi = map(_pair, row['start_volume_bounds_m3'])
        if row['kind'] == 'algebraic-port':
            continue
        value = material[key]
        geometric = reference[key]
        raw = errors.get(key)
        if raw is None:
            raw = (Q(0), Q(0))
        a, b = map(Q, raw)
        lo, hi = max(lo, geometric+a), min(hi, geometric+b)
        if lo > hi or value > 0 and hi == 0:
            raise ValueError('booked material and retained true geometry disagree')
        row['start_volume_bounds_m3'] = [_enc(lo), _enc(hi)]
        # In particular, DO NOT expand true end bounds using B or its error.

    inventory = {r['stock_id']: r for r in finite['stocks']}
    finite_geometry, finite_material = {}, {}
    for stock_id, stock in inventory.items():
        if dual:
            values = finite_measures[stock_id]
            g = measure(values['geometric_start_m3'], 'finite geometric start')
            b = measure(values['material_quadrature_m3'], 'finite material quadrature')
        else:
            g = b = _pair(stock['volume_m3'])
        finite_geometry[stock_id], finite_material[stock_id] = g, b
    faces = result['face_intervals']
    exports, used = {}, set()
    exchanges = result.pop('finite_exchange_intervals', [])
    for face in exchanges:
        direction = face['direction']
        lo, hi = map(_pair, face['volume_bounds_m3'])
        stock_id = face['stock_id']
        node = 'finite-stock:'+stock_id
        used.add(stock_id)
        if direction == 'export':
            exports[stock_id] = exports.get(stock_id, Q(0))+hi
        donor, receiver = ((node, face['physical_cell_id']) if direction == 'supply'
                           else (face['physical_cell_id'], node))
        faces.append(dict(face_id=face['face_id'], donor=donor, receiver=receiver,
                          volume_bounds_m3=face['volume_bounds_m3'], finite_exchange=True,
                          physical_certificate_id=face['physical_certificate_id']))
    for stock_id in sorted(used):
        stock = inventory[stock_id]
        value = finite_geometry[stock_id]
        node = 'finite-stock:'+stock_id
        end = ((Q(0), value) if stock['kind'] == 'source' else
               (Q(0) if stock['kind'] == 'reservoir' else value, value+exports.get(stock_id, Q(0))))
        rows.append(dict(cell_id=node, kind='finite-inventory', stock_id=stock_id,
                         stock_kind=stock['kind'], stock_lineage=deepcopy(stock['lineage']),
                         start_volume_bounds_m3=[_enc(value)]*2,
                         end_volume_bounds_m3=list(map(_enc, end))))
        material[node] = finite_material[stock_id]
    # Keep unconnected stocks explicitly: omitting them would hide B/error or
    # turn a later global mass check into a check of only participating nodes.
    for stock_id in sorted(set(inventory)-used):
        node = 'finite-stock:'+stock_id
        value = finite_geometry[stock_id]
        rows.append(dict(cell_id=node, kind='finite-inventory', stock_id=stock_id,
                         stock_kind=inventory[stock_id]['kind'],
                         stock_lineage=deepcopy(inventory[stock_id]['lineage']),
                         start_volume_bounds_m3=[_enc(value)]*2,
                         end_volume_bounds_m3=[_enc(value)]*2))
        material[node] = finite_material[stock_id]
    result['finite_inventory_complete'] = sorted('finite-stock:'+key for key in inventory)
    result['measure_input_contract'] = dict(
        mode='explicit-dual-G-B' if dual else 'explicit-legacy-B-equals-G-conversion',
        retained_error_reference='true geometry minus selected G; legacy mode takes its reference G from B',
        geometric_starts={key: _enc(value) for key, value in reference.items()},
        finite_geometric_starts={key: _enc(value) for key, value in finite_geometry.items()},
        finite_material_quadrature={key: _enc(value) for key, value in finite_material.items()},
        physical_debit_authority=False)
    return result, material


def _minimum_cost(nodes, edges, arena, *, require_unique=False, return_potentials=False):
    """Exact bounded min-cost circulation; integral costs, rational capacities.

    Saturate negative-cost arcs initially. Every initial residual cost is
    nonnegative, though this pseudoflow has node imbalances. Successive shortest
    augmenting paths remove those imbalances while retaining feasible dual
    potentials. The final residual reduced costs certify optimality, not an
    approximate LP residual. Resource refusal returns no candidate.
    """
    from atlas_tectonics.integration.coupling import spatial_ale as A
    from . import volume as V
    from atlas_tectonics._exact_runtime import selected
    from . import exact_gmp as X
    native = selected.library() is not None and hasattr(Q, '_from_coprime_ints')

    def shift(value, num, den):
        # Both inputs are reduced. Only the common denominator factor
        # can divide the combined numerator (as in Fraction addition).
        a, b = X.mpz(value.numerator), X.mpz(value.denominator)
        g = X._gcd(b, den)
        if g == 1:
            return Q._from_coprime_ints(int(a*den + b*num), int(b*den))
        scale = b//g
        top = a*(den//g) + num*scale
        common = X._gcd(top, g)
        return Q._from_coprime_ints(int(top//common), int(scale*(den//common)))

    labels = {key: i for i, key in enumerate(nodes)}
    n = len(nodes); source, sink = n, n+1
    adjacency = [[] for _ in range(n+2)]
    # Arcs per node, counting those never stored: each is still charged as visited.
    degree = [0]*(n+2)
    balance = [Q(0)]*n
    saved = []

    def add(i, j, forward, backward, cost):
        a = [j, len(adjacency[j]), forward, cost]
        degree[i] += 1; degree[j] += 1
        if forward or backward:    # an arc without capacity either way never gains any
            b = [i, len(adjacency[i]), backward, -cost]
            adjacency[i].append(a); adjacency[j].append(b)
        return a

    for a, b, low, high, cost in edges:
        i, j = labels[a], labels[b]
        initial = high if cost < 0 else low
        if initial:
            balance[i] -= initial; balance[j] += initial
        saved.append(add(i, j, high-initial, initial-low, cost))
    required = Q(0)
    for i, value in enumerate(balance):
        if value > 0:
            add(source, i, value, Q(0), 0); required += value
        elif value < 0:
            add(i, sink, -value, Q(0), 0)
    arena.keep((*balance, *(v for edge in edges for v in edge[2:4])), 12*(n+len(edges)))
    potentials = [0]*(n+2); sent = Q(0); augmentations = 0
    active = [i for i in range(n+2) if adjacency[i]]
    # sent never passes required, and both are reduced: != is the cheap form of <.
    while sent != required:
        distance = [None]*(n+2); previous = [None]*(n+2)
        distance[source] = 0; queue = [(0, source)]; visits = 0
        while queue:
            d, i = heapq.heappop(queue)
            if distance[i] != d:
                continue
            visits += degree[i]
            for ei, (j, _, capacity, cost) in enumerate(adjacency[i]):
                if not capacity:
                    continue
                reduced = cost+potentials[i]-potentials[j]
                candidate = d+reduced
                if distance[j] is None or candidate < distance[j]:
                    distance[j] = candidate; previous[j] = (i, ei)
                    heapq.heappush(queue, (candidate, j))
        arena.work(n+2+2*visits)
        if distance[sink] is None:
            cut = {key for key, i in labels.items() if distance[i] is not None}
            incoming = sum((lo for a, b, lo, hi, _ in edges if a not in cut and b in cut), Q(0))
            outgoing = sum((hi for a, b, lo, hi, _ in edges if a in cut and b not in cut), Q(0))
            raise A.GCLInfeasible(sorted(cut), incoming, outgoing, required-sent)
        # Unreachable→reachable residual arcs also retain nonnegative reduced
        # cost; no residual arc goes from a reachable to an unreachable node.
        maximum = max(v for v in distance if v is not None)
        # A node without arcs is never reached and its potential is never read.
        for i in active:
            d = distance[i]
            potentials[i] += maximum if d is None else d
        at = sink; path = []
        while at != source:
            i, ei = previous[at]; path.append((i, ei)); at = i
        amount = min(adjacency[i][ei][2] for i, ei in path)
        arena.work(4*len(path))
        operands = (amount, sent, *(adjacency[i][ei][2] for i, ei in path))
        bits = sum(map(V._bits, operands)) if native else 0
        if native and bits <= X.CEILING_BITS:
            # Same charge as V._work, using the widths already counted.
            with X._work(bits, len(operands), arena.resource):
                num, den = X.mpz(amount.numerator), X.mpz(amount.denominator)
                for i, ei in path:
                    j, reverse, capacity, _ = adjacency[i][ei]
                    adjacency[i][ei][2] = shift(capacity, -num, den)
                    back = adjacency[j][reverse]
                    # Reverse capacity is not among the lease's operands.
                    if V._bits(back[2]) <= min(bits, X.CEILING_BITS-bits):
                        back[2] = shift(back[2], num, den)
                    else:
                        back[2] += amount
                sent = shift(sent, num, den)
                del num, den
        else:
            with V._work(operands, arena.resource, convert_values=False):
                for i, ei in path:
                    j, reverse, capacity, _ = adjacency[i][ei]
                    adjacency[i][ei][2] = capacity-amount
                    adjacency[j][reverse][2] += amount
                sent += amount
        del operands
        augmentations += 1
    values = tuple(edge[3]-arc[2] for edge, arc in zip(edges, saved))
    if require_unique:
        A._require_unique_circulation(labels, edges, values, arena, potentials)
    if return_potentials:
        return values, augmentations, tuple(potentials[:n])
    return values, augmentations




def _selection_q_bits(value):
    if type(value) is int:
        return max(1, abs(value).bit_length()), 1
    if type(value) is Q:
        return max(1, abs(value.numerator).bit_length()), value.denominator.bit_length()
    # Preserve the existing preferred-start validation and its exception.
    return 1, 1


def _selection_raw_bits(encoded):
    # Prefix/sign/leading zeroes only increase this bound. No integer, Fraction
    # or decoded graph is allocated by the admission scan.
    return max(1, 4 * len(encoded[0])), max(1, 4 * len(encoded[1]))


def _selection_q_bytes(bits):
    return 64 + sum(_selection_int_bytes(b) for b in bits)


def _selection_encoding_bytes(bits):
    # _enc creates a two-reference list and two ASCII hex strings. This counts
    # the widest uncancelled form, including signs/prefixes and object headers.
    return 128 + sum(96 + (b + 3) // 4 for b in bits)


def _selection_map_bytes(count):
    return 256 + 128 * count


def _selection_sequence_bytes(count):
    return 128 + 16 * count


def _selection_deepcopy_bytes(value):
    """New mutable JSON containers, deepcopy memo and traversal allowance.

    deepcopy reuses immutable strings/numbers; charging their text again would
    invent a copy. Repeated mutable references are conservatively counted at
    every occurrence, so no identity set or unadmitted memo is needed here.
    The input is an issued JSON record, hence has no custom objects or cycles.
    """
    if type(value) is dict:
        return 512 + _selection_map_bytes(len(value)) + sum(
            _selection_deepcopy_bytes(v) for v in value.values())
    if type(value) in (list, tuple):
        return 512 + _selection_sequence_bytes(len(value)) + sum(
            _selection_deepcopy_bytes(v) for v in value)
    if type(value) in (str, int, float, bool, type(None), Q):
        return 0
    raise TypeError('issued JSON geometry metadata required for copy accounting')


def _selection_input_workspace(record, preferred_starts):
    """Only selection-owned input edges/indices, not the borrowed evidence.

    Residual adjacency, balances, searches and rational path updates belong to
    the unchanged circulation arena. Expanded split capacities get a local
    cross-product bound, not a global denominator multiplied by every arc.
    """
    rows, faces = record['cells'], record['face_intervals']
    r, f = len(rows), len(faces)
    e = 2 * r + f
    size = 65536 + _selection_sequence_bytes(r)
    size += _selection_map_bytes(r) + _selection_map_bytes(f)
    size += _selection_sequence_bytes(e) + e * _selection_sequence_bytes(4)
    size += _selection_sequence_bytes(e)  # returned representatives
    largest = 1
    for row in rows:
        for name in ('start_volume_bounds_m3', 'end_volume_bounds_m3'):
            for value in row[name]:
                bits = _selection_raw_bits(value)
                size += _selection_q_bytes(bits)
                largest = max(largest, sum(bits))
        if preferred_starts is not None:
            low, high = map(_selection_raw_bits, row['start_volume_bounds_m3'])
            preferred = _selection_q_bits(preferred_starts.get(row['cell_id'], 0))
            middle = tuple(max(values) for values in zip(low, high, preferred))
            for bound in (low, high):
                bits = _selection_difference_bits(middle, bound)
                size += _selection_q_bytes(bits)
                largest = max(largest, sum(bits))
            size += 2 * _selection_q_bytes((1, 1)) + _selection_q_bytes(preferred)
    for face in faces:
        for value in face['volume_bounds_m3']:
            bits = _selection_raw_bits(value)
            size += _selection_q_bytes(bits)
            largest = max(largest, sum(bits))
    if preferred_starts is not None:
        x = e + 2 * r
        size += _selection_sequence_bytes(x) + x * _selection_sequence_bytes(5)
        size += _selection_sequence_bytes(e) + e * _selection_sequence_bytes(2)
        size += _selection_sequence_bytes(x) + 2 * _selection_map_bytes(r)
    # One decode/subtraction at a time: uncancelled products, GCD and result.
    return size + 32 * _selection_int_bytes(2 * largest + 2)


def _selection_sum_workspace(values):
    """Sequential exact sums, without a graph-wide common-denominator copy.

    Every sum/difference denominator divides the product of the operand
    denominators. This conservative bit-only bound funds a constant number of
    accumulators/products, never one worst-case Fraction for every graph arc.
    The generator is consumed once and no operand list/LCM is materialised.
    """
    denominator_bits, magnitude_bits, count = 1, 1, 0
    for value in values:
        n, d = _selection_q_bits(value)
        denominator_bits += d
        magnitude_bits = max(magnitude_bits, n)
        count += 1
    numerator_bits = denominator_bits + magnitude_bits + (count + 1).bit_length() + 3
    return 4096 + 32 * (_selection_int_bytes(2 * numerator_bits + 1) +
                       _selection_int_bytes(2 * denominator_bits))


def _selection_objective_workspace(edges, chosen, values, preferred_starts):
    from itertools import chain
    return _selection_sum_workspace(chain(chosen, values,
        (edge[2] for edge in edges), preferred_starts.values()))


def _selection_output_workspace(record, chosen):
    """Admission from the actual selected rationals, before fixed/output copies.

    Top-level provenance and nested row/face metadata remain borrowed in all
    shallow copies. Only original_face_intervals really deep-copies full face
    metadata. The original endpoint/bound lists are also genuinely copied.
    """
    rows, faces = record['cells'], record['face_intervals']
    r, f = len(rows), len(faces)
    e = 2 * r + f
    size = 65536 + 2 * _selection_map_bytes(len(record) + 10)
    # select_geometry and _assemble_graph indices, sets, maps and output lists;
    # all slots are new, their identity/metadata referents are borrowed.
    size += 12 * _selection_map_bytes(r) + 4 * _selection_map_bytes(f)
    size += 2 * _selection_map_bytes(2 * f)
    size += 8 * _selection_sequence_bytes(r) + 8 * _selection_sequence_bytes(f)
    size += _selection_sequence_bytes(e) + e * _selection_sequence_bytes(4)
    size += 2 * sum(_selection_map_bytes(len(row) + 2) for row in rows)
    size += 3 * sum(_selection_map_bytes(len(face) + 2) for face in faces)
    size += (2 * r + f) * _selection_sequence_bytes(2)
    # Fixed-edge decodes, selected copies and final GCL partial balances. Each
    # edge contributes to at most two node sums. The actual rational payload
    # sum bounds their aggregate limb storage without a per-node global LCM.
    size += 16 * sum(_selection_q_bytes(_selection_q_bits(v)) for v in chosen)
    for index, row in enumerate(rows):
        for position, name in ((2 * index, 'start_volume_bounds_m3'),
                               (2 * index + 1, 'end_volume_bounds_m3')):
            size += 2 * _selection_encoding_bytes(_selection_q_bits(chosen[position]))
            size += _selection_deepcopy_bytes(row[name])
    for index, face in enumerate(faces):
        selected = _selection_q_bits(chosen[2 * r + index])
        size += 2 * _selection_encoding_bytes(selected)
        differences = [_selection_difference_bits(selected, _selection_raw_bits(v))
                       for v in face['volume_bounds_m3']]
        difference = tuple(max(v) for v in zip(*differences))
        size += 3 * _selection_encoding_bytes(difference)
        size += 2 * _selection_deepcopy_bytes(face['volume_bounds_m3'])
        size += 16 * _selection_q_bytes(difference)
    size += _selection_deepcopy_bytes(faces)
    return size + _selection_sum_workspace(chosen)



def _physical_problem(record, edges, preferred_starts, physical_surfaces, arena):
    """Project only fully matched terminal symmetries; retain an exact lift.

    None requests a unique solution on the original graph. Never partially
    reorder an unresolved coupled choice or infer a surface.
    """
    from atlas_tectonics.integration.coupling import spatial_ale as A
    rows, faces = record['cells'], record['face_intervals']
    n = len(rows)
    physical, _ = A._physical_cell_keys(record, physical_surfaces=physical_surfaces, arena=arena)
    multiplicities = {}
    for key in physical.values():
        multiplicities[key] = multiplicities.get(key, 0) + 1
    by_id = {row['cell_id']: at for at, row in enumerate(rows)}
    incoming, outgoing = {key: [] for key in by_id}, {key: [] for key in by_id}
    for at, face in enumerate(faces):
        if face['donor'] not in by_id or face['receiver'] not in by_id:
            return None
        incoming[face['receiver']].append(at)
        outgoing[face['donor']].append(at)
    candidates, slots = {}, {}
    isolated = {}
    for at, row in enumerate(rows):
        key = row['cell_id']
        if row.get('kind') != 'finite-inventory':
            continue
        start, end = edges[2 * at][2:], edges[2 * at + 1][2:]
        if not incoming[key] and not outgoing[key] and start[0] == start[1] == end[0] == end[1]:
            isolated[key] = start[0]
            continue
        if physical[key] is None or multiplicities[physical[key]] < 2:
            continue
        lineage = row.get('stock_lineage')
        condition_key = A._terminal_condition_key(lineage, row.get('stock_kind'))
        if (physical[key] is None or outgoing[key] or not incoming[key] or
                row.get('stock_kind') not in ('sink', 'reservoir') or start[0] != start[1] or condition_key is None):
            continue
        matched = {}
        for fi in incoming[key]:
            face = faces[fi]
            donor = physical[face['donor']]
            surface = A._surface_key(record, face, physical_surfaces)
            if (donor is None or multiplicities[donor] != 1 or surface is None or
                    face.get('partition_total', False)):
                break
            slot = (donor, surface, edges[2 * n + fi][2:])
            if slot in matched:
                break
            matched[slot] = fi
        else:
            lineage = row.get('stock_lineage', {})
            declared_node = lineage.get('declared_stock_node')
            # This flag is a condition for interchangeability, never a ranking
            # by destination names or by current heat/material quantities.
            condition = declared_node if type(declared_node) is bool else None
            target = None if preferred_starts is None else Q(preferred_starts[key])
            signature = (physical[key], row['stock_kind'], start, end, target,
                         condition, condition_key, tuple(A._physical_sorted(list(matched), arena=arena)))
            candidates.setdefault(signature, []).append(key)
            slots[key] = matched
    if not any(len(members) > 1 for members in candidates.values()):
        ordered = A._physical_order(record, physical, physical_surfaces, arena, edges)
        if ordered is None:
            return None
        return ordered, edges, preferred_starts, [(i, Q(1)) for i in range(len(edges))], len(rows)
    groups = {row['cell_id']: (row['cell_id'],) for row in rows if row['cell_id'] not in isolated}
    for members in candidates.values():
        if len(members) > 1:
            for key in members:
                groups.pop(key)
            # This name is a lookup token only. Its ordering and its output
            # identity never select a member's flow; every member gets 1/m.
            groups[members[0]] = tuple(members)
    representative = {key: token for token, members in groups.items() for key in members}
    reduced_rows, reduced_edges, reduced_faces = [], [], []
    lift = [None] * len(edges)
    targets = None if preferred_starts is None else {}
    for token, value in isolated.items():
        at = by_id[token]
        lift[2 * at] = lift[2 * at + 1] = (None, value)
    for token, members in groups.items():
        row = rows[by_id[token]]
        count = len(members)
        current = []
        for role in (0, 1):
            edge = edges[2 * by_id[token] + role]
            position = len(reduced_edges)
            reduced_edges.append((edge[0], edge[1], edge[2] * count, edge[3] * count))
            current.append([_enc(edge[2] * count), _enc(edge[3] * count)])
            for member in members:
                lift[2 * by_id[member] + role] = (position, Q(1, count))
        reduced_rows.append(dict(row, start_volume_bounds_m3=current[0], end_volume_bounds_m3=current[1]))
        if targets is not None and row.get('kind') != 'algebraic-port':
            targets[token] = Q(preferred_starts[token]) * count
    collected = set()
    for fi, face in enumerate(faces):
        if fi in collected:
            continue
        receiver = face['receiver']
        token = representative[receiver]
        members = groups[token]
        if len(members) > 1:
            slot = next(slot for slot, index in slots[receiver].items() if index == fi)
            originals = [slots[member][slot] for member in members]
        else:
            originals = [fi]
        collected.update(originals)
        count = len(originals)
        edge = edges[2 * n + fi]
        position = len(reduced_edges)
        reduced_edges.append((representative[face['donor']], token, edge[2] * count, edge[3] * count))
        reduced_faces.append(dict(face, donor=representative[face['donor']], receiver=token,
            volume_bounds_m3=[_enc(edge[2] * count), _enc(edge[3] * count)]))
        for original in originals:
            lift[2 * n + original] = (position, Q(1, count))
    reduced = dict(record, cells=reduced_rows, face_intervals=reduced_faces)
    reduced_physical = {row['cell_id']: physical[row['cell_id']] for row in reduced_rows}
    ordered = A._physical_order(reduced, reduced_physical, physical_surfaces, arena, reduced_edges)
    if ordered is None:
        return None
    return ordered, reduced_edges, targets, lift, len(reduced_rows)


def select_geometry(record, *, budget, preferred_starts=None, physical_surfaces=None):
    """Pure geometric feasibility, with shared ports and fixed inventory caps.

    No source-group sum is invented from booked material funding. Such a
    constraint would require an independent exact GEOMETRIC identity.
    """
    from atlas_tectonics.integration.coupling import spatial_ale as A
    from . import volume_bounds as B
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    from atlas_shared.execution.budgets import _workspace

    rows, faces = record['cells'], record['face_intervals']
    keys = [r['cell_id'] for r in rows]
    reservoir = 'volume-endpoint-reservoir'
    original_workspace = _selection_input_workspace(record, preferred_starts)
    ordering_workspace = (65536 + 1024 * (16 * len(rows) + 8 * len(faces)) +
        4 * original_workspace + 8 * _width(physical_surfaces) +
        8 * A._physical_region_width(record) +
        8 * sum(_width(row.get('stock_lineage')) for row in rows) +
        128 * (len(rows) + len(faces)) * _selection_int_bytes(max(1, len(rows).bit_length())))
    with _workspace(budget, original_workspace + ordering_workspace, 'private-geometric-circulation') as storage:
        surface_cache = dict(physical_surfaces or {})
        edges = []
        for row in rows:
            edges.append((reservoir, row['cell_id'], *map(_pair, row['start_volume_bounds_m3'])))
            edges.append((row['cell_id'], reservoir, *map(_pair, row['end_volume_bounds_m3'])))
        edges.extend((f['donor'], f['receiver'], *map(_pair, f['volume_bounds_m3'])) for f in faces)
        port_nodes = tuple(row['cell_id'] for row in rows if row.get('kind') == 'algebraic-port')
        start_edges = tuple(2 * at for at in range(len(rows)))
        total_edges = tuple(
            2 * len(rows) + fi for fi, face in enumerate(faces) if face.get('partition_total', False)
        )
        optimum = None
        with B._Arena(budget) as arena:
            arena.work(64 * len(rows) + 32 * len(faces))
            uncertain_end_edges = A._uncertain_end_edges(rows, faces, edges, arena=arena)
            problem = _physical_problem(record, edges, preferred_starts, surface_cache, arena)
            if problem is None:
                # The identity lift makes solver uniqueness sufficient here.
                node_order, edge_order = keys, list(range(len(edges)))
                solver_edges, targets, solver_rows = edges, preferred_starts, len(rows)
                lift = [(i, Q(1)) for i in range(len(edges))]
            else:
                (node_order, edge_order), solver_edges, targets, lift, solver_rows = problem
            use_uncert = problem is not None and bool(uncertain_end_edges)
            solver_uncert = ({lift[e][0] for e in uncertain_end_edges if lift[e][0] is not None}
                             if use_uncert else set())
            raw_potentials = None
            if preferred_starts is None:
                if use_uncert:
                    mc_edges = [(*solver_edges[i], 1 if i in solver_uncert else 0) for i in edge_order]
                    ordered, _, raw_potentials = _minimum_cost(
                        [reservoir] + node_order, mc_edges, arena,
                        require_unique=False, return_potentials=True,
                    )
                else:
                    ordered = A._circulation([reservoir] + node_order,
                                            [solver_edges[i] for i in edge_order], arena,
                                            require_unique=problem is None)
                reduced = [None] * len(solver_edges)
                for index, value in zip(edge_order, ordered, strict=True):
                    reduced[index] = value
            else:
                # +-3 start costs strictly dominate +1 undecided-end preference on any simple cycle.
                start_weight = 3 if use_uncert else 1
                expanded, indices = [], []
                for index, (a, b, lo, hi) in enumerate(solver_edges):
                    begin = len(expanded)
                    if index < 2 * solver_rows and index % 2 == 0:
                        preferred = Q(targets.get(b, 0))
                        middle = min(hi, max(lo, preferred))
                        expanded.extend(((a, b, lo, lo, 0), (a, b, Q(0), middle-lo, -start_weight),
                                         (a, b, Q(0), hi-middle, start_weight)))
                    else:
                        expanded.append((a, b, lo, hi, 1 if index in solver_uncert else 0))
                    indices.append((begin, len(expanded)))
                expanded_order = [i for edge in edge_order for i in range(*indices[edge])]
                if problem is None:
                    ordered, augmentations = _minimum_cost([reservoir] + node_order,
                        [expanded[i] for i in expanded_order], arena, require_unique=True)
                else:
                    ordered, augmentations, raw_potentials = _minimum_cost([reservoir] + node_order,
                        [expanded[i] for i in expanded_order], arena,
                        require_unique=False, return_potentials=True)
                values = [None] * len(expanded)
                for index, value in zip(expanded_order, ordered, strict=True):
                    values[index] = value
                reduced = [sum(values[a:b], Q(0)) for a, b in indices]
            # Lift/inverse-map BEFORE Stage 2, original bounds, objective, fixed graph
            # assembly or port elimination. Fixed isolated stocks keep theirs.
            lift_ops = [v for index, value in lift if index is not None and value != 1
                        for v in (reduced[index], value)]
            if lift_ops:
                from . import volume as V
                with V._work(lift_ops, arena.resource, convert_values=False):
                    chosen = tuple(value if index is None else reduced[index] * value for index, value in lift)
                del lift_ops
            else:
                chosen = tuple(value if index is None else reduced[index] * value for index, value in lift)
            tie_resolution = None
            if problem is not None:
                from . import volume as V
                if raw_potentials is None:
                    p_orig = None
                else:
                    pot_by_node = dict(zip([reservoir] + node_order, raw_potentials, strict=True))
                    p_orig = {reservoir: pot_by_node[reservoir]}
                    for at, key in enumerate(keys):
                        index, _ = lift[2 * at]
                        p_orig[key] = Q(0) if index is None else pot_by_node[solver_edges[index][1]]
                orig_segments = None
                seg_lease = None
                try:
                    if preferred_starts is not None:
                        seg_ops = [
                            v
                            for e_orig in range(len(edges))
                            for index, scale in (lift[e_orig],)
                            if index is not None
                            for k in range(*indices[index])
                            for (_, _, lo_s, hi_s, _) in (expanded[k],)
                            for v in (lo_s, hi_s, values[k], scale)
                        ]
                        with V._work(seg_ops, arena.resource, convert_values=False):
                            orig_segments = []
                            for e_orig, (a_orig, b_orig, _, _) in enumerate(edges):
                                index, scale = lift[e_orig]
                                if index is None:
                                    orig_segments.append(((a_orig, b_orig, scale, scale, 0, scale),))
                                else:
                                    begin, end = indices[index]
                                    orig_segments.append(tuple(
                                        (a_orig, b_orig, lo_s * scale, hi_s * scale, cost_s, values[k] * scale)
                                        for k in range(begin, end)
                                        for (_, _, lo_s, hi_s, cost_s) in (expanded[k],)
                                    ))
                        del seg_ops
                        seg_vals = tuple(
                            v
                            for segs in orig_segments
                            for (_, _, lo_s, hi_s, _, x_s) in segs
                            for v in (lo_s, hi_s, x_s)
                        )
                        pending_seg_lease = arena.resource.reserve(
                            B._keep_bytes(seg_vals, sum(len(segs) for segs in orig_segments)),
                            category='private-geometric-circulation',
                        )
                        del seg_vals
                        pending_seg_lease.__enter__()
                        seg_lease = pending_seg_lease
                    chosen, tie_resolution = A._resolve_tied_circulation(
                        [reservoir] + keys,
                        edges,
                        chosen,
                        potentials=p_orig,
                        expanded_segments=orig_segments,
                        uncertain_end_edges=uncertain_end_edges,
                        port_nodes=port_nodes,
                        total_edges=total_edges,
                        start_edges=start_edges,
                        arena=arena,
                    )
                finally:
                    if seg_lease is not None:
                        seg_lease.__exit__(None, None, None)
                    orig_segments = None
            if preferred_starts is not None:
                storage.enter_context(budget.reserve(
                    _selection_objective_workspace(edges, chosen, values, preferred_starts),
                    category='private-geometric-objective'))
                objective = sum((abs(chosen[2*i]-Q(preferred_starts.get(key, 0)))
                                 for i, key in enumerate(keys)), Q(0))
                method_text = (
                    'exact-rational minimum-L1 geometric rebase'
                    if problem is None
                    else 'exact-rational minimum-L1 geometric rebase with lexicographic minimax tie resolution'
                )
                optimum = dict(method=method_text,
                    optimality='all primal balances/bounds and all residual reduced costs verified exactly',
                    augmentations=augmentations,
                    objective_m3=_enc(objective))
                if tie_resolution is not None:
                    positive_uncertain = [
                        edges[2 * at + 1][3] - edges[2 * at + 1][2]
                        for at, row in enumerate(rows)
                        if row.get('kind') != 'algebraic-port'
                        and chosen[2 * at + 1] > 0
                        and edges[2 * at + 1][2] == 0
                    ]
                    tie_resolution['positive_subset_uncertain_count'] = len(positive_uncertain)
                    tie_resolution['max_positive_subset_uncertain_width_m3'] = (
                        _enc(max(positive_uncertain)) if positive_uncertain else None
                    )
                    optimum['tie_resolution'] = tie_resolution
        storage.enter_context(budget.reserve(_selection_output_workspace(record, chosen),
            category='private-geometric-output'))
        starts = {r['cell_id']: chosen[2*i] for i, r in enumerate(rows)}
        graph = A._assemble_graph(record, starts, edges, chosen, copy_bounds=True)
        selection_text = (
            'joint GEOMETRIC start/end/face representatives in unchanged enclosures; unique unordered fallback; NOT booked material'
            if problem is None
            else 'joint GEOMETRIC start/end/face representatives in unchanged enclosures; secondary numerical preference minimises undecided [0, tiny] ends (not proved absence) and resolves ties by symmetric minimax; NOT booked material'
        )
        graph.update(schema='atlas.private-geometric-only-circulation.v1',
                     scientific_acceptance=False,
                     selection=selection_text)
        if optimum is not None:
            graph['geometric_rebase_minimum'] = optimum
        return graph


def initial_allocation(bounds, total, *, relative_limits, max_total_width, budget):
    """Prospective static quadrature with explicit local accuracy, no defaults.

    Caller must prove complete source partition/independent total and supply
    its STATIC certified bounds. This pure arithmetic seam cannot certify
    coverage, source density or geometry. It never reads future motion.

    For true V in [l,h], |B/V-1| <= r holds for every positive V iff
    (1-r)h <= B <= (1+r)l (0<=r<1). Intersect with original [l,h], then use
    the existing exact partition allocator. A contradiction refuses: no
    tolerance relaxation, post-transport material correction or new stock.
    This controls geometric dilution of a source-uniform extensive field,
    not the source's own uncertainty or later transport discretisation error.

    Inputs/results are caller-owned diagnostic arithmetic. Retention must be
    charged by the caller. No material state or scientific acceptance issued.
    """
    from atlas_tectonics.integration.geometry.collar_geometry import _partition
    from atlas_tectonics.integration.coupling.regional_inventory import _width
    from . import volume as V

    with budget.reserve(65536+12*_width((bounds, total, relative_limits, max_total_width)),
                        category='private-initial-accuracy-allocation'):
        keys = sorted(bounds)
        admitted, raw, width = [], [], Q(0)
        for key in keys:
            pair = bounds[key]
            low, high = map(Q, pair)
            r = Q(relative_limits[key])
            a, b = max(low, (1-r)*high), min(high, (1+r)*low)
            admitted.append((a, b)); raw.append((low, high)); width += high-low
        if width > max_total_width:
            raise V.VolumeError('original total initial geometry width exceeds declared allowance')
        # No allocation occurs until all local and original absolute bounds
        # have passed. This is a NEW initial state, never a repair to old B.
        values = _partition(admitted, Q(total))
        errors = []
        for value, (low, high), key in zip(values, raw, keys):
            error = max(abs(value/low-1), abs(value/high-1)) if low else Q(0)
            errors.append(error)
        return dict(status='STATIC_ARITHMETIC_ONLY_NOT_ACCEPTED', scientific_acceptance=False,
            booked=dict(zip(keys, values)), original_bounds=dict(zip(keys, raw)),
            admissible_bounds=dict(zip(keys, admitted)), independent_total=Q(total),
            actual_total_width=width, declared_total_width=Q(max_total_width),
            relative_limits={k: Q(relative_limits[k]) for k in keys},
            worst_relative_quadrature_errors=dict(zip(keys, errors)),
            selection='fresh static source partition only; no future trajectory or evolved-stock edit')


def measure_initial_component(support, cell_id, *, relative_error, absolute_width_m3,
                              max_leaves_per_query, budget, _volume=None, _support_record=None):
    """One retained certified query on unchanged initial static support.

    Absolute and relative stopping use the progressively refined enclosure.
    The queue is never restarted with a weaker earlier lower bound; failure
    retains the actual work and bounds without starting another try.
    The caller must establish complete initial partition/funding authority.
    """
    from . import differential_geometry as G
    from . import volume as V
    from . import wall_measures as W

    r, width = Q(relative_error), Q(absolute_width_m3)
    with budget.reserve(65536+16*len(support._json), category='initial-local-accuracy'):
        raw = _support_record
        if _volume is not None and raw is None:
            raw = support.record()
        queries = []

        def query(target):
            # initpar r1 (T/ck/transforms/initpar_r1.py): a worker's measure of exactly this call, adopted at
            # this serial position by an opened pass, else the unchanged call.
            adopted = None if _volume is None else _volume.claim(support, cell_id, raw,
                max_width_m3=target, max_leaves=max_leaves_per_query, relative_error=r, budget=budget, _return_record=True)
            result = (G.component_volume_bounds(support, cell_id, endpoint='start',
                max_width_m3=target, max_leaves=max_leaves_per_query,
                positive_witness=True, budget=budget, relative_error=r).record() if adopted is None else adopted[1])
            adopted = None
            queries.append(result)
            return W._decode(result['lower_m3']), W._decode(result['upper_m3'])

        low, high = query(width)
        if low == 0 and high > 0:
            failure = V.VolumeError('initial positive support unresolved within declared work; no material assigned')
            failure.initial_accuracy = dict(cell_id=cell_id, bounds=(low, high),
                relative_error_bound=None, requested_relative_error=r, queries=queries)
            raise failure
        error = (high-low)/low if low else Q(0)
        if high-low > width or error > r:
            failure = V.VolumeError('initial local/absolute accuracy unmet within declared work; no material assigned')
            failure.initial_accuracy = dict(cell_id=cell_id, bounds=(low, high),
                relative_error_bound=error, requested_relative_error=r, queries=queries)
            raise failure
        if low < 0 or high < low or high and not low:
            raise V.VolumeError('initial support is neither certified empty nor positive')
        measured = queries[-1]
        if (measured['met'] is not True or high > 0 and
                (not 0 < W._decode(measured['positive_witness_m3']) <= low or
                 not measured.get('positive_witness_point_m') or
                 len(measured['positive_witness_point_m']) != 3)):
            failure = V.VolumeError('initial support lacks a completed physical volume/witness certificate; no material assigned')
            failure.initial_accuracy = dict(cell_id=cell_id, bounds=(low, high),
                relative_error_bound=error, requested_relative_error=r, queries=queries)
            raise failure
        return dict(cell_id=cell_id, support_id=support.support_id,
            bounds=(low, high), relative_error_bound=error, requested_relative_error=r,
            absolute_width_m3=width, queries=queries,
            query_count=len(queries), cumulative_leaf_units=sum(q['leaves'] for q in queries),
            cumulative_work_units=sum(q['work_units'] for q in queries),
            declared_max_queries=1, declared_max_leaves_per_query=max_leaves_per_query,
            rule='every allocation and every true volume in this enclosure obey |B/V-1| <= r')


class MeasurementGroup:
    """Hold bounded groups of cached_initial_component misses for publication.

    The execution identity is captured at group open. A stopped process loses
    the held misses; they are measured again.
    """
    CALLS = 64          # calls before held misses are flushed
    BYTES = 4 << 20     # encoded misses held; one more record of up to 1 MiB may join

    def __init__(self, store, context, budget):
        self.store, self.context, self.budget = store, context, budget
        self.identity = context.identity        # the property runs the strict check, once
        self.held, self.bytes, self.calls = {}, 0, 0
        self._lease = budget.reserve(self.BYTES+(1 << 20), category='initial-measurement-cache-held')

    def __enter__(self):
        self._lease.__enter__()
        return self

    def __exit__(self, kind, error, traceback):
        try:
            if kind is None:
                self.flush()
        finally:
            self.held.clear()
            self._lease.__exit__(kind, error, traceback)
        return False

    def hold(self, key, payload, metadata):
        if self.bytes+len(payload) > self.BYTES:
            self.flush()
        self.held[key] = payload, metadata
        self.bytes += len(payload)

    def called(self):
        self.calls += 1
        if self.calls >= self.CALLS:
            self.flush()

    def flush(self):
        """Publish funded prefixes of the held misses in their original order."""
        if self.held:
            with self.budget.reserve(4 << 20, category='initial-measurement-cache-codec'):
                if len(self.held) == 1:
                    import numpy as np
                    key = next(iter(self.held))
                    payload, metadata = self.held[key]
                    self.store._put_single(key, {'measurement': np.frombuffer(payload, dtype=np.uint8)}, metadata,
                                           budget=self.budget, measurement=True)
                    self.held.clear()
                    self.bytes = 0
                else:
                    for key in self.store._put_measurements(self.held, budget=self.budget):
                        payload, _ = self.held.pop(key)
                        self.bytes -= len(payload)
        self.calls = 0


def _require_initial_cache_record(result, cell_id, support_id, time_s, r, width, max_leaves_per_query, decode):
    from . import volume as V

    # Storage authenticates bytes; these checks establish their query and
    # precision meaning before the normal complete-partition allocator.
    low, high = result['bounds']
    query, = result['queries']
    error = (high-low)/low if low else Q(0)
    if (result['cell_id'] != cell_id or result['support_id'] != support_id or
            result['requested_relative_error'] != r or result['absolute_width_m3'] != width or
            result['declared_max_leaves_per_query'] != max_leaves_per_query or
            result['declared_max_queries'] != 1 or result['query_count'] != 1 or
            not 0 <= low <= high or high > 0 and low == 0 or high-low > width or
            result['relative_error_bound'] != error or error > r or
            query['support_id'] != support_id or query['logical_cell_id'] != cell_id or
            query['endpoint'] != 'start' or query['time_s'] != time_s or
            decode(query['lower_m3']) != low or decode(query['upper_m3']) != high or
            decode(query['relative_error']) != r or decode(query['max_width_m3']) != width or
            query['met'] is not True or query['max_leaves'] != max_leaves_per_query or
            not 1 <= query['leaves'] <= max_leaves_per_query or
            query['leaves'] != result['cumulative_leaf_units'] or
            query['work_units'] != result['cumulative_work_units']):
        raise V.VolumeError('cached initial measurement does not certify the requested bounds')


def _require_received_initial_cache_record(result, cell_id, support_id, time_s, r, width, max_leaves_per_query, decode):
    from . import volume as V

    _require_initial_cache_record(result, cell_id, support_id, time_s, r, width, max_leaves_per_query, decode)
    query, = result['queries']
    low, high = result['bounds']
    if high > 0 and (not 0 < decode(query['positive_witness_m3']) <= low or
                     not query.get('positive_witness_point_m') or
                     len(query['positive_witness_point_m']) != 3):
        raise V.VolumeError('cached initial measurement does not certify the requested bounds')


def cached_initial_component(support, cell_id, *, relative_error, absolute_width_m3,
                             max_leaves_per_query, budget, store, context, _volume=None, _group=None,
                             _support_record=None):
    """Explicit lossless reuse of successful static measurements, not material.

    Use the existing verified ArrayStore and full ExecutionContext identity.
    The exact support, requested accuracy and work ceiling all participate in
    the key. Failed/partial queries are never cached. Older diagnostic JSON is
    not imported or rebound. A hit retains its original query/work provenance.
    """
    import json
    import numpy as np
    from . import differential_geometry as G
    from . import volume as V
    from . import wall_measures as W
    from atlas_shared.execution.budgets import WorkBudget
    from atlas_tectonics.integration.reuse import ExecutionContext
    from atlas_tectonics.codecs.storage import ArrayStore

    if (type(budget) is not WorkBudget or type(support) is not G.DifferentialSupport or
            support._resource is not budget or type(relative_error) not in (int, Q) or
            type(absolute_width_m3) not in (int, Q) or not 0 <= relative_error < 1 or
            absolute_width_m3 < 0 or type(max_leaves_per_query) is not int or
            max_leaves_per_query < 1 or type(store) is not ArrayStore or
            type(context) is not ExecutionContext or context.backend != 'reference'):
        raise V.VolumeError('explicit initial query, ArrayStore and reference ExecutionContext required')
    raw = support.record() if _support_record is None else _support_record
    r, width = Q(relative_error), Q(absolute_width_m3)
    metadata = dict(schema='atlas.initial-component-cache.v1',
        execution_identity=context.identity if _group is None else _group.identity,
        support_id=support.support_id, cell_id=cell_id, relative_error=str(r),
        absolute_width_m3=str(width), max_leaves_per_query=max_leaves_per_query)
    key = W._hash(metadata)
    if _group is not None and key in _group.held:
        _group.flush()
    with budget.reserve(4 << 20, category='initial-measurement-cache-codec'):
        restored = store.get(key, budget=budget)
        if restored is None:
            result = measure_initial_component(support, cell_id, relative_error=r,
                absolute_width_m3=width, max_leaves_per_query=max_leaves_per_query, budget=budget,
                _volume=_volume, _support_record=raw)
            payload = json.dumps(result, default=str, sort_keys=True, separators=(',', ':'),
                                 allow_nan=False).encode('utf8')
            if len(payload) > 1 << 20:
                raise V.VolumeError('initial measurement exceeds bounded cache record size')
            if _group is None:
                store.put(key, {'measurement': np.frombuffer(payload, dtype=np.uint8)}, metadata, budget=budget)
            else:
                _group.hold(key, payload, metadata)
        else:
            if (set(restored) != {'measurement'} or store.metadata(key) != metadata or
                    restored['measurement'].dtype != np.dtype('uint8') or
                    restored['measurement'].ndim != 1 or restored['measurement'].size > 1 << 20):
                raise V.VolumeError('initial measurement cache contract differs')
            result = json.loads(restored['measurement'].tobytes())
            result['bounds'] = tuple(map(Q, result['bounds']))
            for name in ('relative_error_bound', 'requested_relative_error', 'absolute_width_m3'):
                result[name] = Q(result[name])
        if restored is None and _volume is None:
            _require_initial_cache_record(result, cell_id, support.support_id, raw['start_time_s'],
                                          r, width, max_leaves_per_query, W._decode)
        else:
            _require_received_initial_cache_record(result, cell_id, support.support_id, raw['start_time_s'],
                                                   r, width, max_leaves_per_query, W._decode)
        if _group is None:
            return result
    _group.called()     # after the codec lease: a flush never holds two
    return result
