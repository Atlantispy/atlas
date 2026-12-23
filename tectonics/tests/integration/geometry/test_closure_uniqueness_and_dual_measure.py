"""Ordered minimum-rebase sensitivity and the separate material quadrature gate."""
from fractions import Fraction as Q
import unittest
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_tectonics._private.integration.heat.heat_interval_spec import POLICY
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.coupling import spatial_ale as A
from atlas_tectonics.integration.coupling.spatial_transport import PreparedSpatialTransport
from atlas_tectonics.integration.geometry import dual_geometry as D, dual_measures as M
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q


_START = {'a': 2, 'b': 1, 'c': 1}
_POLICY = M.policy_record(POLICY)


def _fork(budget, order='abc', reverse=False):
    cells = [dict(cell_id=k, kind='collar', index=order.index(k),
                  start_volume_bounds_m3=[_enc(v)]*2,
                  end_volume_bounds_m3=[_enc(1), _enc(1 if k == 'a' else 2)])
             for k, v in _START.items()]
    faces = [dict(face_id='a'+k, donor='a', receiver=k, volume_bounds_m3=[_enc(0), _enc(1)])
             for k in 'bc']
    if reverse:
        cells.reverse()
        faces.reverse()
    return D.select_geometry(dict(cells=cells, face_intervals=faces), budget=budget,
                             preferred_starts=_START)


class Closure(unittest.TestCase):
    def setUp(self):
        self.budget = WorkBudget(32 << 20)

    def test_ordered_optima(self):
        # Both recipients can take the whole unit; symmetric minimax splits 1/2 each regardless of order.
        with threadpool_limits(1):
            for order in ('abc', 'acb'):
                graph = _fork(self.budget, order)
                for g in (graph, _fork(self.budget, order, reverse=True)):
                    self.assertEqual(_q(g['geometric_rebase_minimum']['objective_m3']), 0)
                    self.assertEqual({f['receiver']: _q(f['volume_m3'])
                                      for f in g['selected_face_representatives']}, {'b': Q(1, 2), 'c': Q(1, 2)})
                self._measure(graph)

    def test_require_unique_on_same_expanded_problem(self):
        solve = D._minimum_cost

        def unique(nodes, edges, arena, *, require_unique, return_potentials=False):
            self.assertFalse(require_unique)
            return solve(nodes, edges, arena, require_unique=True, return_potentials=return_potentials)

        with patch.object(D, '_minimum_cost', unique), self.assertRaises(A.NonUniqueFallbackCirculation):
            _fork(self.budget)

    def _measure(self, graph):
        # A separate synthetic prior tests the allowed rebase on the selected graph.
        prior = dict(a=Q(2001, 1000), b=Q(1999, 2000), c=Q(1999, 2000))
        high, low = Q(100999, 100000), Q(99002, 100000)
        keys = [r['cell_id'] for r in graph['cells']]
        stocks = {M.B_NAME: [2*high if k == 'a' else low for k in keys],
                  'mass_kg': [Q(2 if k == 'a' else 0) for k in keys]}
        with PreparedSpatialTransport(graph, budget=self.budget) as operator:
            result = operator.advance(stocks, state_id='fork', source_stage_id='flow',
                                      max_projection_errors={k: sum(v)/10**10 for k, v in stocks.items()},
                                      nonnegative_fields=tuple(stocks)).record()
        audit = M.transport_audit(graph, result, prior, _POLICY, budget=self.budget)
        self.assertEqual(_q(audit['rebase_l1_m3']), Q(1, 500))
        self.assertLess(_q(audit['end_l1_m3']), _q(audit['input_l1_m3']))
        end = {r['cell_id']: _q(r['end_volume_m3']) for r in graph['cells']}
        material, mass = (dict(zip(result['cell_ids'], map(_q, result['exact_stocks'][k]), strict=True))
                          for k in (M.B_NAME, 'mass_kg'))
        for k, b, q, vol in (('a', high, Q(1), Q(1)),
                             ('b', low + high/2, Q(1, 2), Q(3, 2)),
                             ('c', low + high/2, Q(1, 2), Q(3, 2))):
            self.assertAlmostEqual(material[k], b, delta=1e-12)
            self.assertAlmostEqual(mass[k], q, delta=1e-12)
            self.assertAlmostEqual(mass[k]/end[k], q/vol, delta=1e-12)
            self.assertAlmostEqual(mass[k]/material[k], q/b, delta=1e-12)

    def test_constructed_breaches(self):
        # Old B/G passes at the boundary. Moving G within its allowance breaks input B/G.
        g = _enc(Q(1000, 1001))
        graph = dict(cells=[dict(cell_id='a', start_volume_m3=g, end_volume_m3=g)])
        field = {M.B_NAME: [_enc(Q(101, 100))]}
        data = dict(exact_input_stocks=field, exact_stocks=field,
                    exact_projection_accounts={M.B_NAME: [_enc(0)]})
        with self.assertRaisesRegex(TectonicsError, 'input B minus G exceeds local allowance'):
            M.transport_audit(graph, data, {'a': Q(1)}, _POLICY, budget=self.budget)
        with self.assertRaisesRegex(TectonicsError, 'zero volume exceeds local allowance'):
            M.check_discrepancies({'a': Q(1)}, {'a': Q(0)}, label='zero volume',
                                  relative=POLICY['max_relative_material_error'],
                                  absolute=POLICY['max_l1_material_error_m3'])


def _coupled_island_record():
    cells = [
        dict(cell_id='s', kind='collar', index=0,
             start_volume_bounds_m3=[_enc(4)] * 2, end_volume_bounds_m3=[_enc(1), _enc(3)]),
        dict(cell_id='c', kind='collar', index=1,
             start_volume_bounds_m3=[_enc(0)] * 2, end_volume_bounds_m3=[_enc(2)] * 2),
        dict(cell_id='k', kind='collar', index=2,
             start_volume_bounds_m3=[_enc(1)] * 2, end_volume_bounds_m3=[_enc(1), _enc(4)]),
    ]
    faces = [
        dict(face_id='sc1', donor='s', receiver='c', volume_bounds_m3=[_enc(0), _enc(1)]),
        dict(face_id='sc2', donor='s', receiver='c', volume_bounds_m3=[_enc(0), _enc(1)]),
        dict(face_id='sc3', donor='s', receiver='c', volume_bounds_m3=[_enc(0), _enc(1)]),
        dict(face_id='sk1', donor='s', receiver='k', volume_bounds_m3=[_enc(0), _enc(1)]),
        dict(face_id='sk2', donor='s', receiver='k', volume_bounds_m3=[_enc(0), _enc(1)]),
    ]
    surfaces = {f['face_id']: (i,) for i, f in enumerate(faces)}
    return dict(cells=cells, face_intervals=faces), surfaces, {'s': 4, 'c': 0, 'k': 1}


class TieResolution(unittest.TestCase):
    def setUp(self):
        self.budget = WorkBudget(32 << 20)

    def test_coupled_island_forward_and_shuffled(self):
        record, surfaces, preferred = _coupled_island_record()
        expected = dict(sc1=Q(2, 3), sc2=Q(2, 3), sc3=Q(2, 3), sk1=Q(1, 2), sk2=Q(1, 2))
        real_circ = A._circulation
        infeasible = 0

        def spy_circ(nodes, edges, arena, *, require_unique=False):
            nonlocal infeasible
            try:
                return real_circ(nodes, edges, arena, require_unique=require_unique)
            except A.GCLInfeasible:
                infeasible += 1
                raise

        with patch.object(A, '_circulation', spy_circ):
            forward = D.select_geometry(record, budget=self.budget, preferred_starts=preferred,
                                        physical_surfaces=surfaces)
        self.assertGreaterEqual(infeasible, 1)
        self.assertEqual(
            {f['face_id']: _q(f['volume_m3']) for f in forward['selected_face_representatives']},
            expected,
        )
        shuffled = dict(
            cells=[record['cells'][2], record['cells'][0], record['cells'][1]],
            face_intervals=[record['face_intervals'][i] for i in (4, 1, 3, 0, 2)],
        )
        reordered = D.select_geometry(shuffled, budget=self.budget, preferred_starts=preferred,
                                      physical_surfaces=surfaces)
        self.assertEqual(
            {f['face_id']: _q(f['volume_m3']) for f in reordered['selected_face_representatives']},
            expected,
        )

    def test_undecided_end_stays_zero(self):
        tiny = Q(1, 10**6)
        record = dict(
            cells=[
                dict(cell_id='a', kind='collar', index=0,
                     start_volume_bounds_m3=[_enc(1)] * 2, end_volume_bounds_m3=[_enc(1 - tiny), _enc(1)]),
                dict(cell_id='u', kind='collar', index=1,
                     start_volume_bounds_m3=[_enc(0)] * 2, end_volume_bounds_m3=[_enc(0), _enc(tiny)]),
            ],
            face_intervals=[
                dict(face_id='au', donor='a', receiver='u', volume_bounds_m3=[_enc(0), _enc(tiny)]),
            ],
        )
        surfaces = {'au': (0,)}
        for mode in ('direct', 'feasible', 'minimum'):
            with self.subTest(mode=mode):
                if mode == 'direct':
                    graph = A._close_record(record, {'a': 1, 'u': 0}, self.budget, physical_surfaces=surfaces)
                else:
                    graph = D.select_geometry(
                        record, budget=self.budget,
                        preferred_starts={'a': 1, 'u': 0} if mode == 'minimum' else None,
                        physical_surfaces=surfaces,
                    )
                ends = {r['cell_id']: _q(r['end_volume_m3'])
                        for r in graph['cells'] + graph['inactive_zero_measure_cells']}
                self.assertEqual(ends['u'], 0)
                if mode == 'minimum':
                    self.assertEqual(graph['geometric_rebase_minimum']['tie_resolution']['uncertain_end_count'], 1)

    def test_mixed_transport_tie_renumbered(self):
        def make_graph(order, swap_charts):
            c_hi, c_lo = (1, 0) if swap_charts else (0, 1)
            base_cells = [
                dict(cell_id='col_a', kind='collar', index=5, start_volume_m3=_enc(4), end_volume_m3=_enc(1)),
                dict(cell_id='sis_1', kind='exterior', source_key=['src', 0], voxel_index=[0, 0, 0],
                     radial_band=0, chart=c_hi, shape_key='same_sk',
                     start_volume_m3=_enc(1), end_volume_m3=_enc(2)),
                dict(cell_id='sis_2', kind='exterior', source_key=['src', 0], voxel_index=[0, 0, 0],
                     radial_band=0, chart=c_lo, shape_key='same_sk',
                     start_volume_m3=_enc(1), end_volume_m3=_enc(3)),
                dict(cell_id='col_b', kind='collar', index=1, start_volume_m3=_enc(2), end_volume_m3=_enc(2)),
            ]
            return dict(
                schema='atlas.source-bound-spatial-ale-graph.v1',
                physical_geometry_family='differential-plate-component-partition-v1',
                cells=[base_cells[i] for i in order],
                transfers=[
                    dict(face_id='f1', donor='col_a', receiver='sis_1', volume_m3=_enc(1)),
                    dict(face_id='f2', donor='col_a', receiver='sis_2', volume_m3=_enc(2)),
                ],
                inactive_zero_measure_cells=[],
            )

        stock_by_id = dict(col_a=Q(8), sis_1=Q(3), sis_2=Q(5), col_b=Q(2))
        results = []
        for order, swap in (((0, 1, 2, 3), False), ((3, 2, 0, 1), True)):
            graph = make_graph(order, swap)
            with PreparedSpatialTransport(graph, budget=self.budget) as op:
                self.assertFalse(op._equivariant)
                stocks = {'m': [stock_by_id[r['cell_id']] for r in graph['cells']]}
                rec = op.advance(stocks, state_id='mix', source_stage_id='t1',
                                 max_projection_errors={'m': Q(1, 10**12)},
                                 nonnegative_fields=('m',)).record()
                results.append({k: _q(v) for k, v in zip(rec['cell_ids'], rec['exact_stocks']['m'], strict=True)})
        self.assertEqual(results[0], results[1])

    def test_stage2_accounting_and_budget_refusal(self):
        record, surfaces, preferred = _coupled_island_record()
        budget = WorkBudget(32 << 20)
        D.select_geometry(record, budget=budget, preferred_starts=preferred, physical_surfaces=surfaces)
        self.assertEqual(budget.reserved_bytes, 0)
        peak = budget.peak_reserved_bytes
        self.assertGreater(peak, 0)
        tight = WorkBudget(peak - 1)
        with self.assertRaises(MemoryLimitError):
            D.select_geometry(record, budget=tight, preferred_starts=preferred, physical_surfaces=surfaces)
        self.assertEqual(tight.reserved_bytes, 0)
        # Coupled streams with free start and matching end slack: alpha==0 freezes streams
        # at 1/2, invalidating the Stage-1 witness (start_a=0) before Tier 2 implied bounds.
        from atlas_tectonics.integration.geometry import volume_bounds as B
        free_edges = [
            ('R', 'a', Q(0), Q(2)),
            ('a', 'R', Q(0), Q(2)),
            ('R', 'b', Q(0), Q(0)),
            ('b', 'R', Q(0), Q(2)),
            ('a', 'b', Q(0), Q(1)),
            ('a', 'b', Q(0), Q(1)),
        ]
        with B._Arena(budget) as arena:
            vals, meta = A._resolve_tied_circulation(
                ('R', 'a', 'b'), free_edges, (Q(0),) * 6,
                start_edges=(0, 2), arena=arena,
            )
        self.assertEqual(vals, (Q(3, 2), Q(1, 2), Q(0), Q(1), Q(1, 2), Q(1, 2)))
        self.assertEqual(meta['tied_start_count'], 1)
        self.assertEqual(budget.reserved_bytes, 0)
