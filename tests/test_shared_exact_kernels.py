"""Independent controls for directed intervals and binary64 sign filters."""
from decimal import Context, Decimal as D, Overflow, ROUND_HALF_EVEN
from fractions import Fraction as Q
from itertools import product
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/src"))
from atlas_shared.errors import AtlasError  # noqa: E402
from atlas_shared.exact import filtered_predicates as filters  # noqa: E402
from atlas_shared.exact.decimal_intervals import DecimalIntervals  # noqa: E402


class MpfrKeys(unittest.TestCase):
    def test_fields(self):
        import gmpy2 as g
        from atlas_shared.exact.exact_arithmetic import mpfr_key
        for literal, tag in [('0','zero'),('inf','inf'),('nan','nan')]:
            for sign in (-1,1):
                value = g.copy_sign(g.mpfr(literal),g.mpfr(sign))
                self.assertEqual(mpfr_key(value),(tag,value.precision,sign < 0))
        self.assertNotEqual(mpfr_key(g.mpfr(1,53)),mpfr_key(g.mpfr(1,100)))
        x = g.mpfr(1)/3
        exact = g.mpfr(g.mpq(x))
        self.assertEqual(mpfr_key(x),mpfr_key(exact))
        self.assertNotEqual(mpfr_key(x,include_rc=True),mpfr_key(exact,include_rc=True))
        self.assertTrue(all(type(v) is int for v in mpfr_key(x)))
        with self.assertRaises(TypeError):
            mpfr_key(1.)

    def test_python_backend(self):
        import os
        import subprocess
        code = ('import sys; from atlas_shared.exact.exact_arithmetic import select; '
                'assert select(ValueError).library() is None and "gmpy2" not in sys.modules')
        subprocess.run([sys.executable,'-B','-S','-c',code],check=True,
                       env=dict(os.environ,ATLAS_EXACT_ARITHMETIC='python',
                                PYTHONPATH=str(Path(__file__).resolve().parents[1]/'shared/src')))


class DirectedIntervals(unittest.TestCase):
    def test_rational_arithmetic_and_cancellation(self):
        d = DecimalIntervals()
        x, y = Q(1, 3), Q(-7, 13)
        a, b = d.point(x), d.point(y)
        tiny = Q(1, 10**85)
        for bounds, exact in ((a, x), (b, y), (d.add(a, b), x+y), (d.neg(b), -y),
                              (d.sub(a, b), x-y), (d.mul(a, b), x*y), (d.div(a, b), x/y),
                              (d.div(d.point(1), d.point(3)), x),
                              (d.sub(d.add(d.point(1), d.point(tiny)), d.point(1)), tiny)):
            lo, hi = map(Q, bounds)
            self.assertLessEqual(lo, exact)
            self.assertGreaterEqual(hi, exact)
            self.assertLess(hi-lo, Q(1, 10**77))

        for lo, hi in ((x, x), (y, x), (y, Q(-1, 3)), (0, tiny), (-1, 0), (Q(1, 3), Q(1, 3)), (Q(10**90+1, 7), Q(10**90+2, 7))):
            got, want = d.outer(lo, hi), (d.point(lo)[0], d.point(hi)[1])
            self.assertEqual([v.as_tuple() for v in got], [v.as_tuple() for v in want])

        lo, hi = map(Q, d.sqrt(d.point(2)))
        self.assertTrue(0 < lo and lo*lo <= 2 <= hi*hi)
        self.assertLess(hi-lo, Q(1, 10**77))
        # Nearest rounding alone would give false singleton enclosures.
        nearest = Context(prec=80, rounding=ROUND_HALF_EVEN)
        self.assertNotEqual(Q(nearest.divide(D(1), D(3))), x)
        self.assertNotEqual(Q(nearest.sqrt(D(2)))**2, 2)

    def test_product_corners_and_signed_zero(self):
        d = DecimalIntervals()
        intervals = [(D(lo), D(hi)) for lo, hi in
                     ((1, 3), (-5, -2), (-2, 5), (-7, 1), ('-0', 1), (-1, 0), ('-0', '-0'))]
        for a, b in product(intervals, repeat=2):
            with self.subTest(a=a, b=b):
                corners = [x*y for x, y in product(a, b)]
                for actual, expected in zip(d.mul(a, b), (min(corners), max(corners)), strict=True):
                    self.assertEqual(Q(actual), Q(expected))
                    self.assertEqual(actual.is_signed(), expected.is_signed())

    def test_division_selects_the_extreme_corners(self):
        d = DecimalIntervals()
        ends = [D('-3'), D('-.7'), D('-0'), D('0'), D('0.00'), D('.7'), D('7')]
        divisors = [(x, y) for x, y in product(ends, repeat=2) if x <= y and x*y > 0]
        ends += D('-1E-1000078'), D('1E-1000078')   # the smallest size: a quotient of it can round to zero
        for a, b in product([(x, y) for x, y in product(ends, repeat=2) if x <= y], divisors):
            with self.subTest(a=a, b=b):
                want = (min(d.lo.divide(x, y) for x in a for y in b), max(d.hi.divide(x, y) for x in a for y in b))
                for actual, expected in zip(d.div(a, b), want, strict=True):
                    self.assertEqual(actual, expected)
                    self.assertEqual(actual.is_signed(), expected.is_signed())

    def test_branch_errors_and_exponent_limits(self):
        d = DecimalIntervals()
        for bounds in ((D('-0'), D(1)), (D('-0'), D('-0')), (D(-1), D(1)), (D(-1), D(0))):
            with self.assertRaises(AtlasError):
                d.div(d.point(1), bounds)
            with self.assertRaises(AtlasError):
                d.sqrt(bounds)
        tiny = D('1E-1000078')
        self.assertEqual(d.mul((tiny, tiny), (D('.01'), D('.01'))), (0, tiny))
        huge = D('1E+999999')
        with self.assertRaises(Overflow):
            d.mul((huge, huge), d.point(10))


class SignFilters(unittest.TestCase):
    def test_unavailable_requires_exact_fallback(self):
        with patch.object(filters, '_available', return_value=False):
            self.assertIsNone(filters.rational_bounds(Q(1)))
            self.assertIsNone(filters.orientation2d((0, 0), (1, 0), (0, 1)))
            self.assertIsNone(filters.plane_side((1, 0, 0, 0), (1, 0, 0)))

    def test_binary64_bounds_and_signs(self):
        if not filters._available():
            self.skipTest('Bounds and signs require IEEE binary64 with gradual underflow')
        # Scaling pads a second time and can hide a missing division bound.
        # Isolate division on unshifted limbs, then check the full path below.
        with patch.object(filters, '_scaled', lambda value, exponent, direction: value):
            for d in range(3, 200):
                q = Q(1, d)
                lo, hi = filters.rational_bounds(q)
                self.assertTrue(Q(lo) <= q <= Q(hi), q)
        a, b, c = (.1, .1), (.2, .2), (.3, .3)
        for bounds, exact in ((filters._add(a, b), Q(.1)+Q(.2)),
                              (filters._mul(a, a), Q(.1)*Q(.1)),
                              (filters._mul(a, c), Q(.1)*Q(.3))):
            lo, hi = bounds
            self.assertTrue(Q(lo) <= exact <= Q(hi), (bounds, exact))
        for q in (Q(2**83+1, 2**69-1), Q(-7, 13), Q(1, 2**1074), Q(1, 2**1075), Q(2**1023)):
            lo, hi = filters.rational_bounds(q)
            self.assertLessEqual(Q(lo), q)
            self.assertGreaterEqual(Q(hi), q)
        self.assertIsNone(filters.ratio_bounds(2**1024, 1))
        for y, expected in ((2, 1), (0, -1), (1, None)):
            self.assertEqual(filters.orientation2d((0, 0), (1, 1), (1, y)), expected)
            self.assertEqual(filters.plane_side((-1, 1, 0, 0), (1, y, 0)), expected)
        for bits in (53, 60, 90):
            y = 1 + Q(1, 2**bits)
            self.assertEqual(float(y)-1., 0.)  # Naive determinant loses the positive turn.
            self.assertIn(filters.orientation2d((0, 0), (1, 1), (1, y)), (1, None))
            self.assertIn(filters.plane_side((-1, 1, 0, 0), (1, y, 0)), (1, None))
