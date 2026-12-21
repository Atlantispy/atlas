"""Standalone exact arithmetic needed ONLY by the private heat finisher.

Import is stdlib-only. Computation requests Atlas's ALREADY selected exact
library at method invocation; Python-backend imports work, while a calculation
requiring MPFR explicitly refuses. There is no silent backend switch.

This extraction preserves directed rounding, exact fallback bit ceiling,
correctly rounded Fraction-to-float conversion, 64 feasible scalar refinements
and the shared-face global identity. No solver, geometry, control driver,
native result origin or WorkBudget admission is imported or claimed.
"""

from concurrent.futures import CancelledError
from fractions import Fraction as Q

from atlas_shared.errors import AtlasError
from atlas_shared.exact.exact_arithmetic import tree_sum  # noqa: F401  (re-exported for heat callers)
# The r1/r2 kernels' stock conversion is the one the later finish kernels use.
from atlas_tectonics._private.integration.heat.public_float import public_float  # noqa: F401



def exact_library():
    """Use the native selected backend, never import gmpy2 or select one here."""
    from atlas_tectonics._exact_runtime import selected
    backend = selected.library()
    return backend


def rational(value):
    G = exact_library()
    if G is None:
        if isinstance(value, (tuple, list)):
            return Q(int(value[0]), int(value[1]))
        return Q(value)
    if isinstance(value, G.mpq):
        return value
    if isinstance(value, (tuple, list)):
        return G.mpq(G.mpz(value[0]), G.mpz(value[1]))
    if type(value) is Q and type(value.numerator) is int and type(value.denominator) is int:
        return G.mpq(value)
    value = Q(value)
    return G.mpq(value.numerator, value.denominator)


def feasible_scalar(predicate):
    G = exact_library()
    rat = Q if G is None else G.mpq
    history = []

    def test(theta):
        passed = bool(predicate(theta))
        history.append(dict(theta=theta, passed=passed))
        return passed

    if test(rat(1)):
        return rat(1), dict(status='FULL_CANDIDATE_CERTIFIED', refinements=0,
                              evaluations=history, maximality_claimed=False)
    lower, upper = rat(0), rat(1)
    for _ in range(64):
        middle = (lower+upper)/2
        if test(middle):
            lower = middle
        else:
            upper = middle
    # A7: explicit, so optimised Python cannot strip them; a bare AssertionError, exactly what the former
    # asserts raised, so every caller and record sees the same refusal.
    if upper-lower != rat(1, 2**64):
        raise AssertionError
    if not predicate(lower):
        raise AssertionError
    return lower, dict(status='FEASIBLE_COMMON_SCALAR_CERTIFIED', refinements=64,
        evaluations=history, final_upper=upper, maximality_claimed=False,
        invariant='Only a directly tested feasible state replaces the lower endpoint; no monotonicity premise.')

class UnresolvedQuadraticSign(ArithmeticError, AtlasError):
    """No sign is issued; never reinterpret this refusal as true or false."""
    def __init__(self, message, evidence):
        super().__init__(message)
        self.evidence = evidence

class Unresolved(ArithmeticError, AtlasError):
    """No finite directed enclosure issued."""


class SupplyGuardRefused(ValueError, AtlasError):
    def __init__(self, message, evidence):
        super().__init__(message)
        self.evidence = evidence


def _mul_interval(a0, a1, b0, b1, down_mul, up_mul):
    """Exact directed interval product preserving MPFR rounding modes and traps."""
    if a0 >= 0 and b0 >= 0:
        return down_mul(a0, b0), up_mul(a1, b1)
    if a1 <= 0 and b1 <= 0:
        return down_mul(a1, b1), up_mul(a0, b0)
    if a0 >= 0 and b1 <= 0:
        return down_mul(a1, b0), up_mul(a0, b1)
    if a1 <= 0 and b0 >= 0:
        return down_mul(a0, b1), up_mul(a1, b0)
    return (min(down_mul(a0, b0), down_mul(a0, b1), down_mul(a1, b0), down_mul(a1, b1)),
            max(up_mul(a0, b0), up_mul(a0, b1), up_mul(a1, b0), up_mul(a1, b1)))


class Arithmetic:
    """Explicit contexts prevent dependence on or changes to global precision."""
    def __init__(self, precision, cancelled=None, evidence=None):
        G = exact_library()
        if G is None:
            raise RuntimeError('Selected gmpy2 backend is required for MPFR interval arithmetic')
        self.backend = G
        self.precision = precision
        options = dict(precision=precision, trap_underflow=True, trap_overflow=True,
                       trap_invalid=True, trap_divzero=True, trap_erange=True)
        self.down = G.context(**options, round=G.RoundDown)
        self.up = G.context(**options, round=G.RoundUp)
        self.near = G.context(**options, round=G.RoundToNearest)
        self.cancelled, self.evidence = cancelled, evidence
        self.zero = G.mpfr(0, precision, self.near)
        self.one = G.mpfr(1, precision, self.near)

    def check(self, phase):
        if self.evidence is not None:
            self.evidence['phase'] = phase
        if self.cancelled is not None and self.cancelled():
            raise CancelledError('Interval functional cancelled at '+phase)

    def point(self, q):
        G = self.backend
        self.check('directed-input')
        prec = self.precision
        return G.mpfr(q, prec, self.down), G.mpfr(q, prec, self.up)

    def add(self, a, b):
        self.check('interval-add')
        return self.down.add(a[0], b[0]), self.up.add(a[1], b[1])

    def mul(self, a, b):
        self.check('interval-product')
        return _mul_interval(a[0], a[1], b[0], b[1], self.down.mul, self.up.mul)


def _quadratic_q(value, G=None):
    if G is None:
        G = exact_library()
    try:
        return G.mpq(value)
    except (ValueError, TypeError, OverflowError, ZeroDivisionError) as error:
        raise ValueError('Finite represented rational energies/capacities required') from error

def quadratic_nonincrease(old, new, capacity, *, precisions=(320, 640, 1280, 2560),
                          exact_fallback=True, exact_fallback_bit_limit=65536,
                          cancelled=None, evidence=None, _factors=None):
    """Return a certified boolean for sum(new^2-old^2)/(2*C)<=0, or refuse.

    All three arrays must have the same nonzero length; capacities are positive.
    Fallback bit caps are conservative prospective arithmetic-size checks, NOT
    a physical tolerance. They may refuse an algebraically reducible operation.
    This helper performs no native WorkBudget admission or runtime guarantee.
    """
    G = exact_library()
    if G is None:
        raise RuntimeError('Selected gmpy2 backend is required for MPFR interval arithmetic')

    def check():
        if cancelled is not None and cancelled():
            raise CancelledError('Quadratic sign certification cancelled')

    audit = {} if evidence is None else evidence
    audit.update(schema='atlas.private-quadratic-sign.r1',
        predicate='sum_i((new_i-old_i)*(new_i+old_i)/(2*C_i)) <= 0',
        physical_predicate_changed=False, native_workbudget_admitted=False,
        exact_fallback_bit_limit=exact_fallback_bit_limit, attempts=[], exact_fallback_executed=False)
    mpq_type = G.mpq
    if _factors is None:
        factors = []
        for before, after, cap in zip(old, new, capacity, strict=True):
            check()
            if type(before) is not mpq_type:
                before = _quadratic_q(before, G)
            if type(after) is not mpq_type:
                after = _quadratic_q(after, G)
            if type(cap) is not mpq_type:
                cap = _quadratic_q(cap, G)
            factors.append((after-before, after+before, mpq_type(1)/(2*cap)))
    else:
        factors = _factors

    def issue(route, bounds, precision, exact=None):
        check()
        audit.update(route=route, precision_bits=precision, bounds=bounds,
            nonincrease=(exact <= 0 if exact is not None else bounds[1] <= 0),
            exact_change=exact, exact_numeric_value_materialised=exact is not None,
            exact_zero_proved=bounds == (mpq_type(0), mpq_type(0)))
        return dict(audit)

    mpfr = G.mpfr
    for precision in precisions:
        check()
        ar = Arithmetic(precision, cancelled=check)
        down, up = ar.down, ar.up
        down_add, up_add = down.add, up.add
        down_mul, up_mul = down.mul, up.mul
        total_lo = total_hi = ar.zero
        for delta, sigma, factor in factors:
            check()
            p0, p1 = _mul_interval(
                mpfr(delta, precision, down), mpfr(delta, precision, up),
                mpfr(sigma, precision, down), mpfr(sigma, precision, up),
                down_mul, up_mul)
            t0, t1 = _mul_interval(
                p0, p1,
                mpfr(factor, precision, down), mpfr(factor, precision, up),
                down_mul, up_mul)
            total_lo = down_add(total_lo, t0)
            total_hi = up_add(total_hi, t1)
        bounds = (mpq_type(total_lo), mpq_type(total_hi))
        audit['attempts'].append(dict(precision_bits=precision, bounds=bounds,
                                     status='SIGN_PROVED' if bounds[1] <= 0 or bounds[0] > 0 else 'ZERO_STRADDLING'))
        if bounds[1] <= 0:
            return issue('DIRECTED_INTERVAL_NONPOSITIVE', bounds, precision)
        if bounds[0] > 0:
            return issue('DIRECTED_INTERVAL_STRICT_POSITIVE', bounds, precision)
    audit['exact_fallback_executed'] = True
    limit = exact_fallback_bit_limit

    def bits(value):
        return abs(value.numerator).bit_length(), value.denominator.bit_length()

    def bounded_product(a, b):
        check()
        if not a or not b:
            return G.mpq(0)
        an, ad = bits(a)
        bn, bd = bits(b)
        if max(an+bn, ad+bd) > limit:
            raise UnresolvedQuadraticSign('Exact quadratic fallback product exceeds explicit bit bound', dict(audit))
        return a*b

    total = G.mpq(0)
    for delta, sigma, factor in factors:
        check()
        term = bounded_product(bounded_product(delta, sigma), factor)
        if not term:
            continue
        if not total or total == -term:
            total += term
            continue
        an, ad = bits(total)
        bn, bd = bits(term)
        if max(max(an+bd, bn+ad)+1, ad+bd) > limit:
            raise UnresolvedQuadraticSign('Exact quadratic fallback sum exceeds explicit bit bound', dict(audit))
        total += term
    return issue('EXACT_ZERO_STRADDLING_FALLBACK', (total, total), precisions[-1], exact=total)

def paired_global_balance(final_energy, loaded_energy, physical_faces, *, cancel=None):
    """Return GMP-exact ``total`` and ``outward`` plus face counts.

    ``loaded_energy`` is old energy plus timestep-integrated source, BEFORE
    exterior debits. Each (i,j,q) uses q outward from i; j=None is exterior.
    Cancellation is checked per cell/face. Individual native exact operations
    remain noninterruptible, but cancelled interior denominators are not built.
    Inputs are read-only. No global residual array is materialised or summed.
    """
    G = exact_library()
    rat_zero = Q(0) if G is None else G.mpq(0)

    def check():
        if cancel is not None and cancel():
            raise CancelledError('Exact paired global balance cancelled')

    check()
    total = rat_zero
    for energy, load in zip(final_energy, loaded_energy, strict=True):
        check()
        total += rational(energy)-rational(load)
    exits = []
    interior_count = 0
    for i, j, amount in physical_faces:
        check()
        # Validate exact/finiteness even for interior values; do not accumulate.
        amount = rational(amount)
        if j is None:
            exits.append(amount)
        else:
            interior_count += 1
    boundary_count = len(exits)
    # Exterior transfers have unrelated wide denominators: pairwise sums keep them narrow.
    outward = tree_sum(boundary_count, exits.__getitem__, rat_zero, check)
    check()
    return dict(total=total+outward, outward=outward, interior_faces=interior_count,
                boundary_faces=boundary_count)
