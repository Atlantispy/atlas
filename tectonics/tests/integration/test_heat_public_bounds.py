"""Heat public bounds: the projected public enclosure of the exact loaded bounds (aiv343 IV2, low_solver_kernel).

A cell at the exact loaded bound publishes float(E)/float(c), which can round below the exact bound. The published
temperature must lie in P(c*lower) <= t <= P(c*upper), P(x) = float(x)/float(c), which exact containment implies.
SPDX-License-Identifier: AGPL-3.0-only
"""
from fractions import Fraction as Q
import math
import unittest

from atlas_tectonics._private.integration.heat import checkpoint_consumer as CC
from atlas_tectonics._private.integration.heat import finish_arithmetic as A
from atlas_tectonics._private.integration.heat import finish_kernel as FK
from atlas_tectonics._private.integration.heat import gmp_resources as GMP
from atlas_tectonics._private.integration.heat import projection_numerics as PN
from atlas_tectonics._private.integration.heat import public_float as PUBLIC

G = A.exact_library()
# aiv343 interval-0001 cold-plateau cell 422: float(E)/float(C) rounds below the exact ratio.
E422, C422 = 15559.566813180927, 12447.653450544753


class _Workspace:
    class lease:
        count = 0

    def resize_before_allocation_or_after_drop(self, amount):
        self.lease.count = amount


def _owner(n):
    return PN._ProjectionArithmetic(_Workspace(), G, GMP, n, 0, 1075, lambda: None)


class EnclosedTest(unittest.TestCase):
    def test_constant_third_is_enclosed(self):
        # lower == upper == 1/3: no double equals 1/3, yet the published 1.0/3.0 is P(c*lower).
        self.assertLess(Q(1.0/3.0), Q(1, 3))
        self.assertTrue(PUBLIC.enclosed(1.0/3.0, Q(3), Q(1), Q(1)))

    def test_plateau_cell_rounding_below_its_exact_bound(self):
        lower = Q(E422)/Q(C422)
        t = E422/C422
        self.assertLess(Q(t), lower)                                    # the aiv343 refusal
        self.assertTrue(PUBLIC.enclosed(t, Q(C422), Q(C422)*lower, Q(C422)*Q(2)))

    def test_outside_the_enclosure_and_non_finite_refuse(self):
        lo = PUBLIC.public_float(Q(1))/3.0
        self.assertFalse(PUBLIC.enclosed(math.nextafter(lo, 0), Q(3), Q(1), Q(2)))
        self.assertFalse(PUBLIC.enclosed(math.nextafter(2.0/3.0, 1), Q(3), Q(1), Q(2)))
        self.assertFalse(PUBLIC.enclosed(math.inf, Q(3), Q(1), Q(2)))
        self.assertFalse(PUBLIC.enclosed(math.nan, Q(3), Q(1), Q(2)))
        self.assertFalse(PUBLIC.enclosed(1.0, Q(0), Q(0), Q(0)))
        self.assertFalse(PUBLIC.enclosed(-1.0, Q(-1), Q(1), Q(2)))

    def test_endpoint_past_the_largest_double(self):
        # Astra's case: c = E = 2**600, bounds (1, 2**600); c*upper = 2**1200 has no double, the cell does.
        c = Q(2**600)
        self.assertTrue(PUBLIC.enclosed(1.0, c, c, c*c))
        self.assertFalse(PUBLIC.enclosed(1.0, c, c*c, c*c))         # lower endpoint past it: nothing finite passes

    def test_overflow_boundary_is_round_to_nearest(self):
        # Just below 2**1024-2**970 an endpoint rounds to the largest double, at it to infinity.
        big, c = 2**1024-2**970, Q(1)
        top = 1.7976931348623157e308
        self.assertTrue(PUBLIC.enclosed(top, c, Q(big-1), Q(big)))
        self.assertFalse(PUBLIC.enclosed(top, c, Q(big), Q(big)))
        self.assertTrue(PUBLIC.enclosed(-top, c, -Q(big), -Q(big-1)))


class ProducerBoundsTest(unittest.TestCase):
    """finish_kernel._bounds and the owned _Arithmetic.bounds: exact containment decides, finiteness remains."""
    def _both(self, energy, cap, bounds):
        unowned = FK._bounds(energy, cap, bounds, lambda: None)
        ar = _owner(len(energy))
        owned = ar.bounds([G.mpq(e) for e in energy], [G.mpq(c) for c in cap], tuple(map(G.mpq, bounds)))
        return [(r['exact_pass'], r['actual_public_pass']) for r in (unowned, owned)]

    def test_plateau_cell_passes(self):
        c, e = Q(C422), Q(E422)
        bounds = (e/c, Q(2))
        self.assertEqual(self._both([e, Q(3)], [c, Q(2)], bounds), [(True, True)]*2)

    def test_exact_excursion_fails_even_when_rounding_hides_it(self):
        c, e = Q(C422), Q(E422)
        below = e-Q(1, 10**80)                                           # same double, exact bound broken
        self.assertEqual(PUBLIC.public_float(below), PUBLIC.public_float(e))
        self.assertEqual(self._both([below], [c], (e/c, Q(2))), [(False, False)]*2)



class SnapshotRuleTest(unittest.TestCase):
    """The reader keeps r1 snapshots strict, checks r2 against the enclosure, and refuses any other rule."""
    def test_dispatch(self):
        self.assertFalse(CC._projected({'schema': PUBLIC.STRICT_SNAPSHOT}))
        self.assertTrue(CC._projected({'schema': PUBLIC.PROJECTED_SNAPSHOT}))
        for meta in ({}, {'schema': 'atlas.private.native-heat-contract.r3'}):
            with self.assertRaises(ValueError):
                CC._projected(meta)

    def test_composed_snapshot_requires_its_original_rule(self):
        composed = {'schema': CC.I.SCHEMA}
        self.assertTrue(CC._projected(dict(composed, public_bound_schema=PUBLIC.PROJECTED_SNAPSHOT)))
        self.assertFalse(CC._projected(dict(composed, public_bound_schema=PUBLIC.STRICT_SNAPSHOT)))
        for meta in (composed, dict(composed, public_bound_schema='unknown'),
                     {'schema': 'unknown', 'public_bound_schema': PUBLIC.PROJECTED_SNAPSHOT}):
            with self.assertRaises(ValueError):
                CC._projected(meta)

    def test_plateau_cell_by_rule(self):
        # aiv343 cell 422 at the exact lower bound: r1 (strict) refuses its stored E/C, r2 (projected) accepts it.
        ar = _owner(1)
        e, c = G.mpq(Q(15559.566813180927)), G.mpq(Q(12447.653450544753))
        low, t = e/c, 15559.566813180927/12447.653450544753
        self.assertLess(Q(t), Q(15559.566813180927)/Q(12447.653450544753))
        self.assertFalse(CC._in_bounds(ar, False, e, c, t, low, low*2))
        self.assertTrue(CC._in_bounds(ar, True, e, c, t, low, low*2))
        self.assertFalse(CC._in_bounds(ar, True, e - G.mpq(Q(1, 10**80)), c, t, low, low*2))


if __name__ == '__main__':
    unittest.main()
