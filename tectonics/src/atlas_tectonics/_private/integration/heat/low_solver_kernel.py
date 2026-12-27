"""Plan40B explicit public spatial-transport source binding.

Private fixed-route LOW join; no native issue, saved solve or probe import.

The exact LOW geometry rows are caller-owned, already prepared from issued
geometry. Exact singleton intervals feed the standalone assembler, then the
fixed Decimal-80 sparse core. L5's exact E/C ledger, bounds, target, constant
path and global gate are unchanged. No high-order/material accuracy is claimed.

Exact-ledger inventory is derived in two admitted stages from original inputs
and then the actual owned sparse result or constant lower bound. Endpoint and
sparse Decimal inventories are also derived. These accounted policies are NOT
a whole-method or OS-RSS guarantee.
The returned OwnedSolve keeps the LOW workspace, assembly and sparse owners
charged together. Borrowed values
must not outlive that owner; failures retain leases with error AND traceback.

R4 keeps those owners alive together, as R3 does, but no longer keeps each at
its worst case. When a sub-stage has returned (the initial inventory, the
assembly with its rounded view, the sparse solve, the ledger inventory), what
it produced exists and is counted (counted blocks r1), and its reservation
falls to that before the next sub-stage is admitted. A result this count does
not know, or another runtime, leaves the reservation as R3 has it. Every
inventory is derived and admitted exactly as before; no arithmetic differs.

R5 counts by counted blocks r2. That module also refuses an interpreter with a
debug or replaced allocator and one that is tracing, so every reservation stays
as R3 has it there as well. It counts a block that may have shrunk from the C
heap at the C-heap figure, and a settle adds that module's allowance for every
record instance with a dictionary that it meets, up to what all the early
instances of one class can hold. A settle now stops as soon as its count
reaches the reservation, which it could not lower then; that also bounds its
walk on a graph with a cycle.
Module import is stdlib/private-stdlib only; selected exact backend and optional
numerical/runtime dependencies are loaded only at invocation.
"""

from concurrent.futures import CancelledError
from decimal import Context, Decimal as D, localcontext, ROUND_HALF_EVEN
from fractions import Fraction as Q
from atlas_shared.exact.exact_arithmetic import reduced_fraction
import math
import sys

from atlas_tectonics._private.integration.heat import low_geometry_kernel as L
from atlas_tectonics._private.integration.heat import endpoint_assembly as M
from atlas_tectonics._private.integration.heat import decimal_sparse_core as P
from atlas_tectonics._private.integration.heat import decimal_inventory as INVENTORY
from atlas_tectonics._private.integration.heat import endpoint_assembly_inventory as ENDPOINT_INVENTORY
from atlas_tectonics._private.integration.heat import finish_arithmetic as A
from atlas_tectonics._private.integration.heat import low_ledger_inventory as LEDGER_INVENTORY
from atlas_shared.exact import counted_blocks as COUNT

PUBLIC_GLOBAL_GATE = Q(1, 10**11)


# Report only, this process: sparse solves completed, and how many of them the MPFR512 core answered
# after the binary64 core failed the residual target.
_solves = [0, 0]


def report():
    return dict(sparse_solves=_solves[0], r1_residual_fallbacks=_solves[1])


def _cancel(cancel):
    if cancel is not None and cancel():
        raise CancelledError('Sparse-backed linear low predictor cancelled')


def _observe(observe, phase):
    if observe is not None:
        observe(phase)


SETTLED_OWNER = 8192
SETTLED_VISITS = 1 << 26


def _settle(owner, graph, cancel):
    """Hold a returned sub-stage at what its result occupies.

    The sub-stage has returned, so its temporaries are gone and ``graph`` is
    what it left for this owner to hold: the owner's value and any view built
    from it. Each object is counted at its own blocks, aliases each time.
    Anything this count does not know, a cycle, or another runtime or
    interpreter mode leaves the reservation alone. What the interpreter and
    gmpy2 keep for reuse once the temporaries are freed (free lists, the
    object cache) is in no graph and is not counted here.

    The walk stops as soon as its count reaches the reservation. Every
    container is counted at more than the references it puts on the walk's
    stack, and none is put there after the count has reached the reservation,
    so the references waiting there take less than the reservation, and the
    stack's list with its spare room at most about nine eighths of it. The
    reservation is still held in full while the walk runs.
    """
    from dataclasses import fields, is_dataclass
    G = A.exact_library()
    if G is None or not COUNT.supported(G):
        return
    numpy = sys.modules.get('numpy')
    total, visits, pending = SETTLED_OWNER, 0, [graph]
    # Read before the walk: a count that reaches this cannot lower it.
    limit, classes = owner._workspace.lease.count, {}
    while pending:
        item = pending.pop()
        _cancel(cancel)
        visits += 1
        if visits > SETTLED_VISITS:
            return
        kind = type(item)
        if kind in (dict, list, tuple, str, bytes, int, bool, float, D, Q, G.mpq, G.mpz, type(None)):
            total += COUNT.own_bytes(item, G)
            if total >= limit:
                return
            if kind is dict:
                for key, child in item.items():
                    pending.append(key)
                    pending.append(child)
            elif kind in (list, tuple):
                pending.extend(item)
            elif kind is Q:
                pending.append(item.numerator)
                pending.append(item.denominator)
        elif is_dataclass(item) and not isinstance(item, type):
            keyed = hasattr(item, '__dict__')
            # An early instance of a class holds more than its dictionary reports.
            total += COUNT.block(sys.getsizeof(item))+(COUNT.record_instance(kind, classes) if keyed else 0)
            if total >= limit:
                return
            if keyed:
                pending.append(item.__dict__)
            else:
                pending.extend(getattr(item, field.name) for field in fields(item))
        elif (numpy is not None and kind is numpy.ndarray and item.dtype == numpy.dtype('float64')
                and item.ndim == 1 and item.flags.owndata):
            total += COUNT.array_bytes(sys.getsizeof(item), item.nbytes)
        elif numpy is not None and kind is numpy.float64:
            total += COUNT.block(sys.getsizeof(item))
        else:
            return
    work = owner._workspace
    if total < work.lease.count:
        work.resize_before_allocation_or_after_drop(total)




def _flux(faces, exact, count, cancel):
    """Each cell's exact net face transfer: +amount from i, -amount into j.

    ``exact`` holds the ledger's transfers as backend rationals, in face order.
    Built once and shared by both residuals; one cell's partials live at a time.
    """
    incident = [[] for _ in range(count)]
    for at, (i, j, _) in enumerate(faces):
        incident[i].append(at)
        if j is not None:
            incident[j].append(~at)

    def term(cell):
        return lambda k: exact[cell[k]] if cell[k] >= 0 else -exact[~cell[k]]
    zero = A.rational(0)
    return [A.tree_sum(len(cell), term(cell), zero, lambda: _cancel(cancel)) for cell in incident]


def _sum_conductances(gs, G, cancel):
    count = len(gs)
    if count == 1:
        return gs[0]
    if count == 2:
        if cancel is not None:
            _cancel(cancel)
        return gs[0]+gs[1]
    denom = G.lcm(*(q.denominator for q in gs))
    total = G.mpz(0)
    divexact = G.divexact
    for q in gs:
        if cancel is not None:
            _cancel(cancel)
        total += q.numerator*divexact(denom, q.denominator)
    return G.mpq(total, denom)


def _flux_grouped(prepared, temperature, delta, cancel):
    """Each cell's exact net transfer on the GMP route, grouped by pair and (cell, T_wall)."""
    G = A.exact_library()
    mpq = G.mpq
    zero = mpq(0)
    step = mpq(delta)
    temps = [mpq(v) for v in temperature]
    boundary = prepared['boundary']
    pairs = {}
    walls = {}
    parts = [[] for _ in range(prepared['cells'])]
    for row in prepared['rows']:
        if cancel is not None:
            _cancel(cancel)
        kind = row['kind']
        if kind == 'interior':
            i, _ = row['owners'][0]
            j = row['owners'][1][0]
            g = row['conductance']
            if g:
                pairs.setdefault((i, j) if i < j else (j, i), []).append(g)
        elif kind == 'temperature':
            i, _ = row['owners'][0]
            g = row['conductance']
            if g:
                walls.setdefault((i, mpq(boundary[row['face_id']][1])), []).append(g)
        else:
            p = mpq(boundary[row['face_id']][1])
            if p:
                parts[row['owners'][0][0]].append(p)
    while pairs:
        if cancel is not None:
            _cancel(cancel)
        (a, b), gs = pairs.popitem()
        diff = temps[a]-temps[b]
        if not diff:
            continue
        q = _sum_conductances(gs, G, cancel)*diff
        parts[a].append(q)
        parts[b].append(-q)
    while walls:
        if cancel is not None:
            _cancel(cancel)
        (i, tw), gs = walls.popitem()
        diff = temps[i]-tw
        if not diff:
            continue
        parts[i].append(_sum_conductances(gs, G, cancel)*diff)
    check = None if cancel is None else (lambda: _cancel(cancel))
    return [step*A.tree_sum(len(p), p.__getitem__, zero, check) if p else zero for p in parts]


def _residual(energy, load, flux):
    # mpq is in lowest terms with a positive denominator, so no second reduction.
    q = A.rational
    return [reduced_fraction(q(e)-q(b)+f) for e, b, f in zip(energy, load, flux, strict=True)]


def singleton_rows(prepared, *, cancel=None):
    """Retain exact coefficient and observation order, without rounding."""
    rows = []
    for row in prepared['rows']:
        _cancel(cancel)
        keys = [tuple(key) for key, _ in row['weights']]
        rows.append(dict(face_id=row['face_id'], owners=row['owners'], ordered_keys=keys,
            bounds={tuple(key): (value, value) for key, value in row['weights']}))
    return rows


def existing_target(prepared, old, capacity, dt, source, reference):
    """Existing X stock-scaled target, without executing its nonlinear solve.

    This reproduces X._run's Decimal-80 arithmetic and its hybrid unknown count
    (cells plus faces not prescribed-temperature). It requires positive old
    stocks, as that inherited target policy does. A caller with an already
    established target should pass that target straight to solve instead.
    """
    with localcontext(Context(prec=80, rounding=ROUND_HALF_EVEN)):
        decimal = lambda value: D.from_float(float(value))
        e0, cap, src = [list(map(decimal, values)) for values in (old, capacity, source)]
        delta, ref = decimal(dt), decimal(reference)
        load = [e+delta*s for e, s in zip(e0, src, strict=True)]
        for row in prepared['rows']:
            if row['kind'] == 'power':
                load[row['owners'][0][0]] -= delta*decimal(prepared['boundary'][row['face_id']][1])
        rhs_max = max(abs(b-c*ref) for b, c in zip(load, cap, strict=True))
        free = prepared['cells']+len(prepared['rows'])-sum(row['kind'] == 'temperature' for row in prepared['rows'])
        stock_target = D('1e-11')*min(e0)/free
        target = min(D('1e-11')*rhs_max, stock_target) if rhs_max else stock_target
        return str(target)


def _uniform_cells(prepared, loaded):
    """True for each cell whose connected part has one exact loaded temperature. No outer wall has a set temperature."""
    import numpy as np
    from scipy.sparse import coo_array
    from scipy.sparse.csgraph import connected_components
    pairs = [(row['owners'][0][0], row['owners'][1][0]) for row in prepared['rows']
             if row['kind'] == 'interior' and row['conductance']]
    ends = np.array(pairs, dtype=np.intp).reshape(-1, 2).T
    _, part = connected_components(coo_array((np.ones(len(pairs)), tuple(ends)), shape=(len(loaded),)*2), directed=False)
    uneven = {part[i] for i, j in pairs if loaded[i] != loaded[j]}
    return [p not in uneven for p in part]


def solve(prepared, old, capacity, dt, source, *, target, budget,
          closed=False, cancel=None, observe=None):
    """Return P.OwnedSolve; value expires on close, with full retained charge.

    No arbitrary solver callback or already-solved state is accepted. Inputs
    and import/runtime baseline need caller admission before this operation.
    Ledger loads/bounds are prospectively admitted first. The actual owned
    sparse energy or constant lower bound then supplies a separate ledger plan
    before exact E/C, physical transfers, residuals and public audit allocation.
    Assembly and sparse allowances remain separately charged and retained;
    all metadata owners are retained too. No whole-method admission is claimed.
    ``closed`` says that ``prepared`` has closed inner faces. A cut-off part with
    one exact temperature then keeps its exact energies, which have no rounding
    to push it outside its bounds, and ``uniform_cells`` marks its cells.
    """
    _cancel(cancel)
    A.exact_library()  # Gate before importing the GMP-dependent resource helper.
    from atlas_tectonics._private.integration.heat import gmp_resources as resources
    initial_owner = LEDGER_INVENTORY.admit_initial(prepared, old, capacity, dt, source, target,
        budget=budget, cancel=cancel)
    try:
        workspace = resources.OwnedWorkspace(budget, initial_owner.value.inventory.total(),
            category='heat-low-joined-private', cancelled=cancel)
        workspace.__enter__()
    except BaseException:
        initial_owner.__exit__(*sys.exc_info())
        raise
    workspace.stack.enter_context(initial_owner)
    try:
        _settle(initial_owner, initial_owner.value, cancel)
        _observe(observe, 'low-workspace-admitted')
        value = _solve(prepared, old, capacity, dt, source, target=target, budget=budget,
            workspace=workspace,
            closed=closed, cancel=cancel, observe=observe)
        return P.OwnedSolve(value, workspace)
    except BaseException:
        workspace.__exit__(*sys.exc_info())
        raise


def _solve(prepared, old, capacity, dt, source, *, target, budget, workspace,
           closed, cancel, observe):
    """r1 result contract with sparse backend and a cooperative cancel callback.

    Numerical output fields retain r1 semantics. Diagnostic spectrum values
    are None (not computed). Exact evidence values stay rational in memory.
    Target remains mandatory; failed bounds/residuals refuse without clipping.
    """
    import numpy as np
    from threadpoolctl import threadpool_limits

    _cancel(cancel)
    nc = prepared['cells']
    e0, cap, src = [list(map(L._binary, values)) for values in (old, capacity, source)]
    delta, absolute_target = L._binary(dt), Q(target)
    load = [e+delta*s for e, s in zip(e0, src, strict=True)]
    loaded = load[:]
    for row in prepared['rows']:
        if row['kind'] == 'power':
            loaded[row['owners'][0][0]] -= delta*Q(prepared['boundary'][row['face_id']][1])
    loaded = [value/c for value, c in zip(loaded, cap, strict=True)]
    walls = [Q(value) for kind, value in prepared['boundary'].values() if kind == 'temperature']
    lower, upper = min(loaded+walls), max(loaded+walls)
    constant = lower == upper
    uniform = _uniform_cells(prepared, loaded) if closed else None
    _cancel(cancel)
    if constant:
        ledger_plan = _admit_ledger(workspace, prepared, old, capacity, dt, source, target,
            budget, constant_lower=lower, cancel=cancel, observe=observe)
        energy = [c*lower for c in cap]
        diagnostics = dict(refinements=0, residual='0', exact_constant_path=True)
    else:
        rows = singleton_rows(prepared, cancel=cancel)
        _observe(observe, 'low-singletons-ready')
        witness = dict(kind='EXACT_LOW_COEFFICIENT_SINGLETONS', geometry_id=prepared['geometry_id'],
                       original_face_order_preserved=True, native_origin_bound=False)
        assembly_plan = ENDPOINT_INVENTORY.derive(rows, nc, prepared['boundary'],
            witness=witness, budget=budget, cancel=cancel)
        assembly = workspace.stack.enter_context(M.assemble(rows, nc, prepared['boundary'],
            witness=witness, budget=budget,
            inventory=assembly_plan.inventory, cancel=cancel))
        rounded = assembly.rounded_system(prepared['boundary'], cancel=cancel)
        _settle(assembly, (assembly.value, rounded), cancel)
        _observe(observe, 'low-rounded-system-ready')
        # This is the same binary64 input conversion used by the frozen core.
        # Snapshot storage is covered by the already admitted ledger workspace.
        old64, capacity64, source64 = (tuple(map(float, values)) for values in (old, capacity, source))
        dt64 = float(dt)
        sparse_plan = INVENTORY.derive(rounded, old64, capacity64, dt64, source64,
            prepared['boundary'], str(target), budget=budget, cancel=cancel)
        with threadpool_limits(1):
            fallback = None
            try:
                solved = workspace.stack.enter_context(P.solve_rounded(rounded, old64, capacity64, dt64, source64,
                    prepared['boundary'], str(target), budget=budget, inventory=sparse_plan.inventory,
                    cancel=cancel, observe=observe))
            except ValueError as error:
                if type(error) is not ValueError or str(error) != 'High predictor failed unchanged algebraic residual target':
                    raise
                # Release r1's escaping workspace and frames before r2 runs on the same budget.
                from atlas_shared.execution.budgets import _drop_preserved_workspaces
                _drop_preserved_workspaces(error)
                fallback = error
            if fallback is not None:
                # binary64 factorisation lost the residual (cancellation on sliver cells). The MPFR512 core
                # the high predictor uses solves the same rounded system to the same unchanged target.
                from atlas_tectonics._private.integration.heat import mpfr_sparse_core as R2
                from atlas_tectonics._private.integration.heat import stage_lifetime as LIFE
                try:
                    raw_solved = workspace.stack.enter_context(R2.solve_rounded(rounded, old64, capacity64, dt64, source64,
                        prepared['boundary'], str(target), budget=budget, cancel=cancel, observe=observe,
                        plan=sparse_plan))
                except BaseException as refused:
                    # r1's failure stays the recorded reason this solve was attempted at all.
                    if refused.__cause__ is None:
                        refused.__cause__ = fallback
                    raise
                solved = workspace.stack.enter_context(LIFE.compact(raw_solved, budget=budget, cancelled=cancel,
                    category='heat-sparse-decimal-private'))
                raw_solved = None
        state = solved.value
        _solves[0] += 1
        _solves[1] += fallback is not None
        if fallback is None:
            _settle(solved, state, cancel)
        if uniform is not None:
            state = dict(state, energy=[c*t if same else e for e, c, t, same in
                                        zip(state['energy'], cap, loaded, uniform, strict=True)])
        ledger_plan = _admit_ledger(workspace, prepared, old, capacity, dt, source, target,
            budget, returned=state, cancel=cancel, observe=observe)
        energy = list(map(Q, state['energy']))
        diagnostics = {key: state[key] for key in ('refinements', 'residual',
                       'symmetric_part_minimum_eigenvalue', 'minimum_real_eigenvalue')}
        diagnostics['exact_constant_path'] = False
        # True: the binary64 core failed the residual target and the MPFR512 core produced this answer.
        diagnostics['low_r1_residual_fallback'] = fallback is not None
        diagnostics['sparse_backend'] = state['sparse_diagnostics']
        diagnostics['assembly_inventory'] = dict(derived_from_owned_inputs=True,
            input_bytes=assembly_plan.inventory.input_bytes, work_bytes=assembly_plan.inventory.work_bytes,
            result_bytes=assembly_plan.inventory.result_bytes, allocator_or_rss_bound=False,
            whole_method_admission=False)
        diagnostics['sparse_inventory'] = dict(derived_from_immutable_inputs=True,
            # The decimal plan is common to both cores; r2's ordering and factor leases are in sparse_backend's own figures.
            core='binary64-r1' if fallback is None else 'mpfr512-r2',
            input_bytes=sparse_plan.inventory.input_bytes, work_bytes=sparse_plan.inventory.work_bytes,
            result_bytes=sparse_plan.inventory.result_bytes, allocator_or_rss_bound=False,
            whole_method_admission=False)
    diagnostics['ledger_inventory'] = dict(derived_in_two_stages=True,
        input_bytes=ledger_plan.inventory.input_bytes, work_bytes=ledger_plan.inventory.work_bytes,
        result_bytes=ledger_plan.inventory.result_bytes, allocator_or_rss_bound=False,
        whole_method_admission=False)
    _cancel(cancel)
    temperature = [e/c for e, c in zip(energy, cap, strict=True)]
    _observe(observe, 'low-before-physical-ledger')
    # Keep exact=None on the GMP route so L.ledger does not retain the per-face mpq list.
    exact = [] if A.exact_library() is None else None
    raw, faces = L.ledger(prepared, temperature, delta, cancel=cancel, exact=exact)
    flux = _flux(faces, exact, nc, cancel) if exact is not None else _flux_grouped(prepared, temperature, delta, cancel)
    del exact
    balance = _residual(energy, load, flux)
    if any(abs(value) > absolute_target for value in balance):    # the max test, without comparing residuals to each other
        raise ValueError('Reconstructed physical ledger failed unchanged algebraic target')
    _cancel(cancel)
    public_energy = list(map(float, energy))
    public_temperature = [e/float(c) for e, c in zip(public_energy, cap, strict=True)]
    if not all(c*lower <= e <= c*upper for e, c in zip(energy, cap, strict=True)):
        raise ValueError('Exact low stock/capacity outside exact loaded bounds; no clipping')
    # Exact containment implies the projected public enclosure (PUBLIC.enclosed); finiteness is what is left.
    if not all(map(math.isfinite, public_temperature)):
        raise ValueError('Actual public stock/capacity outside exact loaded bounds; no clipping')
    public_exact = list(map(Q, public_energy))    # o1 (C18): one exact conversion, read-only below
    public_balance = _residual(public_exact, load, flux)
    source_energy = delta*sum(src)
    global_balance = A.paired_global_balance(public_exact, load, faces, cancel=cancel)
    outward = Q(global_balance['outward'])
    scale = max(sum(map(abs, e0)), sum(map(abs, public_exact)), abs(source_energy), abs(outward))
    relative = Q(abs(global_balance['total']))/scale if scale else Q(0)
    if relative > PUBLIC_GLOBAL_GATE:
        raise ValueError('Actual public stock ledger failed existing global heat gate')
    _cancel(cancel)
    _observe(observe, 'low-ledger-accepted')
    return dict({} if uniform is None else dict(uniform_cells=uniform), staging=dict(native_origin_bound=False, production_resource_admitted=False,
            inventory_coverage_certified=False, production_acceptance=False,
            retained_owner_required=True), energy=energy, temperature=np.asarray(public_temperature),
        absolute_temperature=np.asarray(public_temperature), public_energy=public_energy,
        exact_temperature=temperature, loaded_temperature=loaded, bounds_exact=(lower, upper),
        raw=raw, faces=faces, residual_exact=balance, public_residual_exact=public_balance,
        exact_bounds_pass=True, public_bounds_pass=True, public_global_relative=float(relative),
        public_global_gate_pass=True, exact_pair_defect=Q(0), source_energy=source_energy,
        outward_boundary_energy=outward, diagnostics=diagnostics,
        evidence=dict(absolute_target_decimal=str(target), raw_outward_energy_decimal=raw,
                      energy_exact=energy[:], physical_face_ids=prepared['face_ids'],
                      exact_values='Fraction objects in memory; explicit rational_hex for persistence',
                      global_sum='Exact paired stock/source/exterior-transfer identity; per-cell audits retained',
                      target_preserved=True, method='private:standalone-linear-positive-physical-face-low-r3'))



def _admit_ledger(workspace, prepared, old, capacity, dt, source, target, budget,
                  *, returned=None, constant_lower=None, cancel, observe):
    from atlas_tectonics._private.integration.heat import gmp_resources as resources
    plan_owner = workspace.stack.enter_context(LEDGER_INVENTORY.admit_ledger(
        prepared, old, capacity, dt, source, target,
        budget=budget, returned=returned, constant_lower=constant_lower, cancel=cancel))
    plan = plan_owner.value
    _settle(plan_owner, plan, cancel)
    _observe(observe, 'low-ledger-inventory-ready')
    workspace.stack.enter_context(resources.OwnedWorkspace(budget, plan.inventory.total(),
        category='heat-low-exact-ledger-private', cancelled=cancel))
    _observe(observe, 'low-ledger-workspace-admitted')
    return plan

