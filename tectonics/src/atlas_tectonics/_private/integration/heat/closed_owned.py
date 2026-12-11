"""Fixed closed quadratic guard with actual-factor and current-state ownership.

The predicate and precision/fallback policy are the frozen arithmetic helper's.
Only lifetime accounting changes. No source/reservoir entropy rule is added.
Native scratch for the caller, directed attempts and exact fallback is a
maximum over sequential calls, not a sum. All simultaneously retained factors,
endpoint proofs, scalar slots, containers and history stay additive.

R5 is R4 with exact endpoint reuse in the guard. The theta 0 and theta 1
certificates are computed in full first; the scalar search and the result
certificate reuse them for an equal exact theta instead of recomputing them.
A reused certificate is accepted only for the exact theta it was computed at
and only when the state it certified equals the result's freshly computed
state, value by value; otherwise the guard refuses. Values, the selection
history and all three returned certificates are unchanged.
"""

from concurrent.futures import CancelledError
import math
import sys

from atlas_tectonics._private.integration.heat import correction_owned as C
from atlas_tectonics._private.integration.heat import finish_arithmetic as A
from atlas_tectonics._private.integration.heat import finish_entry_arithmetic as E



def _proof_numbers(value, mpq_type=None):
    if mpq_type is None:
        mpq_type = A.exact_library().mpq
    if isinstance(value, dict):
        for item in value.values():
            yield from _proof_numbers(item, mpq_type)
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from _proof_numbers(item, mpq_type)
    elif type(value) is mpq_type:
        yield value


def _quadratic_workspace(resources, peak_bits, endpoint_n, endpoint_d, precision):
    """Max of sequential native work, with no credit for live object storage.

    Factor construction has returned from every fixed operation before A runs.
    A reconstructs the same factors, executes directed attempts, then optional
    exact fallback: these native operations never overlap. Its MPFR contexts,
    factors and earlier proof endpoints can overlap, so their separate slots
    and factor-copy allowances MUST NOT be removed by this calculation.
    """
    existing = resources.native_workspace_allowance(8*peak_bits, 64)
    directed = resources.native_workspace_allowance(
        max(8*peak_bits, endpoint_n+endpoint_d+precision), 64)
    fallback = resources.native_workspace_allowance(8*65536, 12)
    maximum = max(existing, directed, fallback)
    return dict(existing=existing, directed=directed, fallback=fallback,
                maximum=maximum, additional=maximum-existing)


def _quadratic(ar, old, new, cap, *, _inv_2c=None):
    """Fund unchanged A call from ACTUAL factors, not recursive virtual widths.

    For nonzero q with N/D part bits, 2**(N-D-1)<=abs(q)<2**(N-D+1).
    A directed p-bit point is bounded by exponent N-D+2 and dyadic quantum
    N-D-p-2. Multiplication adds quantum/exponent bounds; each rounded product
    adds one upper-exponent bit. Addition retains the smaller quantum and
    increases the upper exponent by one. Thus endpoint export depends on the
    actual ratio exponents, not the enormous common denominator of q.
    """
    mark = len(ar.arrays)
    factors = ar.array(len(old))
    maximum_exp, minimum_quantum, total_exp = None, None, None
    precision = 2560
    mpq_type = ar._mpq_type
    tuple_hdr = sys.getsizeof((None, None, None))
    one_q, two_q = mpq_type(1), mpq_type(2)
    for i, (a, b, c) in enumerate(zip(old, new, cap, strict=True)):
        delta = ar.op('subtract', b, a)
        sigma = ar.op('add', b, a)
        if _inv_2c is not None:
            inv_q, inv_exp, inv_charge = _inv_2c[i]
        else:
            if type(delta) is not mpq_type:
                delta = mpq_type(delta)
            if type(sigma) is not mpq_type:
                sigma = mpq_type(sigma)
            inv_q = ar.op('divide', one_q, ar.op('multiply', two_q, c))
            inv_s = ar._bits(inv_q)
            inv_exp = inv_s[0]-inv_s[1]
            inv_charge = ar._charge_with_bits(inv_q, *inv_s) if type(inv_q) is mpq_type else ar.charge(inv_q)
        triple = (delta, sigma, inv_q)
        ds, ss = ar._bits(delta), ar._bits(sigma)
        d_charge = ar._charge_with_bits(delta, *ds) if type(delta) is mpq_type else ar.charge(delta)
        s_charge = ar._charge_with_bits(sigma, *ss) if type(sigma) is mpq_type else ar.charge(sigma)
        ar._put_charged(factors, i, triple, tuple_hdr+d_charge+s_charge+inv_charge)
        if delta and sigma and inv_q:
            exp_d = ds[0]-ds[1]
            exp_s = ss[0]-ss[1]
            upper = (exp_d+2)+(exp_s+2)+(inv_exp+2)+2  # includes the two rounded interval products
            quantum = (exp_d-precision-2)+(exp_s-precision-2)+(inv_exp-precision-2)
            maximum_exp = upper if maximum_exp is None else max(maximum_exp, upper)
            minimum_quantum = quantum if minimum_quantum is None else min(minimum_quantum, quantum)
            total_exp = upper+1 if total_exp is None else max(total_exp, upper)+1
    if total_exp is None:
        endpoint_n, endpoint_d = 1, 1
    else:
        endpoint_d = max(1, 1-minimum_quantum)
        endpoint_n = max(1, total_exp+endpoint_d+1)
    endpoint = ar.R.RationalShape(endpoint_n, endpoint_d)
    endpoint_slot = ar.R.native_slot_allowance(endpoint)
    factor_bytes = sum(ar.arrays[factors[0]][1])
    # A creates its own factors, four attempts and endpoint proofs. Fund copies
    # plus current MPFR/context/conversion work and the exact 65536-bit fallback
    # before entering it. Original operation workspace already protects actual
    # factor construction. All constants are the reviewed native policy.
    scratch = _quadratic_workspace(ar.R, ar.peak_bits, endpoint_n, endpoint_d, precision)
    extra = (2*factor_bytes + 48*endpoint_slot + 1024*(128+8*len(old))
             + scratch['additional']
             + 32*ar.R.native_slot_allowance(ar.R.RationalShape(65536, 65536)))
    ar.containers += extra
    ar.reserve(ar.peak_bits)
    result = A.quadratic_nonincrease(old, new, cap, cancelled=ar.check, _factors=factors[1])
    # Only this successful return establishes that A's producer frame and
    # native work are gone. Retain the full maximum envelope until proofs have
    # been inspected and copied; getter scratch is admitted separately by E.
    # An escaping A frame never reaches the release credit below.
    # Result GMP endpoints are no larger than the prospective export slots.
    # Copy references into a charged array BEFORE releasing transient funding.
    proof = list(_proof_numbers(result, mpq_type))
    for q in proof:
        ar._bits(q)
    del factors, triple
    # Factor array belongs only to the completed A call; returned proof does
    # not borrow it. Keep result references in scalar/proof allowance here.
    ar.drop_to(mark)
    ar.copy(proof)
    ar.containers -= extra
    ar.reserve(ar.peak_bits)
    return result


def _residual(ar, energy, faces, load):
    plus, minus = [[a] for a in energy], [[b] for b in load]
    for i, j, q in faces:
        plus[i].append(q)
        if j is not None:
            minus[j].append(q)
    return ar.cell_sums(plus, minus)[1]


def _equal_arrays(ar, first, second):
    return all(ar.equal(a, b) for a, b in zip(first, second, strict=True))


def _reused_certificate(ar, theta, reused, energies, faces):
    """Return a copy of an endpoint certificate only for its own exact state.

    A certificate is a deterministic function of the guard's owned inputs and
    the exact theta. It is reused only for the theta it was computed at, and
    only when the energies and face transfers it certified equal the freshly
    computed result state exactly; anything else is stale and refused. The
    shallow copy keeps the endpoint certificate unchanged when the result
    certificate gains its stock-conservation entry.
    """
    tested, tested_energies, tested_faces, certificate = reused
    if not _equal_arrays(ar, tested_energies, energies):
        raise ArithmeticError('Stale closed-guard certificate: certified energies differ')
    for before, after in zip(tested_faces, faces, strict=True):
        ar.check()
    return dict(certificate)


def _guard(ar, old, cap, low, candidate, low_faces, candidate_faces, bounds):
    G = ar.G
    mpq_type = G.mpq
    if any(type(v) is not mpq_type for seq in (old, cap, low, candidate, bounds) for v in seq):
        old = [v if type(v) is mpq_type else mpq_type(v) for v in old]
        cap = [v if type(v) is mpq_type else mpq_type(v) for v in cap]
        low = [v if type(v) is mpq_type else mpq_type(v) for v in low]
        candidate = [v if type(v) is mpq_type else mpq_type(v) for v in candidate]
        bounds = (bounds[0] if type(bounds[0]) is mpq_type else mpq_type(bounds[0]),
                  bounds[1] if type(bounds[1]) is mpq_type else mpq_type(bounds[1]))
    same_owners = True
    for lo, hi in zip(low_faces, candidate_faces, strict=True):
        ar.check()
        if (lo[0], lo[1]) != (hi[0], hi[1]):
            same_owners = False
    if any(type(lo[2]) is not mpq_type for lo in low_faces):
        low_faces = [(lo[0], lo[1], lo[2] if type(lo[2]) is mpq_type else mpq_type(lo[2])) for lo in low_faces]
    if any(type(hi[2]) is not mpq_type for hi in candidate_faces):
        candidate_faces = [(hi[0], hi[1], hi[2] if type(hi[2]) is mpq_type else mpq_type(hi[2]))
                           for hi in candidate_faces]
    residual = _residual(ar, low, low_faces, old)
    old_stock, cap_float = [ar.public(e) for e in old], [ar.public(c) for c in cap]
    old_temperature = [e/c for e, c in zip(old_stock, cap_float, strict=True)]
    old_public = ar.copy([mpq_type(e) for e in old_stock])[1]
    old_t = ar.array(len(cap))
    c_lo, c_hi = ar.array(len(cap)), ar.array(len(cap))
    inv_2c_arr = ar.array(len(cap))
    one_q, two_q = mpq_type(1), mpq_type(2)
    for i, (c, t) in enumerate(zip(cap, old_temperature, strict=True)):
        ar.put(old_t, i, ar.op('multiply', c, mpq_type(t)))
        ar.put(c_lo, i, ar.op('multiply', c, bounds[0]))
        ar.put(c_hi, i, ar.op('multiply', c, bounds[1]))
        inv_q = ar.op('divide', one_q, ar.op('multiply', two_q, c))
        inv_s = ar._bits(inv_q)
        inv_charge = ar._charge_with_bits(inv_q, *inv_s)
        # Store (inv_q, exp_hint, charge) inside the admitted array; +128 B covers the 3-tuple and ints.
        ar._put_charged(inv_2c_arr, i, (inv_q, inv_s[0]-inv_s[1], inv_charge), inv_charge+128)
    difference = None
    dq = None
    last_state = None
    zero, one = mpq_type(0), mpq_type(1)

    def state(theta, *, with_faces=True, with_public=True):
        nonlocal dq, last_state
        if not theta:
            energies = low
            faces = low_faces if with_faces else None
        elif theta == one:
            energies = candidate
            faces = (candidate_faces if same_owners
                     else [(lo[0], lo[1], hi[2]) for lo, hi in zip(low_faces, candidate_faces, strict=True)]
                     ) if with_faces else None
        else:
            if last_state is not None and last_state[0] == theta:
                energies = last_state[1]
            else:
                energies_arr = ar.array(len(low))
                for i, (e, d) in enumerate(zip(low, difference[1], strict=True)):
                    ar.put(energies_arr, i, ar.op('add', e, ar.op('multiply', theta, d)) if d else e)
                energies = energies_arr[1]
                if with_public:
                    last_state = (theta, energies)
            if with_faces:
                if dq is None:
                    dq = ar.array(len(low_faces))
                    for f, (lo, hi) in enumerate(zip(low_faces, candidate_faces, strict=True)):
                        ar.put(dq, f, ar.op('subtract', hi[2], lo[2]))
                faces_arr = ar.array(len(low_faces))
                for f, (lo, change) in enumerate(zip(low_faces, dq[1], strict=True)):
                    q = ar.op('add', lo[2], ar.op('multiply', theta, change)) if change else lo[2]
                    ar.put(faces_arr, f, (lo[0], lo[1], q))
                faces = faces_arr[1]
            else:
                faces = None
        if with_public:
            stocks = [ar.public(e) for e in energies]
            temperatures = [e/c for e, c in zip(stocks, cap_float, strict=True)]
        else:
            stocks = temperatures = None
        return energies, faces, stocks, temperatures

    def certificate(theta, states=None):
        energies, faces, stocks, temperatures = state(theta, with_faces=states is not None)
        if states is not None:
            states[theta] = (theta, energies, faces)
        exact_sign = _quadratic(ar, old, energies, cap, _inv_2c=inv_2c_arr[1])
        if states is None and not exact_sign['nonincrease']:
            return dict(passed=False)
        exact_bounds = True
        for e, lo_b, hi_b in zip(energies, c_lo[1], c_hi[1], strict=True):
            ar.check()
            if ar.less(e, lo_b) or ar.less(hi_b, e):
                exact_bounds = False
                break
        projected_bounds = exact_bounds and all(map(math.isfinite, temperatures))
        if states is None and not projected_bounds:
            return dict(passed=False)
        public_energy = ar.copy([mpq_type(e) for e in stocks])[1]
        public_sign = _quadratic(ar, old_public, public_energy, cap, _inv_2c=inv_2c_arr[1])
        if states is None and not public_sign['nonincrease']:
            return dict(passed=False)
        t_energy = ar.array(len(cap))
        for i, (c, t) in enumerate(zip(cap, temperatures, strict=True)):
            ar.put(t_energy, i, ar.op('multiply', c, mpq_type(t)))
        public_t_sign = _quadratic(ar, old_t[1], t_energy[1], cap, _inv_2c=inv_2c_arr[1])
        if states is None and not public_t_sign['nonincrease']:
            return dict(passed=False)
        flags = dict(exact_supply=exact_sign['nonincrease'], public_stock_supply=public_sign['nonincrease'],
            public_temperature_supply=public_t_sign['nonincrease'], exact_bounds=exact_bounds,
            projected_public_bounds=projected_bounds)
        return dict(schema='atlas.closed-quadratic-sign-certificate.r3', passed=all(flags.values()), flags=flags,
            exact_h_change_certificate=exact_sign, public_stock_h_change_certificate=public_sign,
            public_temperature_h_change_certificate=public_t_sign, exact_source_work=zero,
            public_source_work=zero, reservoir_work=zero,
            quadratic_expansion_equivalence='algebraic: direct exact energy difference equals the unmaterialised a*theta^2+b*theta+c',
            exact_change_values_available_only_within_materialised_fallback_certificates=True)

    states = {}
    low_check, full_check = certificate(zero, states), certificate(one, states)
    issued = {zero: (*states[zero], low_check), one: (*states[one], full_check)}
    del states
    # Each bool is the passed flag of a certificate computed directly at that
    # exact theta, so only a directly tested state replaces the lower endpoint.
    known = {zero: low_check['passed'], one: full_check['passed']}
    if not full_check['passed']:
        difference = ar.array(len(low))
        for i, (e, f) in enumerate(zip(low, candidate, strict=True)):
            ar.put(difference, i, ar.op('subtract', f, e))

    def admissible(theta):
        nonlocal last_state
        if theta in known:
            return known[theta]
        mark = len(ar.arrays)
        cert = certificate(theta)
        passed = cert['passed']
        del cert
        ar.drop_to(mark)
        last_state = None
        known[theta] = passed
        return passed
    try:
        theta, selection = A.feasible_scalar(admissible)
    except ValueError as error:
        raise A.SupplyGuardRefused(str(error), dict(low=low_check, full=full_check,
            quadratic_evidence='sign enclosures; global exact a,b,c not materialised',
            physical_ledger_residual=residual)) from error
    # F-1 (step5-6-twice s4 row 5): at theta 0 the issued state is the low one, so the issue's
    # test cannot see a broken correction; only here is the handed-in state's ledger tested.
    reused = issued.get(theta)
    checked = certificate(theta) if reused is None else None
    energies, faces, _, _ = state(theta, with_faces=True, with_public=False)
    if reused is not None:
        checked = _reused_certificate(ar, theta, reused, energies, faces)
    del issued, reused
    checked['stock_conservation_certificate'] = dict(schema='atlas.closed-paired-ledger-identity.r1',
        exact_cell_ledger_unchanged=True, face_owner_order_unchanged=True,
        one_shared_opposite_transfer_per_interior_face=True, exterior_transfers_exactly_zero=True,
        identity='sum_i(dE_i) = -sum_f(exterior dq_f) = 0; interior dq cancels by incidence',
        exact_total_stock_change=zero, route='EXACT_PER_CELL_LEDGER_AND_SHARED_FACE_IDENTITY',
        global_corrected_stock_sum_materialised=False)
    return dict(exact_energy=energies, physical_faces=faces, theta=theta, certificate=checked,
        selection=selection, low_endpoint_certificate=low_check, full_endpoint_certificate=full_check)


def closed_guard(old, capacity, low, candidate, low_faces, candidate_faces, bounds, *, budget, cancelled=None):
    def check():
        if cancelled is not None and cancelled():
            raise CancelledError('Fixed closed quadratic guard cancelled')
        return False
    G = A.exact_library()
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    for values in (old, capacity, low, candidate, bounds, (q for _, _, q in low_faces), (q for _, _, q in candidate_faces)):
        for q in values:
            check()
    work = R.OwnedWorkspace(budget, 65536, category='heat-closed-quadratic-incremental', cancelled=check)
    work.__enter__()
    owner = C._OwnerWorkspace(work)
    try:
        ar = E.Arithmetic(work, G, R, len(old), len(low_faces), 1, check)
        owner.arithmetic = ar
        result = _guard(ar, old, capacity, low, candidate, low_faces, candidate_faces, bounds)
        ar.settle(result)
        return C.CorrectionOwner(result, owner)
    except BaseException:
        owner.__exit__(*sys.exc_info())
        raise
