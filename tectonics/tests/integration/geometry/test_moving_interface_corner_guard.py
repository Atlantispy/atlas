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


def _ray(direction, spin, prior=()):
    return {'direction': _vec(direction), 'angular_velocity_rad_s': _vec(spin),
            'prior_rotations': G._history_record(tuple((tuple(Q(q) for q in w), Q(dt)) for w, dt in prior))}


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


def _posed_corner():
    """aiv342 IV2 [341b63e3]: the corner case one interval on, both rays posed about the same axis."""
    cut = {'kind': 'rotated-normal', 'normal': _vec((1, 1, 1)), 'angular_velocity_rad_s': _vec((0, 0, Q(1, 10)))}
    return _interface(_ray((0, 0, -1), (0, 0, 0), (((0, 0, 0), Q(1, 100)),)),
                      _ray((1, 0, -1), (0, 0, Q(-1, 10)), (((0, 0, Q(-1, 9)), Q(1, 100)),)), {'c0': cut})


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

    def test_coaxial_prior_poses_settle_in_one_leaf(self):
        self._one_leaf_on_both_routes(_posed_corner())

    def test_cone_corner_prior_poses(self):
        # a.b = 0 unposed; b turned 1/2 rad about z makes G reach B+sqrt(K) = 2 > sqrt(H) = sqrt(2) at (1, 1).
        z, x = (0, 0, 1), (1, 0, 0)
        cases = {'equal net turns keep the Gram entry': ((((z, 1),), ((z, Q(1, 2)), (z, Q(1, 2)))), True),
                 'unequal net turns refuse the rigid shortcut': (((), ((z, Q(1, 2)),)), False),
                 'non-coaxial poses decline': ((((z, Q(1, 2)),), ((x, Q(1, 2)),)), False),
                 'a zero-duration pose is no pose': ((((x, 0),), ()), True)}
        with B._Arena(WorkBudget(1 << 20)) as arena:
            for label, ((prior_a, prior_b), expected) in cases.items():
                with self.subTest(label):
                    first, second = _ray((1, 0, 1), (0, 0, 0), prior_a), _ray((-1, 0, 1), (0, 0, 0), prior_b)
                    self.assertIs(IM._cone_corner_inside(first, second, Q(1), Q(1), arena), expected)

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


class PhysicalRoot(unittest.TestCase):
    def test_point_needs_only_live_reservations(self):
        case = _corner()
        point = ((Q(0), Q(0)), (Q(1), Q(1)))
        case['fallback'] = mock.Mock(return_value=point)
        budget = WorkBudget(64 << 10, max_predicate_work_units=1)
        with mock.patch.object(IM, '_compiled_leaf_factory', None), B._Arena(budget) as arena:
            self.assertEqual(IM.integrate(**case, arena=arena), (point, 1, True))
        case['fallback'].assert_called_once_with(Q(0), case['duration'], 0)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_nonpoint_still_narrows_once_with_loose_targets(self):
        case = _corner()
        case.update(max_leaves=1, widths=(Q(30), Q(30)))
        for compiled in (False, True):
            fallback = mock.Mock(return_value=((Q(-10), Q(10)),)*2)
            case['fallback'] = fallback
            (values, leaves, met), _ = _run(case, compiled=compiled)
            self.assertEqual((leaves, met), (1, True))
            self.assertTrue(all(hi-lo < 20 for lo, hi in values))
            fallback.assert_called_once_with(Q(0), case['duration'], 0)

    def test_one_sided_root_preserves_mandatory_refusals(self):
        from atlas_shared.execution.budgets import MemoryLimitError, PredicateWorkLimitError

        case = _corner()
        case.update(max_leaves=1, widths=(Q(30), Q(30)))
        for budget, error in ((WorkBudget(64 << 10), MemoryLimitError),
                              (WorkBudget(64 << 20, max_predicate_work_units=1), PredicateWorkLimitError)):
            case['fallback'] = mock.Mock(return_value=((Q(0), Q(0)), (Q(0), Q(1))))
            with mock.patch.object(IM, '_compiled_leaf_factory', None), self.assertRaises(error):
                with B._Arena(budget) as arena:
                    IM.integrate(**case, arena=arena)
            case['fallback'].assert_called_once_with(Q(0), case['duration'], 0)
            self.assertEqual(budget.reserved_bytes, 0)

    def test_required_native_selection_precedes_exact_root(self):
        import os
        from atlas_tectonics._private.codecs import compact_restart_patch

        case = _corner()
        case['fallback'] = mock.Mock(return_value=((Q(0), Q(0)),)*2)
        with (mock.patch.dict(os.environ, ATLAS_MI_NATIVE='required'),
              mock.patch.object(compact_restart_patch, 'load_native_library', return_value=None),
              mock.patch.object(J3.MI, 'selected', J3.MI.selected.__wrapped__),
              self.assertRaises(J3.MI.MIKernelPinError)):
            _run(case, compiled=True)
        case['fallback'].assert_not_called()


if __name__ == '__main__':
    unittest.main()
