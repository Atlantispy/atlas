"""Track A (#115 Tranche 2): exterior_mesh and differential_mesh gmpy2.mpq parity and guards."""
from contextlib import nullcontext
from fractions import Fraction as Q
import hashlib
import itertools
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

from threadpoolctl import threadpool_limits

from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget, _drop_preserved_workspaces
from atlas_tectonics._exact_runtime import BACKEND, selected
from atlas_tectonics._private.codecs import partition_tables as P
from atlas_tectonics.integration.coupling import exterior_mesh as E
from atlas_tectonics.integration.geometry import differential_geometry as D
from atlas_tectonics.integration.geometry import differential_mesh as H
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry import volume_bounds as B
from atlas_tectonics.integration.geometry import volume_overlap as O

if __package__ == 'integration':
    from fixtures.differential_fixtures import ident as _ident
else:
    from ..fixtures.differential_fixtures import ident as _ident


def _qenc(val):
    val = Q(val)
    return [hex(val.numerator), hex(val.denominator)]


def _assert_pure_boundary(test_case, obj):
    """Assert encoded mesh outputs carry only Python primitives, never mpq/mpz."""
    if isinstance(obj, (str, bytes, bool, int)) or obj is None:
        test_case.assertIn(type(obj), (str, bytes, bool, int, type(None)))
        return
    if isinstance(obj, Q):
        test_case.assertIs(type(obj), Q)
        test_case.assertIs(type(obj.numerator), int)
        test_case.assertIs(type(obj.denominator), int)
        return
    if isinstance(obj, (list, tuple)):
        for item in obj:
            _assert_pure_boundary(test_case, item)
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            _assert_pure_boundary(test_case, k)
            _assert_pure_boundary(test_case, v)
        return
    test_case.fail(f'unexpected object type across boundary: {type(obj)!r}')


def _assemble_aggregate_case(budget):
    """Build mixed oblique-cut voxels plus L-shaped star-kernel cells and aggregate them."""
    with B._Arena(budget) as arena:
        candidates, boxes, groups = [], {}, {}
        p1, p2, p3 = (1 << 96) + 17, (1 << 96) + 31, (1 << 96) + 53
        q1, q2, q3 = (1 << 96) + 71, (1 << 96) + 89, (1 << 96) + 97
        for ix in range(2):
            for iy in range(2):
                for iz in range(2):
                    cell = V.CartesianCell((ix, iy, iz), (ix + 1, iy + 1, iz + 1), budget=budget)
                    poly = B._box(cell)
                    off = Q(ix * p1 + iy * p2 + iz * p3 + (p1 + p2 + p3) // 2, p1)
                    p_out, p_in = B._split(poly, (Q(1), Q(p2, p1), Q(p3, p1), off), arena)
                    key = f'v_{ix}_{iy}_{iz}'
                    boxes[key] = cell
                    for piece, part_poly in enumerate((p_out, p_in)):
                        if not part_poly:
                            continue
                        off2 = Q(ix * q1 - iy * q2 + iz * q3 + (q1 + q2 + q3) // 3, q1)
                        clipped = B._clip(part_poly, (Q(1), Q(-q2, q1), Q(q3, q1), off2), arena)
                        if clipped:
                            part = f'{key}_p{piece}'
                            candidates.append((part, clipped, dict(kind='exterior', logical_cell_id=key, piece=piece)))
                            groups[part] = key
        # Add an L-shaped aggregate whose volume centroid lies outside, triggering strict kernel search.
        l_key = 'L_shape'
        boxes[l_key] = V.CartesianCell((10, 0, 0), (20, 10, 1), budget=budget)
        dx = Q(1, 3)
        sub0 = V.CartesianCell((10, 0, 0), (20, 1 + dx, 1), budget=budget)
        sub1 = V.CartesianCell((10, 1 + dx, 0), (11 + dx, 10, 1), budget=budget)
        for piece, sub in enumerate((sub0, sub1)):
            part = f'{l_key}_p{piece}'
            candidates.append((part, B._box(sub), dict(kind='exterior', logical_cell_id=l_key, piece=piece)))
            groups[part] = l_key

        kernel, exact = B._resident(), {}
        with nullcontext() if kernel is B else kernel._NativeRetained(arena) as held:
            cells, faces = E._assemble(candidates, arena, _plane_arena=arena, _exact=exact, _exact_owner=held)
            agg_cells, agg_faces = H._aggregate_cells(cells, faces, groups, boxes, arena, exact)
            exact.clear()
        decoded = H._aggregate_cells(cells, faces, groups, boxes, arena)
        assert (agg_cells, agg_faces) == decoded, 'kept values and records must agree'
    digest = hashlib.sha256(
        json.dumps(dict(cells=agg_cells, faces=agg_faces), sort_keys=True, separators=(',', ':')).encode()
    ).hexdigest()
    kernel_cells = [c['cell_id'] for c in agg_cells if 'metric_point_kind' in c]
    return dict(
        digest=digest,
        n_cells=len(agg_cells),
        n_faces=len(agg_faces),
        kernel_cells=kernel_cells,
        agg_cells=agg_cells,
        agg_faces=agg_faces,
    )


def _differential_mesh_case(budget):
    """Build a small differential mesh exercising collar, cartesian, radial-facet and interface faces."""
    collar_box = V.CartesianCell((-1, 0, 0), (0, 1, 1), budget=budget)
    ext_box = V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget)
    layer = V.RadialLayer(Q(2), Q(1, 2), Q(3, 2), budget=budget)
    cid = _ident('ext_0')
    srow = dict(
        schema=P.SUPPORT, interval_id=None, current_geometry_id=_ident('geom'),
        kind='inherited', plate_id='plate:A', source_key=['patch', 0],
        radial_layer=layer.record(), voxel=ext_box.record(),
        exclusion_ids=[], exclusion_cells=[], material_angular_velocity_rad_s=[_qenc(0)] * 3,
        constraints={'p_obl': dict(kind='fixed-plane',
                                   normal=[_qenc(Q(1, 3)), _qenc(Q(1, 5)), _qenc(Q(1, 7))],
                                   offset=_qenc(Q(1, 2)))},
        components=[dict(logical_cell_id=cid, partition_path=['inherited', 0, [1]],
                         owner_ray_ids=['vertex:a', 'fan:b'], constraints=[['p_obl', 1]],
                         parent_cell_id=None, start_identity='same')],
        max_components=1000, work_units=1, start_time_s=_qenc(0), end_time_s=_qenc(0), duration_s=_qenc(0),
        coverage='synthetic', grid_id=_ident('grid'), voxel_index=[0, 0, 0], radial_band=0,
        chart=_ident('chart'), source_chart_id=_ident('chart'),
    )
    support = D._issue(D.DifferentialSupport, srow, budget)
    bounds_row = dict(
        current_geometry_id=_ident('geom'), time_s=_qenc(0), support_id=_ident('sup_root'),
        grid_id=_ident('grid'),
        grid_lines=[[_qenc(-1), _qenc(0), _qenc(1)], [_qenc(0), _qenc(1)], [_qenc(0), _qenc(1)]],
        trajectory_id=_ident('traj'), partition_id=_ident('part'),
        cells=[
            dict(kind='collar', physical_cell_id=collar_box.cell_id, cell_id=_ident('col_0'), index=[0, 0, 0]),
            dict(kind='exterior', cell_id=cid),
        ],
    )
    bounds = D._issue(D.DifferentialInitialBounds, bounds_row, budget)
    funding = SimpleNamespace(
        funding_id=_ident('fund'),
        _snapshot=SimpleNamespace(nbytes=64),
        descriptor=lambda: dict(source={'fixture_only': True}, volume_map_id=_ident('map'),
                                cell_geometries=[collar_box.record()]),
    )
    mesh = H.build_differential_mesh(
        funding, bounds, (support,), endpoint='start',
        max_geometry_volume_error_m3=Q(1000), max_leaves=128, budget=budget,
        thermal_subdivisions=2, max_witness_refinements=0,
    )
    rec = mesh.record()
    kinds = {}
    for face in rec['faces']:
        k = face['geometry_kind']
        kinds[k] = kinds.get(k, 0) + 1
    out = dict(
        geometry_id=mesh.geometry_id,
        json_sha256=hashlib.sha256(mesh._json).hexdigest(),
        n_cells=len(rec['cells']),
        n_faces=len(rec['faces']),
        kinds=kinds,
        record=rec,
    )
    del mesh, rec, bounds, support
    return out


def _run_parity_bundle():
    budget = WorkBudget(1 << 32, max_predicate_work_units=1 << 28)
    with threadpool_limits(1):
        asm = _assemble_aggregate_case(budget)
        bld = _differential_mesh_case(budget)
    assert budget.reserved_bytes == 0, budget.statistics()
    return dict(
        asm=dict(digest=asm['digest'], n_cells=asm['n_cells'], n_faces=asm['n_faces'],
                 kernel_cells=asm['kernel_cells']),
        bld=dict(geometry_id=bld['geometry_id'], json_sha256=bld['json_sha256'],
                 n_cells=bld['n_cells'], n_faces=bld['n_faces'], kinds=bld['kinds']),
    )


def _naive_ring3(plane, poly):
    """Reference _ring3 implementation via explicit 3D lifting and O._face."""
    p0, p1, p2, p3 = plane
    drop = max(range(3), key=lambda j: abs(plane[j]))
    a0, a1 = (j for j in range(3) if j != drop)
    ca0, ca1, cd = plane[a0], plane[a1], plane[drop]
    pts = set()
    for u, v in poly:
        vec = [None, None, None]
        vec[a0] = u
        vec[a1] = v
        vec[drop] = (p3 - ca0 * u - ca1 * v) / cd
        pts.add(tuple(vec))
    points = tuple(sorted(pts))
    indices = O._face(points, tuple(range(len(points))), plane[:3])
    ring = tuple(points[i] for i in indices)
    start = ring.index(min(ring))
    return ring[start:] + ring[:start] if start else ring


class MeshMpqMigrationTests(unittest.TestCase):
    @unittest.skipUnless(BACKEND == 'gmpy2', 'cross-backend comparison drives python subprocess from gmpy2')
    def test_bit_for_bit_parity_between_gmpy2_and_python(self):
        gmpy2_bundle = _run_parity_bundle()
        self.assertGreater(len(gmpy2_bundle['asm']['kernel_cells']), 0)
        self.assertGreater(gmpy2_bundle['bld']['kinds'].get('radial-facet', 0), 0)
        self.assertGreater(gmpy2_bundle['bld']['kinds'].get('cartesian', 0), 0)
        self.assertGreater(gmpy2_bundle['bld']['kinds'].get('differential-component-interface', 0), 0)

        root = Path(__file__).resolve().parents[3]
        env = dict(
            os.environ,
            ATLAS_EXACT_ARITHMETIC='python',
            PYTHONHASHSEED='0',
            OPENBLAS_NUM_THREADS='1',
            OMP_NUM_THREADS='1',
            MKL_NUM_THREADS='1',
            NUMEXPR_NUM_THREADS='1',
            PYTHONPATH=os.pathsep.join(str(p) for p in (root / 'tectonics', root, root / 'shared/src', root / 'tectonics/src')),
        )
        proc = subprocess.run(
            [sys.executable, '-B', '-c',
             'import json; from tests.integration.test_mesh_mpq_migration import _run_parity_bundle; '
             'print(json.dumps(_run_parity_bundle(), sort_keys=True))'],
            cwd=root, env=env, capture_output=True, text=True, check=True, timeout=60,
        )
        python_bundle = json.loads(proc.stdout)
        self.assertEqual(gmpy2_bundle, python_bundle)

    def test_pure_boundary_types_encoders_and_hooks(self):
        budget = WorkBudget(1 << 32, max_predicate_work_units=1 << 28)
        asm = _assemble_aggregate_case(budget)
        bld = _differential_mesh_case(budget)
        _assert_pure_boundary(self, asm['agg_cells'])
        _assert_pure_boundary(self, asm['agg_faces'])
        _assert_pure_boundary(self, bld['record'])
        self.assertEqual(budget.reserved_bytes, 0)

        # _enc boundary coverage across types
        for val in (0, -1, 42, True, 0.5, Q(-7, 13), Q((1 << 200) + 5, (1 << 199) + 9)):
            self.assertEqual(E._enc(val), V._encoded(Q(val)))
        lib = selected.library()
        if lib is not None:
            mpq = lib.mpq
            for q in (Q(0), Q(-7, 13), Q((1 << 200) + 5, (1 << 199) + 9)):
                m = mpq(q.numerator, q.denominator)
                self.assertEqual(E._enc(m), V._encoded(q))
                self.assertEqual(E._point((m, q, 3)), [V._encoded(q), V._encoded(q), ['0x3', '0x1']])
            # Custom kernel with a non-GMP _exact adapter uses fallback encoder.
            custom = SimpleNamespace(_exact=lambda v: Q(v.numerator + 1, v.denominator))
            enc, point = E._encoders(custom)
            self.assertEqual(enc(mpq(2, 5)), V._encoded(Q(3, 5)))
            self.assertEqual(point((mpq(2, 5),)), [V._encoded(Q(3, 5))])

        # _OVERLAP_OWNER diagnostic callback must receive pure-int Fraction coordinates.
        with B._Arena(budget) as arena:
            box = V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget)
            poly = B._box(box)
            seen = []
            def owner_cb(plane, first, second, shared):
                seen.append((plane, first, second, shared))
                _assert_pure_boundary(self, (plane, first[2], second[2], shared))
            token = E._OVERLAP_OWNER.set(owner_cb)
            try:
                with self.assertRaisesRegex(V.VolumeError, 'overlapping cells'):
                    E._assemble([('c0', poly, dict(kind='exterior')), ('c1', poly, dict(kind='exterior'))], arena)
            finally:
                E._OVERLAP_OWNER.reset(token)
            self.assertEqual(len(seen), 1)

        # _admitted_closure_fails instrumented hook receives pure Python ints and Fraction.
        seen_closure = []
        orig_closure = E._closure_fails
        def oracle(terms, volume):
            seen_closure.append((terms, volume))
            for row, scale in terms:
                self.assertIs(type(scale), int)
                for item in row:
                    self.assertIs(type(item), int)
            self.assertIs(type(volume), Q)
            self.assertIs(type(volume.numerator), int)
            self.assertIs(type(volume.denominator), int)
            return orig_closure(terms, volume)
        with mock.patch.object(E, '_closure_fails', side_effect=oracle):
            self.assertFalse(E._admitted_closure_fails([([0] * 12, 1)], Q(0), budget))
            if lib is not None:
                self.assertFalse(E._admitted_closure_fails([([lib.mpz(0)] * 12, lib.mpz(1))], lib.mpq(0), budget))
        self.assertGreaterEqual(len(seen_closure), 1)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_ring3_and_metrics_edge_cases(self):
        # Test all drop axes (0, 1, 2), negative signs, tie-breaks (abs tie + equal x), and collinear points.
        cases = (
            ((1, 0, 0, 2), ((Q(0), Q(0)), (Q(1), Q(0)), (Q(1, 2), Q(0)), (Q(1), Q(1)), (Q(0), Q(1)))),
            ((-5, 5, 1, 3), ((Q(0), Q(0)), (Q(2), Q(0)), (Q(2), Q(3)), (Q(0), Q(3)))),
            ((1, 5, 5, 4), ((Q(0), Q(0)), (Q(0), Q(2)), (Q(3), Q(2)), (Q(3), Q(0)))),
            ((0, -3, 1, 7), ((Q(0), Q(1)), (Q(0), Q(3)), (Q(2), Q(3)), (Q(2), Q(1)))),
            ((2, -3, 7, 11), ((Q(1, 3), Q(1, 5)), (Q(2), Q(1, 5)), (Q(5, 2), Q(2)), (Q(1, 3), Q(2)))),
            ((2, 3, -7, -11), ((Q(0), Q(0)), (Q(3), Q(1)), (Q(2), Q(4)), (Q(1, 2), Q(4)))),
        )
        lib = selected.library()
        for plane, poly_q in cases:
            expected_ring = _naive_ring3(plane, poly_q)
            self.assertEqual(E._ring3(plane, poly_q), expected_ring)
            m_no_plane = E._face_metrics(expected_ring)
            m_with_plane = E._face_metrics(expected_ring, plane)
            self.assertEqual(m_no_plane, m_with_plane)
            if lib is not None:
                mpq = lib.mpq
                poly_m = tuple((mpq(u.numerator, u.denominator), mpq(v.numerator, v.denominator)) for u, v in poly_q)
                ring_m = E._ring3(plane, poly_m)
                self.assertEqual(tuple(tuple(Q(c.numerator, c.denominator) for c in p) for p in ring_m), expected_ring)
                for p in ring_m:
                    for c in p:
                        self.assertIs(type(c), mpq)
                n_a, c_a = E._face_metrics(ring_m)
                n_b, c_b = E._face_metrics(ring_m, plane)
                self.assertEqual((n_a, c_a), (n_b, c_b))
                for val in (*n_b, *c_b):
                    self.assertIs(type(val), mpq)
            self.assertEqual(E._cleared((Q(1, 2), Q(1, 3))), ((3, 2), 6))
            if lib is not None:
                mpq = lib.mpq
                self.assertEqual(E._cleared((mpq(1, 2), mpq(1, 3)), lib), ((3, 2), 6))
                self.assertEqual(E._cleared((mpq(1, 2), mpq(1, 3), mpq(1, 4), mpq(1, 5)), lib),
                                 ((30, 20, 15, 12), 60))
                sample_face = dict(area_vector_m2=[E._enc(Q(1, 2)), E._enc(Q(1, 3)), E._enc(Q(0))],
                                   centroid_m=[E._enc(Q(1, 5)), E._enc(Q(1, 7)), E._enc(Q(2, 3))])
                for sign in (-1, 1, 2):
                    self.assertEqual(
                        E._signed_face(sample_face, sign, (1, 1, 1), 2),
                        E._signed_face(sample_face, sign, (1, 1, 1), 2, gmp=lib),
                    )

        # Degenerate metrics and _ring3 < 3 unique vertices
        empty_normal = E._face_normal(())
        self.assertEqual(empty_normal, (0, 0, 0))
        self.assertTrue(all(type(c) is int for c in empty_normal))
        self.assertIsNone(E._face_metrics(()))
        collinear = ((Q(0), Q(0), Q(0)), (Q(1), Q(0), Q(0)), (Q(2), Q(0), Q(0)))
        self.assertIsNone(E._face_metrics(collinear))
        self.assertIsNone(E._face_metrics(collinear, (0, 0, 1, 0)))
        with self.assertRaises(TypeError):
            E._ring3((0, 0, 1, 0), ((Q(0), Q(0)), (Q(1), Q(0)), (Q(2), Q(0))))

        budget = WorkBudget(1 << 24)
        with B._Arena(budget) as arena:
            self.assertEqual(E._cell_metrics((), arena), (Q(0), None))
            box = B._box(V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget))
            # Rotate first ring so one face starts at points[0], exercising the skip branch safely.
            flipped_zero = ((), (box[0][0], box[0][0], box[0][0]), box[0])
            vol, centre = E._cell_metrics(flipped_zero, arena)
            self.assertEqual((vol, centre), (Q(0), None))
        self.assertEqual(budget.reserved_bytes, 0)

    def _overlay(self, pieces, groups, *, native, skip=True):
        """The faces issued and their aggregate, for boxes given as (key, lower, upper, kind)."""
        budget = WorkBudget(1 << 28, max_predicate_work_units=1 << 26)
        with mock.patch.object(B, '_resident', B._resident if native else lambda: B), B._Arena(budget) as arena:
            boxes = {key: V.CartesianCell(low, high, budget=budget) for key, low, high, _ in pieces}
            cells, faces = E._assemble([(key, B._box(boxes[key]), dict(kind=kind)) for key, _, _, kind in pieces],
                                       arena, _owner_groups=groups if skip else None)
            return faces, H._aggregate_cells(cells, faces, groups, boxes, arena)

    def test_faces_inside_one_cell_are_not_issued(self):
        # b's low side is half a, half c. The collar's low side is b's twin, and d sits on b's twin top.
        pieces = [('a', (0, 0, 0), (1, 1, 1), 'exterior'), ('b', (1, 0, 0), (2, 2, 1), 'exterior'),
                  ('c', (0, 1, 0), (1, 2, 1), 'exterior'), ('k', (2, 0, 0), (3, 2, 1), 'collar'),
                  ('d', (1, 0, 1), (2, 2, 2), 'exterior')]
        for native in (False, True):
            for inside in ('ab', 'bd'):     # a partial match and a twin
                with self.subTest(native=native, inside=inside):
                    groups, clipped, clip = dict.fromkeys(inside, 'cell'), [], E._intersection_with_area

                    def watched(first, second, arena):
                        clipped.append(first == second)
                        return clip(first, second, arena)
                    with mock.patch.object(E, '_intersection_with_area', watched):
                        every, wanted = self._overlay(pieces, groups, native=native, skip=False)
                        kept, merged = self._overlay(pieces, groups, native=native)
                    self.assertEqual(merged, wanted)
                    self.assertEqual(kept, [f for f in every if f['owners'] not in ([*inside], [*inside[::-1]])])
                    self.assertEqual(len(every)-len(kept), 1)
                    self.assertIn('collar-exterior', [f['kind'] for f in merged[1]])
                    self.assertTrue(clipped and not any(clipped))       # no twin is clipped

    def test_a_third_face_on_a_covered_pair_is_still_refused(self):
        # a and b meet exactly at z=0, the first shared plane. c then overlaps both, fully or in part.
        for native in (False, True):
            for width in (1, Q(1, 2)):
                pieces = [('a', (0, 0, -1), (1, 1, 0), 'exterior'), ('b', (0, 0, 0), (1, 1, 1), 'exterior'),
                          ('c', (0, 0, 0), (width, 1, 1), 'exterior')]
                seen = []
                token = E._OVERLAP_OWNER.set(lambda *witness: seen.append(witness))
                try:
                    with self.subTest(native=native, width=width), self.assertRaisesRegex(V.VolumeError, 'overlapping cells'):
                        self._overlay(pieces, dict.fromkeys('abc', 'cell'), native=native)
                finally:
                    E._OVERLAP_OWNER.reset(token)
                (plane, first, second, shared), = seen
                self.assertEqual((plane, first[0], first[3], second[0], second[3]), ((0, 0, 1, 0), 'b', 1, 'c', 2))
                self.assertEqual(E._area(shared), width)
                _assert_pure_boundary(self, (first[2], second[2], shared))

    def test_apart_never_hides_an_overlap(self):
        square = ((0, 0), (1, 0), (1, 1), (0, 1))
        tiny, slope = Q(1, 10**30), Q(1, 3)

        def moved(poly, x, y):      # sheared, so that no edge is axis-aligned and the products cancel
            return tuple((u+x+slope*(v+y)+10**6, v+y+slope*(u+x)) for u, v in poly)
        for wrap in (Q, *([E._MPQ] if E._MPQ is not None else ())):
            for x, y, apart, overlap in (
                    (1, 0, True, False), (1, Q(1, 2), False, False), (1+tiny, Q(1, 2), False, False),
                    (1-tiny, Q(1, 2), False, True), (1-tiny, 0, False, True), (Q(11, 10), Q(1, 2), True, False),
                    (Q(1, 2), 0, False, True)):
                a, b = (tuple(tuple(map(wrap, p)) for p in moved(square, *at)) for at in ((0, 0), (x, y)))
                with self.subTest(wrap=wrap, x=x, y=y), B._Arena(WorkBudget(1 << 24)) as arena:
                    self.assertEqual(bool(E._intersection(a, b, arena)), overlap)
                    for floats in {False, E._filtered._available()}:
                        with mock.patch.object(E._filtered, '_available', return_value=floats):
                            found = E._Apart()(0, a, 1, b), E._Apart()(0, b, 1, a)
                        self.assertEqual(found, (apart and floats,)*2)
            # The same edge in the same direction: one triangle lies inside the other.
            a, b = (tuple(tuple(map(wrap, p)) for p in ((0, 0), (2, 0), top)) for top in ((1, 2), (1, 1)))
            self.assertFalse(E._Apart()(0, a, 1, b))

    def test_two_polygons_that_do_not_overlap_are_clipped_once_a_plane(self):
        # A cube each side of z=0, both cut along one diagonal: the four halves meet z=0 as two triangles, twice each.
        # With step, one half is cut again, so its long edge meets half of the other's: only the exact clip settles that.
        budgets = []

        def assemble(native, extra=False, back=False, step=False):
            budget, found, clip = WorkBudget(1 << 28, max_predicate_work_units=1 << 26), [], E._intersection_with_area
            budgets.append(budget)

            def watched(first, second, arena):
                got = clip(first, second, arena)
                found.append(bool(got[0]))
                return got
            with mock.patch.object(B, '_resident', B._resident if native else lambda: B), B._Arena(budget) as arena, \
                    mock.patch.object(E, '_intersection_with_area', watched):
                pieces = []
                for side, low in (('below', -1), ('above', 0)):
                    cube = B._box(V.CartesianCell((0, 0, low), (1, 1, low+1), budget=budget))
                    halves = B._split(cube, (Q(1), Q(1), Q(0), Q(1)), arena)
                    if step:
                        halves = halves[0], *B._split(halves[1], (Q(1), Q(-1), Q(0), Q(0)), arena)
                    pieces += [(f'{half} {side}', part, dict(kind='exterior')) for half, part in zip('abc' if step else 'ab', halves, strict=True)]
                if extra:
                    small = V.CartesianCell((0, 0, 0), (Q(1, 4), Q(1, 4), 1), budget=budget)
                    pieces.append(('c', B._box(small), dict(kind='exterior')))
                return E._assemble(pieces[::-1] if back else pieces, arena), found

        for native, floats in itertools.product((False, True), {False, E._filtered._available()}):
            with self.subTest(native=native, floats=floats), \
                    mock.patch.object(E._filtered, '_available', return_value=floats):
                (cells, faces), found = assemble(native)
                # The halves share their whole long edge, which floats settle. Without them: once each on z=-1, 0 and 1.
                self.assertEqual(found, [] if floats else [False]*3)
                found = assemble(native, step=True)[1]
                self.assertEqual((found.count(False), found.count(True)), (6 if floats else 9, 4))
                shared = sorted(sorted(f['owners']) for f in faces if len(f['owners']) == 2)
                self.assertEqual(shared, [['a above', 'a below'], ['a above', 'b above'],
                                          ['a below', 'b below'], ['b above', 'b below']])
                self.assertEqual(len(faces), 16)
                self.assertEqual(assemble(native, back=True)[0][0], cells)
                # Remembering that the halves miss each other must not hide a third cell inside one of them.
                seen = []
                token = E._OVERLAP_OWNER.set(lambda *witness: seen.append(witness))
                try:
                    assemble(native, extra=True)
                except V.VolumeError as error:
                    self.assertIn('overlapping cells', str(error))
                    self.assertGreater(budgets[-1].reserved_bytes, E._filtered.FILTER_BYTES)    # held with the error
                    _drop_preserved_workspaces(error)
                else:
                    self.fail('the overlap was not refused')
                finally:
                    E._OVERLAP_OWNER.reset(token)
                (plane, first, second, shared), = seen
                self.assertEqual((plane, {first[0], second[0]}, E._area(shared)), ((0, 0, 1, 0), {'b above', 'c'}, Q(1, 16)))
                self.assertEqual([budget.reserved_bytes for budget in budgets], [0]*len(budgets))

    def test_empty_kernel_fallback_routes_and_budget_refusals(self):
        budget = WorkBudget(1 << 32, max_predicate_work_units=1 << 28)
        # U-shaped non-convex aggregate has empty strict star-shaped kernel -> must refuse cleanly with 0 leaks.
        with B._Arena(budget) as arena:
            outer = V.CartesianCell((0, 0, 0), (10, 10, 1), budget=budget)
            bars = (
                V.CartesianCell((0, 0, 0), (10, 2, 1), budget=budget),
                V.CartesianCell((0, 2, 0), (2, 10, 1), budget=budget),
                V.CartesianCell((8, 2, 0), (10, 10, 1), budget=budget),
            )
            cands = [(f'u_{i}', B._box(bar), dict(kind='exterior', piece=i)) for i, bar in enumerate(bars)]
            groups = {f'u_{i}': 'U' for i in range(len(bars))}
            cells, faces = E._assemble(cands, arena)
            with self.assertRaisesRegex(V.VolumeError, 'strict star-shaped kernel'):
                H._aggregate_cells(cells, faces, groups, {'U': outer}, arena)
        self.assertEqual(budget.reserved_bytes, 0)

        # Fallback equivalence: direct route=None, B._resident() is B, and selected.library() is None.
        ref = _assemble_aggregate_case(budget)
        with B._Arena(budget) as arena:
            l_box = V.CartesianCell((10, 0, 0), (20, 10, 1), budget=budget)
            dx = Q(1, 3)
            s0 = V.CartesianCell((10, 0, 0), (20, 1 + dx, 1), budget=budget)
            s1 = V.CartesianCell((10, 1 + dx, 0), (11 + dx, 10, 1), budget=budget)
            cells, faces = E._assemble(
                [('L_shape_p0', B._box(s0), dict(kind='exterior', logical_cell_id='L_shape', piece=0)),
                 ('L_shape_p1', B._box(s1), dict(kind='exterior', logical_cell_id='L_shape', piece=1))],
                arena,
            )
            groups = {'L_shape_p0': 'L_shape', 'L_shape_p1': 'L_shape'}
            agg_route_none, faces_route_none = H._aggregated(
                cells, faces, groups, {'L_shape': l_box}, arena, None, None)
            agg_route_gmp, faces_route_gmp = H._aggregate_cells(
                cells, faces, groups, {'L_shape': l_box}, arena)
            _assert_pure_boundary(self, (agg_route_none, faces_route_none))
            self.assertIn('metric_point_kind', agg_route_none[0])
            self.assertEqual((agg_route_none, faces_route_none), (agg_route_gmp, faces_route_gmp))
        with mock.patch.object(B, '_resident', return_value=B):
            py_asm = _assemble_aggregate_case(budget)
            py_bld = _differential_mesh_case(budget)
        self.assertEqual(py_asm['digest'], ref['digest'])
        ref_bld = _differential_mesh_case(budget)
        self.assertEqual(py_bld['geometry_id'], ref_bld['geometry_id'])
        with mock.patch('atlas_tectonics._exact_runtime.selected.library', return_value=None):
            no_lib_bld = _differential_mesh_case(budget)
        self.assertEqual(no_lib_bld['geometry_id'], ref_bld['geometry_id'])
        self.assertEqual(budget.reserved_bytes, 0)

        # Tight WorkBudget refuses cleanly without byte leaks.
        tight = WorkBudget(4096, max_predicate_work_units=1 << 20)
        with self.assertRaises(MemoryLimitError):
            with B._Arena(tight) as arena:
                b0 = B._box(V.CartesianCell((0, 0, 0), (1, 1, 1), budget=WorkBudget(1 << 24)))
                E._assemble([('c0', b0, dict(kind='exterior'))], arena)
        self.assertEqual(tight.reserved_bytes, 0)

        # Tight WorkBudget during _aggregated strict kernel search leaves 0 leased bytes.
        full_budget = WorkBudget(1 << 32, max_predicate_work_units=1 << 28)
        with B._Arena(full_budget) as arena:
            l_box = V.CartesianCell((0, 0, 0), (10, 10, 1), budget=full_budget)
            dx = Q(1, 3)
            s0 = V.CartesianCell((0, 0, 0), (10, 1 + dx, 1), budget=full_budget)
            s1 = V.CartesianCell((0, 1 + dx, 0), (1 + dx, 10, 1), budget=full_budget)
            cands = [('l0', B._box(s0), dict(kind='exterior')), ('l1', B._box(s1), dict(kind='exterior'))]
            cells, faces = E._assemble(cands, arena)
        cells_bytes = len(json.dumps([cells, faces]).encode())
        tight_agg = WorkBudget(cells_bytes + 8192, max_predicate_work_units=1 << 20)
        with self.assertRaises(MemoryLimitError):
            with B._Arena(tight_agg) as agg_arena:
                H._aggregate_cells(cells, faces, {'l0': 'L', 'l1': 'L'}, {'L': l_box}, agg_arena)
        self.assertEqual(tight_agg.reserved_bytes, 0)


if __name__ == '__main__':
    unittest.main()
