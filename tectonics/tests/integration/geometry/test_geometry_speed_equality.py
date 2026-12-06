"""Old route against new route on fixed operands, work_units compared (geometry speed plan)."""
from collections import Counter
from contextlib import contextmanager
from fractions import Fraction as Q
import math
import unittest
from unittest import mock

from atlas_tectonics._exact_runtime import BACKEND
from atlas_tectonics.integration.geometry import cone_zero as CZ
from atlas_tectonics.integration.geometry import differential_geometry as DG
from atlas_tectonics.integration.geometry import exact_gmp as EG
from atlas_tectonics.integration.geometry import moving_face_moments as MFM
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import volume_bounds as B
from atlas_tectonics.integration.geometry import wall_measures as W
from atlas_tectonics.integration.resources import MemoryLimitError, WorkBudget


def _vec(*v):
    return DG._store_vec(tuple(Q(x) for x in v))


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
        for a, b in ((Q(0), Q(1, 2)), (Q(-1, 3), Q(2, 3)), (Q(1, 4), Q(1, 4))):
            with self.subTest(a=a, b=b):
                expected = (_old_bernstein_range_fraction(self.COEFFICIENTS, a, b) if a != b else
                            DG._sum(DG._product(c, (a**k, a**k)) for k, c in enumerate(self.COEFFICIENTS)))
                self.assertEqual(DG._bernstein_range_fraction(self.COEFFICIENTS, a, b), expected)
                self.assertEqual(DG._bernstein_range(self.COEFFICIENTS, a, b), expected)

    def test_rotation_routes_equal(self):
        vector = ((Q(1, 3), Q(1, 2)), (Q(-1), Q(-2, 3)), (Q(0), Q(1, 5)))
        omega = (Q(1, 7), Q(-1, 5), Q(1, 3))
        with B._Arena(WorkBudget(1 << 30)) as old, B._Arena(WorkBudget(1 << 30)) as new:
            for level in (0, 2):
                self.assertEqual(DG._rotation_boxes(vector, omega, Q(0), Q(1, 2), level, new),
                                 DG._rotation_boxes_fraction(vector, omega, Q(0), Q(1, 2), level, old))
            self.assertEqual(new.work_units, old.work_units)
            self.assertGreater(new.work_units, 0)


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
        from atlas_tectonics.integration.geometry import volume as V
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


if __name__ == '__main__':
    unittest.main()
