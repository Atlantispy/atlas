"""Fixed exact FCT/public-bound correction with incremental owned admission.

Only this numerical route is supported: no supplied arithmetic callback or
saved result is admitted. Actual live array entries have individual GMP sizes;
the largest operand is used only for 64 current scalar/getter/product slots,
not multiplied across every cell. Reserve unreduced operation growth BEFORE
each call. Array replacement settles after dropping that array's old reference.
The private owner retains arrays, scratch and failed frames; no native origin,
allocator/RSS theorem or whole-method admission is asserted.
"""

from concurrent.futures import CancelledError
import math
import sys

from atlas_tectonics._private.integration.heat import finish_arithmetic as A
from atlas_tectonics._private.integration.heat import public_float as PUBLIC
from atlas_tectonics._private.integration.heat.decimal_sparse_core import OwnedSolve



class _OwnerWorkspace:
    """Drop owned arrays before release; retain them with escaping frames."""
    def __init__(self, workspace):
        self.workspace, self.arithmetic = workspace, None

    def __exit__(self, kind, error, traceback):
        if error is None:
            if self.arithmetic is not None:
                self.arithmetic.arrays.clear()
            self.arithmetic = None
        # On error this wrapper's frame keeps arithmetic and arrays alive.
        return self.workspace.__exit__(kind, error, traceback)


class CorrectionOwner(OwnedSolve):
    @property
    def inventory(self):
        self.value
        ar = self._workspace.arithmetic
        return dict(route='FIXED_EXACT_OPERATIONS_WITH_ACTUAL_LIVE_ARRAY_WIDTHS',
            operations=ar.operations, retained_array_bytes=ar.live,
            scalar_peak_bits=ar.peak_bits, scalar_slots=64,
            reserved_bytes=ar.workspace.lease.count,
            allocator_or_rss_bound=False, native_origin_bound=False)


class _Arithmetic:
    """Internal fixed-route arrays and at most 64 current exact temporaries."""
    def __init__(self, workspace, gmp, resources, n, f, initial_bits, check, *, extra_fixed_bytes=0):
        self.workspace, self.G, self.R, self.check = workspace, gmp, resources, check
        self.arrays, self.live, self.peak_bits, self.operations = [], 0, 1, 0
        # Counts cover array values/count vectors, indices, floats, six bound
        # checks, corrections/evidence, and 66 scalar-history dictionaries.
        # This is the existing conservative 1024-byte container-unit policy.
        self.containers = 1024*(512+32*n+32*f)+extra_fixed_bytes
        self.history = 70*resources.native_slot_allowance(resources.RationalShape(65, 65))
        self._fixed_peak = None
        self._getter_reserved = 0
        self._mpq_type = gmp.mpq
        self._fast_policy = hasattr(resources, '_installed_policy') and hasattr(resources, 'native_slot_bytes')
        if self._fast_policy:
            resources._installed_policy()
        self._fast_shape = type(self).shape is _Arithmetic.shape
        self.reserve(initial_bits)

    def reserve(self, bits):
        self.check()
        peak = max(self.peak_bits, bits, 1)
        if peak != self._fixed_peak:
            # The allowances are pure functions of peak; a put reserves twice at one peak.
            slot = (self.R.native_slot_bytes(peak, peak) if self._fast_policy
                    else self.R.native_slot_allowance(self.R.RationalShape(peak, peak)))
            self._fixed = 64*slot+self.R.native_workspace_allowance(8*peak, 64)
            self._fixed_peak = peak
        amount = self.containers+self.history+self.live+self._fixed+self._getter_reserved
        self.workspace.resize_before_allocation_or_after_drop(amount)
        self.peak_bits = peak

    def settle(self, retained=None):
        # The fixed numerical producer frame is gone before this is called.
        # When a fixed producer supplies its complete returned graph, retain
        # each ACTUAL immutable GMP object once by identity, including objects
        # referenced only by dictionaries/proofs. This is not value equality
        # deduplication or an assumption about caller sharing. Fund the new
        # reference vector while all old arrays remain alive; only then drop
        # private scratch arrays. No arbitrary callback is invoked here.
        if retained is not None:
            known, pending, rationals = set(), [retained], []
            while pending:
                self.check()
                value = pending.pop()
                key = id(value)
                if key in known:
                    continue
                known.add(key)
                if type(value) is self._mpq_type:
                    rationals.append(value)
                elif type(value) is dict:
                    pending.extend(value.values())
                elif type(value) in (tuple, list):
                    pending.extend(value)
            result = self.copy(rationals)
            kept = self.arrays[result[0]]
            self.arrays[:] = [kept]
            self.live = sum(kept[1])
            del result, kept, rationals, known, pending, value
        # Current scalar/native workspace no longer exists after the fixed
        # producer frame is gone. Exception paths never take this return credit.
        self.check()
        self._getter_reserved = 0
        self.workspace.resize_before_allocation_or_after_drop(
            self.containers+self.history+self.live)

    def _shape_bits(self, value):
        if type(value) is int:
            return max(1, value.bit_length()), 1
        # Getters fit the already-admitted current scalar envelope, including
        # the shallow-size-derived first envelope before any getter is used.
        return max(1, value.numerator.bit_length()), value.denominator.bit_length()

    def shape(self, value):
        return self.R.RationalShape(*self._shape_bits(value))

    def _bits(self, value):
        if self._fast_shape:
            return self._shape_bits(value)
        s = self.shape(value)
        return s.numerator_bits, s.denominator_bits

    def _charge_with_bits(self, value, n_bits, d_bits):
        slot = (self.R.native_slot_bytes(n_bits, d_bits) if self._fast_policy
                else self.R.native_slot_allowance(self.R.RationalShape(n_bits, d_bits)))
        return max(sys.getsizeof(value), slot)

    def op(self, operation, left, right):
        a, b = self._bits(left)
        c, d = self._bits(right)
        n, den, _ = self.R.growth_bits(operation, a, b, c, d)
        self.reserve(n if n > den else den)
        self.operations += 1
        if operation == 'add':
            return left+right
        if operation == 'subtract':
            return left-right
        if operation == 'multiply':
            return left*right
        return left/right

    def less(self, left, right):
        an, ad = self._bits(left)
        bn, bd = self._bits(right)
        x, y = an+bd, bn+ad
        self.reserve(x if x > y else y)
        self.operations += 1
        return left < right

    def equal(self, left, right):
        an, ad = self._bits(left)
        bn, bd = self._bits(right)
        x, y = an+bd, bn+ad
        self.reserve(x if x > y else y)
        self.operations += 1
        return left == right

    def minimum(self, left, right):
        return left if self.less(left, right) else right

    def neg(self, value):
        n, d = self._bits(value)
        self.reserve(n if n > d else d)
        return -value

    def charge(self, value):
        t = type(value)
        if t is self._mpq_type:
            n_bits, d_bits = self._bits(value)
            return self._charge_with_bits(value, n_bits, d_bits)
        if t is tuple:
            return sys.getsizeof(value)+sum(self.charge(v) for v in value)
        if t in (int, type(None)):
            return sys.getsizeof(value)
        raise TypeError('Only fixed correction array entries supported')

    def array(self, count):
        self.check()
        # Exact array/container maxima were reserved before constructing any.
        values, charges = [None]*count, [0]*count
        self.arrays.append((values, charges))
        return len(self.arrays)-1, values

    def _put_charged(self, array, at, value, size):
        index, values = array
        charges = self.arrays[index][1]
        previous = charges[at]
        # New value is still in the 64-slot scalar envelope until admission.
        # Fund both array references while replacing, then settle the removed
        # reference. Other live aliases are charged in their own array entries.
        self.live += size
        try:
            self.reserve(self.peak_bits)
        except BaseException:
            self.live -= size
            raise
        values[at] = value
        charges[at] = size
        if previous:  # nothing released: the same peak and total were just reserved
            self.live -= previous
            self.reserve(self.peak_bits)

    def put(self, array, at, value):
        self._put_charged(array, at, value, self.charge(value))

    def copy(self, values):
        result = self.array(len(values))
        for at, value in enumerate(values):
            self.put(result, at, value)
        return result

    def cell_sums(self, plus, minus, into=None):
        """Each cell's exact sum(plus[c]) - sum(minus[c]), each list added as a balanced tree.

        An exact sum does not depend on its order, so every value is the running sum's; k terms still
        take k-1 operations, each booked by op from its operands' true shapes. Narrow terms join
        first, so most additions run below the full width. One put a cell, of the final value.
        Every plus list holds at least one term (each caller seeds one).
        """
        result = self.array(len(plus)) if into is None else into
        for at, (terms, taken) in enumerate(zip(plus, minus, strict=True)):
            value = self._tree(terms, 0, len(terms))
            if taken:
                value = self.op('subtract', value, self._tree(taken, 0, len(taken)))
            self.put(result, at, value)
        return result

    def _tree(self, terms, lo, hi):
        """Exact sum of terms[lo:hi], equal to the depth-first binary tree in value and operations (#68).

        Terms sharing an odd denominator part are added as one integer numerator over
        d_odd*2^T first; at most 32 terms per call keep groups plus carry within the
        64-slot scalar envelope.
        """
        count = hi-lo
        if count == 1:
            return terms[lo]
        if count == 2:
            return self.op('add', terms[lo], terms[lo+1])
        if count > 32:
            mid = (lo+hi)//2    # depth first: at most log2(k) partial sums live at once
            return self.op('add', self._tree(terms, lo, mid), self._tree(terms, mid, hi))
        # A getter-charging subclass (finish entry) must read shapes before peak_bits rises.
        shapes = [self._bits(terms[k]) for k in range(lo, hi)]
        self.reserve(max(nb if nb > db else db for nb, db in shapes))
        mpz, mpq, bit_scan1 = self.G.mpz, self.G.mpq, self.G.bit_scan1    # gmpy2 is required (gmp_resources)
        one = mpz(1)
        groups, coalesced = {}, False
        for offset in range(count):
            idx = lo+offset
            q = terms[idx]
            if type(q) is int:
                d_odd, tz = one, 0
            else:
                d = q.denominator
                tz = bit_scan1(d, 0)
                d_odd = d >> tz if tz else d
            item = (idx, tz, shapes[offset][0])
            prev = groups.get(d_odd)
            if prev is None:
                groups[d_odd] = item
            elif type(prev) is tuple:
                coalesced = True
                groups[d_odd] = [max(tz, prev[1]), [prev, item]]
            else:
                prev[0] = max(tz, prev[0])
                prev[1].append(item)
        del shapes
        if not coalesced:
            groups.clear()
            return self._plain(terms, lo, hi)
        # shortcut: an inline binary carry; replace with atlas_shared CarrySum once #114 lands on remake
        carry = []

        def push(value):
            for level, held in enumerate(carry):
                if held is None:
                    carry[level] = value
                    return
                carry[level] = None
                value = self.op('add', held, value)
            carry.append(value)
        group_count = len(groups)
        while groups:
            d_odd, entry = groups.popitem()
            if type(entry) is tuple:
                push(terms[entry[0]])
                continue
            self.check()
            top, items = entry
            width = max(nb+top-tz for _, tz, nb in items)+(len(items)-1).bit_length()
            self.reserve(max(d_odd.bit_length()+top, width))
            numerator, whole = mpz(0), top == 0 and d_odd == one
            for idx, tz, _ in items:
                q = terms[idx]
                if type(q) is int:
                    n = mpz(q)
                else:
                    whole = False
                    n = q.numerator
                numerator += n << (top-tz) if tz != top else n
            push(int(numerator) if whole else mpq(numerator, d_odd << top if top else d_odd))
            del numerator
        live = [held for held in carry if held is not None]
        carry.clear()
        value = self._plain(live, 0, len(live))
        self.operations += (count-1)-(group_count-1)    # the binary tree's count; group_count-1 adds were made
        return value

    def _plain(self, terms, lo, hi):
        if hi-lo == 1:
            return terms[lo]
        mid = (lo+hi)//2    # depth first: at most log2(k) partial sums live at once
        return self.op('add', self._plain(terms, lo, mid), self._plain(terms, mid, hi))

    def drop_to(self, mark):
        # Only used after predicate-local arrays have been explicitly deleted;
        # the known predicate returns a bool, never a borrowed numeric value.
        freed = sum(sum(item[1]) for item in self.arrays[mark:])
        del self.arrays[mark:]
        self.live -= freed
        self.reserve(self.peak_bits)

    def public(self, value):
        n, d = self._bits(value)
        self.reserve(max(n, d, 1075))
        return PUBLIC.public_float(value)

    def bounds(self, energy, cap, bounds):
        exact = True
        for e, c in zip(energy, cap, strict=True):
            self.check()
            if self.less(e, self.op('multiply', c, bounds[0])) or self.less(self.op('multiply', c, bounds[1]), e):
                exact = False
                break
        stocks = [self.public(e) for e in energy]
        temperatures = [e/self.public(c) for e, c in zip(stocks, cap, strict=True)]
        # Exact containment implies the projected public enclosure (PUBLIC.enclosed); finiteness is what is left.
        public = exact and all(map(math.isfinite, temperatures))
        return dict(exact_pass=exact, actual_public_pass=public,
                    enthalpy_j=stocks, temperature_k=temperatures)

    def residual(self, energy, faces):
        plus, minus = [[e] for e in energy], [[] for _ in energy]
        for i, j, amount in faces:
            plus[i].append(amount)
            if j is not None:
                minus[j].append(amount)
        return self.cell_sums(plus, minus)


def _public_guard(ar, low, candidate, cap, lo_faces, faces, alphas, bounds, *, candidate_check=None):
    final = ar.bounds(candidate, cap, bounds) if candidate_check is None else candidate_check
    if final['actual_public_pass']:
        return candidate, faces, alphas, final, None
    low_check = ar.bounds(low, cap, bounds)
    if not low_check['exact_pass'] or not low_check['actual_public_pass']:
        raise ValueError('Low endpoint fails exact or actual public bounds')
    difference = ar.array(len(low))
    for i, (e, l) in enumerate(zip(candidate, low, strict=True)):
        ar.put(difference, i, ar.op('subtract', e, l))
    failing = []
    for i, t in enumerate(final['temperature_k']):
        ar.check()
        if (not math.isfinite(t) or ar.less(candidate[i], ar.op('multiply', cap[i], bounds[0]))
                or ar.less(ar.op('multiply', cap[i], bounds[1]), candidate[i])):
            failing.append(i)
    sel_lo, sel_hi = ar.array(len(failing)), ar.array(len(failing))
    sel_cap_f = []
    for pos, i in enumerate(failing):
        c = cap[i]
        ar.put(sel_lo, pos, ar.op('multiply', c, bounds[0]))
        ar.put(sel_hi, pos, ar.op('multiply', c, bounds[1]))
        sel_cap_f.append(ar.public(c))
    diff_vals, lo_vals, hi_vals = difference[1], sel_lo[1], sel_hi[1]
    def admissible(theta):
        for pos, i in enumerate(failing):
            ar.check()
            v = ar.op('add', low[i], ar.op('multiply', theta, diff_vals[i]))
            if ar.less(v, lo_vals[pos]) or ar.less(hi_vals[pos], v):
                return False
            if not math.isfinite(ar.public(v)/sel_cap_f[pos]):
                return False
        return True
    theta, selection = A.feasible_scalar(admissible)
    corrected, paired, scaled = ar.array(len(low)), ar.array(len(faces)), ar.array(len(alphas))
    for i, value in enumerate(low):
        d = diff_vals[i]
        ar.put(corrected, i, ar.op('add', value, ar.op('multiply', theta, d)) if d else value)
    for f, (before, after) in enumerate(zip(lo_faces, faces, strict=True)):
        q = before[2] if before[2] == after[2] else ar.op('add', before[2], ar.op('multiply', theta, ar.op('subtract', after[2], before[2])))
        ar.put(paired, f, (before[0], before[1], q))
    zero = ar.G.mpq(0)
    for f, alpha in enumerate(alphas):
        ar.put(scaled, f, ar.op('multiply', theta, alpha) if alpha else zero)
    final = ar.bounds(corrected[1], cap, bounds)
    return corrected[1], paired[1], scaled[1], final, dict(
        schema='atlas.conservative-public-rounding-contraction.r1', theta=theta,
        selection=selection, original_bounds=bounds, clipping_used=False, tolerance_changed=False,
        exact_cell_ledger_preserved_by_common_face_scalar=True)


def _share(ar, corrections, alphas):
    """H-6 R-1 (design public-guard-h6-r1 s2, "The share record"): the sum over faces of the final factor times
    |delta| over the sum of |delta|, in doubles: each term rounded once, the sums by math.fsum, so face order cannot
    move it. None when no delta is nonzero as a double. A report figure, recorded, never a stop."""
    kept, total = [], []
    for (_, _, delta), alpha in zip(corrections, alphas, strict=True):
        ar.check()
        size = abs(ar.public(delta))
        if size:
            total.append(size)
            kept.append(ar.public(alpha)*size)
    whole = math.fsum(total)
    return math.fsum(kept)/whole if whole else None


_EDGE_STEPS = 8


def _public_edge(ar, c, edge, bounds, inward, *, fc=None):
    """H-6 (design public-guard-h6-r1 s2): the double nearest the exact edge c*bound, on its inner side
    (inward = -inf for the top edge, +inf for the bottom), whose public temperature passes the check
    bounds() makes, and False. Past _EDGE_STEPS steps: the exact edge (the limiter edge before H-6), and
    True, so the caller counts it (N-1); the guard then contracts as before."""
    d = ar.public(edge)
    if fc is None:
        fc = ar.public(c)
    for _ in range(_EDGE_STEPS+1):
        if math.isfinite(d):
            ar.reserve(max(ar.peak_bits, 1075))
            q = ar.G.mpq(d)
            if not (ar.less(edge, q) if inward < 0 else ar.less(q, edge)):
                t = d/fc
                if math.isfinite(t):
                    ar.reserve(max(ar.peak_bits, 1075))
                    tq = ar.G.mpq(t)
                    if not (ar.less(tq, bounds[0]) or ar.less(bounds[1], tq)):
                        return q, False
        d = math.nextafter(d, inward)
    return edge, True


def _correct(ar, low, cap, low_faces, high_faces, bounds, permitted):
    zero, one = ar.G.mpq(0), ar.G.mpq(1)
    mpq_type = ar._mpq_type
    n, nf = len(low), len(low_faces)
    full_faces, full_alphas, corrections = ar.array(nf), ar.array(nf), ar.array(nf)
    plus, minus = [[e] for e in low], [[] for _ in range(n)]
    for f, ((i, j, lo), (_, _, high)) in enumerate(zip(low_faces, high_faces, strict=True)):
        ar.check()
        allowed = j is not None or f in permitted
        if allowed:
            delta = ar.op('subtract', lo, high)
            if delta:
                plus[i].append(delta)
                if j is not None:
                    minus[j].append(delta)
            face_val = high if type(high) is mpq_type else ar.op('subtract', lo, delta)
            ar.put(corrections, f, (i, j, delta))
            ar.put(full_faces, f, (i, j, face_val))
            ar.put(full_alphas, f, one)
        else:
            face_val = lo if type(lo) is mpq_type else ar.op('subtract', lo, zero)
            ar.put(corrections, f, (i, j, zero))
            ar.put(full_faces, f, (i, j, face_val))
            ar.put(full_alphas, f, zero)
    full = ar.cell_sums(plus, minus)
    del plus, minus
    full_check = ar.bounds(full[1], cap, bounds)
    if full_check['exact_pass'] and full_check['actual_public_pass']:
        energy, faces, alphas = full[1], full_faces[1], full_alphas[1]
        branch, fallbacks = 'COMPLETE_PHYSICAL_CORRECTION_ADMISSIBLE', None
        candidate_check = full_check
    else:
        pos_plus, pos_minus = [[zero] for _ in range(n)], [[] for _ in range(n)]
        neg_plus, neg_minus = [[zero] for _ in range(n)], [[] for _ in range(n)]
        fallbacks = 0
        # The limiter is Zalesak's: S. T. Zalesak, "Fully multidimensional flux-corrected transport algorithms
        # for fluids", J. Comput. Phys. 31, 335-362 (1979). Published there: the per-cell sums of incoming gains
        # and losses, the two ratios, and the smaller of a face's two owners. Ours (H-6): the public-safe edges,
        # the guard's common factor, and the use of this limiter between two conduction schemes at all.
        for i, j, delta in corrections[1]:
            ar.check()
            if not delta:
                continue
            if ar.less(zero, delta):
                pos_plus[i].append(delta)
                if j is not None:
                    neg_minus[j].append(delta)
            else:
                neg_plus[i].append(delta)
                if j is not None:
                    pos_minus[j].append(delta)
        positive = ar.cell_sums(pos_plus, pos_minus)
        negative = ar.cell_sums(neg_plus, neg_minus)
        del pos_plus, pos_minus, neg_plus, neg_minus
        up, down = ar.array(n), ar.array(n)
        for i, (c, e) in enumerate(zip(cap, low, strict=True)):
            bottom, top = ar.op('multiply', c, bounds[0]), ar.op('multiply', c, bounds[1])
            fc = ar.public(c)
            # H-6: public-safe edges, so the limited candidate passes the public check and the guard never contracts.
            top, fell_top = _public_edge(ar, c, top, bounds, -math.inf, fc=fc)
            top = e if ar.less(top, e) else top
            bottom, fell_bottom = _public_edge(ar, c, bottom, bounds, math.inf, fc=fc)
            bottom = ar.minimum(bottom, e)
            fallbacks += fell_top+fell_bottom
            pos_i, neg_i = positive[1][i], negative[1][i]
            ar.put(up, i, ar.minimum(one, ar.op('divide', ar.op('subtract', top, e), pos_i)) if pos_i else one)
            ar.put(down, i, ar.minimum(one, ar.op('divide', ar.op('subtract', bottom, e), neg_i)) if neg_i else one)
        limited_faces, limited_alphas = ar.array(nf), ar.array(nf)
        limited_plus, limited_minus = [[e] for e in low], [[] for _ in range(n)]
        up_vals, down_vals = up[1], down[1]
        for f, ((i, j, delta), (_, _, lo), (_, _, high)) in enumerate(
                zip(corrections[1], low_faces, high_faces, strict=True)):
            ar.check()
            nonnegative = not ar.less(delta, zero)
            alpha = up_vals[i] if nonnegative else down_vals[i]
            if j is not None:
                alpha = ar.minimum(alpha, down_vals[j] if nonnegative else up_vals[j])
            if delta:
                if alpha == one:
                    step = delta
                    face_val = high if type(high) is mpq_type else ar.op('subtract', lo, step)
                else:
                    step = ar.op('multiply', alpha, delta)
                    face_val = ar.op('subtract', lo, step)
                if step:
                    limited_plus[i].append(step)
                    if j is not None:
                        limited_minus[j].append(step)
            else:
                face_val = lo if type(lo) is mpq_type else ar.op('subtract', lo, zero)
            ar.put(limited_faces, f, (i, j, face_val))
            ar.put(limited_alphas, f, alpha)
        limited = ar.cell_sums(limited_plus, limited_minus)
        del limited_plus, limited_minus
        energy, faces, alphas = limited[1], limited_faces[1], limited_alphas[1]
        branch = 'UNCHANGED_SIGNWISE_FCT_FALLBACK'
        candidate_check = None
    energy, faces, alphas, final, guard = _public_guard(
        ar, low, energy, cap, low_faces, faces, alphas, bounds, candidate_check=candidate_check)
    share = _share(ar, corrections[1], alphas)      # R-1: the final factors, after any guard theta
    evidence = dict(branch=branch, unchanged_bounds=bounds, full_candidate=full[1],
        full_candidate_check=full_check, final_check=final, public_rounding_contraction=guard,
        public_edge_fallbacks=fallbacks, surviving_correction_share=share,
        exact_low_ledger_preserved=True, fixed_exterior_transfers_preserved=True,
        one_antisymmetric_transfer_per_physical_face=True,
        full_admission_preserves_all_permitted_high_face_transfers=(
            True if guard is None else all(
                ar.equal(faces[f][2], high_faces[f][2]) for f, (_, j, _) in enumerate(faces)
                if j is not None or f in permitted)
        ) if branch.startswith('COMPLETE') else None,
        no_change_to_reconstruction_or_exact_degree3_moments=True)
    return energy, faces, alphas, evidence


def correct(low, capacity, low_faces, high_faces, bounds, permitted, *, budget, cancelled=None):
    """Owned exact fixed correction; caller retains original input ownership."""
    def check():
        if cancelled is not None and cancelled():
            raise CancelledError('Fixed incremental heat correction cancelled')
        return False
    check()
    G = A.exact_library()
    from atlas_tectonics._private.integration.heat import gmp_resources as R
    n, nf = len(low), len(low_faces)
    largest = 1
    for values in (low, capacity, bounds, (q for _, _, q in low_faces), (q for _, _, q in high_faces)):
        for q in values:
            check()
            largest = max(largest, sys.getsizeof(q))
    workspace = R.OwnedWorkspace(budget, 65536, category='heat-fixed-correction-incremental', cancelled=check)
    workspace.__enter__()
    owner_workspace = _OwnerWorkspace(workspace)
    try:
        ar = _Arithmetic(workspace, G, R, n, nf, 8*largest+64, check)
        owner_workspace.arithmetic = ar
        value = _correct(ar, low, capacity, low_faces, high_faces, bounds, permitted)
        # The fixed numerical frame has returned. Transfer its complete actual
        # result graph to the owner before discarding private scratch arrays.
        ar.settle(value)
        return CorrectionOwner(value, owner_workspace)
    except BaseException:
        owner_workspace.__exit__(*sys.exc_info())
        raise
