"""Outward-rounded Decimal interval arithmetic with explicit branch errors.

Pure standard library (plus atlas_shared.errors); no tectonics dependencies.
SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

from decimal import Context, Decimal, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction

from atlas_shared.errors import AtlasError


class DecimalIntervals:
    """Outward-rounded Decimal interval arithmetic with explicit branch errors."""

    branch_error = AtlasError

    def __init__(self, prec=80, branch_error=AtlasError):
        self.lo = Context(prec=prec, rounding=ROUND_FLOOR)
        self.hi = Context(prec=prec, rounding=ROUND_CEILING)
        # Keep self.__dict__ limited to {'lo', 'hi'} when branch_error matches
        # the class default, matching callers that inspect instance attributes.
        if branch_error is not type(self).branch_error:
            self.branch_error = branch_error

    def point(self, q):
        q = Fraction(q)
        n, d = Decimal(q.numerator), Decimal(q.denominator)
        return self.lo.divide(n, d), self.hi.divide(n, d)

    def outer(self, lo, hi):
        """(point(lo)[0], point(hi)[1]) without the two ends that would be dropped."""
        if lo is hi:
            return self.point(lo)
        lo, hi = Fraction(lo), Fraction(hi)
        return (self.lo.divide(Decimal(lo.numerator), Decimal(lo.denominator)),
                self.hi.divide(Decimal(hi.numerator), Decimal(hi.denominator)))

    def add(self, a, b):
        return self.lo.add(a[0], b[0]), self.hi.add(a[1], b[1])

    def neg(self, a):
        return a[1].copy_negate(), a[0].copy_negate()

    def sub(self, a, b):
        return self.add(a, self.neg(b))

    def mul(self, a, b):
        # Multiplication is monotone in each argument while its sign is fixed.
        # Select the SAME exact extrema as the four-corner rule, then round
        # those products outward. Mixed/mixed intervals need two candidates
        # per bound, not all four. This changes neither precision nor bounds.
        if a[0] == a[1] and b[0] == b[1]:
            return self.lo.multiply(a[0], b[0]), self.hi.multiply(a[0], b[0])
        # Preserve the old first-corner convention for signed-zero ties.
        if ((a[0].is_zero() or a[1].is_zero() or b[0].is_zero() or b[1].is_zero())
                if len(a) == 2 == len(b) else any(x.is_zero() for x in (*a, *b))):
            return (min(self.lo.multiply(x, y) for x in a for y in b),
                    max(self.hi.multiply(x, y) for x in a for y in b))
        if a[0] > 0:
            if b[0] > 0:
                low, high = (a[0], b[0]), (a[1], b[1])
            elif b[1] < 0:
                low, high = (a[1], b[0]), (a[0], b[1])
            else:
                low, high = (a[1], b[0]), (a[1], b[1])
        elif a[1] < 0:
            if b[0] > 0:
                low, high = (a[0], b[1]), (a[1], b[0])
            elif b[1] < 0:
                low, high = (a[1], b[1]), (a[0], b[0])
            else:
                low, high = (a[0], b[1]), (a[0], b[0])
        elif b[0] > 0:
            low, high = (a[0], b[1]), (a[1], b[1])
        elif b[1] < 0:
            low, high = (a[1], b[0]), (a[0], b[0])
        else:
            return (min(self.lo.multiply(a[0], b[1]), self.lo.multiply(a[1], b[0])),
                    max(self.hi.multiply(a[0], b[0]), self.hi.multiply(a[1], b[1])))
        return self.lo.multiply(*low), self.hi.multiply(*high)

    def div(self, a, b):
        if b[0] <= 0 <= b[1]:
            raise self.branch_error()
        if (len(a) == 2 == len(b)
                and type(a[0]) is Decimal and type(a[1]) is Decimal
                and type(b[0]) is Decimal and type(b[1]) is Decimal
                and a[0].is_finite() and a[1].is_finite()
                and b[0].is_finite() and b[1].is_finite()
                and a[0].as_tuple() == a[1].as_tuple()
                and b[0].as_tuple() == b[1].as_tuple()):
            return self.lo.divide(a[0], b[0]), self.hi.divide(a[0], b[0])
        return (min(self.lo.divide(x, y) for x in a for y in b),
                max(self.hi.divide(x, y) for x in a for y in b))

    def sqrt(self, a):
        if a[0] <= 0:
            raise self.branch_error()
        # Decimal.sqrt is correctly nearest-rounded regardless of context's
        # rounding attribute; one adjacent Decimal on each side encloses it.
        return self.lo.next_minus(self.lo.sqrt(a[0])), self.hi.next_plus(self.hi.sqrt(a[1]))
