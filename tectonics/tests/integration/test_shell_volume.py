from fractions import Fraction as Q
from itertools import product
import unittest

from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import volume_bounds as B
from atlas_tectonics.integration.geometry.shell_volume import shell_volume
from tests.fixtures.shell_heat_fixtures import PI

BALL = ((-2, -2, -2), (2, 2, 2))
KERNELS = tuple({id(k): k for k in (B, B._resident())}.values())


class ShellVolumeTests(unittest.TestCase):
    def setUp(self):
        self.budget = WorkBudget(1 << 26)

    def measure(self, box, inner, outer, planes=(), kernel=None, bits=96):
        """The shell inside a box and the halfspaces ``(normal, limit)``."""
        kernel = B._resident() if kernel is None else kernel
        with B._Arena(self.budget) as arena:
            poly = kernel._owned_box(V.CartesianCell(*box, budget=self.budget), arena)
            for normal, limit in planes:
                poly = kernel._clip(poly, kernel._plane((*map(Q, normal), Q(limit))), arena)
            return shell_volume(poly, Q(inner), Q(outer), bits, arena)

    def assertEncloses(self, bounds, low, high, width=Q(1, 10**24)):
        """The true value lies in ``[low, high]``: exact when both are equal, else a bracket from pi."""
        self.assertLessEqual(bounds[0], high)
        self.assertGreaterEqual(bounds[1], low)
        self.assertLessEqual(bounds[1]-bounds[0], width)

    def assertPi(self, bounds, multiple):
        self.assertEncloses(bounds, multiple*PI[0], multiple*PI[1])

    def test_shapes_with_known_volumes(self):
        cap = lambda r, c: (r-c)**2*(2*r+c)/3 if r > c else Q(0)
        inner, outer, half = Q(3, 4), Q(1), Q(1, 2)
        shell = Q(4, 3)*(outer**3-inner**3)
        for kernel in KERNELS:
            for name, box, r, expected in (
                    ('whole shell', BALL, inner, shell),
                    ('octant', ((0, 0, 0), (2, 2, 2)), inner, shell/8),
                    ('cap', ((half, -2, -2), (2, 2, 2)), inner, cap(outer, half)-cap(inner, half)),
                    ('cap touching the inner sphere', ((half, -2, -2), (2, 2, 2)), half, cap(outer, half)),
                    ('band with two rings', ((-half, -2, -2), (half, 2, 2)), inner,
                     shell-2*(cap(outer, half)-cap(inner, half))),
                    ('thin shell', BALL, 1-Q(1, 10**6), Q(4, 3)*(1-(1-Q(1, 10**6))**3))):
                with self.subTest(name, kernel=kernel.__name__):
                    self.assertPi(self.measure(box, r, outer, kernel=kernel), expected)

    def test_pieces_cut_away_from_the_centre_add_up(self):
        shell = Q(4, 3)*(1-Q(3, 4)**3)
        # The second set of cuts meets the outer sphere at single points and along no arc.
        for cuts in ((Q(1, 5), Q(-1, 7), Q(1, 3)), (Q(3, 5), Q(4, 5), Q(0)), (Q(1, 10**15), Q(0), Q(-1, 10**15))):
            low = high = Q(0)
            for sides in product((0, 1), repeat=3):
                box = tuple(zip(*((c, 2) if s else (-2, c) for s, c in zip(sides, cuts, strict=True)), strict=True))
                bounds = self.measure(box, Q(3, 4), 1)
                low, high = low+bounds[0], high+bounds[1]
            with self.subTest(cuts=cuts):
                self.assertPi((low, high), shell)

    def test_oblique_cuts_and_both_kernels(self):
        planes = (((3, -2, 5), 1), ((-1, 4, 2), Q(-1, 3)), ((7, 1, -3), 0))
        shell, low, high = Q(4, 3)*(1-Q(3, 4)**3), Q(0), Q(0)
        for signs in product((1, -1), repeat=3):
            cut = [(tuple(s*x for x in normal), s*limit) for s, (normal, limit) in zip(signs, planes, strict=True)]
            bounds = [self.measure(BALL, Q(3, 4), 1, cut, kernel) for kernel in KERNELS]
            self.assertEqual(len(set(bounds)), 1)
            low, high = low+bounds[0][0], high+bounds[0][1]
        self.assertPi((low, high), shell)

    def test_pieces_missing_a_sphere(self):
        small = ((Q(1, 10),)*3, (Q(1, 5),)*3)
        self.assertEqual(self.measure(small, 1, 2), (0, 0))              # inside the hole
        self.assertEncloses(self.measure(((3, 0, 0), (4, 1, 1)), 1, 2), 0, 0)
        self.assertEncloses(self.measure(((1, 0, 0), (2, 1, 1)), Q(1, 2), 3), 1, 1)  # wholly in the layer

    def test_earth_layer(self):
        volume = Q(6371000**3-6364000**3, 6)
        for bits, width in ((24, volume), (96, volume/10**20)):     # the octant away from the coordinate planes
            low = high = Q(0)
            for sides in product((0, 1), repeat=3):
                box = tuple(zip(*((-150000, 0) if s else (-6371000, -150000) for s in sides), strict=True))
                bounds = self.measure(box, 6364000, 6371000, bits=bits)
                low, high = low+bounds[0], high+bounds[1]
            with self.subTest(bits=bits):
                self.assertEncloses((low, high), volume*PI[0], volume*PI[1], width)

    def test_only_the_result_stays_reserved(self):
        with B._Arena(self.budget) as arena:
            kernel = B._resident()
            poly = kernel._owned_box(V.CartesianCell(*BALL, budget=self.budget), arena)
            before = self.budget.reserved_bytes
            bounds = shell_volume(poly, Q(3, 4), Q(1), 96, arena)
            self.assertLessEqual(self.budget.reserved_bytes-before, V._keep_bytes(bounds, 2)+32*arena.work_units)
            self.assertTrue(all(type(x) is Q and type(x.numerator) is int for x in bounds))
            held = self.budget.reserved_bytes
            with self.budget.reserve(self.budget.max_bytes-held-4096), self.assertRaises(MemoryLimitError):
                shell_volume(poly, Q(3, 4), Q(1), 96, arena)
        self.assertEqual(self.budget.reserved_bytes, 0)


if __name__ == '__main__':
    unittest.main()
