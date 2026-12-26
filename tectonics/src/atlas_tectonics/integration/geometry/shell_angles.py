"""Exact-rational outward enclosures for square roots and arctangents.

SPDX-License-Identifier: AGPL-3.0-only

Internal geometry primitive for certified spherical-shell edge integrals.
Accepts exact non-negative rationals (Fraction, int, or gmpy2.mpq) and returns
exact Python Fraction endpoints ``(low, high)`` with ``high - low <= 2**-bits``.
All intermediate integer scratch is admitted to ``arena.resource`` and released
before return; the returned pair is charged to ``arena`` via ``arena.keep``.
"""
from fractions import Fraction as Q
from math import isqrt

_HALVINGS = 4


def _atan_fixed(z, p, *, upper):
    """One-sided bound on 2**p * atan(z / 2**p) after half-angle reduction.

    Enclose each successive power with floor and ceiling. For the upper
    bound round every signed term up and finish on a positive term. For
    the lower bound round down and finish on a negative term.
    """
    shift = 2*p
    mask = (1 << shift)-1
    z2 = z*z
    down = up = z
    total = 0
    positive = True
    k = 1
    while True:
        outward = positive == upper
        term = (up+k-1)//k if outward else down//k
        total += term if positive else -term
        if outward and up < k:
            return total
        down = (down*z2) >> shift
        up = (up*z2+mask) >> shift
        positive = not positive
        k += 2


def _root(square, p):
    scaled = int(square.numerator) << (2*p)
    den = int(square.denominator)
    n = isqrt(scaled//den)
    return n, n if n*n*den == scaled else n+1


def sqrt_bounds(square, bits, arena):
    """Dyadic bounds with a positive lower endpoint for positive inputs."""
    n, d = square.numerator.bit_length(), square.denominator.bit_length()
    p = max(bits, (d-n+1)//2+1)
    arena.work(32+p)
    with arena.resource.reserve(65536+128*(n+d+4*p), category='shell-angle-scratch'):
        low, high = _root(square, p)
        out = Q(low, 1 << p), Q(high, 1 << p)
        arena.keep(out, objects=2)
        return out


def angle(sign, square, bits, arena):
    """Enclose atan(sign * sqrt(square)) with absolute width <= 2**-bits.

    The increasing half-angle map sends every finite nonnegative argument
    into [0, 1). Applied directly to both ends, it needs no pi constant,
    even when the initial argument is large.
    """
    if not sign or not square:
        arena.work(16)
        out = Q(0), Q(0)
        arena.keep(out, objects=2)
        return out
    n, d = square.numerator.bit_length(), square.denominator.bit_length()
    p = max(bits+18, (d-n+1)//2+10)
    while True:
        arena.work(96+8*p+16*((p+5)//6+6))
        with arena.resource.reserve(65536+128*(n+d+8*p), category='shell-angle-scratch'):
            scale = 1 << p
            scale2 = scale << p
            lo, hi = _root(square, p)
            for _ in range(_HALVINGS):
                rad = scale2+lo*lo
                root = isqrt(rad)
                lo = (lo << p)//(scale+root+(root*root < rad))
                divisor = scale+isqrt(scale2+hi*hi)
                hi = ((hi << p)+divisor-1)//divisor
            low = _atan_fixed(lo, p, upper=False) << _HALVINGS
            high = _atan_fixed(hi, p, upper=True) << _HALVINGS
            if low > 0 and high-low <= 1 << (p-bits):
                if sign < 0:
                    low, high = -high, -low
                out = Q(low, scale), Q(high, scale)
                arena.keep(out, objects=2)
                return out
        p *= 2
