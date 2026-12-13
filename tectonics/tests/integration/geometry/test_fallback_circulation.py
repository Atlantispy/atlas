"""A-47. No arbitrary free choice when physical ordering is incomplete."""
from fractions import Fraction as Q
import unittest

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.coupling import spatial_ale as A
from atlas_tectonics.integration.geometry import dual_geometry as D, volume_bounds as B


class FallbackCirculation(unittest.TestCase):
    def setUp(self):
        self.budget = WorkBudget(16 * 1024 * 1024)

    def test_parallel_interior_edges(self):
        labels = {'a': 0, 'b': 1}
        edge = ('a', 'b', Q(0), Q(2))
        with B._Arena(self.budget) as arena:
            A._require_unique_circulation(labels, [edge, ('b', 'a', Q(1), Q(1))], (Q(1), Q(1)), arena)
            with self.assertRaises(A.NonUniqueFallbackCirculation):
                A._require_unique_circulation(labels, [edge, edge, ('b', 'a', Q(2), Q(2))], (Q(1), Q(1), Q(2)), arena)

    def test_residual_cycles(self):
        # One unit must get from a to b. The direct edge alone is
        # interior but unique. Either alternative creates a real cycle.
        base = [('b', 'a', Q(1), Q(1)), ('a', 'b', Q(0), Q(2))]
        for extra in ([], [('a', 'b', Q(0), Q(2))],
                      [('a', 'c', Q(0), Q(1)), ('c', 'b', Q(0), Q(1))]):
            for reverse in (False, True):
                nodes, edges = list('abc'), base + extra
                if reverse:
                    nodes.reverse()
                    edges.reverse()
                for solve in (A._circulation, D._minimum_cost):
                    # Both routes cost 1, so the tight arcs need not cost zero.
                    arcs = (edges if solve is A._circulation else
                            [(*edge, int(edge[0] == 'a')) for edge in edges])
                    with self.subTest(extra=extra, reverse=reverse, solver=solve.__name__), B._Arena(self.budget) as arena:
                        if extra:
                            with self.assertRaises(A.NonUniqueFallbackCirculation):
                                solve(nodes, arcs, arena, require_unique=True)
                        else:
                            result = solve(nodes, arcs, arena, require_unique=True)
                            self.assertEqual(result if solve is A._circulation else result[0], (1, 1))

    def test_parallel_faces(self):
        # Two free faces without surface keys naturally reach both fallbacks.
        # At total 2 both must saturate. At total 1 either face could carry it.
        zero, one, two = map(D._enc, (0, 1, 2))
        for reverse in (False, True):
            for total in (1, 2):
                fixed = [D._enc(total)] * 2
                cells = [dict(cell_id='a', kind='collar', index=0, start_volume_bounds_m3=fixed,
                              end_volume_bounds_m3=[zero]*2),
                         dict(cell_id='b', kind='collar', index=1, start_volume_bounds_m3=[zero]*2,
                              end_volume_bounds_m3=fixed)]
                faces = [dict(face_id=k, donor='a', receiver='b', volume_bounds_m3=[zero, one]) for k in 'xy']
                if reverse:
                    cells.reverse()
                    faces.reverse()
                record = dict(cells=cells, face_intervals=faces)
                for mode in ('direct', 'feasible', 'minimum'):
                    def select():
                        if mode == 'direct':
                            return A._close_record(record, {'a': total, 'b': 0}, self.budget)
                        return D.select_geometry(record, budget=self.budget,
                            preferred_starts={'a': 1, 'b': 0} if mode == 'minimum' else None)

                    with self.subTest(reverse=reverse, total=total, mode=mode):
                        if total == 1:
                            with self.assertRaises(A.NonUniqueFallbackCirculation):
                                select()
                            continue
                        graph = select()
                        self.assertEqual({r['cell_id']: (r['start_volume_m3'], r['end_volume_m3'])
                                          for r in graph['cells']}, {'a': (two, zero), 'b': (zero, two)})
                        for field in ('selected_face_representatives', 'transfers'):
                            self.assertEqual({r['face_id']: r['volume_m3'] for r in graph[field]}, {'x': one, 'y': one})
                        if mode == 'minimum':
                            self.assertEqual(graph['geometric_rebase_minimum']['objective_m3'], one)
                if total == 1:
                    surfaces = {'x': (0,), 'y': (1,)}
                    graph = D.select_geometry(record, budget=self.budget, physical_surfaces=surfaces)
                    self.assertEqual([(r['face_id'], r['volume_m3']) for r in graph['transfers']], [('x', one)])

    def test_only_optimal_cycles_count(self):
        edges = [('b', 'a', Q(1), Q(1), 0), ('a', 'b', Q(0), Q(2), -1), ('a', 'b', Q(0), Q(2), 1)]
        with B._Arena(self.budget) as arena:
            values, _ = D._minimum_cost('ab', edges, arena, require_unique=True)
        self.assertEqual(values, (1, 1, 0))
