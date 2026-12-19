"""Analytic spherical controls; native compact fixtures, no physical evolution."""
from dataclasses import FrozenInstanceError, replace
import math
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch
from concurrent.futures import CancelledError

import numpy as np

TECTONICS = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(TECTONICS/'src'), str(TECTONICS/'tools')]
import tectonics.tools.run.new_world_arcs as arcs
from tectonics.tools.run.new_world_contract import ContractError
from atlas_tectonics import SphericalFrame
from atlas_shared.execution.budgets import WorkBudget, MemoryLimitError
from tests.fixtures.new_world_fixtures import SPHERE, point, world

def edge_rows(atlas, rows, pair=('px', 'py')):
    ident = next(i for i, (a, b) in enumerate(atlas.edge_vertices)
                 if {atlas.vertex_ids[a], atlas.vertex_ids[b]} == set(pair))
    selected = [row for row in rows if row.edge_index == ident]
    a = atlas.vertex_ids[atlas.edge_vertices[ident, 0]]
    if a != pair[0]:
        selected = [replace(row, start_fraction=1-row.end_fraction,
                            end_fraction=1-row.start_fraction) for row in selected[::-1]]
    return selected


RECTANGLE = ((30., -10.), (60., -10.), (60., 10.), (30., 10.))


class ArcCrustTests(unittest.TestCase):
    def test_crossings_complete_partition_and_precedence(self):
        atlas, structure = world(RECTANGLE)
        rows = arcs.crust_intervals(atlas, structure)
        selected = edge_rows(atlas, rows)
        spans = [r for r in selected if r.start_fraction < r.end_fraction]
        self.assertEqual([r.column_ids for r in spans], [('continent',), ('ocean',), ('continent',)])
        np.testing.assert_allclose([(r.start_fraction, r.end_fraction) for r in spans],
                                    [(0, 1/3), (1/3, 2/3), (2/3, 1)], atol=2e-14, rtol=0)
        self.assertEqual([r.column_ids for r in selected if r.start_fraction == r.end_fraction],
                         [('ocean', 'continent')]*2)
        for index in atlas.interplate_edges:
            parts = [r for r in rows if r.edge_index == index and r.start_fraction < r.end_fraction]
            self.assertEqual(parts[0].start_fraction, 0.)
            self.assertEqual(parts[-1].end_fraction, 1.)
            self.assertEqual([r.end_fraction for r in parts[:-1]], [r.start_fraction for r in parts[1:]])
        atlas, structure = world(((20.,-10.),(70.,-10.),(70.,10.),(20.,10.)), second=RECTANGLE)
        contacts = [r for r in edge_rows(atlas, arcs.crust_intervals(atlas, structure))
                    if r.start_fraction == r.end_fraction and abs(r.start_fraction-1/3)<1e-13]
        self.assertEqual(contacts[0].column_ids, ('priority', 'ocean'))

    def test_pole_and_antimeridian_are_rotation_invariant(self):
        q = math.sqrt(.5)
        polar = np.array([[q,-q,0.],[0.,0.,-1.],[q,q,0.]])
        angle = math.radians(135.)
        seam = np.array([[math.cos(angle),-math.sin(angle),0.],
                         [math.sin(angle),math.cos(angle),0.],[0.,0.,1.]])
        for rotation in (polar, seam):
            with self.subTest(rotation=rotation.tolist()):
                atlas, structure = world(RECTANGLE, rotation=rotation)
                spans = [r for r in edge_rows(atlas, arcs.crust_intervals(atlas, structure))
                         if r.start_fraction < r.end_fraction]
                self.assertEqual([r.column_ids for r in spans], [('continent',), ('ocean',), ('continent',)])
                np.testing.assert_allclose([r.end_fraction for r in spans], [1/3,2/3,1], atol=2e-14, rtol=0)

    def test_tangent_vertex_and_endpoint_remain_ambiguous_contacts(self):
        for ring, position in ((((30.,20.),(45.,0.),(60.,20.)), .5),
                               (((-15.,20.),(0.,0.),(15.,20.)), 0.)):
            atlas, structure = world(ring)
            rows = edge_rows(atlas, arcs.crust_intervals(atlas, structure))
            self.assertTrue(all(r.column_ids == ('continent',) for r in rows if r.start_fraction < r.end_fraction))
            contacts = [r for r in rows if r.start_fraction == r.end_fraction]
            self.assertEqual(len(contacts), 1)
            self.assertAlmostEqual(contacts[0].start_fraction, position, places=13)
            self.assertEqual(contacts[0].column_ids, ('ocean', 'continent'))

    def test_coincident_boundary_has_positive_length_ambiguity(self):
        atlas, structure = world(((30.,0.),(60.,0.),(45.,20.)))
        spans = [r for r in edge_rows(atlas, arcs.crust_intervals(atlas, structure))
                 if r.start_fraction < r.end_fraction]
        self.assertEqual([r.column_ids for r in spans], [('continent',), ('ocean','continent'), ('continent',)])
        np.testing.assert_allclose([(r.start_fraction,r.end_fraction) for r in spans],
                                    [(0,1/3),(1/3,2/3),(2/3,1)], atol=2e-14, rtol=0)

    def test_rotated_tilted_and_branch_cut_coincident_arcs(self):
        q = math.sqrt(.5)
        polar = np.array([[q, -q, 0.], [0., 0., -1.], [q, q, 0.]])
        angle = math.radians(135.)
        seam = np.array([[math.cos(angle), -math.sin(angle), 0.],
                         [math.sin(angle), math.cos(angle), 0.], [0., 0., 1.]])
        for name, rotation in (('polar', polar), ('seam', seam)):
            with self.subTest(rotation=name):
                atlas, structure = world(((30., 0.), (60., 0.), (45., 20.)), rotation=rotation)
                spans = [r for r in edge_rows(atlas, arcs.crust_intervals(atlas, structure))
                         if r.start_fraction < r.end_fraction]
                self.assertEqual([r.column_ids for r in spans], [('continent',), ('ocean', 'continent'), ('continent',)])
                np.testing.assert_allclose([(r.start_fraction, r.end_fraction) for r in spans],
                                            [(0, 1/3), (1/3, 2/3), (2/3, 1)], atol=2e-14, rtol=0)
        # Exact 45-degree tilted plane y == z (non-equatorial, exact rational coplanarity).
        ta, tb = np.array([1., 0., 0.]), np.array([0., q, q])
        tc = np.array([.5, math.sqrt(.375), math.sqrt(.375)])
        td = np.array([-.5, math.sqrt(.375), math.sqrt(.375)])
        tlen, tnorm, ttang = arcs._arc_frame(tc, td)
        tang, tintervals, _ = arcs._edge_partition(
            ta, tb, np.asarray([tc]), np.asarray([td]),
            np.asarray([tnorm]), np.asarray([ttang]), np.asarray([tlen]), ['tilted'])
        tspans = [(lo/tang, hi/tang, keys) for lo, hi, keys in tintervals if lo < hi]
        self.assertEqual([keys for _, _, keys in tspans], [set(), {'tilted'}])
        np.testing.assert_allclose([(lo, hi) for lo, hi, _ in tspans], [(0., 2/3), (2/3, 1.)], atol=2e-14, rtol=0)
        # Branch-cut coincident arcs across -a (+40 <-> -150 deg), paired with an
        # adjacent crossing edge at +40 deg, plus exact endpoints (d == a, c == b).
        a, b = point(0.), point(90.)
        adj = point(40., 20.)
        cases = (
            ('forward-branch-cut', point(40.), point(-150.), point(40.), adj, 4/9),
            ('reverse-branch-cut', point(-150.), point(40.), point(40.), adj, 4/9),
            ('endpoint-a', point(-30.), a, a, point(45., 20.), None),
            ('endpoint-b', b, point(120.), point(45., 20.), b, None),
        )
        for label, c, d, e0, e1, expected_start in cases:
            with self.subTest(case=label):
                l0, n0, t0 = arcs._arc_frame(c, d)
                l1, n1, t1 = arcs._arc_frame(e0, e1)
                ang, intervals, _ = arcs._edge_partition(
                    a, b, np.asarray([c, e0]), np.asarray([d, e1]),
                    np.asarray([n0, n1]), np.asarray([t0, t1]), np.asarray([l0, l1]), [label, label])
                spans = [(lo/ang, hi/ang, keys) for lo, hi, keys in intervals if lo < hi]
                if expected_start is not None:
                    self.assertEqual([keys for _, _, keys in spans], [set(), {label}])
                    np.testing.assert_allclose([spans[0][1], spans[1][0], spans[1][1]],
                                                [expected_start, expected_start, 1.], atol=2e-14, rtol=0)
                else:
                    self.assertEqual([keys for _, _, keys in spans], [set()])
                    contacts = [lo/ang for lo, hi, keys in intervals if lo == hi and label in keys]
                    self.assertEqual(contacts, [0.] if label == 'endpoint-a' else [1.])

    def test_native_edge_subdivision_preserves_angular_column_measure(self):
        totals = []
        for subdivide in (False, True):
            atlas, structure = world(RECTANGLE, subdivide=subdivide)
            rows = arcs.crust_intervals(atlas, structure)
            selected = edge_rows(atlas, rows) if not subdivide else (
                edge_rows(atlas, rows, ('px','middle'))+edge_rows(atlas, rows, ('middle','py')))
            scale = math.pi/4 if subdivide else math.pi/2
            totals.append({key: math.fsum((r.end_fraction-r.start_fraction)*scale
                          for r in selected if r.column_ids == (key,)) for key in ('continent','ocean')})
        for key in totals[0]:
            self.assertAlmostEqual(totals[0][key], totals[1][key], places=13)
        self.assertAlmostEqual(totals[0]['ocean'], math.pi/6, places=13)

    def test_source_frame_degeneracy_budget_cancellation_and_immutability_guards(self):
        atlas, structure = world(RECTANGLE)
        budget = WorkBudget(1 << 20)
        rows = arcs.crust_intervals(atlas, structure, budget=budget)
        self.assertEqual(budget.reserved_bytes, 0)
        self.assertGreater(budget.peak_reserved_bytes, 0)
        with self.assertRaises(FrozenInstanceError): rows[0].edge_index = 9
        with self.assertRaises(MemoryLimitError): arcs.crust_intervals(atlas, structure, budget=WorkBudget(1))
        event = threading.Event(); event.set()
        with self.assertRaises(CancelledError): arcs.crust_intervals(atlas, structure, cancel=event)
        other, _ = world(RECTANGLE, sphere=SphericalFrame(SPHERE.radius_m,'foreign'))
        with self.assertRaisesRegex(ContractError, 'frame'): arcs.crust_intervals(other, structure)
        for b in ((1.,0.,0.), (-1.,1e-15,0.), (-1.,1e-10,0.)):
            with self.assertRaisesRegex(ContractError, 'Degenerate|antipodal'): arcs._arc_frame((1.,0.,0.), b)
        # An extremely small plane angle is not a coincident arc. The adaptive
        # exact predicate still finds its isolated equatorial crossing.
        c, d = point(30.), point(60.)
        c[2], d[2] = 1e-15, -1e-15
        length, normal, tangent = arcs._arc_frame(c,d)
        angle, intervals, _ = arcs._edge_partition(point(0.),point(90.),
            np.asarray([c]),np.asarray([d]),np.asarray([normal]),np.asarray([tangent]),
            np.asarray([length]),['near-plane'])
        contacts = [lo/angle for lo,hi,_ in intervals if lo == hi]
        np.testing.assert_allclose(contacts,[.5],atol=2e-14,rtol=0)
        self.assertTrue(all(not keys for lo,hi,keys in intervals if lo < hi))
        with patch.object(arcs, '_LOADED_HASH', '0'*64):
            with self.assertRaisesRegex(ContractError, 'changed'): arcs.crust_intervals(atlas, structure)


if __name__ == '__main__': unittest.main()
