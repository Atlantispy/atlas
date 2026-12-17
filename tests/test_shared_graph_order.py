"""Weighted dissection edge coverage, ordering and interruption."""
from concurrent.futures import CancelledError
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/src"))
from atlas_shared.formulas import graph_order as graph


class GraphOrder(unittest.TestCase):
    def test_order(self):
        order = graph.dissect_edge_order
        for weights in ([], [0], [1], [1,1]):
            self.assertEqual(order(weights, {}), [])
        self.assertEqual(order([1,1], {(0,1):3}), [(0,1)])
        edges = {(0,1):2,(0,2):1,(0,3):1,(4,5):9}
        for weights in ([4,2,1,1,9,9,0], [100,1,1,1,1,1,0]):
            actual = order(weights, edges)
            self.assertCountEqual(actual,edges.keys())
            self.assertEqual(actual[-1], (4,5))
            self.assertEqual(order(weights,dict(reversed(list(edges.items())))),actual)

    def test_invalid(self):
        for weights in ([True], [-1], [1.5]):
            with self.assertRaises((ValueError,TypeError)):
                graph.dissect_edge_order(weights,{})
        for pair, size in [((0,0),1), ((1,0),1), ((0,3),1), ((-1,1),1), ((0,2),1),
                           ((False,1),1), ((0,1),True), ((0,1),0), ((0,1),1.5)]:
            with self.assertRaises((ValueError,TypeError)):
                graph.dissect_edge_order([1,1,0],{pair:size})

    def test_interrupt_traversal_and_refinement(self):
        edges = {(i,i+1):1 for i in range(1099)}
        for name in ('deque','heappop'):
            with patch.object(graph,name,wraps=getattr(graph,name)) as entered:
                def check():
                    if entered.called:
                        raise CancelledError()
                with self.assertRaises(CancelledError):
                    graph.dissect_edge_order([1]*1100,edges,check=check)
