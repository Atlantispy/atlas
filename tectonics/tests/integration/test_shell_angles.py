"""Focused unit tests for exact outward square-root and arctangent enclosures.

SPDX-License-Identifier: AGPL-3.0-only
"""
import unittest
from fractions import Fraction as Q

import gmpy2
from atlas_shared.execution.budgets import (
    MemoryLimitError,
    PredicateWorkLimitError,
    WorkBudget,
)
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import volume_bounds as B

from atlas_tectonics.integration.geometry import shell_angles as SA


def _mpfr_atan_sqrt(sign, square):
    with gmpy2.context(gmpy2.get_context(), precision=320):
        q = gmpy2.mpq(square.numerator, square.denominator)
        return gmpy2.atan(sign * gmpy2.sqrt(q))


def _q_mpfr(value):
    return gmpy2.mpfr(gmpy2.mpq(value.numerator, value.denominator))


class ShellAnglesTests(unittest.TestCase):
    def test_sqrt_bounds_exact_and_non_squares(self):
        budget = WorkBudget(64 << 20)
        with B._Arena(budget) as arena:
            self.assertEqual(SA.sqrt_bounds(0, 96, arena), (Q(0), Q(0)))
            self.assertEqual(SA.sqrt_bounds(Q(9, 16), 96, arena), (Q(3, 4), Q(3, 4)))
            self.assertEqual(SA.sqrt_bounds(4, 32, arena), (Q(2), Q(2)))
            for square in (Q(2), Q(1, 3), Q(3, 7), Q(1, 10**80), Q(10**30)):
                for bits in (1, 16, 96):
                    lo, hi = SA.sqrt_bounds(square, bits, arena)
                    self.assertIs(type(lo), Q)
                    self.assertIs(type(hi), Q)
                    self.assertGreater(lo, 0)
                    self.assertLessEqual(lo * lo, square)
                    self.assertLessEqual(square, hi * hi)
                    self.assertLessEqual(hi - lo, Q(1, 1 << bits))

    def test_angle_known_values_and_mpfr_reference(self):
        budget = WorkBudget(64 << 20)
        cases = (
            Q(0), Q(1), Q(1, 3), Q(3), Q(1, 10000), Q(10000),
            Q(1, 10**60), Q(10**60), Q(2) - Q(1, 1 << 80), Q(1, 10**80),
        )
        with B._Arena(budget) as arena:
            for square in cases:
                for bits in (1, 8, 32, 64, 96, 160):
                    for sign in (-1, 0, 1):
                        lo, hi = SA.angle(sign, square, bits, arena)
                        self.assertIs(type(lo), Q)
                        self.assertIs(type(hi), Q)
                        self.assertIs(type(lo.numerator), int)
                        self.assertIs(type(lo.denominator), int)
                        self.assertLessEqual(hi - lo, Q(1, 1 << bits))
                        if sign == 0 or square == 0:
                            self.assertEqual((lo, hi), (Q(0), Q(0)))
                            continue
                        if sign > 0:
                            self.assertGreater(lo, 0)
                            self.assertLessEqual(lo, hi)
                        else:
                            self.assertLess(hi, 0)
                            self.assertLessEqual(lo, hi)
                        with gmpy2.context(gmpy2.get_context(), precision=320):
                            ref = _mpfr_atan_sqrt(sign, square)
                            self.assertLessEqual(_q_mpfr(lo), ref)
                            self.assertLessEqual(ref, _q_mpfr(hi))

    def test_angle_identities_and_mpq_parity(self):
        budget = WorkBudget(64 << 20)
        with B._Arena(budget) as arena:
            for square in (Q(3, 7), Q(17, 5), Q(1, 1000), Q(1000)):
                pos = SA.angle(1, square, 96, arena)
                neg = SA.angle(-1, square, 96, arena)
                self.assertEqual(neg, (-pos[1], -pos[0]))
                inv = SA.angle(1, 1 / square, 96, arena)
                sum_lo, sum_hi = pos[0] + inv[0], pos[1] + inv[1]
                self.assertLessEqual(sum_hi - sum_lo, Q(1, 1 << 95))
                with gmpy2.context(gmpy2.get_context(), precision=320):
                    half_pi = gmpy2.const_pi() / 2
                    self.assertLessEqual(_q_mpfr(sum_lo), half_pi)
                    self.assertLessEqual(half_pi, _q_mpfr(sum_hi))
                mpq_val = gmpy2.mpq(square.numerator, square.denominator)
                self.assertEqual(SA.angle(1, mpq_val, 96, arena), pos)
                self.assertEqual(SA.sqrt_bounds(mpq_val, 96, arena),
                                 SA.sqrt_bounds(square, 96, arena))

    def test_child_arena_lease_and_unwind(self):
        budget = WorkBudget(64 << 20, max_predicate_work_units=1 << 30)
        with B._Arena(budget) as parent:
            before_parent = budget.reserved_bytes
            with B._ChildArena(parent) as child:
                before_child = budget.reserved_bytes
                pair = SA.angle(1, Q(17, 5), 96, child)
                self.assertEqual(budget.statistics()['categories'].get('shell-angle-scratch', 0), 0)
                retained = budget.reserved_bytes - before_child
                self.assertEqual(retained, V._keep_bytes(pair, objects=2))
                root_pair = SA.sqrt_bounds(Q(17, 5), 96, child)
                self.assertEqual(budget.statistics()['categories'].get('shell-angle-scratch', 0), 0)
                retained_total = budget.reserved_bytes - before_child
                self.assertEqual(retained_total,
                                 V._keep_bytes(pair, objects=2) + V._keep_bytes(root_pair, objects=2))
                self.assertGreater(parent.work_units, 0)
            self.assertEqual(budget.reserved_bytes, before_parent)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_budget_and_work_refusals_unwind_cleanly(self):
        tight_bytes = WorkBudget(1024)
        with self.assertRaises(MemoryLimitError), B._Arena(tight_bytes) as arena:
            SA.angle(1, Q(3, 7), 96, arena)
        self.assertEqual(tight_bytes.reserved_bytes, 0)

        tight_work = WorkBudget(64 << 20, max_predicate_work_units=10)
        with self.assertRaises(PredicateWorkLimitError), B._Arena(tight_work) as arena:
            SA.angle(1, Q(3, 7), 96, arena)
        self.assertEqual(tight_work.reserved_bytes, 0)


if __name__ == '__main__':
    unittest.main()
