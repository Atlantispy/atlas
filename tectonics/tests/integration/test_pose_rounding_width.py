"""Pose-rounding enclosure and width bounds, coaxial axis preservation, and differential mesh deviation enclosure."""
from fractions import Fraction as Q
import gc
from pathlib import Path
import sys
import unittest

from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_shared.execution import budgets as R
from atlas_tectonics.integration.coupling import exterior_mesh as E
from atlas_tectonics.integration.coupling import spatial_pressure as SP
from atlas_tectonics.integration.geometry import differential_mesh as H
from atlas_tectonics.integration.geometry import differential_pressure as DP
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import volume_bounds as B
from atlas_tectonics.integration.geometry import volume_overlap as O
from atlas_tectonics.integration.geometry import wall_measures as W

if not __package__ or __package__ == 'integration':
    if not __package__:
        _tests_root = str(Path(__file__).resolve().parents[1])
        if _tests_root not in sys.path:
            sys.path.insert(0, _tests_root)
    from fixtures.differential_fixtures import octant
else:
    from ..fixtures.differential_fixtures import octant

DURATION = Q(float(3.15576e13))
RAY = tuple(Q(float(v)) for v in (0.6, 0.0, 0.8))
ZERO = (Q(0),) * 3
AXIS = tuple(Q(float(v)) for v in (0.36, -0.48, 0.8))
OTHER_AXIS = tuple(Q(float(v)) for v in (0.8, 0.6, 0.0))
WIDTH_BOUND_RATIO = Q(2) ** (1 - 12)
PREFIX_MAX = 8
OPERATOR_GOAL = Q(1, 10**20)


def _norm2(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b, strict=True))


class PoseRoundingWidthTests(unittest.TestCase):
    def _assert_local(self, rounded, radius, unrounded, exact_radius, scale):
        added = radius - exact_radius
        if not scale:
            self.assertEqual(rounded, unrounded)
            self.assertEqual(added, 0)
            return
        self.assertGreater(added, 0)
        self.assertGreaterEqual(added * added, _norm2(rounded, unrounded))
        self.assertLess(added, WIDTH_BOUND_RATIO * scale)

    def test_range_rounded_to_its_own_step(self):
        long = Q(1, 3**2000)
        for low, high in ((Q(1, 3), Q(1, 3)+long), (-Q(2, 7), Q(5, 9)+long), (Q(0), long)):
            with self.subTest(low=float(low), high=float(high)):
                a, b = W._outward_own((low, high))
                self.assertTrue(a <= low and high <= b)
                self.assertLess((low-a)+(b-high), (high-low)*Q(2)**(1-W.OWN_GAP_BITS))
                self.assertEqual({q.denominator & (q.denominator-1) for q in (a, b)}, {0})
        self.assertEqual(W._outward_own((Q(1, 3), Q(1, 3))), (Q(1, 3), Q(1, 3)))    # exact stays exact
        kept = (Q(1, 3), Q(2, 3))
        self.assertEqual(W._outward_own(kept, Q(1, 3)), kept)                       # never past the asked width
        tiny = Q(1, 3**200)
        self.assertEqual(W._outward_own((tiny, Q(1)))[0], tiny)                     # a nonzero end stays nonzero
        self.assertEqual(W._outward_own((-Q(1), -tiny))[1], -tiny)

    def test_ray_pose_rounding_enclosure_and_width(self):
        budget = R.WorkBudget(1 << 32)
        patterns = (
            (tuple(Q(float(3.17e-15)) * c for c in AXIS),),
            (tuple(Q(float(3.17e-15)) * c for c in AXIS), tuple(Q(float(3.17e-15)) * c for c in OTHER_AXIS)),
        )
        with B._Arena(budget) as arena:
            for pattern in patterns:
                for level in (0, 24):
                    prev_v, prev_e = RAY, Q(0)
                    for k in range(1, PREFIX_MAX + 1):
                        history = tuple((pattern[i % len(pattern)], DURATION) for i in range(k))
                        w = history[-1][0]
                        v, e = W._pose_vector(RAY, ZERO, DURATION, DURATION, level, arena, history)
                        u, delta = W._rotated_normal(prev_v, w, DURATION, DURATION, level, arena)
                        target = max(map(abs, prev_v)) / Q(2 ** (32 + 2 * level))
                        self._assert_local(v, e, u, prev_e + delta, delta and min(delta, target))
                        sv, se = W._pose_vector(RAY, w, Q(0), DURATION, level, arena, history[:-1])
                        su, sdelta = W._rotated_normal(prev_v, w, Q(0), DURATION, level, arena)
                        self._assert_local(sv, se, su, prev_e + sdelta, sdelta and min(sdelta, target))
                        end = W._pose_vector(RAY, w, DURATION, DURATION, level, arena, history[:-1])
                        start = W._pose_vector(RAY, pattern[k % len(pattern)], Q(0), Q(0), level, arena, history)
                        self.assertEqual(end, (v, e))
                        self.assertEqual(start, (v, e))
                        prev_v, prev_e = v, e
            v0, e0 = W._pose_vector(RAY, patterns[0][0], Q(0), Q(0), 24, arena)
            self.assertEqual(v0, RAY)
            self.assertEqual(e0, 0)

    def test_quat_pose_rounding_enclosure_and_coaxial_axis(self):
        w_coax = tuple(Q(float(3.17e-15)) * c for c in AXIS)
        w_other = tuple(Q(float(3.17e-15)) * c for c in OTHER_AXIS)
        budget = R.WorkBudget(1 << 32)
        seg = lambda w: dict(angular_velocity_rad_s=[V._encoded(q) for q in w],
                             start_time_s=V._encoded(Q(0)), end_time_s=V._encoded(DURATION))
        zero_seg = seg(ZERO)
        with B._Arena(budget) as arena:
            rq0, e0 = E._representative_pose([zero_seg, zero_seg], OPERATOR_GOAL, arena)
            self.assertEqual(rq0, (Q(1), Q(0), Q(0), Q(0)))
            self.assertEqual(e0, 0)

            coax_pattern = (w_coax, ZERO, tuple(2 * c for c in w_coax))
            for kind, pattern in (('coaxial', coax_pattern), ('alternating', (w_coax, w_other))):
                rates = [pattern[i % len(pattern)] for i in range(PREFIX_MAX)]
                segs = [seg(w) for w in rates]
                prev_q, prev_e = (Q(1), Q(0), Q(0), Q(0)), Q(0)
                goal = OPERATOR_GOAL / (8 * PREFIX_MAX)
                for k in range(1, PREFIX_MAX + 1):
                    rq, e4 = E._representative_pose(segs[:k] + [zero_seg] * (PREFIX_MAX - k), OPERATOR_GOAL, arena)
                    qseg, delta = E._segment_quaternion(rates[k - 1], DURATION, goal, arena)
                    self._assert_local(rq, e4 / 4, E._qmul(qseg, prev_q), (1 + delta) * prev_e + delta, delta)
                    coaxial = kind == 'coaxial' or k == 1
                    if coaxial:
                        self.assertFalse(any(O._cross(rq[1:], rates[0])))
                    rot = V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget).rotated(rq, budget=budget).basis
                    pose = DP._KernelPose(rot, e4, history=[(w, DURATION) for w in rates[:k]])
                    self.assertEqual(SP._common_axis(rot, rates[:k]) is not None, coaxial)
                    self.assertEqual(SP._pose_axis(pose, budget) is not None, coaxial)
                    prev_q, prev_e = rq, e4 / 4

    def test_build_differential_mesh_deviation_enclosure(self):
        budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        funding, bounds, support = octant(budget)
        # Octant shell r in [1/10, 9/10] strictly inside [0, 1]^3:
        # exact physical volume = (9^3 - 1^3) * pi / 6000 = 91 * pi / 750; planar frustum vol = ((9/10)^6 - (1/10)^6) / 6.
        expected_planar = (Q(9, 10) ** 6 - Q(1, 10) ** 6) / 6
        true_lo = Q(91, 750) * Q(314159265, 100000000)
        true_hi = Q(91, 750) * Q(314159266, 100000000)
        min_expected_dev = true_lo - expected_planar
        self.assertGreater(min_expected_dev, Q(29, 100))

        width = Q(9, 25)
        mesh = H.build_differential_mesh(
            funding, bounds, (support,), endpoint='start', max_geometry_volume_error_m3=width,
            max_leaves=128, budget=budget, thermal_subdivisions=1, max_witness_refinements=0,
        )
        rec = mesh.record()
        ext_cells = [c for c in rec['cells'] if c['kind'] == 'exterior']
        self.assertEqual(len(ext_cells), 1)
        cell = ext_cells[0]
        cell_vol = W._decode(cell['volume_m3'])
        self.assertEqual(cell_vol, expected_planar)
        lo, hi = map(W._decode, cell['physical_volume_bounds_m3'])
        self.assertLessEqual(lo, true_lo)
        self.assertGreaterEqual(hi, true_hi)
        exact_dev = max(abs(cell_vol - lo), abs(cell_vol - hi))
        cell_dev = W._decode(cell['geometry_volume_max_deviation_m3'])
        self.assertEqual(cell_dev, exact_dev)
        self.assertGreater(cell_dev, min_expected_dev)
        self.assertLessEqual(cell_vol - cell_dev, true_lo)
        self.assertGreaterEqual(cell_vol + cell_dev, true_hi)

        hdr_dev = W._decode(rec['geometry_volume_max_deviation_m3'])
        self.assertGreater(hdr_dev, min_expected_dev)
        self.assertGreaterEqual(hdr_dev, exact_dev)
        self.assertLessEqual(hdr_dev, width)
        self.assertLessEqual(cell_vol - hdr_dev, true_lo)
        self.assertGreaterEqual(cell_vol + hdr_dev, true_hi)
        self.assertLessEqual(hdr_dev - exact_dev, exact_dev * Q(2) ** -64)

        capped = H.build_differential_mesh(
            funding, bounds, (support,), endpoint='start', max_geometry_volume_error_m3=exact_dev,
            max_leaves=128, budget=budget, thermal_subdivisions=1, max_witness_refinements=0,
        )
        self.assertEqual(W._decode(capped.record()['geometry_volume_max_deviation_m3']), exact_dev)

        for too_tight in (Q(29, 100), exact_dev * (1 - Q(1, 2**80))):
            with self.subTest(width=too_tight), self.assertRaises(V.VolumeError):
                H.build_differential_mesh(
                    funding, bounds, (support,), endpoint='start', max_geometry_volume_error_m3=too_tight,
                    max_leaves=128, budget=budget, thermal_subdivisions=1, max_witness_refinements=0,
                )

    def test_thermal_span_cap_on_the_witness_route(self):
        budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        lo, hi = Q(91, 750) * Q(314159265, 100000000), Q(91, 750) * Q(314159266, 100000000)
        funding, bounds, support = octant(budget, (lo, hi))
        base = budget.reserved_bytes
        options = dict(endpoint='start', max_geometry_volume_error_m3=Q(9, 25), max_leaves=128, budget=budget,
                       max_witness_refinements=1)
        plain = H.build_differential_mesh(funding, bounds, (support,), **options).record()
        native = H.build_differential_mesh(funding, bounds, (support,), max_thermal_span_m=Q(1, 2), **options)
        capped = native.record()
        self.assertNotIn('max_thermal_span_m', plain)
        self.assertEqual(W._decode(capped['max_thermal_span_m']), Q(1, 2))
        # The compact route keeps the cap in its packed header and the refined lines in its legacy record.
        scope = create_retained_scope(budget, process_epoch='thermal-span-cap-test')
        try:
            compact = H.build_differential_mesh(funding, bounds, (support,), max_thermal_span_m=Q(1, 2),
                                                compact_context={'scope': scope}, **options)
            self.assertEqual(compact.geometry_id, native.geometry_id)
            self.assertEqual(W._decode(compact.header().value['max_thermal_span_m']), Q(1, 2))
            exported = compact.legacy_record()
            self.assertEqual(exported.value['thermal_shared_lines'], capped['thermal_shared_lines'])
            self.assertEqual(exported.value, capped)
            del exported, compact, native
        finally:
            gc.collect()
            scope.close()
            gc.collect()
        self.assertEqual(budget.reserved_bytes, base)
        for before, after in zip(plain['thermal_shared_lines'], capped['thermal_shared_lines'], strict=True):
            before, after = set(map(W._decode, before)), sorted(map(W._decode, after))
            self.assertTrue(before <= set(after))
            self.assertTrue(all(b - a <= Q(1, 2) for a, b in zip(after, after[1:], strict=False)))


if __name__ == '__main__':
    unittest.main()
