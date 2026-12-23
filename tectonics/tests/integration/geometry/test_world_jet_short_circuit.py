"""Behavioural tests for T._normal(..., exact=True) and face-first world_jet (CW-4b)."""
from contextlib import nullcontext
from fractions import Fraction as Q
from types import SimpleNamespace
import unittest
from unittest import mock

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.geometry import moving_face_moments as T
from atlas_tectonics.integration.geometry import moving_interface_moments as IM
from atlas_tectonics.integration.geometry import volume_bounds as B

LAYER = SimpleNamespace(top_radius_m=Q(10), bottom_radius_m=Q(8))
CELL = SimpleNamespace(basis=((1, 0, 0), (0, 1, 0), (0, 0, 1)), origin_m=(Q(0),)*3,
                       lower_m=(Q(-10),)*3, upper_m=(Q(10),)*3)


def _vec(v):
    return G._store_vec(tuple(Q(x) for x in v))


def _ray(direction, spin, prior=()):
    return {'direction': _vec(direction), 'angular_velocity_rad_s': _vec(spin),
            'prior_rotations': G._history_record(tuple((tuple(Q(q) for q in w), Q(dt)) for w, dt in prior))}


def _noncoaxial_edge(spin0=(0, 0, 0), spin1=(0, 0, 0)):
    return {'kind': 'moving-ray-edge', 'rays': (
        _ray((1, 0, 0), spin0, (((1, 0, 0), Q(1, 10)),)),
        _ray((0, 1, 0), spin1, (((0, 1, 0), Q(1, 10)),)),
    )}


def _nonpoint_edge():
    return {'kind': 'moving-ray-edge', 'rays': (
        _ray((1, 1, 0), (0, 0, Q(1, 10)), (((0, 0, Q(1, 7)), Q(1, 10)),)),
        _ray((1, 0, 1), (Q(1, 10), 0, 0), (((Q(1, 9), 0, 0), Q(1, 10)),)),
    )}


def _snapshot_noncoaxial():
    inner = {'kind': 'rotated-normal', 'normal': _vec((1, 1, 0)),
             'angular_velocity_rad_s': _vec((Q(1, 10), 0, 0))}
    return {'kind': 'snapshot-rotated', 'snapshot_offset_s': G._qtext(Q(1, 10)),
            'angular_velocity_rad_s': _vec((0, 0, Q(1, 10))), 'constraint': inner}


class WorldJetShortCircuitTests(unittest.TestCase):
    def _eval_pair(self, constraint, *, preposed=False):
        def run(exact):
            G._ROTATION_TABLE.clear()
            budget = WorkBudget(64 << 20, max_predicate_work_units=1 << 28)
            with B._Arena(budget) as arena:
                jets = T._Jets(T._RationalIntervals(), budget=arena.resource)
                kwargs = {'exact': exact}
                if preposed:
                    def prefix(index):
                        ray = constraint['rays'][index]
                        charges = IM._RotationCharges(arena)
                        vec = tuple((q, q) for q in G._load_vec(ray['direction']))
                        for w, dur in G._history(ray.get('prior_rotations', ())):
                            vec = G._rotation_boxes(vec, w, dur, dur, T.POSE_LEVEL, charges)
                        return (vec, G._load_vec(ray['angular_velocity_rad_s']), tuple(charges.counts), ()), False
                    kwargs['preposed_rays'] = prefix
                out = T._normal(constraint, (Q(0), Q(0)), jets, arena, **kwargs)
                work = arena.work_units
            return out, work, budget.reserved_bytes

        return run(True), run(False)

    def test_point_jets_match_full_normal_and_work(self):
        cases = [
            ('fixed-plane', {'kind': 'fixed-plane', 'normal': _vec((1, 2, 3)), 'offset': G._qtext(Q(5, 7))}, False),
            ('rotated-normal', {'kind': 'rotated-normal', 'normal': _vec((1, 0, 1)),
                                'angular_velocity_rad_s': _vec((0, 0, Q(1, 10)))}, False),
            ('moving-ray-edge-point', {'kind': 'moving-ray-edge', 'rays': (
                _ray((1, 0, 0), (0, 0, Q(1, 10))),
                _ray((0, 1, 0), (0, 0, Q(1, 10))),
            )}, True),
            ('moving-ray-edge-noncoaxial-zero-prior', {'kind': 'moving-ray-edge', 'rays': (
                _ray((1, 0, 0), (0, 0, Q(1, 10))),
                _ray((0, 1, 0), (0, 0, Q(-1, 10))),
            )}, False),
            ('snapshot-rotated-point', {'kind': 'snapshot-rotated', 'snapshot_offset_s': G._qtext(Q(0)),
                                        'angular_velocity_rad_s': _vec((0, 0, Q(1, 10))),
                                        'constraint': {'kind': 'fixed-plane', 'normal': _vec((1, 1, 0)),
                                                       'offset': G._qtext(Q(1, 3))}}, False),
        ]
        for label, constraint, preposed in cases:
            with self.subTest(label):
                got, want = self._eval_pair(constraint, preposed=preposed)
                self.assertIsNotNone(got[0])
                self.assertEqual(got, want)
                self.assertEqual(got[2], 0)

    def test_nonpoint_k0_returns_none_with_matching_work_and_zero_reserved(self):
        resolved = {'kind': 'rotated-normal', 'normal': _vec((1, 1, 0)),
                    'angular_velocity_rad_s': _vec((0, 0, Q(1, 10)))}
        fake_box = ((Q(1), Q(2)), (Q(0), Q(0)), (Q(0), Q(0)))
        for label, constraint, patch_rot in (
            ('moving-ray-edge', _nonpoint_edge(), False),
            ('snapshot-rotated', _snapshot_noncoaxial(), False),
            ('resolved-path', resolved, True),
        ):
            with self.subTest(label):
                if not patch_rot:
                    self.assertIsNone(G._rigid_plane_path(constraint))
                cm = mock.patch.object(G, '_rotation_boxes', return_value=fake_box) if patch_rot else nullcontext()
                with cm:
                    got, want = self._eval_pair(constraint)
                self.assertIsNone(got[0])
                self.assertTrue(any(lo != hi for coord in want[0][0] for lo, hi in (coord[0],)))
                self.assertEqual(got[1], want[1])
                self.assertEqual(got[2], 0)

    def test_zero_factor_interval_collapse_matches_full_normal(self):
        # [1, 2] * [0, 0] == [0, 0]: k=0 cross product collapses to exact zero despite non-point rays.
        box_a = ((Q(1), Q(2)), (Q(0), Q(0)), (Q(0), Q(0)))
        box_b = ((Q(3), Q(4)), (Q(0), Q(0)), (Q(0), Q(0)))
        for label, spins, expect_point in (
            ('zero-spins-stays-exact-point', ((0, 0, 0), (0, 0, 0)), True),
            ('nonzero-spin-keeps-full-jet', ((0, 0, Q(1, 10)), (0, 0, 0)), False),
        ):
            with self.subTest(label):
                constraint = _noncoaxial_edge(*spins)
                self.assertIsNone(G._rigid_plane_path(constraint))

                def fake_rot(vector, omega, a, b, level, arena):
                    if a == b == Q(0):
                        return box_a if vector[0][0] == 1 else box_b
                    return vector

                with mock.patch.object(G, '_rotation_boxes', side_effect=fake_rot):
                    got, want = self._eval_pair(constraint)
                self.assertIsNotNone(got[0])
                self.assertEqual(got, want)
                self.assertEqual(got[2], 0)
                is_point = all(lo == hi for coord in got[0][0] for lo, hi in coord)
                self.assertIs(is_point, expect_point)

    def test_early_exit_integrate_output_parity(self):
        cut = {'kind': 'rotated-normal', 'normal': _vec((1, 1, 1)),
               'angular_velocity_rad_s': _vec((0, 0, Q(1, 10)))}
        cases = (
            ('exact-face', _ray((0, 0, -1), (0, 0, 0)), _ray((1, 0, -1), (0, 0, Q(-1, 10)))),
            ('nonpoint-face',
             _ray((1, 1, 0), (0, 0, Q(1, 10)), (((0, 0, Q(1, 7)), Q(1, 10)),)),
             _ray((1, 0, 1), (Q(1, 10), 0, 0), (((Q(1, 9), 0, 0), Q(1, 10)),))),
        )
        orig_normal = T._normal

        def run_integrate(first, second, *, use_exact):
            G._ROTATION_TABLE.clear()
            budget = WorkBudget(64 << 20, max_predicate_work_units=1 << 28)

            def adapt(constraint, bounds, J, arena, *, path=T._undecoded_path, preposed_rays=None, exact=False):
                return orig_normal(constraint, bounds, J, arena, path=path,
                                   preposed_rays=preposed_rays, exact=exact if use_exact else False)

            with (mock.patch.object(IM, '_compiled_leaf_factory', None),
                  mock.patch.object(T, '_normal', side_effect=adapt),
                  B._Arena(budget) as arena):
                out = IM.integrate(
                    layer=LAYER, cell=CELL, first=first, second=second, outward_sign=1,
                    omega=(Q(0), Q(0), Q(1, 12)), constraints={'c0': cut},
                    literals=(('c0', 1),), duration=Q(1, 100),
                    widths=(Q(1, 10**12), Q(1, 10**12)), max_leaves=4,
                    fallback=lambda t0, t1, level: ((Q(-10), Q(10)), (Q(-10), Q(10))),
                    arena=arena,
                )
                work = arena.work_units
            return out, work, budget.reserved_bytes

        for label, first, second in cases:
            with self.subTest(label):
                got, got_wu, got_res = run_integrate(first, second, use_exact=True)
                want, want_wu, want_res = run_integrate(first, second, use_exact=False)
                self.assertEqual(got, want)
                self.assertEqual(got_res, 0)
                self.assertEqual(want_res, 0)
                self.assertLessEqual(got_wu, want_wu)

    def test_exact_false_path_and_rotation_cache_unaffected(self):
        for label, constraint in (
            ('moving-ray-edge', _nonpoint_edge()),
            ('snapshot-rotated', _snapshot_noncoaxial()),
        ):
            with self.subTest(label):
                G._ROTATION_TABLE.clear()
                budget = WorkBudget(64 << 20, max_predicate_work_units=1 << 28)
                with B._Arena(budget) as arena:
                    jets = T._Jets(T._RationalIntervals())
                    full_first = T._normal(constraint, (Q(0), Q(0)), jets, arena)
                    self.assertIsNotNone(full_first)
                    self.assertIsNone(T._normal(constraint, (Q(0), Q(0)), jets, arena, exact=True))
                    full_after = T._normal(constraint, (Q(0), Q(0)), jets, arena)
                    self.assertEqual(full_after, full_first)
                self.assertEqual(budget.reserved_bytes, 0)

                G._ROTATION_TABLE.clear()
                with B._Arena(WorkBudget(64 << 20, max_predicate_work_units=1 << 28)) as arena:
                    jets = T._Jets(T._RationalIntervals())
                    self.assertIsNone(T._normal(constraint, (Q(0), Q(0)), jets, arena, exact=True))
                    full_after_exact = T._normal(constraint, (Q(0), Q(0)), jets, arena)
                    self.assertEqual(full_after_exact, full_first)


if __name__ == '__main__':
    unittest.main()
