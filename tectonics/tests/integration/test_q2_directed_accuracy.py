"""Known integrals of the negative part of a Q2 flux on the unit square."""
from decimal import Context, Decimal
from fractions import Fraction as Q
from math import isqrt
import unittest

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.coupling import q2_directed
from atlas_tectonics.integration.geometry.native_projection import _bernstein_range


def _log_bounds(lo, hi):
    # Monotone ln, padded on both sides of its nearest-rounded result.
    ctx = Context(prec=110)
    return Q(ctx.next_minus(ctx.ln(lo))), Q(ctx.next_plus(ctx.ln(hi)))


class DirectedAccuracy(unittest.TestCase):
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
