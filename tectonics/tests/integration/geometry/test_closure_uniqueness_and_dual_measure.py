"""Ordered minimum-rebase sensitivity and the separate material quadrature gate."""
from fractions import Fraction as Q
import unittest
from unittest.mock import patch

from threadpoolctl import threadpool_limits

from atlas_shared.execution.budgets import WorkBudget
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
        # Both recipients can take the whole unit. Every split has zero start cost.
        with threadpool_limits(1):
            for order in ('abc', 'acb'):
                graph = _fork(self.budget, order)
                winner, other = order[1:]
                for g in (graph, _fork(self.budget, order, reverse=True)):
                    self.assertEqual(_q(g['geometric_rebase_minimum']['objective_m3']), 0)
                    self.assertEqual({f['receiver']: _q(f['volume_m3'])
                                      for f in g['selected_face_representatives']}, {winner: 1, other: 0})
                self._measure(graph, winner, other)

    def test_require_unique_on_same_expanded_problem(self):
        solve = D._minimum_cost

        def unique(nodes, edges, arena, *, require_unique):
            self.assertFalse(require_unique)
            return solve(nodes, edges, arena, require_unique=True)

        with patch.object(D, '_minimum_cost', unique), self.assertRaises(A.NonUniqueFallbackCirculation):
            _fork(self.budget)

    def _measure(self, graph, winner, other):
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
        for k, b, q in (('a', high, 1), (winner, high+low, 1), (other, low, 0)):
            self.assertAlmostEqual(material[k], b, delta=1e-12)
            self.assertAlmostEqual(mass[k], q, delta=1e-12)
            self.assertAlmostEqual(mass[k]/end[k], Q(q, 2 if k == winner else 1), delta=1e-12)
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
