"""A-47. No arbitrary free choice when physical ordering is incomplete."""
from fractions import Fraction as Q
import unittest

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.coupling import exterior_mesh as E, spatial_ale as A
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
                            self.assertNotIn('minimax', graph['geometric_rebase_minimum']['method'])
                        if mode in ('feasible', 'minimum'):
                            self.assertNotIn('minimax', graph['selection'])
                            self.assertNotIn('undecided', graph['selection'])
                if total == 1:
                    surfaces = {'x': (0,), 'y': (1,)}
                    half = D._enc(Q(1, 2))
                    graph = D.select_geometry(record, budget=self.budget, physical_surfaces=surfaces)
                    self.assertEqual({r['face_id']: r['volume_m3'] for r in graph['transfers']},
                                     {'x': half, 'y': half})

    def test_only_optimal_cycles_count(self):
        edges = [('b', 'a', Q(1), Q(1), 0), ('a', 'b', Q(0), Q(2), -1), ('a', 'b', Q(0), Q(2), 1)]
        with B._Arena(self.budget) as arena:
            values, _ = D._minimum_cost('ab', edges, arena, require_unique=True)
        self.assertEqual(values, (1, 1, 0))

    def test_select_geometry_matches_close_record_and_copies_original_bounds(self):
        zero, one, two = map(D._enc, (0, 1, 2))
        port = E._hash(dict(collar='c0', axis=0, end=1, inward=True))
        cells = [
            dict(cell_id='c0', kind='collar', index=0,
                 start_volume_bounds_m3=[zero, zero], end_volume_bounds_m3=[one, one]),
            dict(cell_id=port, kind='algebraic-port', collar_cell_id='c0',
                 start_volume_bounds_m3=[zero, zero], end_volume_bounds_m3=[zero, zero]),
            dict(cell_id='e0', kind='exterior', source_key=['src', 0], voxel_index=[0, 0, 0],
                 radial_band=0, chart=0, start_volume_bounds_m3=[one, one], end_volume_bounds_m3=[zero, zero]),
            dict(cell_id='idle', kind='collar', index=1,
                 start_volume_bounds_m3=[zero, zero], end_volume_bounds_m3=[zero, zero]),
        ]
        faces = [
            dict(face_id='f0', donor='e0', receiver=port, volume_bounds_m3=[zero, one]),
            dict(face_id='f1', donor=port, receiver='c0', volume_bounds_m3=[one, one], partition_total=True),
        ]
        record = dict(cells=cells, face_intervals=faces)
        surfaces = {'f0': (0,), 'f1': (1,)}
        expected = A._close_record(record, {'c0': 0, 'e0': 1, 'idle': 0}, self.budget, physical_surfaces=surfaces)
        selected = D.select_geometry(record, budget=self.budget, physical_surfaces=surfaces)
        self.assertEqual(selected['schema'], 'atlas.private-geometric-only-circulation.v1')
        self.assertIs(selected['scientific_acceptance'], False)
        self.assertEqual(selected['transfers'], expected['transfers'])
        self.assertEqual(selected['cells'], expected['cells'])
        self.assertEqual(selected['inactive_zero_measure_cells'], expected['inactive_zero_measure_cells'])
        self.assertEqual(selected['selected_face_representatives'], expected['selected_face_representatives'])
        self.assertEqual(selected['original_face_intervals'], faces)
        self.assertEqual(
            [(t['face_id'], t['donor'], t['receiver'], t['volume_m3']) for t in selected['transfers']],
            [('f0', 'e0', 'c0', one)],
        )
        self.assertEqual([c['cell_id'] for c in selected['cells']], ['c0', 'e0'])
        self.assertEqual([c['cell_id'] for c in selected['inactive_zero_measure_cells']], ['idle'])
        total = selected['selected_face_representatives'][1]
        self.assertEqual(total['volume_m3'], one)
        self.assertTrue(total['partition_total'])

        rebase_cells = [
            dict(cell_id='c0', kind='collar', index=0,
                 start_volume_bounds_m3=[zero, zero], end_volume_bounds_m3=[one, one]),
            dict(cell_id=port, kind='algebraic-port', collar_cell_id='c0',
                 start_volume_bounds_m3=[zero, zero], end_volume_bounds_m3=[zero, zero]),
            dict(cell_id='e0', kind='exterior', source_key=['src', 0], voxel_index=[0, 0, 0],
                 radial_band=0, chart=0, start_volume_bounds_m3=[one, two], end_volume_bounds_m3=[zero, zero]),
        ]
        rebase_faces = [
            dict(face_id='f0', donor='e0', receiver=port, volume_bounds_m3=[zero, two]),
            dict(face_id='f1', donor=port, receiver='c0', volume_bounds_m3=[zero, one]),
        ]
        rebase_record = dict(cells=rebase_cells, face_intervals=rebase_faces)
        min_graph = D.select_geometry(rebase_record, budget=self.budget,
                                      preferred_starts={'c0': 0, 'e0': 2}, physical_surfaces=surfaces)
        self.assertEqual(min_graph['geometric_rebase_minimum']['objective_m3'], one)
        self.assertEqual(min_graph['selected_face_representatives'][0]['volume_bounds_m3'], [zero, two])
        self.assertEqual(min_graph['selected_face_representatives'][0]['max_deviation_m3'], one)
        self.assertEqual(min_graph['transfers'][0]['max_deviation_m3'], one)
        self.assertIsNot(min_graph['transfers'][0]['volume_bounds_m3'],
                         min_graph['selected_face_representatives'][0]['volume_bounds_m3'])
        self.assertIsNot(min_graph['transfers'][0]['max_deviation_m3'],
                         min_graph['selected_face_representatives'][0]['max_deviation_m3'])
        min_graph['cells'][0]['start_volume_bounds_m3'][0] = 'mutated'
        min_graph['selected_face_representatives'][0]['volume_bounds_m3'][0] = 'mutated'
        min_graph['transfers'][0]['volume_bounds_m3'][1] = 'mutated'
        min_graph['original_face_intervals'][0]['volume_bounds_m3'][0] = 'mutated'
        self.assertEqual(rebase_cells[0]['start_volume_bounds_m3'], [zero, zero])
        self.assertEqual(rebase_faces[0]['volume_bounds_m3'], [zero, two])
