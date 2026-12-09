"""Pose-rounding enclosure and width bounds, coaxial axis preservation, and differential mesh deviation enclosure."""
from fractions import Fraction as Q
import gc
from hashlib import sha256
from types import SimpleNamespace
import unittest

from atlas_tectonics._private.codecs import partition_tables as P
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_shared.execution import budgets as R
from atlas_tectonics.integration.coupling import exterior_mesh as E
from atlas_tectonics.integration.coupling import spatial_pressure as SP
from atlas_tectonics.integration.geometry import differential_geometry as D
from atlas_tectonics.integration.geometry import differential_mesh as H
from atlas_tectonics.integration.geometry import differential_pressure as DP
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import volume_bounds as B
from atlas_tectonics.integration.geometry import volume_overlap as O
from atlas_tectonics.integration.geometry import wall_measures as W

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


def _ident(text):
    return sha256(text.encode()).hexdigest()


def _qenc(val):
    val = Q(val)
    return [hex(val.numerator), hex(val.denominator)]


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

    def _octant(self, budget, witness_bounds=None):
        """One exterior support over the octant shell r in [1/10, 9/10] beside one collar cell."""
        ext_box = V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget)
        collar_box = V.CartesianCell((-1, 0, 0), (0, 1, 1), budget=budget)
        layer = V.RadialLayer(2, Q(11, 10), Q(19, 10), budget=budget)
        support_row = dict(
            schema=P.SUPPORT, interval_id=None, current_geometry_id=_ident('geom'),
            kind='inherited', plate_id='plate:A', source_key=['patch', 0],
            radial_layer=layer.record(), voxel=ext_box.record(),
            exclusion_ids=[], exclusion_cells=[], material_angular_velocity_rad_s=[_qenc(0)] * 3,
            constraints={'px': dict(kind='fixed-plane', normal=[_qenc(1), _qenc(0), _qenc(0)], offset=_qenc(0))},
            components=[dict(logical_cell_id=_ident('ext0'), partition_path=['inherited', 0, [1]],
                             owner_ray_ids=['vertex:a', 'fan:b'], constraints=[['px', 1]],
                             parent_cell_id=None, start_identity='same')],
            max_components=1000, work_units=1, start_time_s=_qenc(0), end_time_s=_qenc(0), duration_s=_qenc(0),
            coverage='synthetic', grid_id=_ident('grid'), voxel_index=[0, 0, 0], radial_band=0,
            chart=_ident('chart'), source_chart_id=_ident('chart'),
        )
        support = D._issue(D.DifferentialSupport, support_row, budget)
        bounds_row = dict(
            current_geometry_id=_ident('geom'), time_s=_qenc(0), support_id=support.support_id,
            grid_id=_ident('grid'), grid_lines=[[_qenc(-1), _qenc(0), _qenc(1)], [_qenc(0), _qenc(1)], [_qenc(0), _qenc(1)]],
            trajectory_id=_ident('traj'), partition_id=_ident('part'),
            cells=[
                dict(kind='collar', physical_cell_id=collar_box.cell_id, cell_id=_ident('col0'), index=[0, 0, 0]),
                dict(kind='exterior', cell_id=_ident('ext0'), **({} if witness_bounds is None else dict(
                    support_id=support.support_id, volume_bounds_m3=list(map(_qenc, witness_bounds)),
                    positive_witness_m3=_qenc(Q(1, 10))))),
            ],
        )
        bounds = D._issue(D.DifferentialInitialBounds, bounds_row, budget)
        funding = SimpleNamespace(
            funding_id=_ident('fund'),
            _snapshot=SimpleNamespace(nbytes=64),
            descriptor=lambda: dict(source={'fixture_only': True}, volume_map_id=_ident('map'),
                                    cell_geometries=[collar_box.record()]),
        )
        return funding, bounds, support

    def test_build_differential_mesh_deviation_enclosure(self):
        budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        funding, bounds, support = self._octant(budget)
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
        funding, bounds, support = self._octant(budget, (lo, hi))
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
