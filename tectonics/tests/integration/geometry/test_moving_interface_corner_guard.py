"""Chart-corner start zeros and constant residuals on moving interfaces (#114, aiv335 spins)."""
from fractions import Fraction as Q
from types import SimpleNamespace
import unittest
from unittest import mock

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.geometry import moving_interface_moments as IM
from atlas_tectonics.integration.geometry import volume_bounds as B

LAYER = SimpleNamespace(top_radius_m=Q(10), bottom_radius_m=Q(8))
CELL = SimpleNamespace(basis=((1, 0, 0), (0, 1, 0), (0, 0, 1)), origin_m=(Q(0),)*3, lower_m=(Q(-10),)*3, upper_m=(Q(10),)*3)


def _vec(v):
    return G._store_vec(tuple(Q(x) for x in v))


def _ray(direction, spin):
    return {'direction': _vec(direction), 'angular_velocity_rad_s': _vec(spin), 'prior_rotations': ()}


def _interface(first, second, constraints):
    return dict(layer=LAYER, cell=CELL, first=first, second=second, outward_sign=1, omega=(Q(0), Q(0), Q(1, 12)),
                constraints=constraints, literals=tuple((name, 1) for name in constraints), duration=Q(1, 100),
                widths=(Q(1, 10**12), Q(1, 10**12)), max_leaves=4,
                fallback=lambda t0, t1, level: ((Q(-10), Q(10)), (Q(-10), Q(10))))


def _constant_residual():
    """aiv335 [5551]: the corner stays on the z axis, and a 1e-17 tilt leaves a constant residual."""
    cut = {'kind': 'snapshot-rotated', 'snapshot_offset_s': G._qtext(Q(0)), 'angular_velocity_rad_s': _vec((0, 0, Q(1, 10))),
           'constraint': {'kind': 'rotated-normal', 'normal': _vec((1, Q(1, 3), Q(1, 10**17))),
                          'angular_velocity_rad_s': _vec((0, 0, 0))}}
    return _interface(_ray((1, 0, 1), (0, 0, Q(-1, 10))), _ray((0, 0, 1), (0, 0, 0)),
                      {'c_diag': cut, 'c_keep': {'kind': 'fixed-plane', 'normal': _vec((1, 0, 0)), 'offset': G._qtext(Q(-1))}})


def _corner():
    """aiv335 [1900]: a moving cut passes through the authored corner x(0) = (10, 0, -10)."""
    cut = {'kind': 'rotated-normal', 'normal': _vec((1, 1, 1)), 'angular_velocity_rad_s': _vec((0, 0, Q(1, 10)))}
    return _interface(_ray((0, 0, -1), (0, 0, 0)), _ray((1, 0, -1), (0, 0, Q(-1, 10))), {'c0': cut})


def _run(case, *, compiled, reverse=False):
    G._ROTATION_TABLE.clear()
    if reverse:
        case = {**case, 'constraints': dict(reversed(list(case['constraints'].items()))), 'literals': case['literals'][::-1]}
    with mock.patch.object(IM, '_compiled_leaf_factory', J3.make_leaf_evaluator if compiled else None):
        with B._Arena(WorkBudget(64 << 20, max_predicate_work_units=1 << 28)) as arena:
            return IM.integrate(**case, arena=arena), arena.work_units


class MovingInterfaceCornerGuard(unittest.TestCase):
    def _one_leaf_on_both_routes(self, case):
        (result, leaves, met), work = _run(case, compiled=True)
        self.assertEqual((leaves, met), (1, True))
        self.assertEqual(_run(case, compiled=False), ((result, leaves, met), work))
        self.assertEqual(_run(case, compiled=True, reverse=True), ((result, leaves, met), work))

    def test_constant_residual_settles_in_one_leaf(self):
        self._one_leaf_on_both_routes(_constant_residual())

    def test_exact_corner_start_zero_settles_in_one_leaf(self):
        self._one_leaf_on_both_routes(_corner())

    def test_irrational_corner_and_near_misses(self):
        # a=(1,0,0), b=(1,1,1): S=2, so the corner (10, 10) is x(0) = (10, 5*sqrt(2), 5*sqrt(2)).
        a, b = (Q(1), Q(0), Q(0)), (Q(1), Q(1), Q(1))
        face = (IM.O._cross(a, b), Q(0))
        cases = {((1, 0, 0), Q(10)): True, ((-1, 0, 0), Q(-10)): True, ((1, 0, 0), Q(10)+Q(1, 10**18)): False,
                 ((1, 1, 0), Q(10)): False, ((0, 1, -1), Q(0)): True, ((0, 1, -1), Q(1, 10**18)): False}
        with B._Arena(WorkBudget(1 << 20)) as arena:
            for (normal, offset), expected in cases.items():
                with self.subTest(normal=normal, offset=offset):
                    new = (tuple(Q(q) for q in normal), offset)
                    self.assertIs(IM._corner_start_zero(new, face, a, (Q(10), Q(10)), arena), expected)


if __name__ == '__main__':
    unittest.main()
