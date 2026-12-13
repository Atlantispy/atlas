"""#115 Tranche 1: end-to-end gmpy2.mpq migration bit-for-bit parity and trap guards."""
from contextlib import nullcontext
from decimal import Decimal
from fractions import Fraction as Q
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from threadpoolctl import threadpool_limits

from atlas_shared.exact.exact_arithmetic import reduced_fraction, tree_sum
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._exact_runtime import BACKEND, selected
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.codecs.record_tables import _ExactRationalPair
from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
from atlas_tectonics._private.integration.heat import joined_consumer as JC
from atlas_tectonics._private.integration.heat import low_geometry_kernel as LOW
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.coupling import regional_inventory as RI
from atlas_tectonics.integration.coupling import spatial_owner as SO
from atlas_tectonics.integration.coupling import spatial_transport as ST
from atlas_tectonics.integration.heat import mimetic_heat as MH
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot

PRIMES = (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59)


def _sheared_grid(n=2, shear=Q(1, 4), *, indexed=False):
    """Valid MimeticGeometry record with non-dyadic rationals."""
    h = Q(1, n)
    faces, cells = {}, []
    point = lambda x: (x[0]+shear*x[1], x[1], x[2])
    def ident(label):
        return hashlib.sha256(label.encode()).hexdigest() if indexed else label

    for index in np.ndindex((n, n, n)):
        cid = ident('cell:'+','.join(map(str, index)))
        linked = []
        for axis in range(3):
            for end in (0, 1):
                fi = tuple(i+end if j == axis else i for j, i in enumerate(index))
                fid = ident(f'face:{axis}:'+','.join(map(str, fi)))
                if fid not in faces:
                    area = h*h
                    normal = ((area, -shear*area, Q(0)), (Q(0), area, Q(0)), (Q(0), Q(0), area))[axis]
                    centre = point(tuple((i if j == axis else i+Q(1, 2))*h for j, i in enumerate(fi)))
                    faces[fid] = dict(face_id=fid, centroid_m=list(map(MH._enc, centre)),
                                      area_vector_m2=list(map(MH._enc, normal)))
                    if indexed:
                        vertices = []
                        for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                            v = list(fi)
                            v[(axis+1) % 3] += a
                            v[(axis+2) % 3] += b
                            vertices.append(list(map(MH._enc, point([i*h for i in v]))))
                        faces[fid].update(vertices_m=vertices, owners=[])
                if indexed:
                    faces[fid]['owners'].append(cid)
                linked.append([fid, -1 if end == 0 else 1])
        centre = point(tuple((i+Q(1, 2))*h for i in index))
        cells.append(dict(cell_id=cid, volume_m3=MH._enc(h**3), centroid_m=list(map(MH._enc, centre)), faces=linked))
        if indexed:
            cells[-1].update(kind='collar', index=list(index), physical_cell_id=cid,
                             physical_support={'voxel_id': cid})
    return dict(schema='test.mimetic-metric.v1', cells=cells, faces=list(faces.values()))


def _transport_case():
    """6-cell graph triggering multi-iteration componentwise refinement and exact GCL."""
    n = 6
    start = [Q(2*PRIMES[k]+1, PRIMES[k]) for k in range(n)]
    move = [Q(1, 10**6*PRIMES[k+1]) for k in range(n-1)]
    end = [start[k]+(move[k-1] if k else Q(0))-(move[k] if k < n-1 else Q(0)) for k in range(n)]
    graph = dict(
        cells=[dict(cell_id=f'c{k}', kind='exterior',
                    start_volume_m3=MH._enc(start[k]), end_volume_m3=MH._enc(end[k]))
               for k in range(n)],
        transfers=[dict(face_id=f'f{k}', donor=f'c{k}', receiver=f'c{k+1}', volume_m3=MH._enc(move[k]))
                   for k in range(n-1)],
        source='synthetic refinement chain',
        physical_measure_receipts=[{'source_sha256': 'a'*64}],
    )
    stocks = {
        'component_mass_kg:0': [Q(1000, 3)]+[Q(0)]*(n-1),
        'enthalpy_j': [Q(-100*(k+1), PRIMES[k+3]) for k in range(n)],
        'tracer:uniform': [Q(3, 7)*v for v in start],
    }
    bounds = {k: Q(1, 10**6) for k in stocks}
    return graph, stocks, bounds


def _snapshot_bundle(streamed=False):
    """Run spatial_owner.finish and joined_consumer.finish on synthetic inputs and return digest bundle."""
    names = ('component_mass_kg:0', 'enthalpy_j', 'tracer:damage')
    budget = WorkBudget(64 << 20)
    cells = [
        dict(cell_id='c0', kind='collar', index=0, source_key=['p0', 0],
             end_volume_m3=MH._enc(Q(3, 5)), geometry_volume_error_m3=[MH._enc(Q(0)), MH._enc(Q(0))]),
        dict(cell_id='c1', kind='exterior', source_key=['p0', 1],
             end_volume_m3=MH._enc(Q(7, 11)), geometry_volume_error_m3=[MH._enc(Q(1, 1000)), MH._enc(Q(1, 500))]),
        dict(cell_id='c2', kind='exterior', source_key=['p0', 1],
             end_volume_m3=MH._enc(Q(0)), geometry_volume_error_m3=[MH._enc(Q(0)), MH._enc(Q(0))]),
    ]
    graph = dict(
        cells=cells,
        end_time_s=MH._enc(Q(123, 7)),
        end_support_id='support-1',
        trajectory_id='traj-1',
        trajectory={'segments': []},
        grid_id='grid-1',
        physical_geometry_family='differential-plate-component-partition-v1',
    )
    metric = dict(cells=[dict(logical_cell_id='c0'), dict(logical_cell_id='c1')])
    old_state_record = dict(
        intervals=2,
        projection_accounts={k: MH._enc(Q(i+1, PRIMES[i])) for i, k in enumerate(names)},
    )
    transported = dict(
        result_id='tr-1',
        cell_ids=['c0', 'c1', 'c2'],
        exact_projection_accounts={k: [MH._enc(Q((-1)**r*(r+1), PRIMES[r+i])) for r in range(3)]
                                   for i, k in enumerate(names)},
        exact_stocks={
            'component_mass_kg:0': [MH._enc(Q(5, 7)), MH._enc(Q(11, 13)), MH._enc(Q(0))],
            'enthalpy_j': [MH._enc(Q(100, 3)), MH._enc(Q(200, 7)), MH._enc(Q(0))],
            'tracer:damage': [MH._enc(Q(1, 19)), MH._enc(Q(2, 23)), MH._enc(Q(0))],
        },
    )
    heat_meta = dict(exact_cell_storage_residual_j=[MH._enc(Q(1, 101)), MH._enc(Q(-2, 103))])
    heat_fields = dict(
        input_enthalpy_j=np.array([float(Q(100, 3)), float(Q(200, 7))], dtype=np.float64),
        enthalpy_j=np.array([33.5, 28.75], dtype=np.float64),
    )

    class _Heat:
        result_id = 'heat-1'
        _snapshot = SimpleNamespace(_metadata=heat_meta)

        def descriptor(self):
            return heat_meta

        def plan_descriptor(self):
            return {'schema': 'heat-plan'}

        def reference(self):
            return {'schema': 'heat-ref'}

        def array(self, name):
            return heat_fields[name]

    native_fields = {
        'component_mass_kg': np.array([[0.75]], dtype=np.float64),
        'enthalpy_j': np.array([33.5], dtype=np.float64),
        'tracer:damage': np.array([0.05], dtype=np.float64),
        SO.B_NAME: np.array([0.6], dtype=np.float64),
    }

    class _Native:
        def array(self, name):
            return native_fields[name]

    collar_advance = SimpleNamespace(state=SimpleNamespace(result_id='collar-1', fields=_Native()))
    mesh = SimpleNamespace(geometry_id='mesh-1')
    step = SimpleNamespace(
        parent=SimpleNamespace(state_id='parent-1'),
        graph=SimpleNamespace(geometry_id='graph-1'),
        result=SimpleNamespace(result_id='tr-1', _snapshot=SimpleNamespace(_metadata=transported)),
        source=SimpleNamespace(result_id='src-1', source_stage=SimpleNamespace(source_audit=SimpleNamespace(result_id='audit-1'))),
        finite_proposal=None,
        measure_audit=None,
    )
    scope = create_retained_scope(budget, process_epoch='mpq-test') if streamed else None
    try:
        owner = object.__new__(SO.PreparedSpatialOwner)
        owner.owner_id = 'owner-1'
        owner._names = names
        owner._funding = SimpleNamespace(funding_id='funding-1')
        owner._budget = budget
        owner._finite = None
        owner._measure_policy = {'schema': 'dual-v1'} if not streamed else None
        owner._heat_label = 'hybrid-mimetic'
        owner._bound = lambda _state: old_state_record
        if streamed:
            owner._record_scope = scope

        def fake_issue(record, *, _projected_fields=None):
            if streamed:
                cells_ref = record['cells']
                cells_sha = cells_ref.identity().sha256
                with cells_ref.export(max_logical_bytes=1 << 20, max_owned_bytes=1 << 20) as owned:
                    cells_out = owned.value
                rec = dict(record, cells=cells_out, cells_sha=cells_sha)
                proj = {k: v.tolist() for k, v in _projected_fields.items()}
                return SimpleNamespace(record=rec, projected=proj, state_id=hashlib.sha256(
                    json.dumps(rec, sort_keys=True, separators=(',', ':')).encode()).hexdigest())
            return SimpleNamespace(record=record, projected=None, state_id=hashlib.sha256(
                json.dumps(record, sort_keys=True, separators=(',', ':')).encode()).hexdigest())

        owner._issue = fake_issue

        with mock.patch.object(LIVE_SPATIAL, 'record_access', lambda _g, **kw: nullcontext(graph)), \
             mock.patch.object(LIVE_SPATIAL, 'transport_access', lambda r, **kw: nullcontext(transported)), \
             mock.patch.object(LIVE_SPATIAL, 'mesh_input', lambda _m: metric), \
             mock.patch.object(LIVE_SPATIAL, 'mesh_value', lambda _m, _met: {'mesh': 'm'}), \
             mock.patch.object(JC.INDEXED, 'mesh_rows', lambda _m: metric), \
             mock.patch.object(JC.INDEXED, 'stored_mesh', lambda _m: {'mesh': 'm'}), \
             mock.patch.object(LIVE_SPATIAL, 'reference', lambda _t: {'tr': 'ref'}), \
             mock.patch.object(SO._EXCHANGE_RECORD, 'finish_graph', lambda g, **kw: {'graph': len(g['cells'])}), \
             mock.patch.object(JC.EXCHANGE_RECORD, 'finish_graph', lambda g, **kw: {'graph': len(g['cells'])}), \
             mock.patch.object(SO._EXCHANGE_RECORD, 'build_advance', lambda cls, st, ex, *a, **kw: (st, ex)), \
             mock.patch.object(JC.EXCHANGE_RECORD, 'build_advance', lambda cls, st, ex, *a, **kw: (st, ex)):
            if not streamed:
                with mock.patch.object(SO._EXCHANGE_RECORD, 'required_scope', lambda _o: None):
                    so_adv = owner.finish(step, mesh, _Heat(), collar_advance)
                so_state = so_adv.state
                out = dict(so_state_id=so_state.state_id, so_accounts=so_state.record['projection_accounts'],
                           so_cells=so_state.record['cells'])
                del so_state, so_adv
            else:
                owner._heat_label = 'PRIVATE uniform-k composed physical-face heat; original transported caloric stocks'
                grouped_val = dict(account=('0x1', '0x2'), proof=dict(rule='test-rule'))
                with mock.patch.object(JC, '_grouped_account_records', lambda *a, **kw: nullcontext(SimpleNamespace(value=grouped_val))):
                    jc_state, _jc_ex = JC.finish(owner, step, mesh, _Heat(), collar_advance)
                out = dict(jc_state_id=jc_state.state_id, jc_accounts=jc_state.record['projection_accounts'],
                           jc_cells=jc_state.record['cells'], jc_proj=jc_state.projected)
                del jc_state, _jc_ex
    finally:
        if scope is not None:
            scope.close()
    assert budget.reserved_bytes == 0, budget.reserved_bytes
    return out


def _run_parity_bundle():
    """Execute all 4 Tranche 1 workloads in the current process backend and return canonical JSON dict."""
    with threadpool_limits(1):
        # 1. PreparedSpatialTransport
        graph, stocks, bounds = _transport_case()
        t_budget = WorkBudget(64 << 20)
        with ST.PreparedSpatialTransport(graph, budget=t_budget) as op:
            t_res = op.advance(stocks, state_id='s0', source_stage_id='src0',
                               max_projection_errors=bounds, nonnegative_fields=('component_mass_kg:0', 'tracer:uniform'))
            t_meta = t_res.record()
            t_id = t_res.result_id
        t_peak = t_budget.peak_reserved_bytes
        del t_res
        assert t_budget.reserved_bytes == 0

        # 2. MimeticGeometry + PreparedMimeticHeat3D
        grid = _sheared_grid(2, Q(1, 4))
        m_budget = WorkBudget(64 << 20)
        geom = MH.MimeticGeometry(grid, budget=m_budget)
        outside = [row['face_id'] for row, inc in zip(grid['faces'], geom._incidence, strict=True) if len(inc) == 1]
        boundary = {fid: ('temperature', 300.0 + i) if i % 2 == 0 else ('power', 1.25 * (i + 1))
                    for i, fid in enumerate(outside)}
        with MH.PreparedMimeticHeat3D(geom, 2.5, budget=m_budget) as heat_plan:
            nc = len(geom._cells)
            h_res = heat_plan.advance(
                [1000.0 + 10.0*i for i in range(nc)],
                [4.0 + 0.5*i for i in range(nc)],
                0.25, state_id='h0', source_w=[0.5*(i+1) for i in range(nc)], boundary=boundary)
            h_meta = h_res.descriptor()
            h_id = h_res.result_id
            h_plan_id = heat_plan.plan_id
            h_arrays = {k: h_res.array(k).tolist() for k in h_res.array_names}
        cells_enc = [[MH._enc(c[0]), [MH._enc(x) for x in c[1]], list(c[2]), list(c[3]),
                      [[MH._enc(x) for x in o] for o in c[4]],
                      [[MH._enc(x) for x in n] for n in c[5]],
                      [MH._enc(d) for d in c[6]]] for c in geom._cells]
        del h_res, heat_plan, geom
        assert m_budget.reserved_bytes == 0

        # 3. low_geometry_kernel (prepare_geometry + ledger)
        geom2 = MH.MimeticGeometry(grid, budget=m_budget)
        prep = LOW.prepare_geometry(geom2, 2.5, boundary)
        temps = [Q(300*i+1, i+2) for i in range(len(geom2._cells))]
        exact_transfers = []
        raw, faces = LOW.ledger(prep, temps, 0.25, exact=exact_transfers)
        low_bundle = dict(
            rows=[[row['face_id'], row['kind'], MH._enc(row['conductance']),
                   [[k[0], str(k[1]), MH._enc(w)] for k, w in row['weights']],
                   [MH._enc(d) for d in row['owner_normal_distances']]] for row in prep['rows']],
            raw=[[[o, s, MH._enc(a)] for o, s, a in r] for r in raw],
            faces=[[i, -1 if j is None else j, MH._enc(a)] for i, j, a in faces],
            exact=[MH._enc(v) for v in exact_transfers],
        )
        del geom2

        # 4. spatial_owner.finish (non-streamed) & joined_consumer.finish (streamed CellSink)
        so_out = _snapshot_bundle(streamed=False)
        jc_out = _snapshot_bundle(streamed=True)

    return dict(
        transport=dict(id=t_id, meta=t_meta, peak=t_peak),
        mimetic=dict(cells=cells_enc, plan_id=h_plan_id, id=h_id, meta=h_meta, arrays=h_arrays),
        low=low_bundle,
        so=so_out,
        jc=jc_out,
    )


class MpqHelperAndTrapTests(unittest.TestCase):
    @unittest.skipUnless(BACKEND == 'gmpy2', 'requires gmpy2 backend')
    def test_width_enc_and_reduced_fraction_no_mpz_leak(self):
        mpq = selected.library().mpq
        samples = [Q(0), Q(1), Q(-7, 13), Q((1 << 256)+5, (1 << 255)+9), Q(-(1 << 1900)+3, (1 << 1901)-1)]
        for q in samples:
            m = mpq(q.numerator, q.denominator)
            self.assertEqual(RI._width(m), RI._width(q))
            self.assertEqual(ST._exact_bits(m), ST._exact_bits(q))
            self.assertEqual(MH._enc(m), MH._enc(q))
            self.assertEqual(MH._q(MH._enc(m), exact=mpq), m)
            f = reduced_fraction(m)
            self.assertIs(type(f), Q)
            self.assertIs(type(f.numerator), int)
            self.assertIs(type(f.denominator), int)
            self.assertEqual(f, q)
            # TRAP 2 guard: Decimal(f.numerator) must never encounter gmpy2.mpz.
            self.assertEqual(Decimal(f.numerator), Decimal(int(m.numerator)))
        nested = dict(a=[mpq(3, 5), (mpq(-7, 11), 'ok')], b=mpq(1 << 300, 3))
        nested_q = dict(a=[Q(3, 5), (Q(-7, 11), 'ok')], b=Q(1 << 300, 3))
        self.assertEqual(RI._width(nested), RI._width(nested_q))
        self.assertEqual(MH._enc(42), ['0x2a', '0x1'])
        self.assertEqual(MH._enc(True), ['0x1', '0x1'])
        self.assertEqual(MH._enc(0.5), ['0x1', '0x2'])
        pair = _ExactRationalPair(int(mpq(-9, 14).numerator), int(mpq(-9, 14).denominator))
        self.assertIs(type(pair.numerator), int)
        self.assertIs(type(pair.denominator), int)

    def test_mimetic_geometry_cells_hold_pure_python_ints_and_validate_errors(self):
        grid = _sheared_grid(2, Q(1, 4))
        budget = WorkBudget(16 << 20)
        geom = MH.MimeticGeometry(grid, budget=budget)
        for vol, centre, _, _, offsets, vectors, distances in geom._cells:
            for item in (vol, *centre, *(x for o in offsets for x in o), *(x for v in vectors for x in v), *distances):
                self.assertIs(type(item), Q)
                self.assertIs(type(item.numerator), int)
                self.assertIs(type(item.denominator), int)
        # Negative controls: bad hex metric, unclosed face vectors, moment identity failure.
        with self.assertRaisesRegex(TectonicsError, 'invalid exact thermal metric'):
            MH._q(['0x1', '0x0'], exact=Q if selected.library() is None else selected.library().mpq)
        bad_closure = _sheared_grid(1, Q(0))
        bad_closure['faces'][0]['area_vector_m2'] = MH._enc(Q(2)), MH._enc(Q(0)), MH._enc(Q(0))
        with self.assertRaisesRegex(TectonicsError, 'do not close'):
            MH.MimeticGeometry(bad_closure, budget=budget)
        bad_moment = _sheared_grid(1, Q(0))
        bad_moment['cells'][0]['volume_m3'] = MH._enc(Q(2))
        with self.assertRaisesRegex(TectonicsError, 'divergence identity'):
            MH.MimeticGeometry(bad_moment, budget=budget)

    def test_mimetic_geometry_from_compact_matches_json_and_holds_pure_ints(self):
        grid = _sheared_grid(2, Q(1, 4))
        budget = WorkBudget(16 << 20)
        json_geom = MH.MimeticGeometry(grid, budget=budget)
        face_index = {row['face_id']: i for i, row in enumerate(grid['faces'])}
        q_vec = lambda vec: tuple(MH._q(p) for p in vec)
        face_rows = [
            dict(face_id=row['face_id'], centre=q_vec(row['centroid_m']), normal=q_vec(row['area_vector_m2']))
            for row in grid['faces']
        ]
        cell_rows = [
            dict(cell_id=row['cell_id'], volume=MH._q(row['volume_m3']), centre=q_vec(row['centroid_m']),
                 face_indices=tuple(face_index[fid] for fid, _ in row['faces']),
                 signs=tuple(sign for _, sign in row['faces']))
            for row in grid['cells']
        ]
        class _View:
            scope = None
            geometry_id = json_geom.geometry_id
            face_count = len(face_rows)
            cell_count = len(cell_rows)
            _arrays = {'id.bytes': None}
            def _admitted_metric_rationals(self, *_):
                raise AssertionError('unused')
            def _face_metrics(self, idx, *_):
                return SimpleNamespace(value=face_rows[idx])
            def _cell_metrics(self, idx, *_):
                return SimpleNamespace(value=cell_rows[idx])
            def _face_metric_profiles(self):
                for row in face_rows:
                    yield None, 64, tuple((1, 1) for _ in row['centre']), tuple((1, 1) for _ in row['normal']), 0
            def cell_metric_profile(self, idx):
                row = cell_rows[idx]
                return (1, 1), tuple((1, 1) for _ in row['centre']), len(row['face_indices']), ()
        compact_geom = MH.MimeticGeometry.from_compact(_View(), budget=budget)
        self.assertEqual(compact_geom._cells, json_geom._cells)
        self.assertEqual(compact_geom._incidence, json_geom._incidence)
        for vol, centre, _, _, offsets, vectors, distances in compact_geom._cells:
            for item in (vol, *centre, *(x for o in offsets for x in o), *(x for v in vectors for x in v), *distances):
                self.assertIs(type(item), Q)
                self.assertIs(type(item.numerator), int)
                self.assertIs(type(item.denominator), int)
        del json_geom, compact_geom
        self.assertEqual(budget.reserved_bytes, 0)

    def test_spatial_transport_hooks_and_negative_controls(self):
        graph, stocks, bounds = _transport_case()
        budget = WorkBudget(64 << 20)
        inside = []
        def shadow(count, item, zero, check=None):
            inside.append(1)
            return tree_sum(count, item, zero, check)
        with threadpool_limits(1), ST.PreparedSpatialTransport(graph, budget=budget) as op:
            with mock.patch.object(ST, 'tree_sum', shadow):
                res = op.advance(stocks, state_id='s0', source_stage_id='src0',
                                 max_projection_errors=bounds, nonnegative_fields=('component_mass_kg:0',))
            self.assertGreater(len(inside), 0)
            self.assertGreater(res.record()['field_errors']['component_mass_kg:0']['componentwise_refinements'], 0)
            del res
            with self.assertRaisesRegex(TectonicsError, 'finite exact spatial stocks'):
                op.advance(dict(stocks, enthalpy_j=[float('nan')]*6), state_id='s0', source_stage_id='src0',
                           max_projection_errors=bounds, nonnegative_fields=())
            with self.assertRaisesRegex(TectonicsError, 'negative implicit concentration'):
                op.advance(stocks, state_id='s0', source_stage_id='src0',
                           max_projection_errors=bounds, nonnegative_fields=('enthalpy_j',))
        self.assertEqual(budget.reserved_bytes, 0)

    def test_low_prepare_geometry_when_library_is_none(self):
        grid = _sheared_grid(2, Q(1, 4))
        geom = MH.MimeticGeometry(grid, budget=WorkBudget(16 << 20))
        with mock.patch('atlas_tectonics._exact_runtime.selected.library', return_value=None):
            prep = LOW.prepare_geometry(geom, 2.5, {})
            raw, faces = LOW.ledger(prep, [Q(300)]*len(geom._cells), 0.25)
        self.assertEqual(len(prep['rows']), len(geom._face_ids))
        self.assertEqual(len(raw), len(faces))

    @unittest.skipUnless(BACKEND == 'gmpy2', 'cross-backend comparison drives python subprocess from gmpy2')
    def test_bit_for_bit_parity_between_gmpy2_and_python(self):
        gmpy2_bundle = _run_parity_bundle()
        root = Path(__file__).resolve().parents[3]
        env = dict(os.environ, ATLAS_EXACT_ARITHMETIC='python', PYTHONHASHSEED='0',
                   OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1',
                   PYTHONPATH=os.pathsep.join(str(p) for p in (root / 'tectonics', root, root / 'shared/src', root / 'tectonics/src')))
        proc = subprocess.run(
            [sys.executable, '-B', '-c',
             'import json; from tests.integration.test_mpq_hot_paths import _run_parity_bundle; '
             'print(json.dumps(_run_parity_bundle(), sort_keys=True))'],
            cwd=root, env=env, capture_output=True, text=True, check=True, timeout=20,
        )
        python_bundle = json.loads(proc.stdout)
        self.assertEqual(gmpy2_bundle, python_bundle)


if __name__ == '__main__':
    unittest.main()
