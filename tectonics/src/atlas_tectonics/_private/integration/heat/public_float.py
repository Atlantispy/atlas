"""Exactly the installed Fraction float conversion, without redundant gcd.

CPython Fraction.__float__ computes int(numerator)/int(denominator), not two
float conversions. Integer true division rounds the exact ratio to binary64,
including subnormals and ties. Canonical GMP rationals already have coprime
integer parts and a positive denominator: rebuilding a Fraction first only
repeats gcd. No MPFR context, approximate intermediate or rounding-mode change.
Nonpositive denominators retain the original Fraction normalisation/refusal.
Storage for the two Python integer copies remains a caller-owned obligation.
"""
import math
from fractions import Fraction


def public_float(value):
    numerator, denominator = int(value.numerator), int(value.denominator)
    if denominator <= 0:
        return float(Fraction(numerator, denominator))
    return numerator / denominator


def enclosed(t, c, low_energy, high_energy, public=public_float):
    """The published temperature t = float(E)/float(c) lies in the projected enclosure of the loaded bounds:
    P(c*lower) <= t <= P(c*upper), P(x) = float(x)/float(c). Round-to-nearest and division by a positive
    double are monotone, so exact containment c*lower <= E <= c*upper implies it; producers that publish
    from their exact state therefore test only exact containment and finiteness. A reader of stored values
    tests this directly. ``low_energy``/``high_energy`` are c*lower and c*upper, exact; ``public`` is the
    caller's (budgeted) conversion."""
    fc = public(c)
    return math.isfinite(t) and public(low_energy)/fc <= t <= public(high_energy)/fc
