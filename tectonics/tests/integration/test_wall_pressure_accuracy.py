"""#76. Independent Cartesian moments for carved pressure walls."""
from fractions import Fraction as Q
import unittest

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.coupling import pressure_coupling as C, spatial_pressure as S
from atlas_tectonics.integration.geometry.differential_pressure import _KernelPose
from atlas_tectonics.integration.geometry.volume import CartesianCell


A, B = (0, 0, 1), (1, 0, 0)
IDENTITY = tuple(tuple(Q(i == j) for j in range(3)) for i in range(3))
EXACT = _KernelPose(IDENTITY, Q(0))
PROFILES = tuple(((Q(1), Q(5), Q(1), Q(p)),) for p in (2, 6))


def _moments():
    # x,z in [1,2]. Split at x=z so the exit along a ray is always 2r/x
    # on the lower triangle. Reflection changes the z moment into the x moment.
    t, w = np.polynomial.legendre.leggauss(16)
    x = (3+t[:, None])/2
    z = 1+(x-1)*(t+1)/2
    r = np.hypot(x, z)
    weights = w[:, None]*w*(x-1)*(x+z)/4
    return tuple(float(np.sum(weights*f)) for f in (r, r-1/r**2, (2/x-1)*r))


class WallPressureAccuracy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.moments = _moments()

    def setUp(self):
        self.budget = WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        self.plus, self.minus, self.both = (self.box(*pair) for pair in ((0, 1), (-1, 0), (-1, 1)))

    def box(self, lo, hi):
        return CartesianCell((1, lo, 1), (2, hi, 2), budget=self.budget)

    def wall(self, box, pose, donors=(), *, gravity=0, width=Q(1, 1000), held=None, density=True):
        options = dict(support_radius=1, gravity=gravity, width=width, max_leaves=256, budget=self.budget)
        if pose is None:
            return C.wall_integrals(A, B, PROFILES, [c for c, _ in donors], [d for _, d in donors], box, **options)
        regions = [dict(cell=c, density=Q(d), side=None, radial=(Q(1), Q(5)), cone=()) for c, d in donors]
        return S.moving_wall_integrals(A, B, PROFILES, regions, box, pose, radius=5,
                                       compute_density=density, _held=held, **options)

    def check_moment(self, bounds, value):
        # -(a cross b) cross (x,0,z) = (-z,0,x).
        for (lo, hi), expected in zip(bounds, (-value, 0, value), strict=True):
            self.assertLessEqual(float(lo), expected+1e-12)
            self.assertGreaterEqual(float(hi), expected-1e-12)

    def test_side_halves_and_seam(self):
        for pose in (None, EXACT):
            with self.subTest(moving=pose is not None):
                for cell, pressure in ((self.plus, 1), (self.minus, 3), (self.both, 4)):
                    delta, removed, _ = self.wall(cell, pose)
                    self.check_moment(delta, 0)
                    self.check_moment(removed, 1.5*pressure)
                for seam in (Q(-1, 100), Q(0), Q(1, 100)):
                    left, right = (self.wall(c, pose)[1] for c in (self.box(-1, seam), self.box(seam, 1)))
                    self.check_moment([C._add(l, r) for l, r in zip(left, right, strict=True)], 6)

    def test_donor_sides_and_density_are_independent(self):
        radial, kernel, column = self.moments
        donors = ((self.plus, 2), (self.minus, 4))
        for pose in (None, EXACT):
            held = {}
            for cell, sides in ((self.plus, (0,)), (self.minus, (1,)), (self.both, (0, 1))):
                with self.subTest(moving=pose is not None, sides=sides):
                    delta, removed, _ = self.wall(cell, pose, donors, gravity=1, held=held,
                                                  width=4 if pose is None else Q(1, 100))
                    self.check_moment(delta, 4*kernel/6)
                    expected = sum(((7+4*i)*1.5-radial+(1+2*i)*column)/2 for i in sides)
                    self.check_moment(removed, expected)

    def test_pose_contact_and_excluded_strip(self):
        error = Q(1, 10**10)
        axis = _KernelPose(IDENTITY, error, history=(((0, error/2, 0), 1),))
        # The opposite donor cannot consume the receiver's strip allowance.
        # Extending y beyond the outer radius disables the strip shortcut
        # without changing this wall. The leaf fallback must also ignore −y.
        for receiver, width in ((self.plus, Q(1, 1000)), (self.box(0, 5), 16)):
            _, removed, _ = self.wall(receiver, axis, ((self.minus, 10**9),),
                                      gravity=1, density=False, width=width)
            self.check_moment(removed, (7*1.5-self.moments[0])/2)
        tilted = _KernelPose(IDENTITY, error, history=(((error/2, 0, 0), 1),))
        with self.assertRaisesRegex(C.PressureCouplingRefused, 'width'):
            self.wall(self.plus, tilted)
        _, removed, _ = self.wall(self.plus, tilted, width=32)
        self.check_moment(removed, 0)
        self.check_moment(removed, 1.5)
        _, removed, _ = self.wall(self.box(Q(-1, 1000), 1), tilted)
        self.check_moment(removed, 6)
        # Two rotation axes prevent the representative-strip shortcut.
        step = error/4
        mixed = _KernelPose(IDENTITY, error, history=(((step, 0, 0), 1), ((0, step, 0), 1)))
        delta, removed, _ = self.wall(self.both, mixed, ((self.both, 2),), gravity=1, width=4)
        radial, kernel, column = self.moments
        self.check_moment(delta, kernel/3)
        self.check_moment(removed, 9*1.5-radial+column)

    def test_uncertain_receiver_encloses_absent_trace(self):
        error = Q(1, 10**10)
        tilted = _KernelPose(IDENTITY, error, history=(((error/2, 0, 0), 1),))
        # The lower face lies between the erosion margin (5e) and every
        # vertex's signed error (>=6e). The inner polygon survives, but
        # neither half-trace is certified by the vertex bounds.
        receiver = CartesianCell((3, -11*error/2, 3), (Q(13, 4), 1, Q(13, 4)), budget=self.budget)
        donor = CartesianCell((2, -1, 2), (4, 1, 4), budget=self.budget)
        _, removed, _ = self.wall(receiver, tilted, ((donor, 3),), gravity=1, density=False, width=20)
        self.check_moment(removed, 0)


if __name__ == '__main__':
    unittest.main()
