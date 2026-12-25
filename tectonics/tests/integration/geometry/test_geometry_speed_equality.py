"""Old route against new route on fixed operands, work_units compared (geometry speed plan)."""
import ast
from collections import Counter
from contextlib import contextmanager
from fractions import Fraction as Q
import heapq
import math
import unittest
from unittest import mock

from atlas_tectonics._exact_runtime import BACKEND
from atlas_tectonics.integration.geometry import cone_zero as CZ
from atlas_tectonics.integration.geometry import differential_geometry as DG
from atlas_tectonics.integration.geometry import moving_face_moments as MFM
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import volume_bounds as B
from atlas_tectonics.integration.geometry import wall_measures as W
from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget


def _vec(*v):
    return DG._store_vec(tuple(Q(x) for x in v))


class ExactIntervalProducts(unittest.TestCase):
    def test_signed_and_zero_endpoints(self):
        intervals = ((Q(-5, 3), Q(-1, 2)), (Q(-2), Q(3)), (Q(1, 4), Q(2)),
                     (-2, 0), (0, 3), (0, 0), (Q(-1), Q(-1)), (Q(2), Q(2)))
        for a in intervals:
            for b in intervals:
                corners = [x*y for x in a for y in b]
                self.assertEqual(DG._product(a, b), (min(corners), max(corners)), (a, b))


class ComponentPoseMemory(unittest.TestCase):
    """G-A route 2: compare point-pose reuse with the existing ray cache attached."""

    def test_hits_equal_direct_poses_and_work(self):
        def ray(direction, omega):
            return dict(direction=_vec(*direction), angular_velocity_rad_s=_vec(*omega))

        shared = ray((1, 0, 0), (0, 0, Q(1, 7)))
        constraints = {
            'e1': dict(kind='moving-ray-edge', rays=[shared, ray((0, 1, 0), (0, 0, Q(1, 7)))]),
            'e2': dict(kind='moving-ray-edge', rays=[shared, ray((0, 0, 1), (Q(1, 5), 0, 0))]),
            'normal': dict(kind='rotated-normal', normal=_vec(0, 1, 0),
                           angular_velocity_rad_s=_vec(0, 0, Q(1, 7))),
        }
        constraints['snapshot'] = dict(kind='snapshot-rotated', constraint=constraints['normal'],
                                       snapshot_offset_s=DG._qtext(Q(1)), angular_velocity_rad_s=_vec(Q(1, 5), 0, 0))
        cases = (
            (256, ('e1', 'e1')),
            (256, ('e1', 'e2', 'e1')),
            (256, ('e2', 'e1', 'e2', 'e1')),
            (1, ('e1', 'e2', 'e1')),
            (256, ('snapshot', 'normal', 'snapshot', 'normal')),
        )
        time, level = Q(3), 4
        for limit, order in cases:
            with self.subTest(limit=limit, order=order), mock.patch.object(
                    DG._ComponentRayCache, 'MAX_ENTRIES', limit):
                with B._Arena(WorkBudget(1 << 30)) as direct, B._Arena(WorkBudget(1 << 30)) as cached:
                    direct._component_ray_cache = DG._ComponentRayCache(direct)
                    cached._component_ray_cache = DG._ComponentRayCache(cached)
                    before = direct.work_units
                    for name in order:
                        before = direct.work_units
                        cached_before = cached.work_units
                        expected = DG._constraint_pose(constraints[name], time, time, level, direct)
                        self.assertEqual(DG._component_point_pose(name, constraints[name], time, level, cached),
                                         expected)
                        self.assertEqual(cached.work_units-cached_before, direct.work_units-before)
                        self.assertEqual(cached._component_ray_cache.values.keys(),
                                         direct._component_ray_cache.values.keys())
                    self.assertIn((order[-1], time, level), cached._component_ray_cache.poses)
                    if limit == 1:
                        self.assertGreater(direct.work_units-before, 128)
                    elif order == ('e1', 'e1'):
                        self.assertEqual(direct.work_units-before, 128)


class ConeZeroCarry(unittest.TestCase):
    """G-B: ascending orders with a carry against fresh calls, on both arithmetic routes."""
    OPERANDS = [((Q(1), Q(-2, 3), Q(1, 2)), (Q(1, 3), Q(-1, 4), Q(1, 5)), (Q(2), Q(1), Q(-1, 7))),
                ((Q(3, 2), Q(0), Q(-1)), (Q(0), Q(9, 10), Q(1, 11)), (Q(1, 3), Q(-5), Q(2))),
                ((Q(1), Q(1), Q(1)), (Q(0), Q(0), Q(0)), (Q(1), Q(0), Q(0))),
                ((Q(1), Q(0), Q(0)), (Q(1), Q(1), Q(0)), (Q(0), Q(1), Q(0)))]

    def run_orders(self, carry):
        budget = WorkBudget(1 << 30)
        out = []
        with B._Arena(budget) as arena:
            for u, theta, g in self.OPERANDS:
                state = {} if carry else None
                out.append([CZ.projection_bounds(u, theta, g, arena, order=k, carry=state) for k in CZ.ORDERS])
            return out, arena.work_units, budget.peak_reserved_bytes

    def test_carry_equals_fresh_calls(self):
        for route in ('resident', 'python'):
            with self.subTest(route=route), mock.patch.object(
                    CZ.G.B, '_resident', (lambda: CZ.G.B) if route == 'python' else CZ.G.B._resident):
                old, new = self.run_orders(False), self.run_orders(True)
                self.assertEqual(new, old)
                self.assertGreater(old[1], 0)

    def test_float_sign_agrees_with_the_exact_enclosure(self):
        shortest, longest = (Q(1, 2**20), 0, Q(-1, 3**12)), (Q(3, 5), 0, Q(4, 5))
        operands = [*self.OPERANDS[:3], *((u, theta, g) for theta in (shortest, longest)
                                          for u, _, g in self.OPERANDS)]
        with B._Arena(WorkBudget(1 << 30)) as arena:
            for u, theta, g in operands:
                with self.subTest(u=u, theta=theta, g=g):
                    low, high = CZ.projection_bounds(u, theta, g, arena, order=16)
                    rotated = CZ._rotated(theta, g)
                    near = CZ._near(u)
                    self.assertEqual(CZ._sign(near, rotated), (low > 0)-(high < 0))
                    value = Q(near[0]*rotated[0]+near[1]*rotated[1]+near[2]*rotated[2])
                    error = sum(map(abs, u))*sum(map(abs, g))*64/2**53     # as documented
                    self.assertLessEqual(low-error, value)
                    self.assertLessEqual(value, high+error)
        for scale in (2**512, 10**400, Q(1, 2**512), Q(1, 2**1074)):
            self.assertIsNone(CZ._near((scale, 0, 0)))
        still = CZ._rotated((0, 0, 0), (1, 0, 0))
        self.assertEqual([CZ._sign((x, 1., 0.), still) for x in (2.**-30, 2.**-50, -2.**-50, -2.**-30)], [1, 0, 0, -1])


class ConeZeroLiteralDecodeSharing(unittest.TestCase):
    """cone_zero.certificate / plane_certificate share literal decodes and preserve admissions."""

    @staticmethod
    def _fixture():
        def ray(d, w, prior=()):
            rec = dict(direction=_vec(*d), angular_velocity_rad_s=_vec(*w))
            if prior:
                rec['prior_rotations'] = [
                    dict(angular_velocity_rad_s=_vec(*pw), duration_s=DG._qtext(dt))
                    for pw, dt in prior
                ]
            return rec

        omega = (0, 0, Q(1, 20))
        prior = (((0, 0, Q(1, 30)), Q(1)),)
        # Three moving-ray-edge faces whose normals (-4,1,1), (-4,-1,1), (-4,0,-1) confine their cone to x <= 0.
        edges = (
            ('e0', ((0, -1, 1), (4, 1, 15))),
            ('e1', ((-4, -1, 15), (0, 1, 1))),
            ('e2', ((-1, 0, 4), (0, 1, 0))),
        )
        constraints = {
            'fp_nz': dict(kind='fixed-plane', normal=_vec(1, 0, 0), offset=DG._qtext(Q(1))),
            'fp_z': dict(kind='fixed-plane', normal=_vec(0, 1, 0), offset=DG._qtext(Q(0))),
            'fp_neg': dict(kind='fixed-plane', normal=_vec(-1, 0, 0), offset=DG._qtext(Q(0))),
            'rn': dict(kind='rotated-normal', normal=_vec(0, 0, 1), angular_velocity_rad_s=_vec(0, 0, Q(1, 20))),
        }
        for name, (d0, d1) in edges:
            inner = dict(kind='moving-ray-edge', rays=[ray(d0, omega, prior), ray(d1, omega, prior)])
            constraints[name] = dict(kind='snapshot-rotated', snapshot_offset_s=DG._qtext(Q(1)),
                                     angular_velocity_rad_s=_vec(*omega), constraint=inner)
        cell = V.CartesianCell((Q(0), Q(0), Q(0)), (Q(1), Q(1), Q(1)))
        literals = [('fp_nz', 1), ('fp_z', 1), ('rn', 1), ('e0', 1), ('e0', 1), ('e1', 1), ('e2', 1)]
        plane_literals = [('fp_nz', 1), ('fp_z', 1), ('fp_neg', 1), ('rn', 1), ('e0', 1), ('e1', 1), ('e2', 1)]
        return cell, literals, plane_literals, constraints, Q(1)

    @staticmethod
    def _run_with_logs(fn, cell, literals, constraints, time, *, max_bytes=1 << 30, log_work=True):
        work_calls = []
        decode_calls = [0]
        orig_work = V._work
        orig_decode = W._decode

        @contextmanager
        def logged_work(values, budget, *, pairs=0, convert_values=True):
            work_calls.append((len(values), Counter(values), sum(V._bits(v) for v in values), pairs))
            with orig_work(values, budget, pairs=pairs, convert_values=convert_values) as held:
                yield held

        def logged_decode(pair):
            decode_calls[0] += 1
            return orig_decode(pair)

        budget = WorkBudget(max_bytes)
        work_patch = mock.patch.object(V, '_work', logged_work) if log_work else mock.patch.object(
            CZ.G.B, '_resident', CZ.G.B._resident)
        with work_patch, mock.patch.object(W, '_decode', logged_decode):
            with B._Arena(budget) as arena:
                result = fn(cell, literals, constraints, time, arena)
                work_units = arena.work_units
            stats = budget.statistics()
            return (result, work_calls, work_units, budget.peak_reserved_bytes,
                    decode_calls[0], stats)

    def test_certificate_and_plane_certificate_share_decodes_and_preserve_admissions(self):
        cell, literals, plane_literals, constraints, time = self._fixture()
        for fn, lits, expected_kind in (
            (CZ.certificate, literals, 'exact-rigid-normal-cone-voxel-endpoint-zero-volume'),
            (CZ.plane_certificate, plane_literals, 'exact-rigid-plane-voxel-endpoint-zero-volume'),
        ):
            for log_work in (True, False):
                with self.subTest(fn=fn.__name__, log_work=log_work):
                    DG._history_rows.clear()
                    shared = self._run_with_logs(fn, cell, lits, constraints, time, log_work=log_work)
                    self.assertIsNotNone(shared[0])
                    self.assertEqual(shared[0]['kind'], expected_kind)
                    self.assertGreater(shared[2], 0)
                    self.assertEqual(shared[5]['reserved_bytes'], 0)
                    self.assertEqual(shared[5]['refusals'], 0)
                    if log_work:
                        self.assertTrue(shared[1])

                    expected_decodes = (
                        4 + 4 + 6 + 3 * (4 + 2 * (6 + 4)) if fn is CZ.certificate
                        else 4 + 4 + 4 + 6 + 3 * (4 + 2 * (6 + 4))
                    )
                    self.assertEqual(shared[4], expected_decodes)

        miss_cell = V.CartesianCell((Q(-1), Q(-1), Q(-1)), (Q(1), Q(1), Q(1)))
        with B._Arena(WorkBudget(1 << 30)) as arena:
            self.assertIsNone(CZ.certificate(miss_cell, literals, constraints, time, arena))
        with self.assertRaises(MemoryLimitError):
            self._run_with_logs(CZ.certificate, cell, literals, constraints, time, max_bytes=80000)

    def test_plane_filter_keeps_every_exact_proof(self):
        def prove(lower, scale):
            cell = V.CartesianCell((Q(lower),)*3, (Q(lower+1),)*3)
            planes = dict(p=dict(kind='fixed-plane', normal=_vec(scale, Q(-3, 4)*scale, Q(-3, 4)*scale),
                                 offset=DG._qtext(Q(0))))
            with B._Arena(WorkBudget(1 << 30)) as arena, mock.patch.object(
                    CZ, 'projection_bounds', wraps=CZ.projection_bounds) as exact:
                return CZ.plane_certificate(cell, [('p', 1)], planes, Q(1), arena), exact.call_count

        self.assertEqual(prove(0, 1), (None, 0))    # the corner (1, 0, 0) is outside
        for lower in (2, 2**512):                   # one corner on the plane, or a box too large for the float range
            for scale in (1, 2**512, 10**400, Q(1, 2**1074)):
                with self.subTest(lower=lower, scale=scale):
                    proof, calls = prove(lower, scale)
                    self.assertIsNotNone(proof)
                    self.assertEqual(calls, 8)

    def test_a_group_declined_for_one_voxel_proves_the_next_from_the_memo(self):
        cell, literals, _, constraints, time = self._fixture()
        # Its one usable side is y = 0, which every cone here crosses.
        miss_cell = V.CartesianCell((Q(-1), Q(0), Q(-1)), (Q(1), Q(1), Q(1)))
        budget = WorkBudget(1 << 30)
        with B._Arena(budget) as arena:
            memo = CZ.BoundsMemo(arena)
            with mock.patch.object(CZ, 'projection_bounds', wraps=CZ.projection_bounds) as exact:
                self.assertIsNone(CZ.certificate(miss_cell, literals, constraints, time, arena, bounds_memo=memo))
                exact.assert_not_called()       # floats alone decline
                self.assertTrue(memo.chart[4])  # the declined groups are held
                held = CZ.certificate(cell, literals, constraints, time, arena, bounds_memo=memo)
                self.assertEqual(exact.call_count, 3)
        self.assertEqual(budget.reserved_bytes, 0)
        with B._Arena(WorkBudget(1 << 30)) as arena:
            self.assertEqual(held, CZ.certificate(cell, literals, constraints, time, arena))
        normals, generators = ([DG._load_vec(v) for v in held[name]] for name in ('signed_normals', 'generators'))
        self.assertEqual(held['adjugate_identity'],
                         [[DG._qtext(sum(a*b for a, b in zip(m, g, strict=True))) for g in generators] for m in normals])



def _old_bernstein_range_fraction(coefficients, a, b):
    """cb43e88's general route of _bernstein_range_fraction (four products per scale)."""
    degree = len(coefficients)-1
    power = tuple(DG._sum(DG._product(coefficients[k], (factor, factor))
        for k in range(j, degree+1)
        for factor in (Q(math.comb(k, j))*a**(k-j)*(b-a)**j,)) for j in range(degree+1))
    bernstein = tuple(DG._sum(DG._product(power[k], (factor, factor)) for k in range(j+1)
        for factor in (Q(math.comb(j, k), math.comb(degree, k)),)) for j in range(degree+1))
    return min(lo for lo, _ in bernstein), max(hi for _, hi in bernstein)


class BernsteinWeights(unittest.TestCase):
    """G-E: shared weights and two-product scaling against the old four-product route."""
    COEFFICIENTS = ((Q(1), Q(2)), (Q(-3, 2), Q(-1, 3)), (Q(-1, 5), Q(1, 7)), (Q(0), Q(0)), (Q(-1, 9), Q(1, 9)))

    def test_ranges_equal(self):
        for a, b in ((Q(0), Q(1, 2)), (Q(1, 4), Q(2, 3)), (Q(-1, 3), Q(2, 3)), (Q(1, 4), Q(1, 4))):
            with self.subTest(a=a, b=b):
                expected = (_old_bernstein_range_fraction(self.COEFFICIENTS, a, b) if a != b else
                            DG._sum(DG._product(c, (a**k, a**k)) for k, c in enumerate(self.COEFFICIENTS)))
                self.assertEqual(DG._bernstein_range_fraction(self.COEFFICIENTS, a, b), expected)
                self.assertEqual(DG._bernstein_range(self.COEFFICIENTS, a, b), expected)

    def test_rotation_routes_equal(self):
        vector = ((Q(1, 3), Q(1, 2)), (Q(-1), Q(-2, 3)), (Q(0), Q(1, 5)))
        omega = (Q(1, 7), Q(-1, 5), Q(1, 3))
        with B._Arena(WorkBudget(1 << 30)) as old, B._Arena(WorkBudget(1 << 30)) as new:
            # The second turn leaves the third side alone, and its whole numbers always take the route without GMP.
            for box, turn in (vector, omega), (((1, 1), (-2, 3), (0, 2)), (Q(0), Q(0), Q(1, 3))):
                for level in (0, 2, 127, 128):
                    fast = DG._rotation_boxes(tuple((Q(lo), Q(hi)) for lo, hi in box), turn, Q(0), Q(1, 2), level, new)
                    with mock.patch.object(DG._exact_backend, 'library', return_value=None):
                        self.assertEqual(fast, DG._rotation_boxes(box, turn, Q(0), Q(1, 2), level, old))
            self.assertEqual(new.work_units, old.work_units)
            self.assertGreater(new.work_units, 0)

    def test_rotation_boxes_are_rounded_outward(self):
        tiny = Q(1, 3 << 400)
        box = (tiny, Q(2, 3)), (Q(-2, 3), -tiny), (Q(0), Q(1, 3)), (-tiny, tiny), (Q(1, 7), Q(1, 7))
        for norm in (Q(1), Q(5, 7), Q(1 << 360)):    # the last one rounds to whole numbers above 1
            short = DG._short_box(box, norm, 128)
            for (lo, hi), (low, high) in zip(box, short, strict=True):
                self.assertTrue(lo-norm/2**352 < low <= lo and hi <= high < hi+norm/2**352)
            self.assertEqual((short[0][0], short[1][1], short[2][0], short[4]), (0, 0, 0, box[4]))
        for level in (127, 129):
            self.assertIs(DG._short_box(box, Q(1), level), box)

        def turned():
            posed = tuple((q, q) for q in (Q(1, 3), Q(-2, 7), Q(3, 5)))
            with B._Arena(WorkBudget(1 << 30)) as arena:
                for omega in ((Q(1, 7), Q(-1, 5), Q(1, 3)), (Q(1, 11), Q(1, 6), Q(-1, 9)), (Q(-1, 8), Q(1, 7), Q(0))):
                    posed = DG._rotation_boxes_fraction(posed, omega, Q(1), Q(1), 128, arena)
            return posed

        short = turned()
        with mock.patch.object(DG, '_short_box', lambda box, norm, level: box):
            exact = turned()
        for (lo, hi), (low, high) in zip(exact, short, strict=True):
            self.assertTrue(low <= lo < hi <= high)
        bits = [max(n.bit_length() for pair in posed for q in pair for n in q.as_integer_ratio()) for posed in (exact, short)]
        self.assertTrue(bits[1] <= 360 < bits[0], bits)


class PlaneIdentityMemo(unittest.TestCase):
    """G-D: one identity per fan edge across voxels against per-voxel identities."""

    def test_memo_equals_fresh(self):
        raw = {r: dict(direction=_vec(*d), angular_velocity_rad_s=_vec(0, 0, Q(1, 6)))
               for r, d in (('r0', (1, 0, 0)), ('r1', (0, 1, 0)), ('r2', (1, 1, 1)))}
        rays = {r: DG._ray_parts((DG._load_vec(v['direction']), DG._load_vec(v['angular_velocity_rad_s']),
                                  DG._history(()))) for r, v in raw.items()}
        fans = [('r0', 'r1', 'r2')]
        groups = {0: ('e0', 'e1', 'e2')}
        constraints = {'e%d' % i: dict(kind='moving-ray-edge', rays=[raw[fans[0][i]], raw[fans[0][(i+1) % 3]]])
                       for i in range(3)}
        constraints['x'] = dict(kind='fixed-plane', normal=_vec(0, 0, 1), offset=DG._qtext(Q(0)))
        fresh = DG._ordered_plane_identities(constraints, groups, fans, raw, rays)
        memo = {}
        for _ in range(3):
            self.assertEqual(DG._ordered_plane_identities(constraints, groups, fans, raw, rays, memo), fresh)
        self.assertEqual(len(memo), 3)
        other = dict(raw, r0=dict(raw['r0'], angular_velocity_rad_s=_vec(0, 0, Q(1, 5))))
        moved = {n: dict(c, rays=[other[r] for r in (fans[0][int(n[1])], fans[0][(int(n[1])+1) % 3])])
                 if n != 'x' else c for n, c in constraints.items()}
        moved_rays = dict(rays, r0=DG._ray_parts((DG._load_vec(other['r0']['direction']),
                          DG._load_vec(other['r0']['angular_velocity_rad_s']), ())))
        self.assertEqual(DG._ordered_plane_identities(moved, groups, fans, other, moved_rays, memo),
                         DG._ordered_plane_identities(moved, groups, fans, other, moved_rays))



def _old_gpy_walk(J, a, b):
    """cb43e88's full pair walk of _gpy_mul (after the classes)."""
    ka = [MFM._gpy_class(x) for x in a]
    kb = [MFM._gpy_class(y) for y in b]
    lm, hm, la, ha = J.I.lo.multiply, J.I.hi.multiply, J.I.lo.add, J.I.hi.add
    z0, z1 = J.zero
    result = []
    for k in range(MFM.ORDER+1):
        v0, v1, live = z0, z1, False
        for i in range(k+1):
            kx, ky = ka[i], kb[k-i]
            if kx[0] and ky[0]:
                p0, p1 = MFM._gpy_product(lm, hm, a[i], kx, b[k-i], ky)
                v0, v1, live = la(v0, p0), ha(v1, p1), True
        result.append((v0, v1) if live else J.zero)
    return tuple(result)


class OneCoefficientProduct(unittest.TestCase):
    """G-G J-2: the one-live-coefficient product against the full walk (and its start-at-0 mutant)."""

    def test_equal_to_full_walk(self):
        J = MFM._Jets()
        n = MFM.ORDER+1
        def jet(values):
            return tuple(J.zero if v is None else (J.I.point(v) if type(v) is not tuple else
                         (J.I.point(v[0])[0], J.I.point(v[1])[1])) for v in values)
        full = jet([Q(1, 3), (Q(-1, 7), Q(2, 9)), None, Q(-5, 11)]+[Q(k, 13) for k in range(4, n)])
        cases = []
        for i in (0, 1, 5, n-1):
            one = jet([None]*i+[(Q(-2, 3), Q(1, 5))]+[None]*(n-1-i))
            cases += [(one, full), (full, one), (one, one)]
        for a, b in cases:
            self.assertEqual(MFM._gpy_mul(J, a, b), _old_gpy_walk(J, a, b))
        self.assertEqual(MFM._gpy_mul(J, full, full), _old_gpy_walk(J, full, full))


class _Pose:
    def __init__(self, rotation, error):
        self._rotation, self._error = rotation, error

    def rotation(self):
        return self._rotation


class KeptBackBox(unittest.TestCase):
    """G-F: the kept back-box against a direct _back_box, equal cells for equal values."""

    def test_kept_equals_direct(self):
        from atlas_tectonics.integration.coupling import spatial_pressure as SP
        budget = WorkBudget(1 << 30)
        rotation = ((Q(3, 5), Q(-4, 5), Q(0)), (Q(4, 5), Q(3, 5), Q(0)), (Q(0), Q(0), Q(1)))
        pose = _Pose(rotation, Q(1, 1000))
        cells = [V.CartesianCell((Q(0), Q(0), Q(0)), (Q(1), Q(2), Q(3)), budget=budget),
                 V.CartesianCell((Q(-1), Q(0), Q(1)), (Q(1), Q(1), Q(2)), (Q(1), Q(0), Q(0)), budget=budget)]
        twin = V.CartesianCell(cells[0].lower_m, cells[0].upper_m, budget=budget)
        calls = [(c, r, e, ax) for c in cells+[twin] for r in (Q(0), Q(10))
                 for e in (False, True) for ax in (None, (Q(0), Q(0), Q(1)))]
        kept = {}
        for _ in range(2):
            for c, r, e, ax in calls:
                self.assertEqual(SP._kept_back_box(kept, c, pose, r, budget, erode=e, axis=ax),
                                 SP._back_box(c, pose, r, budget, erode=e, axis=ax))
        self.assertEqual(len(kept), 16)
        self.assertEqual(SP._kept_back_box(None, cells[1], pose, Q(10), budget),
                         SP._back_box(cells[1], pose, Q(10), budget))


class IntervalTables(unittest.TestCase):
    """G-H: rotation results shared between jobs in one process against tables off (results and work_units)."""
    VECTOR = tuple((Q(x), Q(x)) for x in (Q(1, 3), Q(-1, 2), Q(2)))
    OMEGA = (Q(1, 7), Q(0), Q(1, 3))
    BOUNDS = (Q(0), Q(1, 2))

    def _jobs(self, cap, classes):
        records = []
        with mock.patch.object(DG, 'ROTATION_TABLE_CAP_BYTES', cap):
            DG._ROTATION_TABLE.clear()
            for name in classes:
                intervals = MFM._RationalIntervals() if name == 'rational' else MFM._Intervals()
                with B._Arena(WorkBudget(1 << 30)) as arena:
                    rotated = MFM._rotated(self.VECTOR, self.OMEGA, self.BOUNDS, MFM._Jets(intervals), arena)
                    boxes = DG._rotation_boxes(self.VECTOR, self.OMEGA, *self.BOUNDS, MFM.POSE_LEVEL, arena)
                    records.append((rotated, boxes, arena.work_units))
            table = DG._ROTATION_TABLE
            return records, (len(table.tables['a']), len(table.tables['b']))

    def test_tables_on_equal_tables_off(self):
        off, off_sizes = self._jobs(None, ['interval', 'rational', 'interval'])
        self.assertEqual(off_sizes, (0, 0))
        for order in (['interval', 'rational', 'interval'], ['rational', 'interval', 'rational']):
            on, sizes = self._jobs(1 << 30, order)
            self.assertEqual(sizes, (1 if BACKEND == 'gmpy2' else 0, 2))
            for name, got, want in zip(order, on, self._jobs(None, order)[0], strict=True):
                self.assertEqual(got, want, name)
        self.assertGreater(off[0][2], 0)

    def test_cap_too_small_to_store_changes_nothing(self):
        off, _ = self._jobs(None, ['interval', 'rational'])
        tiny, sizes = self._jobs(1, ['interval', 'rational'])
        self.assertEqual(sizes, (0, 0))
        self.assertEqual(tiny, off)

    def test_a_stored_rotation_is_not_converted_again(self):
        moving, still = (self.VECTOR, self.OMEGA, self.BOUNDS), (self.VECTOR, (Q(0),)*3, self.BOUNDS)
        jets = MFM._Jets(MFM._RationalIntervals())
        with mock.patch.object(DG, 'ROTATION_TABLE_CAP_BYTES', 1 << 30), B._Arena(WorkBudget(1 << 30)) as arena:
            DG._ROTATION_TABLE.clear()
            first = [MFM._rotated(*args, jets, arena) for args in (moving, still)]
            with mock.patch.multiple(MFM._RationalIntervals, point=None, outer=None):    # calling either would fail
                self.assertEqual([MFM._rotated(*args, jets, arena) for args in (moving, still)], first)
                # Asked for exactly, a stored box with width is still declined.
                self.assertIsNone(MFM._rotated(*moving, jets, arena, exact=True))
                self.assertEqual(MFM._rotated(*still, jets, arena, exact=True), first[1])

    def test_lru_partial_eviction_keeps_recent_entries(self):
        cap_box = [None]
        memo = W.BoundedLRUMemo(lambda: cap_box[0], ('ns1', 'ns2'))
        entry_bytes = W._ENTRY_OVERHEAD_BYTES + W._memo_bytes('k1') + W._memo_bytes('v1')
        cap_box[0] = 2 * entry_bytes
        memo.put('ns1', 'k1', 'v1')
        memo.put('ns2', 'k2', 'v2')
        self.assertEqual((memo.entries, memo.bytes), (2, 2 * entry_bytes))
        self.assertEqual(memo.get('ns1', 'k1'), 'v1')  # refresh k1; k2 is now LRU
        memo.put('ns1', 'k3', 'v3')
        self.assertEqual(memo.entries, 2)
        self.assertLessEqual(memo.bytes, cap_box[0])
        self.assertIsNone(memo.get('ns2', 'k2'))
        self.assertEqual(memo.get('ns1', 'k1'), 'v1')
        self.assertEqual(memo.get('ns1', 'k3'), 'v3')
        memo.put('ns1', 'huge', 'x' * 5000)
        self.assertEqual(memo.entries, 2)
        self.assertEqual(memo.get('ns1', 'k1'), 'v1')
        self.assertEqual(memo.get('ns1', 'k3'), 'v3')

        # Also exercise partial LRU eviction through DG._ROTATION_TABLE with real rotated calls.
        omegas = (self.OMEGA, (Q(1, 5), Q(0), Q(1, 3)), (Q(1, 9), Q(0), Q(1, 3)))
        jets = MFM._Jets(MFM._RationalIntervals())
        native = BACKEND == 'gmpy2'
        expected_entries = 4 if native else 2
        with mock.patch.object(DG, 'ROTATION_TABLE_CAP_BYTES', 1 << 30):
            DG._ROTATION_TABLE.clear()
            for omega in omegas[:2]:
                with B._Arena(WorkBudget(1 << 30)) as arena:
                    MFM._rotated(self.VECTOR, omega, self.BOUNDS, jets, arena)
            two_cap = DG._ROTATION_TABLE.bytes
            self.assertEqual(DG._ROTATION_TABLE.entries, expected_entries)

        with mock.patch.object(DG, 'ROTATION_TABLE_CAP_BYTES', two_cap):
            DG._ROTATION_TABLE.clear()
            for omega in omegas[:2]:
                with B._Arena(WorkBudget(1 << 30)) as arena:
                    MFM._rotated(self.VECTOR, omega, self.BOUNDS, jets, arena)
            with B._Arena(WorkBudget(1 << 30)) as arena:
                MFM._rotated(self.VECTOR, omegas[0], self.BOUNDS, jets, arena)  # promote omega[0]
            with B._Arena(WorkBudget(1 << 30)) as arena:
                got_third = MFM._rotated(self.VECTOR, omegas[2], self.BOUNDS, jets, arena)
            table = DG._ROTATION_TABLE
            self.assertLessEqual(table.bytes, two_cap)
            self.assertEqual(table.entries, sum(len(t) for t in table.tables.values()))
            self.assertGreaterEqual(table.entries, 2)  # partial eviction, never full wipe
            if native:
                self.assertGreater(table.entries, 2)
                # omega[2] (newest) and omega[0] (refreshed) remain cached while omega[1] was evicted.
                self.assertIn((self.VECTOR, omegas[0], *self.BOUNDS, MFM.POSE_LEVEL), table.tables['a'])
                self.assertIn((self.VECTOR, omegas[2], *self.BOUNDS, MFM.POSE_LEVEL), table.tables['a'])
                self.assertNotIn((self.VECTOR, omegas[1], *self.BOUNDS, MFM.POSE_LEVEL), table.tables['a'])
        with mock.patch.object(DG, 'ROTATION_TABLE_CAP_BYTES', None):
            with B._Arena(WorkBudget(1 << 30)) as arena:
                want_third = MFM._rotated(self.VECTOR, omegas[2], self.BOUNDS, jets, arena)
            self.assertEqual(got_third, want_third)

    def test_memo_bytes_invariants(self):
        from enum import IntEnum
        import sys

        class _Flag(IntEnum):
            A = 1

        class _SubFrac(Q):
            pass

        class _SubTuple(tuple):
            pass

        def reference(value, _seen=None):
            seen = set() if _seen is None else _seen
            total = 0
            stack = [value]
            while stack:
                item = stack.pop()
                kind = type(item)
                if kind is Q:
                    total += sys.getsizeof(item.numerator) + sys.getsizeof(item.denominator)
                elif kind is tuple or kind is list or kind is dict or kind is frozenset or kind is set:
                    if id(item) in seen:
                        continue
                    seen.add(id(item))
                    if kind is dict:
                        for k, v in item.items():
                            stack.append(k)
                            stack.append(v)
                    else:
                        stack.extend(item)
                total += sys.getsizeof(item)
            return total

        shared_frac = Q(17, 19)
        shared_str = 'shared-scalar'
        shared_tuple = (shared_frac, shared_str, True, _Flag.A)
        cyclic = [shared_frac]
        cyclic.append(cyclic)
        cases = (
            shared_frac,
            _SubFrac(3, 5),
            _SubTuple((Q(1, 2), 'x')),
            (shared_frac, shared_frac, shared_str, shared_str, True, _Flag.A, None),
            [shared_tuple, shared_tuple, {'k': (shared_frac, [1, 2])}, {shared_frac, 's'}, frozenset({1, Q(2, 3)})],
            cyclic,
        )
        for case in cases:
            got_seen, want_seen = set(), set()
            self.assertEqual(W._memo_bytes(case, got_seen), reference(case, want_seen))
            self.assertEqual(got_seen, want_seen)
        # Pre-seeded _seen deduplicates containers but still counts scalars at each reference.
        got_seen, want_seen = {id(shared_tuple), id(shared_frac)}, {id(shared_tuple), id(shared_frac)}
        pair = (shared_tuple, shared_frac, [shared_frac])
        self.assertEqual(W._memo_bytes(pair, got_seen), reference(pair, want_seen))
        self.assertEqual(got_seen, want_seen)


class PressureCouplingReferenceParity(unittest.TestCase):
    """P3: wall_integrals, _integrate_radial_shell and _integrate_radial_pressure vs polar Gauss quadrature."""

    @staticmethod
    def _polar_integrate(poly, a, b, radial_knots, eval_r, extra_polys=()):
        import numpy as np

        nodes, weights = np.polynomial.legendre.leggauss(16)
        a_f = np.array([float(q) for q in a])
        b_f = np.array([float(q) for q in b])
        n_f = np.cross(a_f, b_f)

        def ray_span(shape, dx, dy):
            lo, hi = 0.0, math.inf
            pts = [(float(u), float(v)) for u, v in shape]
            for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1], strict=True):
                ex, ey = x1 - x0, y1 - y0
                num, den = -ey * x0 + ex * y0, -ey * dx + ex * dy
                if den > 1e-15:
                    lo = max(lo, num / den)
                elif den < -1e-15:
                    hi = min(hi, num / den)
                elif num > 1e-15:
                    return 0.0, 0.0
            return (lo, hi) if hi > lo else (0.0, 0.0)

        angles = set()
        for shape in (poly, *extra_polys):
            pts = [(float(u), float(v)) for u, v in shape]
            angles.update(math.atan2(v, u) for u, v in pts)
            for (u0, v0), (u1, v1) in zip(pts, pts[1:] + pts[:1], strict=True):
                x0 = u0 * a_f + v0 * b_f
                dx = (u1 - u0) * a_f + (v1 - v0) * b_f
                aa, bb, c0 = float(np.dot(dx, dx)), 2.0 * float(np.dot(x0, dx)), float(np.dot(x0, x0))
                if aa < 1e-30:
                    continue
                for rad in radial_knots:
                    disc = bb * bb - 4.0 * aa * (c0 - rad * rad)
                    if disc >= 0.0:
                        sd = math.sqrt(disc)
                        for s in ((-bb - sd) / (2.0 * aa), (-bb + sd) / (2.0 * aa)):
                            if 0.0 <= s <= 1.0:
                                angles.add(math.atan2(v0 + s * (v1 - v0), u0 + s * (u1 - u0)))
        thetas = sorted(angles)
        total = np.zeros(3)
        for t0, t1 in zip(thetas, thetas[1:], strict=False):
            if t1 - t0 < 1e-14:
                continue

            def f_theta(theta):
                c, s = math.cos(theta), math.sin(theta)
                l0, l1 = ray_span(poly, c, s)
                if l1 <= l0:
                    return np.zeros(3)
                d_vec = c * a_f + s * b_f
                d_len = float(np.linalg.norm(d_vec))
                mom = np.cross(n_f, d_vec)
                r0, r1 = l0 * d_len, l1 * d_len
                extra_spans, knots = [], {r0, r1}
                knots.update(rk for rk in radial_knots if r0 < rk < r1)
                for ep in extra_polys:
                    el0, el1 = ray_span(ep, c, s)
                    extra_spans.append((el0 * d_len, el1 * d_len))
                    knots.update(rk for rk in (el0 * d_len, el1 * d_len) if r0 < rk < r1)
                ordered = sorted(knots)
                r_sum = np.zeros(3)
                for ra, rb in zip(ordered, ordered[1:], strict=False):
                    rm, rh = 0.5 * (ra + rb), 0.5 * (rb - ra)
                    val = sum(float(wi) * (rm + rh * float(xi)) ** 2 * eval_r(rm + rh * float(xi), extra_spans)
                              for xi, wi in zip(nodes, weights, strict=True))
                    r_sum += (rh * val) * (mom / (d_len ** 3))
                return r_sum

            mid, half = 0.5 * (t0 + t1), 0.5 * (t1 - t0)
            total += half * sum(float(wi) * f_theta(mid + half * float(xi)) for xi, wi in zip(nodes, weights, strict=True))
        return total

    def _assert_encloses(self, bounds, ref, width):
        self.assertLessEqual(max(hi - lo for lo, hi in bounds), width)
        for (lo, hi), target in zip(bounds, ref, strict=True):
            self.assertLessEqual(float(lo) - 1e-9, float(target))
            self.assertGreaterEqual(float(hi) + 1e-9, float(target))

    def test_radial_shell_pressure_and_wall_integrals_match_reference(self):
        from atlas_tectonics.integration.coupling import pressure_coupling as PC

        budget = WorkBudget(1 << 30)
        a3, b3 = (Q(1), Q(0), Q(0)), (Q(0), Q(0), Q(1))
        poly = ((Q(3), Q(1, 2)), (Q(4), Q(1, 2)), (Q(4), Q(3, 2)), (Q(3), Q(3, 2)))
        tri = ((Q(2), Q(0)), (Q(5), Q(0)), (Q(2), Q(3)))
        rc, outer, g = Q(1), Q(10), Q(10)

        for bot, top, w_shell in ((Q(7, 2), Q(4), Q(1, 10**4)), (Q(1), Q(10), Q(1, 10**3))):
            got_s, _ = PC._integrate_radial_shell(poly, a3, b3, bot, top, rc, width=w_shell, max_leaves=256, budget=budget)
            ref_s = self._polar_integrate(
                poly, a3, b3, [float(bot), float(top)],
                lambda r, _, lo=float(bot), hi=float(top): (r - 1.0 / (r * r)) if lo <= r <= hi else 0.0)
            self._assert_encloses(got_s, ref_s, w_shell)

        p0 = ((Q(1), Q(5), Q(3000), Q(1000)), (Q(5), Q(10), Q(2500), Q(0)))
        p1 = ((Q(1), Q(4), Q(3100), Q(900)), (Q(4), Q(10), Q(2600), Q(0)))
        profiles = tuple((*row, Q(1, 2)) for prof in (p0, p1) for row in prof)
        donors = ((tri, Q(3), Q(9, 2), Q(-500)), (poly, Q(1), Q(4), Q(300)))
        w_press = Q(10)
        got_p, _ = PC._integrate_radial_pressure(poly, a3, b3, profiles, donors, rc, outer, g,
                                                width=w_press, max_leaves=400, budget=budget)

        def eval_p(r, spans):
            if not (1.0 <= r <= 10.0):
                return 0.0
            p = sum(float(w) * (float(ptop) + 10.0 * float(rho) * (float(top) - r))
                    for bot, top, rho, ptop, w in profiles if float(bot) <= r <= float(top))
            for (_, db, dt, coef), (er0, er1) in zip(donors, spans, strict=True):
                hi = min(float(dt), er1)
                lo = max(r, float(db), er0)
                if hi > lo:
                    p += float(coef) * (hi - lo)
            return p

        ref_p = self._polar_integrate(poly, a3, b3, [1.0, 3.0, 4.0, 4.5, 5.0, 10.0], eval_p, extra_polys=(tri, poly))
        self._assert_encloses(got_p, ref_p, w_press)

        side_cells = [V.CartesianCell((3, 0, 0), (4, 1, 1), budget=budget),
                      V.CartesianCell((3, -1, 1), (4, 0, 2), budget=budget)]
        owned = V.CartesianCell((3, -Q(1, 2), 0), (4, Q(1, 2), 2), budget=budget)
        densities = [3000, Q(5201, 2)]
        g_w, rc_w, w_wall = Q(98, 10), Q(1, 2), Q(3 * 10**5)
        delta, removed, _ = PC.wall_integrals(a3, b3, [p0, p1], side_cells, densities, owned,
                                              gravity=g_w, support_radius=rc_w, width=w_wall, max_leaves=256, budget=budget)
        ref_delta = [0.0, 0.0, 0.0]
        active_polys = []
        for cell, rho_c in zip(side_cells, densities, strict=True):
            poly_c, side = PC.wall_polygon(cell, a3, b3)
            active_polys.append((poly_c, float(rho_c), side))
            prof = [p0, p1][side]
            knots = sorted({float(x) for row in prof for x in row[:2]})
            part = self._polar_integrate(
                poly_c, a3, b3, knots,
                lambda r, _, pf=prof, rc_v=float(rc_w), rv=float(rho_c), gv=float(g_w):
                    (-gv * (rv - next(float(rho) for b, t, rho, _ in pf if float(b) <= r <= float(t))) * 0.5 / 3.0)
                    * (r - (rc_v ** 3) / (r * r)))
            ref_delta = [a + b for a, b in zip(ref_delta, part, strict=True)]
        owned_poly, _ = PC.wall_polygon(owned, a3, b3)
        knots_p = sorted({float(x) for prof in (p0, p1) for row in prof for x in row[:2]})

        def eval_rem(r, spans):
            p = sum(0.5 * next(float(ptop) + float(g_w) * float(rho) * (float(t) - r)
                               for b, t, rho, ptop in prof if float(b) <= r <= float(t)) for prof in (p0, p1))
            for (_, rv, side), (er0, er1) in zip(active_polys, spans, strict=True):
                for b, t, rho_old, _ in [p0, p1][side]:
                    lo, hi = max(r, float(b), er0), min(float(t), er1)
                    if hi > lo and rv != float(rho_old):
                        p += 0.5 * float(g_w) * (rv - float(rho_old)) * (hi - lo)
            return -p

        ref_removed = self._polar_integrate(owned_poly, a3, b3, knots_p, eval_rem,
                                            extra_polys=tuple(p for p, _, _ in active_polys))
        self._assert_encloses(delta, ref_delta, w_wall)
        self._assert_encloses(removed, ref_removed, w_wall)



class LeafSumEquality(unittest.TestCase):
    """#114 Fix B: _LeafSum makes the running sum's every decision, figure and type."""

    @staticmethod
    def refine(leaf, widths, max_leaves, live=None):
        first = leaf(Q(0), Q(1), 0)
        totals = [list(pair) for pair in first]
        queue, serial, leaves, order = [], 0, 1, []
        def push(a, b, level, values):
            nonlocal serial
            if live is not None:
                live.add(values)
            if max(hi-lo for lo, hi in values):
                serial += 1
                heapq.heappush(queue, (-max(hi-lo for lo, hi in values), serial, a, b, level, values))
            elif live is not None:
                live.complete(values)
        push(Q(0), Q(1), 0, first)
        while queue and leaves < max_leaves and (live.needs_more(queue, 5) if live is not None else
                any(hi-lo > w for (lo, hi), w in zip(totals, widths, strict=False))):
            _, s, a, b, level, old = heapq.heappop(queue); order.append(s)
            if live is not None:
                live.add(old, -1)
            children = [leaf(a, (a+b)/2, level+1), leaf((a+b)/2, b, level+1)]
            push(a, (a+b)/2, level+1, children[0]); push((a+b)/2, b, level+1, children[1])
            if live is None:
                for i in range(len(widths)):
                    for j in range(2):
                        totals[i][j] += sum(v[i][j] for v in children)-old[i][j]
            leaves += 1
        if live is not None:
            totals = live.totals(queue, 5)
        return [tuple(p) for p in totals], [type(v) for p in totals for v in p], leaves, order

    def test_leaf_sum_matches_the_running_sum(self):
        primes = (1009, 1013, 1019, 1021, 1031, 1033, 1039, 1049)
        def leaf(a, b, level):
            exact = level >= 2 and int(a*64) % 5 == 0  # a whole leaf with zero width: never queued
            out = []
            for i in range(3):
                k = (level*7+i*3+int(a*64)) % len(primes)
                if i == 2 and (exact or level % 3 == 0):
                    out.append((k, k))  # an int pair: the running sum stays int only while all are
                    continue
                mid = Q(k, primes[k])*(b-a)
                half = 0 if exact else (b-a)**2*Q(level % 4+1, primes[k-1])
                out.append((mid-half, mid+half))
            return tuple(out)
        completed, split = [0], [0]
        for widths in ((Q(1, 10**6), Q(1, 10**9), Q(0)), (1e-7, math.inf, Q(-1)), (math.nan, Q(1, 10**12))):
            for max_leaves in (1, 40, 300):
                with self.subTest(widths=widths, max_leaves=max_leaves):
                    budget = WorkBudget(1 << 30)
                    live = V._LeafSum(leaf(Q(0), Q(1), 0), widths, len(widths), budget, 'test')
                    complete = live.complete
                    live.complete = lambda values: (completed.__setitem__(0, completed[0]+1), complete(values))
                    try:
                        got = self.refine(leaf, widths, max_leaves, live)
                    finally:
                        live.close()
                    self.assertEqual(got, self.refine(leaf, widths, max_leaves))
                    self.assertEqual(budget.reserved_bytes, 0)
                    split[0] = max(split[0], got[2])
        self.assertGreater(split[0], 100)       # the refinement really splits
        self.assertGreater(completed[0], 10)    # and folds exact leaves into the carry

    def test_leaf_sum_refuses_a_tight_budget_and_releases_it(self):
        from atlas_shared.errors import AtlasError
        first = ((Q(0), Q(1)),)
        budget = WorkBudget(1 << 17)
        live = V._LeafSum(first, (Q(1, 10**9),), 1, budget, 'test')
        with self.assertRaises(AtlasError):
            try:
                for k in range(1, 400):
                    live.complete(((Q(1, 1000003*k), Q(1, 1000003*k)),))
            finally:
                live.close()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_interface_moments_match_their_running_sum(self):
        # The real moving_interface_moments caller, shadowed by the running sum it replaced.
        from types import SimpleNamespace
        from atlas_tectonics.integration.geometry import moving_interface_moments as IM
        seen = []

        class Shadow(V._LeafSum):
            def __init__(self, first, widths, count, resource, category):
                super().__init__(first, widths, count, resource, category)
                self.widths, self.ref = widths, [[0, 0] for _ in range(count)]

            def add(self, values, sign=1):
                super().add(values, sign)
                for i in range(self.count):
                    for j in range(2):
                        self.ref[i][j] += sign*values[i][j]

            def needs_more(self, queue, at):
                got = super().needs_more(queue, at)
                full = [list(p) for p in self.ref]+[list(p) for p in self.first[self.count:]]
                assert got == any(hi-lo > w for (lo, hi), w in zip(full, self.widths, strict=False))
                return got

            def totals(self, queue, at):
                got = super().totals(queue, at)
                want = [list(p) for p in self.ref]+[list(p) for p in self.first[self.count:]]
                assert got == want and [type(v) for p in got for v in p] == [type(v) for p in want for v in p]
                seen.append(len(queue))
                return got

        layer = SimpleNamespace(top_radius_m=Q(10), bottom_radius_m=Q(8))
        cell = SimpleNamespace(basis=((1, 0, 0), (0, 1, 0), (0, 0, 1)), origin_m=(Q(0), Q(0), Q(0)),
                               lower_m=(Q(-3), Q(-3), Q(7)), upper_m=(Q(3), Q(3), Q(11)))
        first = {'direction': _vec(1, 0, 3), 'angular_velocity_rad_s': _vec(0, 0, Q(1, 20)), 'prior_rotations': ()}
        second = {'direction': _vec(0, 1, 3), 'angular_velocity_rad_s': _vec(0, Q(1, 30), 0), 'prior_rotations': ()}
        constraints = {'c0': {'kind': 'rotated-normal', 'normal': _vec(1, 0, 0),
                              'angular_velocity_rad_s': _vec(0, 0, Q(1, 25))}}
        with mock.patch.object(V, '_LeafSum', Shadow):
            for max_leaves in (1, 4, 64):
                budget = WorkBudget(16 << 20, max_predicate_work_units=1 << 28)
                with B._Arena(budget) as arena:
                    IM.integrate(layer=layer, cell=cell, first=first, second=second, outward_sign=1,
                                 omega=(Q(1, 15), 0, Q(1, 20)), constraints=constraints, literals=(('c0', 1),),
                                 duration=Q(1, 100), widths=(Q(1, 10**40), Q(1, 10**40)), max_leaves=max_leaves,
                                 fallback=lambda t0, t1, level: ((Q(-10), Q(10)), (Q(-10), Q(10))), arena=arena)
        self.assertTrue(seen)   # the shadowed path ran (max_leaves=1 takes the no-split return)


class AxialSeparatorZeroVolume(unittest.TestCase):
    """IV2 stall: a voxel separator along the common rotation axis uses exact ray dots, not pose boxes."""

    @staticmethod
    def _fixture(lift):
        omega, prior = (0, 0, Q(1, 20)), (((0, 0, Q(1, 30)), Q(1)),)

        def ray(d):
            return dict(direction=_vec(*d), angular_velocity_rad_s=_vec(*omega),
                        prior_rotations=[dict(angular_velocity_rad_s=_vec(*w), duration_s=DG._qtext(dt))
                                         for w, dt in prior])
        # Cone over a=(1,0,lift), c, b (det > 0); b and c lie below z=0, the voxel above it.
        a, b, c = (1, 0, lift), (0, 1, -1), (-1, -1, -1)
        constraints = {'e0': dict(kind='moving-ray-edge', rays=[ray(a), ray(c)]),
                       'e1': dict(kind='moving-ray-edge', rays=[ray(c), ray(b)]),
                       'e2': dict(kind='moving-ray-edge', rays=[ray(b), ray(a)])}
        cell = V.CartesianCell((Q(0), Q(-1), Q(0)), (Q(1), Q(1), Q(1)))
        with B._Arena(WorkBudget(1 << 30)) as arena:
            return DG._common_ray_cone_zero_volume([('e0', 1), ('e1', 1), ('e2', 1)], constraints,
                                                   Q(1), Q(1), 0, arena, cell=cell)

    def test_equatorial_ray_touching_the_voxel_is_zero_volume(self):
        # The pose box of the z=0 ray straddles z=0; the exact axial dot is 0, so the separator holds.
        result = self._fixture(Q(0))
        self.assertEqual(result['kind'], 'exact-cone-voxel-zero-volume')
        self.assertEqual(result['separator_normal'], _vec(0, 0, 1))

    def test_ray_lifted_into_the_voxel_is_not_certified(self):
        self.assertIsNone(self._fixture(Q(1, 10)))
        # Independent positive witness: a strictly positive combination of the three rays, rotated about z
        # by the total phase 1/30+1/20 = 1/12 rad, lies strictly inside the voxel.
        x, y, z = 0.5*(1-0.01), 0.5*(0.01-0.01), 0.5*(0.1-0.02)
        phase = 1/12
        x, y = x*math.cos(phase)-y*math.sin(phase), x*math.sin(phase)+y*math.cos(phase)
        self.assertTrue(0 < x < 1 and -1 < y < 1 and 0 < z < 1)


class AngularProofTexts(unittest.TestCase):
    """_AngularCache holds and books each key text once, however many proofs use it."""
    CATEGORY = 'differential-angular-proof-cache'
    OMEGA = (Q(0), Q(0), Q(1, 20))

    def setUp(self):
        self.budget = WorkBudget(1 << 30)
        self.arena = self.enterContext(B._Arena(self.budget))
        self.cache = DG._AngularCache(self.arena)

    def prove(self, *literals):
        """One proof as a new support makes it: every key text is encoded afresh."""
        constraints = {name: dict(kind='rotated-normal', normal=_vec(*normal), angular_velocity_rad_s=_vec(*self.OMEGA))
                       for name, normal in dict(x=(1, 0, 0), y=(0, 1, 0), z=(1, 1, 0), same=(1, 0, 0)).items()}
        return DG._angular_possible(literals, constraints, self.OMEGA, Q(1), self.arena, self.cache, _frames={})

    def booked(self):
        return self.budget.statistics()['categories'].get(self.CATEGORY, 0)

    def proofs(self):
        return [key for key in self.cache.entries if type(key) is tuple]

    def test_exchange_separates_keys_and_reuses_a_false_proof(self):
        from atlas_tectonics._private.integration.geometry.partition_parallel import _ProofExchange
        digest = _ProofExchange.digest
        key = digest(((b'a', 1), (b'b', 1)), b'c')
        self.assertNotEqual(key, digest(((b'a', -1), (b'b', 1)), b'c'))
        self.assertNotEqual(key, digest(((b'a\x02b', 1),), b'c'))
        self.assertNotEqual(key, digest(((b'a', 1), (b'b', 1)), b'd'))

        first = self.cache.exchange = _ProofExchange()
        self.assertFalse(self.prove(('x', 1), ('x', -1)))
        offered, = first.pending
        work = self.arena.work_units
        self.cache = DG._AngularCache(self.arena)
        second = self.cache.exchange = _ProofExchange()
        second.received[offered[:-1]] = offered[-1] == '1'
        self.assertFalse(self.prove(('x', 1), ('x', -1)))
        self.assertEqual(self.arena.work_units, work)
        self.assertEqual(second.pending, [])

    def test_proofs_share_each_text(self):
        first = self.prove(('x', 1), ('y', 1))
        self.prove(('x', 1), ('z', 1))
        self.prove(('x', -1), ('y', 1))
        proofs = self.proofs()
        self.assertEqual(len(proofs), 3)
        held = [text for angular, context in proofs for text in (context, *(text for text, _ in angular))]
        self.assertEqual(len({id(text) for text in held}), 4)     # x, y, z and the one context
        self.assertEqual({id(text) for text in held}, {id(text) for text in self.cache.texts})
        work, booked = self.arena.work_units, self.booked()
        self.assertEqual(self.prove(('x', 1), ('y', 1)), first)   # found by value, not by object
        self.assertEqual((self.arena.work_units, self.booked(), self.proofs()), (work, booked, proofs))

    def rays(self, context):
        return 128+2*len(context)+V._keep_bytes((), 1)      # the context's own entry, for no owner rays

    def test_a_text_repeated_in_one_proof_is_booked_once(self):
        self.prove(('x', 1), ('same', 1))
        (((x, _), (again, _)), context), = self.proofs()
        self.assertIs(x, again)
        self.assertEqual(self.booked(), self.rays(context)+192+2*72+sum(128+2*len(text) for text in (x, context)))

    def test_each_text_is_booked_once(self):
        self.prove(('x', 1), ('y', 1))
        (((x, _), (y, _)), context), = self.proofs()
        self.assertEqual(self.booked(), self.rays(context)+192+2*72+sum(128+2*len(text) for text in (x, y, context)))
        for literals, fresh in (((('y', 1), ('x', 1)), 0), ((('x', 1), ('z', 1)), 1), ((('x', 1), ('same', -1)), 0)):
            with self.subTest(literals=literals):
                before = self.booked()
                self.prove(*literals)
                added = list(self.cache.texts)[-fresh:] if fresh else []
                self.assertEqual(self.booked()-before, 192+2*72+sum(128+2*len(text) for text in added))

    def test_a_refused_proof_keeps_nothing(self):
        self.prove(('x', 1), ('y', 1))      # the context's own entry is legal without a proof, so it is kept first
        entries, texts, booked, reserve = dict(self.cache.entries), dict(self.cache.texts), self.booked(), WorkBudget.reserve

        def refuse(budget, size, *, category):
            if category == self.CATEGORY:
                raise MemoryLimitError('refused')
            return reserve(budget, size, category=category)
        with mock.patch.object(WorkBudget, 'reserve', refuse), self.assertRaises(MemoryLimitError):
            self.prove(('x', 1), ('z', 1))
        self.assertEqual((self.cache.entries, self.cache.texts, self.booked()), (entries, texts, booked))


class EarlierTurns(unittest.TestCase):
    """The material's turns in earlier intervals round nothing in its own frame."""
    NOW, BEFORE = (Q(0), Q(0), Q(1, 20)), ((Q(0), Q(0), Q(1, 30)), Q(1))
    PAST = (Q(0), Q(0), Q(1, 30))

    def ray(self, direction, now=NOW):
        return dict(direction=_vec(*direction), angular_velocity_rad_s=_vec(*now),
                    prior_rotations=DG._history_record((self.BEFORE,)))

    def possible(self, first, second, past, *, frozen=False):
        """Can two fans of a plate, given by their corners, overlap? ``frozen``: the first was cut out one interval ago."""
        constraints, literals = {}, []
        for label, fan in (('first', first), ('second', second)):
            for i in range(3):
                a, b = fan[i], fan[(i+1) % 3]
                value = dict(kind='moving-ray-edge', rays=[a, b])
                if frozen and label == 'first':
                    w, dt = self.BEFORE
                    old = [dict(ray, angular_velocity_rad_s=_vec(*w), prior_rotations=[]) for ray in (a, b)]
                    value = dict(kind='snapshot-rotated', constraint=dict(kind='moving-ray-edge', rays=old),
                                 snapshot_offset_s=DG._qtext(dt), angular_velocity_rad_s=_vec(*self.NOW))
                constraints[label, i] = value
                literals.append(((label, i), 1))
        budget = WorkBudget(1 << 30)
        with B._Arena(budget) as arena:
            return DG._angular_possible(literals, constraints, self.NOW, Q(1), arena, None, second, past=past)

    def test_fans_that_only_touch_are_dropped(self):
        corner, a, b, c, d = map(self.ray, ((3, 1, 2), (5, 1, 2), (3, 4, 2), (1, -2, 3), (2, -5, 3)))
        for frozen in (False, True):
            with self.subTest(frozen=frozen):
                self.assertTrue(self.possible((corner, a, b), (corner, c, d), (Q(0),)*3, frozen=frozen))
                self.assertFalse(self.possible((corner, a, b), (corner, c, d), self.PAST, frozen=frozen))
                self.assertTrue(self.possible((corner, a, b), (corner, a, b), self.PAST, frozen=frozen))

    def test_a_corner_that_moves_differently_still_sweeps_across(self):
        corner, a, b, c, d = map(self.ray, ((3, 1, 2), (5, 1, 2), (3, 4, 2), (1, -2, 3), (2, -5, 3)))
        for rate in (Q(1, 10), Q(-1, 10)):
            with self.subTest(rate=rate):
                moving = self.ray((3, 1, 2), (Q(0), Q(0), rate))
                self.assertTrue(self.possible((corner, a, b), (moving, a, b), self.PAST, frozen=True))
        # Turned back about z, the corner passes into the neighbour that the fixed corner only touches.
        self.assertTrue(self.possible((corner, a, b), (self.ray((3, 1, 2), (Q(0), Q(0), Q(1, 4))), c, d), self.PAST))

    def test_a_corner_that_turned_about_its_own_axis_does_not_tilt_its_edge(self):
        # Neither corner ever left its place: one lies on the present axis, the other on the axis of its earlier turn.
        pole, turned, moved, *fan = (dict(self.ray(direction), prior_rotations=[]) for direction in
                                     ((0, 0, 1), (1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 1, 2), (2, 1, 1)))
        for ray in (turned, moved):
            ray['prior_rotations'] = DG._history_record((((Q(-1), Q(0), Q(0)), Q(1)),))
        edge = dict(kind='moving-ray-edge', rays=[pole, turned])
        for side in (1, -1):                     # the fan lies wholly on the edge's positive side, y > 0
            with self.subTest(side=side), B._Arena(WorkBudget(1 << 30)) as arena:
                self.assertEqual(DG._angular_possible([('edge', side)], dict(edge=edge), self.NOW, Q(1), arena, None, fan),
                                 side == 1)
        # A corner off that axis did move, so the edge has no single motion and both corners keep their own.
        edge = DG._material_frame_constraint(dict(edge, rays=[pole, moved]), self.NOW, (Q(0),)*3)
        self.assertEqual(edge['kind'], 'moving-ray-edge')


class DifferentialGeometryResidentParity(unittest.TestCase):
    """#68: 3-site differential_geometry B._resident() parity (GMP vs pure-Python fallback)."""

    @staticmethod
    def _interval_fixture(budget):
        interval = object.__new__(DG.DifferentialInterval)
        object.__setattr__(interval, '_json', b'{"orientation_work_units":0}')
        object.__setattr__(interval, '_resource', budget)
        object.__setattr__(interval, '_interval_id', '0' * 64)
        ray_w = _vec(0, 0, Q(1, 20))
        record = dict(
            radius_m=DG._qtext(Q(4)),
            start_time_s=DG._qtext(Q(0)),
            end_time_s=DG._qtext(Q(1)),
            duration_s=DG._qtext(Q(1)),
            plate_angular_velocity_rad_s={1: ray_w},
            plate_ids=[1],
            ownership_fans=[
                dict(plate_id=1, ray_ids=['a', 'b', 'c']),
                dict(plate_id=1, ray_ids=['b', 'd', 'c']),
            ],
            rays={
                'a': dict(direction=_vec(1, 0, 0), angular_velocity_rad_s=ray_w, prior_rotations=[]),
                'b': dict(direction=_vec(0, 1, 0), angular_velocity_rad_s=ray_w, prior_rotations=[]),
                'c': dict(direction=_vec(0, 0, 1), angular_velocity_rad_s=ray_w, prior_rotations=[]),
                'd': dict(direction=_vec(-1, 0, 0), angular_velocity_rad_s=ray_w, prior_rotations=[]),
            },
        )
        return interval, record, ray_w

    def _assert_pure_fractions(self, value):
        if isinstance(value, tuple):
            for item in value:
                self._assert_pure_fractions(item)
        elif value is not None:
            self.assertIs(type(value), Q)
            self.assertIs(type(value.numerator), int)
            self.assertIs(type(value.denominator), int)

    def _assert_tight_refusal(self, fn, *, peak=None, frame=None, needle=None, nonzero=()):
        if peak is None:
            big = WorkBudget(1 << 30)
            out = fn(big)
            del out
            peak = big.peak_reserved_bytes
            self.assertEqual(big.reserved_bytes, 0)
        tight = WorkBudget(peak - 1)

        def capture():
            try:
                fn(tight)
            except MemoryLimitError as exc:
                names = []
                tb = exc.__traceback__
                while tb is not None:
                    names.append(tb.tb_frame.f_code.co_name)
                    tb = tb.tb_next
                return str(exc), names
            return None

        caught = capture()
        self.assertIsNotNone(caught)
        msg, names = caught
        if needle is not None:
            self.assertIn(needle, msg)
        for key in nonzero:
            self.assertIn(f"'{key}': ", msg)
            self.assertNotIn(f"'{key}': 0,", msg)
            self.assertNotIn(f"'{key}': 0}}", msg)
        if frame is not None:
            self.assertIn(frame, names)
        self.assertEqual(tight.reserved_bytes, 0)
        return msg, peak

    def _exercise(self):
        # 1. _angular_possible: positive (separated=False) + cache hit, polyhedral zero, moving error > 0, peak - 1.
        omega, duration = (Q(0), Q(0), Q(1, 20)), Q(1)
        c_ang = {
            'c_pos': dict(kind='rotated-normal', normal=_vec(1, 0, 0), angular_velocity_rad_s=_vec(*omega)),
            'c_neg': dict(kind='rotated-normal', normal=_vec(-1, 0, 0), angular_velocity_rad_s=_vec(*omega)),
            'c_y': dict(kind='rotated-normal', normal=_vec(0, 1, 0), angular_velocity_rad_s=_vec(*omega)),
            'c_move': dict(kind='moving-ray-edge', rays=[
                dict(direction=_vec(0, 0, 1), angular_velocity_rad_s=_vec(0, 0, Q(1, 10))),
                dict(direction=_vec(1, 0, 1), angular_velocity_rad_s=_vec(0, 0, Q(1, 10))),
            ]),
        }
        owner_rays = (dict(direction=_vec(1, 1, 0), angular_velocity_rad_s=_vec(*omega)),)
        b1 = WorkBudget(1 << 30)
        with B._Arena(b1) as arena:
            cache, frames, poses = DG._AngularCache(arena), {}, DG._PoseCache(arena)
            r_pos = DG._angular_possible((('c_pos', 1), ('c_y', 1)), c_ang, omega, duration, arena,
                                         cache, owner_rays, _frames=frames, _poses=poses)
            wu_pos = arena.work_units
            r_hit = DG._angular_possible((('c_pos', 1), ('c_y', 1)), c_ang, omega, duration, arena,
                                         cache, owner_rays, _frames=frames, _poses=poses)
            wu_hit = arena.work_units - wu_pos
            before = arena.work_units
            r_zero = DG._angular_possible((('c_pos', 1), ('c_neg', 1), ('c_y', 1)), c_ang, omega, duration, arena,
                                          None, (), _frames=frames, _poses=poses)
            wu_zero = arena.work_units - before
            before = arena.work_units
            r_move = DG._angular_possible((('c_move', 1), ('c_y', 1)), c_ang, omega, duration, arena,
                                          None, (), _frames=frames, _poses=poses)
            wu_move = arena.work_units - before
        self.assertEqual((r_pos, r_hit, r_zero, r_move), (True, True, False, True))
        self.assertGreater(wu_pos, 0)
        self.assertEqual(wu_hit, 0)
        self.assertGreater(wu_zero, 0)
        self.assertGreater(wu_move, 0)
        self.assertEqual(b1.reserved_bytes, 0)

        def run_ang(b):
            with B._Arena(b) as arena:
                return DG._angular_possible((('c_pos', 1), ('c_y', 1)), c_ang, omega, duration, arena, None, ())
        _, ang_peak = self._assert_tight_refusal(run_ang, frame='_clip')

        # 2. partition_physical_support: _source_chart carried_prefix + _AngularCache, exclusion subtract, peak - 1.
        b2_chart = WorkBudget(1 << 30)
        interval, record, ray_w = self._interval_fixture(b2_chart)
        layer = V.RadialLayer(4, 0, 4, budget=b2_chart)
        voxel = V.CartesianCell((-1, -1, 0), (1, 1, 2), budget=b2_chart)
        chart = dict(
            constraints={
                'sc0': dict(kind='fixed-plane', normal=_vec(0, 0, 1), offset=DG._qtext(Q(0))),
                'sc1': dict(kind='rotated-normal', normal=_vec(0, 1, 0), angular_velocity_rad_s=ray_w),
            },
            literals=[('sc0', 1), ('sc1', 1)],
        )
        with B._Arena(b2_chart) as cache_arena:
            ac, pc = DG._AngularCache(cache_arena), DG._PoseCache(cache_arena)
            sup_chart = DG.partition_physical_support(
                interval, 1, layer, voxel, source_key=['chart', 0], kind='inherited',
                max_components=16, budget=b2_chart, _source_chart=chart,
                _angular_cache=ac, _pose_cache=pc, _interval_record=record,
            )
            chart_rec = sup_chart.record()
            chart_res = (sup_chart.support_id, sup_chart._json, chart_rec['work_units'],
                         len(chart_rec['components']), len(ac.fans))
            del sup_chart
        del interval, layer, voxel
        self.assertGreater(chart_res[2], 0)
        self.assertEqual((chart_res[3], chart_res[4]), (2, 2))
        self.assertEqual(b2_chart.reserved_bytes, 0)

        def run_excl(b):
            ti, tr, _ = self._interval_fixture(b)
            tl = V.RadialLayer(4, 0, 4, budget=b)
            tv = V.CartesianCell((-1, -1, 0), (1, 1, 2), budget=b)
            te = (V.CartesianCell((0, 0, 0), (Q(1, 2), Q(1, 2), 1), budget=b),)
            return DG.partition_physical_support(
                ti, 1, tl, tv, source_key=['excl', 0], kind='inherited',
                exclusion_cells=te, max_components=16, budget=b, _interval_record=tr,
            )

        b2_excl = WorkBudget(1 << 30)
        sup_excl = run_excl(b2_excl)
        excl_rec = sup_excl.record()
        excl_res = (sup_excl.support_id, sup_excl._json, excl_rec['work_units'], len(excl_rec['components']))
        del sup_excl
        self.assertGreater(excl_res[2], 0)
        self.assertEqual(excl_res[3], 9)
        self.assertEqual(b2_excl.reserved_bytes, 0)
        excl_msg, _ = self._assert_tight_refusal(
            run_excl, peak=b2_excl.peak_reserved_bytes, needle='differential partition',
            nonzero=('vertices', 'coordinate_bits'),
        )
        excl_info = ast.literal_eval(excl_msg.split('; differential partition ', 1)[1])

        # 3. _component_volume_leaf & _component_cube_from_poly: repeat_volume, bottom_surrogate, loose_witness, peak - 1.
        b3 = WorkBudget(1 << 30)
        with B._Arena(b3) as arena:
            res_a = DG._component_volume_leaf(
                V.RadialLayer(10, 0, 9, budget=b3), V.CartesianCell((2, 2, 2), (4, 4, 4), budget=b3),
                (('f0', 1),), {'f0': dict(kind='fixed-plane', normal=_vec(1, 0, 0), offset=DG._qtext(Q(3)))},
                Q(0), 0, arena, witness_point=True,
            )
            wu_a = arena.work_units
            res_b = DG._component_volume_leaf(
                V.RadialLayer(6, 1, 3, budget=b3), V.CartesianCell((3, -1, -1), (7, 1, 1), budget=b3),
                (('f0', 1),), {'f0': dict(kind='fixed-plane', normal=_vec(0, 1, 0), offset=DG._qtext(Q(0)))},
                Q(0), 0, arena, witness_point=True,
            )
            wu_b = arena.work_units - wu_a
        self.assertEqual(b3.reserved_bytes, 0)

        def run_loose(b):
            with B._Arena(b) as arena:
                res = DG._component_volume_leaf(
                    V.RadialLayer(5, Q(1, 2), 2, budget=b), V.CartesianCell((-2, -2, 2), (2, 2, 6), budget=b),
                    (('f0', 1), ('f1', 1)),
                    {'f0': dict(kind='fixed-plane', normal=_vec(1, 0, 0), offset=DG._qtext(Q(0))),
                     'f1': dict(kind='fixed-plane', normal=_vec(0, 1, 0), offset=DG._qtext(Q(0)))},
                    Q(0), 0, arena, witness_point=True, _loose_witness=True,
                )
                return res, arena.work_units

        b3_loose = WorkBudget(1 << 30)
        res_c, wu_c = run_loose(b3_loose)
        self.assertEqual(b3_loose.reserved_bytes, 0)
        self.assertEqual(res_a, ((Q(4), Q(4)), (Q(7, 2), Q(3), Q(3))))
        self.assertEqual(res_b, ((Q(14, 5), Q(4)), (Q(37, 10), Q(1, 2), Q(0))))
        self.assertEqual(res_c, ((Q(1, 512), Q(81, 8)), (Q(1), Q(1), Q(4))))
        self._assert_pure_fractions((res_a, res_b, res_c))
        self.assertGreater(wu_a, 0)
        self.assertGreater(wu_b, 0)
        self.assertGreater(wu_c, 0)
        self._assert_tight_refusal(run_loose, peak=b3_loose.peak_reserved_bytes, frame='_component_cube_from_poly')

        K = B._resident()
        to_native = getattr(K, '_native', lambda q: q)
        retained_coords = (
            *(q for bounds, pt in (res_a, res_b, res_c) for q in (*bounds, *(pt or ()))),
            *(W._decode(pair) for key in ('lower_m', 'upper_m') for pair in excl_rec['voxel'][key]),
        )
        native_coords = tuple(to_native(q) for q in retained_coords)
        coord_bits = tuple(K._bits(v) for v in native_coords)
        keep_size = V._keep_bytes(native_coords, len(native_coords), bits=K._bits)

        parity_payload = (
            (r_pos, r_hit, r_zero, r_move, wu_pos, wu_hit, wu_zero, wu_move),
            chart_res,
            excl_res,
            (res_a, res_b, res_c, wu_a, wu_b, wu_c),
            (coord_bits, keep_size, (excl_info['vertices'], excl_info['coordinate_bits'])),
        )
        peaks_tuple = (
            b1.peak_reserved_bytes,
            ang_peak,
            b2_chart.peak_reserved_bytes,
            b2_excl.peak_reserved_bytes,
            b3.peak_reserved_bytes,
            b3_loose.peak_reserved_bytes,
        )
        return parity_payload, peaks_tuple

    def test_three_sites_resident_parity(self):
        with mock.patch.object(B, '_resident', return_value=B):
            py_out, py_peaks = self._exercise()
        if B._gmp is None:
            self.skipTest('native GMP resident mode unavailable')
        self.assertIs(B._resident(), B._gmp)
        gmp_out, gmp_peaks = self._exercise()
        self.assertEqual(gmp_out, py_out)
        for py_peak, gmp_peak in zip(py_peaks, gmp_peaks, strict=True):
            self.assertGreaterEqual(gmp_peak, py_peak)


if __name__ == '__main__':
    unittest.main()
