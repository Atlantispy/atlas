"""#91: a differential thermal mesh is saved whole and taken by a later run of the same build."""
from fractions import Fraction as Q
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from atlas_shared.execution import budgets as R
from atlas_tectonics._private.integration.geometry import mesh_saves as MS
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics.integration.coupling import exterior_mesh as E
from atlas_tectonics.integration.geometry import differential_mesh as H
from atlas_tectonics.integration.geometry import volume as V, volume_bounds as B
from . import test_end_mesh_query_saves as END
from . import test_pose_rounding_width as POSE


def _inputs(endpoint, budget):
    return (END._end_octant(budget) if endpoint == 'end' else
            POSE.PoseRoundingWidthTests._octant(None, budget, (Q(91, 750)*Q(314159265, 100000000),
                                                               Q(91, 750)*Q(314159266, 100000000))))   # START: static


def _build(width=Q(9, 25), endpoint='end', budget=None, **options):
    budget = budget or R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
    funding, bounds, support = _inputs(endpoint, budget)
    return H.build_differential_mesh(funding, bounds, (support,), endpoint=endpoint, max_geometry_volume_error_m3=width,
                                     max_leaves=128, budget=budget, max_witness_refinements=1, **options)._json


class MeshSaves(unittest.TestCase):
    def test_a_saved_mesh_is_taken_and_another_build_is_not(self):
        from atlas_tectonics._private.integration import run_prepared_restart as RUN
        from atlas_tectonics._private.integration.geometry import endpoint_factory
        built = _build()
        cold, warm = {}, {}
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
            with RUN.mesh_save_capture(cold):
                with mock.patch.object(endpoint_factory, 'claim'), mock.patch.object(endpoint_factory, 'release'), \
                        mock.patch.object(H, '_build_differential_mesh'), mock.patch.object(MS, 'open_save') as opened:
                    _build(end_geometry_provider=object())
                    opened.assert_not_called()
                self.assertNotIn('mesh_saves', cold)
                self.assertEqual(_build(), built)
                with MS.capture(warm), mock.patch.object(H, '_build_differential_mesh', side_effect=AssertionError('rebuilt')):
                    self.assertEqual(_build(), built)
            self.assertEqual(len(list(Path(folder).iterdir())), 1)
            self.assertNotEqual(_build(Q(1, 2)), built)                          # another width: built and saved
            self.assertEqual(len(list(Path(folder).iterdir())), 2)
            saved, = cold['mesh_saves']
            self.assertEqual((saved['status'], saved['bytes']), ('saved', len(built)))
            self.assertGreaterEqual(saved['write_seconds'], 0)
            self.assertEqual(warm['mesh_saves'], [dict(endpoint='end', compact=False, key=saved['key'],
                                                      status='restored', bytes=len(built))])

    def test_the_start_route_is_saved_and_taken(self):
        built = _build(endpoint='start')
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
            self.assertEqual(_build(endpoint='start'), built)
            with mock.patch.object(H, '_build_differential_mesh', side_effect=AssertionError('rebuilt')):
                self.assertEqual(_build(endpoint='start'), built)

    def test_an_empty_save_stops_and_the_file_is_the_record_alone(self):
        """Ruling (#91): the save format's own checks only, no resume-time digest."""
        built = _build()
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
            _build()
            saved, = Path(folder).iterdir()
            self.assertEqual(saved.read_bytes(), built)                         # no trailer
            saved.write_bytes(b'')
            with self.assertRaises(ValueError), \
                    mock.patch.object(H, '_build_differential_mesh', side_effect=AssertionError('rebuilt')):
                _build()
            self.assertEqual(saved.read_bytes(), b'')                           # kept for the next resume

    def test_a_typed_option_is_not_its_string(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
            _build(thermal_subdivisions=1)
            with self.assertRaises(Exception) as refused:                       # a cold build refuses '1': so does a warm one
                _build(thermal_subdivisions='1')
            self.assertNotIsInstance(refused.exception, AssertionError)
            self.assertEqual(len(list(Path(folder).iterdir())), 1)

    def test_the_key_keeps_the_supports_order_and_asks_for_them_only_with_a_folder(self):
        from types import SimpleNamespace as N
        funding, bounds = N(funding_id='f'), N(bounds_id='b')

        def key(ids):
            save = MS.open_save(funding, bounds, lambda: ids, endpoint='end', closed_graph=None, options={},
                                compact=False)
            return None if save is None else save.key
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
            self.assertNotEqual(key(['a', 'b']), key(['b', 'a']))
            self.assertNotEqual(key(['a', 'a']), key(['a']))
        with mock.patch.dict(os.environ, {FP.FACES_VARIABLE: ''}):
            self.assertIsNone(MS.open_save(funding, bounds, mock.Mock(side_effect=AssertionError('asked')),
                                           endpoint='end', closed_graph=None, options={}, compact=False))

    def test_a_disk_error_is_reported_and_the_run_goes_on(self):
        record = {}
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}), \
                mock.patch.object(MS.SP, 'atomic_write', side_effect=OSError('disk full')), MS.capture(record):
            self.assertTrue(_build())
            self.assertEqual(list(Path(folder).iterdir()), [])
            event, = record['mesh_saves']
            self.assertEqual((event['status'], event['error']), ('not saved', 'OSError'))

    def test_under_a_meter_the_read_is_one_step(self):
        from atlas_shared.execution import process_meter as METER
        from atlas_tectonics._private.integration.heat.meter_policy import HEAT
        built = _build()
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
            _build()
            saved, = Path(folder).iterdir()
            budget = R.WorkBudget(16 << 30, max_predicate_work_units=1 << 30)
            funding, bounds, support = _inputs('end', budget)
            meter = METER.open(budget, HEAT)
            self.assertIsNotNone(meter, METER.runtime(budget))
            try:
                entered, burst = [], METER.burst

                def counted(budget, count):
                    self.assertEqual(meter.bursts, [])
                    entered.append(count)
                    return burst(budget, count)
                with mock.patch.object(METER, 'burst', counted), \
                        mock.patch.object(H, '_build_differential_mesh', side_effect=AssertionError('rebuilt')):
                    mesh = H.build_differential_mesh(funding, bounds, (support,), endpoint='end',
                        max_geometry_volume_error_m3=Q(9, 25), max_leaves=128, budget=budget, max_witness_refinements=1)
                self.assertEqual(entered, [saved.stat().st_size])
                self.assertEqual(mesh._json, built)
                self.assertEqual(meter.bursts, [])
                del mesh
            finally:
                METER.finish(meter)

    def test_a_committed_file_that_does_not_read_stops_and_no_folder_saves_nothing(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
            _build()
            saved, = Path(folder).iterdir()
            saved.unlink()
            saved.mkdir()                                                       # a committed name that is not a file
            with self.assertRaises(Exception):
                _build()
            self.assertTrue(saved.exists())
        with mock.patch.dict(os.environ, {FP.FACES_VARIABLE: ''}), \
                mock.patch.object(Path, 'mkdir', side_effect=AssertionError('saved')):
            _build()


class CompactMeshSaves(unittest.TestCase):
    def test_a_compact_build_takes_its_saved_record(self):
        from atlas_tectonics._private.codecs.content_cache import create_retained_scope
        import gc
        budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        funding, bounds, support = END._end_octant(budget)
        options = dict(endpoint='end', max_geometry_volume_error_m3=Q(9, 25), max_leaves=128, budget=budget,
                       max_witness_refinements=1)
        native = H.build_differential_mesh(funding, bounds, (support,), **options).record()
        scope = create_retained_scope(budget, process_epoch='mesh-save-test')
        record, failed = {}, {}
        try:
            with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}), \
                    MS.capture(record):
                built = H.build_differential_mesh(funding, bounds, (support,), compact_context={'scope': scope},
                                                  **options)
                self.assertEqual(len(list(Path(folder).iterdir())), 1)
                with mock.patch.object(H, '_build_differential_mesh', side_effect=AssertionError('rebuilt')):
                    taken = H.build_differential_mesh(funding, bounds, (support,), compact_context={'scope': scope},
                                                      **options)
                self.assertEqual(taken.geometry_id, built.geometry_id)
                exported = taken.legacy_record()
                self.assertEqual(exported.value, native)
                del exported, taken, built
                saved, = Path(folder).iterdir()
                saved.write_bytes(b'not json')                                  # the compact record is parsed
                with self.assertRaises(ValueError), MS.capture(failed), \
                        mock.patch.object(H, '_build_differential_mesh', side_effect=AssertionError('rebuilt')):
                    H.build_differential_mesh(funding, bounds, (support,), compact_context={'scope': scope}, **options)
                self.assertNotIn('mesh_saves', failed)
                write, restore = record['mesh_saves']
                self.assertEqual((write['status'], restore['status']), ('saved', 'restored'))
                self.assertTrue(restore['compact'])
                self.assertEqual(restore['bytes'], write['bytes'])
        finally:
            gc.collect()
            scope.close()
            gc.collect()


class WitnessKnotsAndReservoirCuts(unittest.TestCase):
    def test_inserted_knots_stay_ordered_and_a_repeat_adds_none(self):
        seen = []
        real = H._witness_grid

        def twice(passing, lines, **options):
            first = real(passing, lines, **options)
            seen.append((lines, first[0], real(passing, first[0], **options)[0]))   # second pass: every knot is there
            return first
        with mock.patch.object(H, '_radial_interpolation_errors', side_effect=lambda lines, point: [Q(10)**40]*3), \
                mock.patch.object(H, '_witness_grid', twice):
            _build()
        (lines, first, again), = seen
        self.assertEqual(again, first)
        for before, after in zip(lines, first, strict=True):
            self.assertEqual(len(after), len(before)+1)                         # the witness adds one knot an axis
            self.assertLess(set(before), set(after))
            self.assertEqual(after, tuple(sorted(set(after))))

    def test_a_reservoir_cut_takes_whole_faces_either_way_round(self):
        def face(name, points, owners=('a',)):
            return dict(face_id=name, owners=list(owners), vertices_m=[
                [[format(Q(c).numerator, 'x'), format(Q(c).denominator, 'x')] for c in p] for p in points])
        budget = R.WorkBudget(64 << 20, max_predicate_work_units=1 << 30)
        native = V.CartesianCell((0, 0, 0), (2, 2, 2), budget=budget)
        basal = dict(excluded_cells=[V.CartesianCell((0, 0, -1), (1, 1, 0), budget=budget).record()])
        square = [(1, 0, -1), (1, 1, -1), (1, 1, 0), (1, 0, 0)]                   # the carved box's exposed x = 1 side
        faces = [face('anticlockwise', square), face('clockwise', square[::-1]),
                 face('half', [(1, 0, -1), (1, Q(1, 2), -1), (1, Q(1, 2), 0), (1, 0, 0)]),
                 face('interior', square, ('a', 'b')),
                 face('beside', [(1, 1, -1), (1, 2, -1), (1, 2, 0), (1, 1, 0)])]
        with B._Arena(budget) as arena:
            self.assertEqual(H._reservoir_thermal_boundaries(faces, None, (native,), basal, budget, arena),
                             ['anticlockwise', 'clockwise', 'half'])
            straddling = [face('straddling', [(1, 0, -1), (1, 2, -1), (1, 2, 0), (1, 0, 0)])]
            with self.assertRaisesRegex(V.VolumeError, 'straddles a reservoir cut'):
                H._reservoir_thermal_boundaries(straddling, None, (native,), basal, budget, arena)
            a, b = ((0, 0), (2, 0), (2, 2), (0, 2)), ((1, 1), (3, 1), (3, 3), (1, 3))
            shared, area = E._intersection_with_area(a, b, arena)
            self.assertEqual((shared, area), (E._intersection(a, b, arena), 1))
            self.assertEqual(area, E._area(shared))
            apart = tuple((x+2, y) for x, y in a)                                # touching along an edge: no area
            self.assertEqual(E._intersection_with_area(a, apart, arena), ((), None))
            self.assertEqual(E._intersection(a, apart, arena), ())
        self.assertEqual(budget.reserved_bytes, 0)

    def test_reservoir_cuts_in_two_frames_each_project_the_face_in_their_own(self):
        from atlas_tectonics.integration.geometry import differential_pressure as DP

        def face(name, points):
            return dict(face_id=name, owners=['a'], vertices_m=[
                [[format(Q(c).numerator, 'x'), format(Q(c).denominator, 'x')] for c in p] for p in points])
        budget = R.WorkBudget(64 << 20, max_predicate_work_units=1 << 30)
        native = V.CartesianCell((0, 0, 0), (2, 2, 2), budget=budget)
        here = V.CartesianCell((0, 0, -1), (1, 1, 0), budget=budget)
        there = V.CartesianCell((0, 0, -1), (1, 1, 0), (5, 0, 0), budget=budget)   # the same box, moved 5 m along x
        x_side, y_side, moved = (here, 0, 1), (here, 1, 1), (there, 0, 1)
        faces = [('x', [(1, 0, -1), (1, 1, -1), (1, 1, 0), (1, 0, 0)]),
                 ('y', [(0, 1, -1), (1, 1, -1), (1, 1, 0), (0, 1, 0)]),
                 ('moved', [(6, 0, -1), (6, 1, -1), (6, 1, 0), (6, 0, 0)])]
        for cuts in ((x_side, y_side, moved), (x_side, moved, y_side), (moved, x_side, y_side)):
            with self.subTest(order=[('here', 'there')[cell is there] for cell, _, _ in cuts]), \
                    mock.patch.object(DP, '_cut_faces', return_value=cuts), B._Arena(budget) as arena:
                rows = [face(*f) for f in faces]
                self.assertEqual(H._reservoir_thermal_boundaries(rows, None, (native,), dict(excluded_cells=[]),
                                                                 budget, arena), ['x', 'y', 'moved'])
                self.assertEqual([r['reservoir_cut']['axis'] for r in rows], [0, 1, 0])
        self.assertEqual(budget.reserved_bytes, 0)
