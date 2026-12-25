"""#91: a differential thermal mesh is saved whole and taken by a later run of the same build."""
from contextlib import contextmanager
from fractions import Fraction as Q
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
import zlib
from unittest import mock

from atlas_shared.execution import budgets as R
from atlas_tectonics._private.integration.geometry import mesh_saves as MS
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics.integration.coupling import exterior_mesh as E
from atlas_tectonics.integration.geometry import differential_mesh as H
from atlas_tectonics.integration.geometry import volume as V, volume_bounds as B
if __package__ == 'integration':
    from fixtures.differential_fixtures import end_octant, octant
else:
    from ..fixtures.differential_fixtures import end_octant, octant


def _inputs(endpoint, budget):
    return (end_octant(budget) if endpoint == 'end' else
            octant(budget, (Q(91, 750)*Q(314159265, 100000000),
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

    def test_the_file_is_the_record_compressed_and_damage_stops(self):
        """Ruling (#91): the save format's own checks only, no resume-time digest."""
        built, record = _build(), {}
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
            with MS.capture(record):
                _build()
            saved, = Path(folder).iterdir()
            stored = saved.read_bytes()
            self.assertLess(len(stored), len(built)//2)
            self.assertEqual((int.from_bytes(stored[:8], 'little'), zlib.decompress(stored[8:])), (len(built), built))
            event, = record['mesh_saves']
            self.assertEqual((event['bytes'], event['stored_bytes']), (len(built), len(stored)))
            short = (len(built)-1).to_bytes(8, 'little')+stored[8:]
            middle = len(stored)//2
            flipped = stored[:middle]+bytes([stored[middle] ^ 1])+stored[middle+1:]
            for damaged in (b'', stored[:5], stored[:-1], short, flipped, bytes(8)+stored[8:]):
                with self.subTest(size=len(damaged)):
                    saved.write_bytes(damaged)
                    with self.assertRaises(ValueError), \
                            mock.patch.object(H, '_build_differential_mesh', side_effect=AssertionError('rebuilt')):
                        _build()
                    self.assertEqual(saved.read_bytes(), damaged)               # kept for the next resume

    def test_a_plain_save_of_an_earlier_build_is_taken(self):
        built = _build()
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
            _build()
            saved, = Path(folder).iterdir()
            saved.unlink()
            earlier = Path(folder)/(saved.name[:64]+'.mesh-r1.json')            # the name and bytes before #147
            earlier.write_bytes(built)
            with mock.patch.object(H, '_build_differential_mesh', side_effect=AssertionError('rebuilt')):
                self.assertEqual(_build(), built)
                earlier.write_bytes(b'')
                with self.assertRaises(ValueError):
                    _build()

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
                self.assertEqual(entered, [saved.stat().st_size+len(built)])    # both are held while it expands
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
        funding, bounds, support = end_octant(budget)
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

    def test_reservoir_plane_hits_preserve_cut_order_and_late_straddles(self):
        from atlas_tectonics.integration.geometry import differential_pressure as DP

        budget = R.WorkBudget(64 << 20, max_predicate_work_units=1 << 30)
        native = V.CartesianCell((0, 0, 0), (3, 3, 3), budget=budget)

        def classify(points, cuts, arena):
            face = dict(face_id='f', owners=['a'], vertices_m=list(map(E._point, points)))
            with mock.patch.object(DP, '_cut_faces', return_value=cuts):
                required = H._reservoir_thermal_boundaries([face], None, (native,), dict(excluded_cells=[]),
                                                           budget, arena)
            return required, face.get('reservoir_cut')

        c, s = Q(3, 5), Q(4, 5)
        rotated = V.CartesianCell((0, 0, 0), (1, 1, 1), (Q(1, 2), Q(1, 3), 0),
                                  ((c, -s, 0), (s, c, 0), (0, 0, 1)), budget=budget)
        x, y = Q(1, 2) + c, Q(1, 3) + s
        ring = [(x, y, 0), (x-s, y+c, 0), (x-s, y+c, 1), (x, y, 1)]
        side = [(rotated, 0, 1)]
        with B._Arena(budget) as arena:
            tilted = ring[:2] + [(u+c, v+s, z) for u, v, z in ring[2:]]
            self.assertEqual(classify(tilted, side, arena), ([], None))
            self.assertEqual(arena.work_units, 0)
            self.assertEqual(classify(ring, side, arena), (['f'], dict(cell_id=rotated.cell_id, axis=0, end=1)))

            square = [(0, 2, 0), (1, 2, 0), (1, 2, 1), (0, 2, 1)]
            signed = V.CartesianCell((0, 0, 0), (1, 1, 1), (0, 3, 0),
                                     ((0, 1, 0), (-1, 0, 0), (0, 0, 1)), budget=budget)
            apart = V.CartesianCell((2, 1, 0), (3, 2, 1), budget=budget)
            full = V.CartesianCell((0, 1, 0), (1, 2, 1), budget=budget)
            half = V.CartesianCell((0, 1, 0), (Q(1, 2), 2, 1), budget=budget)
            cuts = [(apart, 1, 1), (signed, 0, 1), (full, 1, 1)]
            self.assertEqual(classify(square, cuts, arena), (['f'], dict(cell_id=signed.cell_id, axis=0, end=1)))
            with self.assertRaisesRegex(V.VolumeError, 'straddles a reservoir cut'):
                classify(square, [*cuts, (half, 1, 1)], arena)

class CompactMeshRawSupportReads(unittest.TestCase):
    def _fixture(self, scoped=False):
        from atlas_tectonics._private.codecs import mesh_tables as M
        from atlas_tectonics._private.codecs.content_cache import create_retained_scope
        budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        funding, bounds, support = end_octant(budget)
        native = H.build_differential_mesh(funding, bounds, (support,), endpoint='end',
            max_geometry_volume_error_m3=Q(9, 25), max_leaves=128, budget=budget, max_witness_refinements=1).record()
        blobs = {}
        meta, arrays = M.pack_mesh(native, support_writer=blobs.__setitem__, budget=budget)
        scope = create_retained_scope(budget, process_epoch='raw-support-test') if scoped else None
        view = M.CompactMesh(meta, arrays, support_reader=lambda k, _s: blobs[k],
            expected_geometry_id=meta['geometry_id'], budget=budget, scope=scope)
        return M, budget, scope, view, native, arrays, blobs

    @contextmanager
    def _watch(self, M, support_set):
        loads0, charge0, hits = json.loads, M._decode_charge, [0, 0]
        def count(i, r): hits[i] += isinstance(r, (bytes, bytearray, memoryview)) and bytes(r) in support_set
        with mock.patch.object(json, 'loads', side_effect=lambda r, *a, **k: (count(0, r), loads0(r, *a, **k))[1]), \
                mock.patch.object(M, '_decode_charge', side_effect=lambda r: (count(1, r), charge0(r))[1]):
            yield hits

    def test_byte_only_paths_and_lifetime(self):
        for scoped in (False, True):
            with self.subTest(scoped=scoped):
                self._check_byte_only_paths(scoped)

    def _check_byte_only_paths(self, scoped):
        from atlas_tectonics._private.codecs import compact_store as CS
        from atlas_tectonics._private.codecs.content_cache import CARRIER_BYTES, OWNER_BYTES
        M, budget, scope, view, native, arrays, blobs = self._fixture(scoped)
        sset = set(blobs.values())
        meter = (lambda: scope.stats().live_bytes) if scoped else (lambda: budget.reserved_bytes)
        extra = OWNER_BYTES + CARRIER_BYTES if scoped else 0
        gen = bgen = row = held = None
        try:
            with self._watch(M, sset) as hits:
                bgen, init = view.support_blobs(), meter()
                row = next(bgen)
                ident, raw = row.value
                bgen.close()
                self.assertEqual((raw, meter() - init), (blobs[ident], 2 * len(raw) + 65536 + extra))
                del row, raw
                row = bgen = None
                self.assertEqual(meter(), init)
                exp = [(view.ident(int(i)), blobs[view.ident(int(i))]) for i in arrays['s.blob']]
                self.assertEqual([b.value for b in view.support_blobs()], exp)
                chunks, gen, init = [], view.iter_legacy_json(), meter()
                before = init
                for part in gen:
                    chunks.append(part)
                    if part in sset:
                        self.assertEqual(meter() - before, 2 * len(part) + 65536 + extra)
                    before = meter()
                gen.close()
                self.assertEqual(meter(), init)
                gen, init = view.iter_legacy_json(), meter()
                before = init
                for part in gen:
                    if part in sset:
                        self.assertEqual(meter() - before, 2 * len(part) + 65536 + extra)
                        gen.close()
                        self.assertEqual(meter(), init)
                        break
                    before = meter()
                else:
                    self.fail('no support blob yielded')
                gen = None
            raw_all = b''.join(chunks)
            self.assertEqual((hits, sha256(raw_all).hexdigest(), len(raw_all)),
                             ([0, 0], view.identity().sha256, view.identity().canonical_bytes))
            tables = json.loads(raw_all)['support_tables']
            self.assertEqual(tables, native['support_tables'])
            table, sid = next((t, next(iter(r))) for t, r in tables.items() if r)
            with self._watch(M, sset) as hits:
                held = view.support(table, sid)
            self.assertEqual((held.value, hits), (tables[table][sid], [1, 1]))
            held = None
            if scoped:
                static, index = b'', []
                for i in range(len(arrays['s.id'])):
                    if M.TABLES[int(arrays['s.table'][i])] != 'differential_supports':
                        blob = blobs[view.ident(int(arrays['s.blob'][i]))]
                        index.append([i, int(arrays['s.blob'][i]), len(blob), len(static)])
                        static += blob
                seen, before_pub = {}, scope.stats().live_bytes
                def pub(*_, **k):
                    seen.update({x.info.name: x.array.copy() for x in k['arrays']() if x.info.name.startswith('static.')})
                    return 'ref'
                with mock.patch('atlas_tectonics._private.codecs.segment_store.SegmentBackend') as bk, \
                        self._watch(M, sset) as hits:
                    bk.return_value.publish.side_effect = pub
                    src = SimpleNamespace(binding=SimpleNamespace(to_wire=lambda: {}))
                    ref = CS.CompactMeshStoreV3(None, scope=scope, support_source=src).publish(
                        view, producer='0' * 64)
                self.assertTrue(static)
                self.assertEqual((ref, bytes(seen['static.bytes']), hits, scope.stats().live_bytes),
                                 ('ref', static, [0, 0], before_pub))
                self.assertEqual((seen['static.index'].tolist(), seen['static.index'].dtype.str), (index, '<u8'))
        finally:
            for active in (gen, bgen):
                if active is not None:
                    active.close()
            del row, held, view
            gc.collect()
            if scope is not None:
                scope.close()
                gc.collect()

    def test_support_raw_check_error(self):
        _, budget, _, view, _, arrays, blobs = self._fixture()
        size, init, calls = int(arrays['s.size'][0]), budget.reserved_bytes, 0
        def fail_check():
            self.assertEqual(budget.reserved_bytes - init, 2 * size + 65536)
            raise RuntimeError('support-check')
        def count_reader(k, _s):
            nonlocal calls
            calls += 1
            return blobs[k]
        view._check, view._reader = fail_check, count_reader
        with self.assertRaisesRegex(RuntimeError, 'support-check'):
            view._support_raw(0)
        gc.collect()
        self.assertEqual((calls, budget.reserved_bytes), (0, init))


class CompiledSupportReadTests(unittest.TestCase):
    def test_compiled_dispatch_parity_fallbacks_and_cancel(self):
        from types import MappingProxyType
        from atlas_tectonics._private.codecs import mesh_tables as M, record_tables as T, record_views as RV
        from atlas_tectonics._private.codecs.compact_contracts import LogicalIdentity
        from atlas_tectonics._private.codecs.content_cache import ChargeSpec, create_retained_scope
        from atlas_tectonics._private.integration.geometry import live_mesh_patch as LMP
        from atlas_tectonics._private.integration.geometry import partition_adapter as PA
        from atlas_tectonics._private.integration.geometry.support_source import SupportSource

        budget = R.WorkBudget(32 << 20, max_predicate_work_units=1 << 30)
        scope = create_retained_scope(budget, process_epoch='compiled-support-test')
        big_obj, small_obj = {'pad': 'x' * 70000}, {'pad': 'y'}
        big_raw, small_raw = T.canonical(big_obj), T.canonical(small_obj)
        big_id, small_id = sha256(big_raw).hexdigest(), sha256(small_raw).hexdigest()
        rec = T.RecordCodec().pack_record(
            {'big': big_obj, 'small': small_obj}, record_schema='t', scope=scope, check=lambda: None,
        )
        root = rec.root()
        big_ref, small_ref = root.field('big'), root.field('small')
        nodes = (big_ref.index, small_ref.index)
        big_ref.close()
        small_ref.close()
        root.close()
        ids = (big_id, small_id)
        identities = (LogicalIdentity('t', big_id, len(big_raw)), LogicalIdentity('t', small_id, len(small_raw)))
        part = object.__new__(PA.PartitionV2)
        part._record, part._segment_ref, part._sealed = rec, None, True
        part._index = scope.reserve(ChargeSpec('partition-support-index', 64)).commit(
            (ids, MappingProxyType({big_id: 0, small_id: 1}), identities, nodes),
        )
        checks, emitted, streams, deps_list = [], [], [], []
        src = SupportSource(part, check=lambda: checks.append(1))
        by_node, orig_iter, real_admit = {nodes[0]: big_raw, nodes[1]: small_raw}, RV.RecordRef.iter_json, R._admit_budgets

        def fake_emit(_rec, node, _out, limit, write, check):
            emitted.append((node, limit))
            raw = by_node[node]
            for at in range(0, len(raw), limit):
                check()
                write(raw[at:at + limit])
            return True

        def spy_iter(self_ref, *, max_chunk_bytes=65536):
            streams.append(self_ref.index)
            return orig_iter(self_ref, max_chunk_bytes=max_chunk_bytes)

        def refuse_opt(count, *budgets, **kw):
            if kw.get('_optional') and kw.get('category') == 'record-workspace':
                return None
            return real_admit(count, *budgets, **kw)

        try:
            readers = []
            for parent, src_arg in ((src, src), (part, None)):
                shared = {ident: M.SharedSupportRecord(parent, ident) for ident in ids}
                with mock.patch.object(M, 'pack_mesh', return_value=({}, {}, None, (0, None))):
                    _, _, _, reader, deps, _ = LMP._pack(
                        M.OwnedRow({'support_tables': {'differential_supports': shared}}, None),
                        budget=budget, scope=scope, source=src_arg,
                    )
                readers.append(reader)
                deps_list.append(deps)
            read_src, read_part = readers
            live0, res0, refusals0 = scope.stats().live_bytes, budget.reserved_bytes, budget.statistics()['refusals']
            with (
                mock.patch.object(RV, '_compiled_memory_emitter', fake_emit),
                mock.patch.object(RV.RecordRef, 'iter_json', spy_iter),
            ):
                checks.clear()
                self.assertEqual(read_src(big_id, len(big_raw)), big_raw)
                self.assertEqual((emitted, streams, len(checks)), ([(nodes[0], 65536)], [], 4))
                self.assertEqual(read_part(big_id, len(big_raw)), big_raw)
                self.assertEqual(M._shared_bytes(M.SharedSupportRecord(part, big_id), budget=budget), (big_id, big_raw))
                self.assertEqual((emitted, streams), ([(nodes[0], 65536)] * 3, []))
                # D3: multi-block SupportSource in _shared_bytes stays on ref.iter_json.
                self.assertEqual(M._shared_bytes(M.SharedSupportRecord(src, big_id), budget=budget), (big_id, big_raw))
                self.assertEqual(read_src(small_id, len(small_raw)), small_raw)
                for target, attr, val in (
                    (RV, '_compiled_memory_emitter', None),
                    (R, '_admit_budgets', refuse_opt),
                    (RV, '_compiled_memory_emitter', lambda _r, _n, _o, _l, _w, _c: False),
                    (RV, '_compiled_memory_emitter', lambda _r, _n, _o, _l, w, _c: (w(big_raw + b'x'), True)[1]),
                    (RV, '_compiled_memory_emitter', lambda _r, _n, _o, _l, w, _c: (w(big_raw[:-1]), True)[1]),
                ):
                    with mock.patch.object(target, attr, val):
                        self.assertEqual(read_src(big_id, len(big_raw)), big_raw)
                self.assertEqual((len(emitted), len(streams), budget.statistics()['refusals']), (3, 7, refusals0))
                checks.clear()

                def cancel_on_third():
                    checks.append(1)
                    if len(checks) == 3:
                        raise RuntimeError('cancelled')

                src._check = cancel_on_third
                with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                    read_src(big_id, len(big_raw))
                self.assertEqual((len(checks), len(streams)), (3, 7))
            self.assertEqual((scope.stats().live_bytes, budget.reserved_bytes), (live0, res0))
        finally:
            for deps in deps_list:
                deps[0].close()
            src.close()
            part._index.close()
            rec.close()
            gc.collect()
            scope.close()
            gc.collect()
            self.assertEqual(budget.reserved_bytes, 0)


class CompactMeshPairFormattingTests(unittest.TestCase):
    def test_bind_published_and_cold_segment_pair_formatting(self):
        import numpy as np
        from atlas_tectonics._private.codecs.content_cache import ChargeSpec
        arrays = cold_arrays = c_ref = f_ref = c0 = f0 = bound = cold = wrapped = None
        M, budget, scope, view, _, arrays, _ = CompactMeshRawSupportReads()._fixture(scoped=True)
        events, calls, owners, orig = [], [], [], M.CompactMesh.rational
        @contextmanager
        def sealed_read():
            events.append('batch')
            yield
        def make_seg(label, identity=None):
            owner = scope.reserve(ChargeSpec(label, 64)).commit(None)
            owners.append(owner)
            return SimpleNamespace(
                _owner=owner, scope=scope, resolver=None,
                info=SimpleNamespace(ref=SimpleNamespace(identity=identity)),
                check_unchanged=lambda: events.append('check'),
                _sealed_read=sealed_read, close=lambda: events.append('close'),
            )
        def spy_rational(self_view, index):
            calls.append(index)
            return orig(self_view, index)
        try:
            c_ref, f_ref = view.cell(0), view.face(0)
            exp_c, exp_f, exp_id = c_ref.value, f_ref.value, view.identity()
            c_ref = f_ref = None
            seg = make_seg('test-bound-segment')
            bound = M.bind_published(view, seg, None)
            self.assertIs(bound._canonical_pairs, True)
            self.assertIs(bound._segment, seg)
            self.assertEqual(bound.identity(), exp_id)
            self.assertIn('check', events)
            with mock.patch.object(M.CompactMesh, 'rational', spy_rational):
                c0, f0 = bound.cell(0), bound.face(0)
                self.assertEqual((c0.value, f0.value), (exp_c, exp_f))
                c0 = f0 = None
                events.clear()
                raw = b''.join(bound.iter_legacy_json())
                self.assertEqual((sha256(raw).hexdigest(), len(raw), calls, 'batch' in events),
                                 (exp_id.sha256, exp_id.canonical_bytes, [], True))
                self.assertIsInstance(bound.rational(0), Q)
                self.assertEqual(calls, [0])
            bound.close()
            self.assertIn('close', events)
            bound = None
            n0, last = len(arrays['int.sign']), int(arrays['int.offset'][-1])
            cold_arrays = dict(arrays)
            cold_arrays['int.sign'] = np.append(arrays['int.sign'], np.array([1, 1], dtype='i1'))
            cold_arrays['int.offset'] = np.append(arrays['int.offset'], np.array([last + 1, last + 2], dtype='<u8'))
            cold_arrays['int.bytes'] = np.append(arrays['int.bytes'], np.array([2, 4], dtype='u1'))
            cold_arrays['q.pair'] = arrays['q.pair'].copy()
            cold_arrays['q.pair'][0] = (n0, n0 + 1)
            reader_owner = scope.reserve(ChargeSpec('test-cold-reader', 64)).commit(None)
            owners.append(reader_owner)
            cold = M.mesh_from_segment(make_seg('test-cold-segment', exp_id), json.loads(view._metadata),
                                       cold_arrays, SimpleNamespace(owner=reader_owner))
            wrapped = M.bind_published(cold, make_seg('test-wrap-segment', exp_id), None)
            self.assertIs(cold._canonical_pairs, False)
            self.assertIs(wrapped._canonical_pairs, False)
            calls.clear()
            with mock.patch.object(M.CompactMesh, 'rational', spy_rational):
                self.assertEqual((cold._pair(0), wrapped._pair(0), calls), (['0x1', '0x2'], ['0x1', '0x2'], [0, 0]))
            wrapped.close()
            wrapped = cold = None
        finally:
            c_ref = f_ref = c0 = f0 = None
            if bound is not None:
                bound.close()
            if wrapped is not None:
                wrapped.close()
            elif cold is not None:
                cold._owner.close()
            if cold is not None:
                cold._arrays = None  # A traceback can retain the fixture through the cold view.
            for owner in reversed(owners):
                owner.close()
            bound = cold = wrapped = view = arrays = cold_arrays = None
            gc.collect()
            scope.close()
            gc.collect()
            self.assertEqual(budget.reserved_bytes, 0)

    @contextmanager
    def _published_and_paged(self, *, mutate_face_centroid=True):
        from contextlib import closing, nullcontext
        from atlas_tectonics._private.codecs import mesh_tables as M
        from atlas_tectonics._private.codecs.compact_contracts import proofs
        from atlas_tectonics._private.codecs.compact_store import CompactMeshStoreV3
        from atlas_tectonics._private.codecs.content_cache import ChargeSpec, create_retained_scope
        from atlas_tectonics._private.codecs.interval_store_set import IntervalStoreSet
        from atlas_tectonics._private.codecs.segment_store import SegmentBackend
        if __package__ == 'integration':
            from fixtures.heat_fixtures import sheared_grid
        else:
            from ..fixtures.heat_fixtures import sheared_grid

        budget = R.WorkBudget(1 << 29)
        grid = sheared_grid(2, indexed=True)
        grid['support_tables'] = {}
        if mutate_face_centroid:
            grid['faces'][0]['centroid_m'][0] = ['0x2', '0x4']
        grid['faces'][0].update(geometry_kind='cartesian', boundary_role='wall', kind='boundary')
        grid['faces'][1]['vertices_m'] = []
        meta, arrays = M.pack_mesh(grid, support_writer=None, budget=budget)
        with (tempfile.TemporaryDirectory() as folder, proofs(False),
              closing(create_retained_scope(budget, process_epoch='polygon')) as scope,
              closing(IntervalStoreSet.create_migration(str(Path(folder)/'catalog.json'),
                                                       workflow_id='1'*64, scope=scope)) as stores,
              closing(stores.begin_interval(None, producer_identity='2'*64, runtime_identity='3'*64)) as store,
              closing(scope.reserve(ChargeSpec('empty-support', 64)).commit(None)) as support):
            source = SimpleNamespace(binding=SimpleNamespace(to_wire=lambda: {}), _owner=support,
                                     _partition=SimpleNamespace(record=SimpleNamespace(_read_batch=nullcontext)))
            codec = CompactMeshStoreV3(store, scope=scope, support_source=source)
            view = M.CompactMesh(meta, arrays, support_reader=None, expected_geometry_id=meta['geometry_id'],
                                 budget=budget, scope=scope)
            del arrays
            ref = codec.publish(view, producer='4'*64)
            with (closing(M.bind_published(view, SegmentBackend().open(store, ref, scope=scope), source)) as fresh,
                  closing(codec.open(ref, expected_geometry_id=meta['geometry_id'])) as cold):
                self.assertIs(type(cold._arrays['int.bytes']), M.SegmentColumn)
                # Closing the published view releases the producer owner too.
                del view
                yield budget, fresh, cold
        self.assertEqual(budget.reserved_bytes, 0)

    def test_mimetic_metrics_on_published_and_paged_mesh(self):
        from atlas_tectonics.integration.heat.mimetic_heat import MimeticGeometry

        with self._published_and_paged(mutate_face_centroid=False) as (budget, fresh, cold):
            baseline = fresh._owner.borrow_count, cold._owner.borrow_count
            published = MimeticGeometry.from_compact(fresh, budget=budget)
            paged = MimeticGeometry.from_compact(cold, budget=budget)
            self.assertEqual(published._cells, paged._cells)
            self.assertEqual(published._incidence, paged._incidence)
            self.assertEqual(published._face_ids, paged._face_ids)
            self.assertEqual(published.geometry_id, paged.geometry_id)
            del published, paged
            gc.collect()
            self.assertEqual((fresh._owner.borrow_count, cold._owner.borrow_count), baseline)

    def test_face_geometry_on_published_and_paged_mesh(self):
        from atlas_tectonics._private.integration.heat import hho_k2_closure as H
        with self._published_and_paged() as (_, fresh, cold):
            charges = []
            for mesh in (fresh, cold):
                base = mesh._owner.borrow_count
                with self.subTest(paged=mesh is cold):
                    for j in (0, 1, 2):
                        owned = mesh.face_geometry(j, rational=H.g.mpq)
                        if mesh is fresh:
                            charges.append(owned._owner.charged_bytes)
                        else:
                            self.assertEqual(owned._owner.charged_bytes, charges[j])
                        row = mesh.face(j)
                        raw = row.value
                        if j == 1:
                            self.assertEqual(owned.value[:3], (None, None, ()))
                            with self.assertRaisesRegex(H.Refused, 'polygon and owners required'):
                                H._face(owned.value, j, (), H._Directed(), None)
                        else:
                            self.assertEqual(owned.value, (H._point(raw['centroid_m']),
                                H._point(raw['area_vector_m2']), tuple(map(H._point, raw['vertices_m'])),
                                len(raw['owners']), (raw.get('geometry_kind', 'unspecified'),
                                raw.get('boundary_role', 'unspecified')), raw.get('kind')))
                            if j == 0:
                                self.assertEqual(owned.value[0][0], H.g.mpq(1, 2))
                                self.assertEqual(owned.value[-2:], (('cartesian', 'wall'), 'boundary'))
                        del raw, row, owned
                        self.assertEqual(mesh._owner.borrow_count, base)

                    def stop(*_):
                        raise RuntimeError('stop decoding')

                    try:
                        mesh.face_geometry(0, rational=stop)
                    except RuntimeError as exc:
                        self.assertEqual(str(exc), 'stop decoding')
                        self.assertGreater(mesh._owner.borrow_count, base)
                    else:
                        self.fail('expected interrupted decode')
                    self.assertEqual(mesh._owner.borrow_count, base)

    def test_trusted_indexed_metric_pairs(self):
        from atlas_tectonics._private.integration.heat.heat_payload_indexed_patch import materialise
        from gmpy2 import mpq

        with self._published_and_paged() as (budget, fresh, cold):
            for mesh in (fresh, cold):
                with self.subTest(paged=mesh is cold):
                    base = mesh._owner.borrow_count
                    with materialise(SimpleNamespace(_indexed=mesh), budget=budget, _trusted=True) as result:
                        graph = result.value
                        self.assertTrue(graph['_trusted'])
                        self.assertEqual(graph['faces'][0]['centroid_m'][0], mpq(1, 2))
                        for rows, column, span in (('cells', 'c.q', slice(1, 4)), ('faces', 'f.q', slice(6))):
                            self.assertEqual(len(graph[rows]), len(mesh._arrays[column]))
                            for index, row in enumerate(graph[rows]):
                                coords = row['centroid_m'] + row.get('area_vector_m2', [])
                                for value, q in zip(coords, mesh._arrays[column][index, span], strict=True):
                                    self.assertIs(type(value), mpq)
                                    self.assertEqual(value, mpq(*mesh.rational(int(q)).as_integer_ratio()))
                    self.assertEqual(mesh._owner.borrow_count, base)
