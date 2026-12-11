"""Backend-gated extraction of the reviewed exact rational Decimal converter.

Importing this module is stdlib-only. The selected native GMP backend is
required at invocation; no backend switch, installation or resource admission.
Exact GMP rational to current-context Decimal, without huge Decimal ints.

Fast contract: finite integer numerator/denominator, ROUND_HALF_EVEN, clamp=0.
Other rounding/clamp contexts and zero denominator explicitly use the original
Decimal(integer)/Decimal(integer) operation. No global context change occurs.

Proof: locate e with 10**e <= abs(n/d) < 10**(e+1) by exact comparisons.
The rounding quantum is t=max(e-prec+1,Etiny). Compute the exact truncation
q=floor(abs(n/d)/10**(t-2)) and its remainder. If nonzero, q+0.1 lies in the
same open guard interval as the original value: HALF_EVEN thresholds lie at
integer multiples of 50 guard units, so its side/tie and retained parity are
unchanged. The extra digit is sticky, NOT an approximation accepted as exact.
For zero remainder the decimal is exact. Remove its trailing zeros only while
the exponent is negative: integer/integer division has preferred exponent0.
Context.create_decimal then rounds a bounded coefficient, including exponent
limits, signals and traps. The substituted value has the same tiny/normal and
inexact status. Native GMP scalar calls remain non-interruptible.
"""
from concurrent.futures import CancelledError
from decimal import Decimal, ROUND_HALF_EVEN, getcontext
from operator import index

SMALL_BITS = 1800  # Decimal integer division is faster below this width; GMP guard route above it

def _library():
    from atlas_tectonics._exact_runtime import selected
    result = selected.library()
    return result


def _check(cancelled):
    if cancelled is not None and cancelled():
        raise CancelledError('Exact rational Decimal conversion cancelled')


def _integer(value, G):
    return value if isinstance(value, G.mpz) else G.mpz(index(value))


def _compare_power(numerator, denominator, exponent, cancelled, G):
    _check(cancelled)
    power = G.mpz(10)**abs(exponent)
    _check(cancelled)
    return G.cmp(numerator, denominator*power) if exponent >= 0 else G.cmp(numerator*power, denominator)


def dec(value, *, context=None, cancelled=None, evidence=None, _gmp=None):
    """Same numeric value, Decimal tuple and flags as integer/integer division.

``context=None`` uses (and signals into) the current context, like the frozen
``dec``. Explicit contexts are never installed globally. Cancellation occurs
between exact scalar operations. Evidence is optional caller-owned metadata.
``_gmp``: the selected library, for a caller already holding it.
"""
    _check(cancelled)
    context = getcontext() if context is None else context
    G = _library() if _gmp is None else _gmp
    if G is not None and type(value) is G.mpq:
        numerator, denominator = value.numerator, value.denominator
        if evidence is None and numerator.bit_length() <= SMALL_BITS and denominator.bit_length() <= SMALL_BITS:
            _check(cancelled)
            return context.divide(Decimal(int(numerator)), Decimal(int(denominator)))
    elif type(value.numerator) is int and type(value.denominator) is int:
        numerator, denominator = value.numerator, value.denominator
        if evidence is None and numerator.bit_length() <= SMALL_BITS and denominator.bit_length() <= SMALL_BITS:
            _check(cancelled)
            return context.divide(Decimal(numerator), Decimal(denominator))
        if G is None:
            if evidence is not None:
                evidence.update(route='ORIGINAL_DECIMAL_INTEGER_DIVISION_FALLBACK',
                    reason='No native GMP library selected')
            _check(cancelled)
            return context.divide(Decimal(numerator), Decimal(denominator))
        numerator, denominator = G.mpz(numerator), G.mpz(denominator)
    elif G is None:
        numerator, denominator = index(value.numerator), index(value.denominator)
        if evidence is not None:
            evidence.update(route='ORIGINAL_DECIMAL_INTEGER_DIVISION_FALLBACK',
                reason='No native GMP library selected')
        _check(cancelled)
        return context.divide(Decimal(numerator), Decimal(denominator))
    else:
        numerator, denominator = _integer(value.numerator, G), _integer(value.denominator, G)
    if context.rounding != ROUND_HALF_EVEN or context.clamp != 0 or not denominator:
        if evidence is not None:
            evidence.update(route='ORIGINAL_DECIMAL_INTEGER_DIVISION_FALLBACK',
                reason='Unsupported rounding/clamp context or zero denominator')
        _check(cancelled)
        return context.divide(Decimal(int(numerator)), Decimal(int(denominator)))
    sign = int((numerator < 0) != (denominator < 0))
    if not numerator:
        if evidence is not None:
            evidence.update(route='EXACT_ZERO', bounded_coefficient_digits=1)
        return context.create_decimal(Decimal((sign, (0,), 0)))
    numerator, denominator = abs(numerator), abs(denominator)
    exponent = numerator.num_digits(10)-denominator.num_digits(10)
    lowered = False
    while _compare_power(numerator, denominator, exponent, cancelled, G) < 0:
        exponent, lowered = exponent-1, True
    # A lowering ended just below a power already shown to exceed the value, so the raise loop can only start without one.
    while not lowered and _compare_power(numerator, denominator, exponent+1, cancelled, G) >= 0:
        exponent += 1
    quantum = max(exponent-context.prec+1, context.Etiny())
    work_exponent = quantum-2
    _check(cancelled)
    scale = G.mpz(10)**abs(work_exponent)
    _check(cancelled)
    if work_exponent >= 0:
        quotient, remainder = divmod(numerator, denominator*scale)
    else:
        quotient, remainder = divmod(numerator*scale, denominator)
    _check(cancelled)
    if remainder:
        quotient = 10*quotient+1
        work_exponent -= 1
    else:
        while work_exponent < 0 and quotient and not quotient % 10:
            _check(cancelled)
            quotient //= 10
            work_exponent += 1
    digits = quotient.digits(10)
    if evidence is not None:
        evidence.update(route='EXACT_GMP_GUARD_STICKY', adjusted_exponent=exponent,
            rounding_quantum=quantum, bounded_coefficient_digits=len(digits),
            exact_guard_remainder_zero=not bool(remainder))
    _check(cancelled)
    prefix = '-' if sign else ''
    exact_surrogate = Decimal(f'{prefix}{digits}e{work_exponent}' if work_exponent else f'{prefix}{digits}')
    return context.create_decimal(exact_surrogate)
