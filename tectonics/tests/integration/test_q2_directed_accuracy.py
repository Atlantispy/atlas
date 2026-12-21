"""Known integrals of the negative part of a Q2 flux on the unit square."""
from decimal import Context, Decimal
from fractions import Fraction as Q
from math import isqrt
import unittest
from unittest.mock import patch

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._exact_runtime import selected
from atlas_tectonics.integration.coupling import q2_directed
from atlas_tectonics.integration.geometry import native_projection as NP
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry.native_projection import _bernstein_range
from atlas_tectonics.integration.resources import canonical_json


def _log_bounds(lo, hi):
    # Monotone ln, padded on both sides of its nearest-rounded result.
    ctx = Context(prec=110)
    return Q(ctx.next_minus(ctx.ln(lo))), Q(ctx.next_plus(ctx.ln(hi)))


class DirectedAccuracy(unittest.TestCase):
    def test_bernstein_range_mpq_parity_and_types(self):
        unit = ((Q(0), Q(1)),)*2
        box = ((Q(1, 7), Q(5, 11)), (Q(1, 13), Q(9, 17)))
        mixed = {(2, 2): Q(5, 3), (2, 1): Q(-7, 5), (1, 2): Q(11, 7),
                 (1, 0): Q(-13, 11), (0, 1): Q(17, 13)}
        cases = (
            ({}, unit),
            ({(0, 0): Q(-5, 3)}, box),
            ({(1, 0): Q(1, 3), (0, 0): Q(-1, 3)}, ((Q(1), Q(1)), unit[1])),
            (mixed, box),
            (mixed, unit),
            ({(2, 0): Q(10**40+7, 10**40+9), (0, 1): Q(-1)}, unit),
        )
        expected = [NP._unit_bernstein_range(NP._unit_polynomial(p, b)) for p, b in cases]
        with patch.object(NP, '_unit_polynomial', wraps=NP._unit_polynomial) as pullback:
            for (poly, bounds), want in zip(cases, expected, strict=True):
                with self.subTest(poly=poly, bounds=bounds):
                    pair = _bernstein_range(poly, bounds)
                    self.assertEqual(pair, want)
                    for value in pair:
                        self.assertIs(type(value), Q)
                        self.assertIs(type(value.numerator), int)
                        self.assertIs(type(value.denominator), int)
            if selected.library() is not None:
                pullback.assert_not_called()

    def test_taylor_coefficients(self):
        jets = q2_directed._Jets()
        linear = jets.variable((1, 1))
        reciprocal = jets.div(jets.constant(1), linear)
        root = jets.sqrt(linear)
        binomial = Q(1)
        for k in range(33):
            with self.subTest(k=k):
                self.assertTrue(reciprocal[k][0] <= (-1)**k <= reciprocal[k][1])
                self.assertTrue(root[k][0] <= binomial <= root[k][1])
            binomial *= Q(1-2*k, 2*(k+1))

    def _check(self, polynomial, reference, observer=_bernstein_range):
        width = Q(1, 10**25)
        lo, hi, leaves = q2_directed.negative_bounds(
            polynomial, target_width=width, max_leaves=16, budget=WorkBudget(1 << 26),
            bernstein_range=observer)
        self.assertLessEqual(lo, reference[0])
        self.assertGreaterEqual(hi, reference[1])
        self.assertLessEqual(hi-lo, width)
        self.assertLessEqual(leaves, 16)
        return leaves

    def test_quadratic_roots(self):
        scale = 10**100
        floor = isqrt(2*scale**2)
        radical = [Q(2, 15)*(4*Q(n, scale)-1) for n in (floor, floor+1)]
        # One positive root, then two interior roots with the same integral.
        self._check({(2, 0): Q(4), (0, 0): Q(-1)}, (Q(1, 3),)*2)
        self._check({(2, 0): Q(4), (0, 0): Q(-1), (0, 1): Q(-1)}, radical)
        self._check({(2, 0): Q(16), (1, 0): Q(-16), (0, 0): Q(3), (0, 1): Q(-1)}, radical)
        # asinh(1)/12 = ln(1+sqrt(2))/12. Form exact endpoints outside the ambient context.
        bounds = _log_bounds(*(Decimal(f'{scale+n}e-100') for n in (floor, floor+1)))
        self._check({(2, 0): Q(1), (2, 2): Q(1), (0, 0): Q(-1, 4)}, [v/12 for v in bounds])

    def test_shifted_linear_flux(self):
        # The negative triangle at fixed y has area (1+y+delta)^2 / (4*(1+y)).
        base = {(1, 0): Q(2), (1, 1): Q(2), (0, 0): Q(-1), (0, 1): Q(-1)}
        logs = _log_bounds(Decimal(2), Decimal(2))
        seen = []

        def observe(poly, bounds):
            seen.append(poly)
            return _bernstein_range(poly, bounds)

        for delta in (Q(1, 100), Q(1, 10**27)):
            shifted = {**base, (0, 0): -1-delta}
            reference = [Q(3, 8)+delta/2+delta**2*v/4 for v in logs]
            seen.clear()
            leaves = self._check(shifted, reference, observe)
            self.assertEqual(seen[0], base)  # Both try a Lipschitz correction first.
            if delta == Q(1, 100):
                self.assertIn(shifted, seen)  # Too wide, so integrate the shifted polynomial.
            else:
                self.assertNotIn(shifted, seen)
                self.assertGreaterEqual(leaves, 2)  # Correction plus recursive base integral.

    def test_sparse_div_and_sqrt_branch_guards(self):
        jets = q2_directed._Jets()
        order = q2_directed.ORDER
        z = jets.zero
        zero_jet = [z]*(order+1)
        signed_zero = (Decimal('-0'), Decimal('0'))
        straddling = (Decimal(-1), Decimal(1))
        for divisor in ([straddling, jets.I.point(1)]+[z]*(order-1),
                        [straddling]+[z]*order, zero_jet,
                        [z, jets.I.point(1)]+[z]*(order-1), [signed_zero]+[z]*order):
            with self.assertRaises(q2_directed._Branch):
                jets.div(zero_jet, divisor)
        with self.assertRaises(q2_directed._Branch):
            jets.div(jets.constant(1), [signed_zero]+[z]*order)
        for bad in (zero_jet, [(Decimal('-0'), Decimal('1'))]+[z]*order):
            with self.assertRaises(q2_directed._Branch):
                jets.sqrt(bad)

    def test_sparse_encoded_bounds_and_leaf_counts(self):
        polys = [
            {(0, 0): Q(1)},
            {(0, 0): Q(-2)},
            {(1, 0): Q(2), (0, 0): Q(-1)},
            {(2, 0): Q(4), (0, 0): Q(-1), (0, 1): Q(-1)},
            {(2, 0): Q(16), (1, 0): Q(-16), (0, 0): Q(3), (0, 1): Q(-1)},
            {(2, 0): Q(1), (2, 2): Q(1), (0, 0): Q(-1, 4)},
        ]
        # Exact bounds and leaf counts from the dense recurrence in dev538.
        expected = [
            b'[["0x0","0x1"],["0x0","0x1"],1]',
            b'[["0x2","0x1"],["0x2","0x1"],1]',
            b'[["0x1","0x4"],["0x1","0x4"],1]',
            b'[["0x14f2512d55eaa8010d3ce0c6f74b5df924922565e5b52f9f334a4c496921e5dffbdd",'
            b'"0x21bc2b266d3a36bf5a680a2ecf7b5c68f7e7e45589f0138a00000000000000000000"],["0x14f2512d55eaa8010d3ce0c71e37dce01125b48d7e645d5a45b8e15c4630bfbf5eeb",'
            b'"0x21bc2b266d3a36bf5a680a2ecf7b5c68f7e7e45589f0138a00000000000000000000"],3]',
            b'[["0x14f2512d55eaa8010d3ce0c70532a3749d702fb87718a9612203634c45d2cc5b61b",'
            b'"0x21bc2b266d3a36bf5a680a2ecf7b5c68f7e7e45589f0138a0000000000000000000"],["0x14f2512d55eaa8010d3ce0c710e753cb2499ec78a9a56e5f1d25caf4b7aadd2c4b73",'
            b'"0x21bc2b266d3a36bf5a680a2ecf7b5c68f7e7e45589f0138a00000000000000000000"],3]',
            b'[["0x18c71362080b5e519a4071dc9634c20851cce535b8d99fa11993a79bd80838208a0b",'
            b'"0x15159af8044462379881065d41ad19c19af0eeb576360c36400000000000000000000"],["0x18c71362080b5e519a40723c27c9b22c56ca3adc7cab5719e218d052c49d1c2c5a23",'
            b'"0x15159af8044462379881065d41ad19c19af0eeb576360c36400000000000000000000"],7]',
        ]
        for poly, want in zip(polys, expected, strict=True):
            with self.subTest(poly=poly):
                lo, hi, leaves = q2_directed.negative_bounds(
                    poly, target_width=Q(1, 10**25), max_leaves=16, budget=WorkBudget(1 << 26),
                    bernstein_range=_bernstein_range)
                self.assertEqual(canonical_json([V._encoded(lo), V._encoded(hi), leaves]), want)
