"""Fixed heat faces as an element edge sweeps across them."""
from fractions import Fraction as Q
import math
from types import SimpleNamespace
import unittest
import weakref

import numpy as np

from atlas_tectonics._private.integration.heat.contact_layer import CONDUCTIVITY, DURATION, Refused
from atlas_tectonics._private.integration.heat.contact_interior import Interior
from atlas_tectonics._private.integration.heat.contact_tiles import FixedTiles, continuation_walls
from .test_contact_interior import source


def face(a, b, pair):
    return np.array([[a, 0, -2], [b, 0, -2], [b, 0, 0], [a, 0, 0]]), [(cell, 1) for cell in pair]


def field(slope):
    def evaluate(x, y, z, f, only=None):
        x, y, z = np.broadcast_arrays(x, y, z)
        gradient = np.zeros(x.shape+(3,))
        gradient[..., 1] = slope(x, z, f)
        return y*gradient[..., 1], gradient
    return evaluate


class Step:
    cuts = ([1., 2.25, 5.], [-5., 0., 1., 5.], [-2., -.6, 2.])

    def __init__(self, start, end, turned):
        self.start, self.end = start, end
        self.case = SimpleNamespace(base=1., far=5., side=2., turned=turned,
                                    inner=field(lambda x, z, f: -1/math.sqrt(f)))
        self.at = field(lambda x, z, f: 3*(x > 2.25)+2*(z > -.6)+(-x*math.tan(turned(f)) > 1))


class Tiles(unittest.TestCase):
    def test_swept_edge_and_split_faces(self):
        start, end = math.atan(.25), math.atan(.75)
        speed = end-start
        watch = FixedTiles({'a': face(1, 2, 'ae'), 'b': face(2, 3, 'ea')}, {'a': 0, 'e': 4}, None)
        for low, high in [(0., .25), (.25, 1.)]:
            step = Step(low, high, lambda f: -start-speed*f)
            ref = weakref.ref(step)
            watch(step)
            del step
            self.assertIsNone(ref())

        # The width beyond the swept edge grows as b - cot(angle), then stays at b - a.
        def beyond(b):
            birth = math.atan(1/b)
            if birth >= end:
                return 0.
            return (b*(end-birth)-math.log(math.sin(end)/math.sin(birth)))/speed

        unit = CONDUCTIVITY*DURATION
        for name, sign, width in [('a', 1, beyond(2)), ('b', -1, beyond(3)-beyond(2)+3*.75)]:
            windows = [(a, b, pair) for (key, a, b), pair in watch.windows.items() if key == name]
            self.assertIn(.25, [b for _, b, _ in windows])
            self.assertEqual(watch.by_face[name], tuple(sum(pair[i] for _, _, pair in windows) for i in (0, 1)))
            for a, b, (heat, change) in windows:
                self.assertIsInstance(change, Q)
                self.assertAlmostEqual(float(heat/unit), 4*sign*(math.sqrt(b)-math.sqrt(a)), places=12)
            self.assertAlmostEqual(float(watch.by_face[name][1]/unit), -sign*(2*width+1.2), places=7)

    def test_no_bounding_box_or_extrapolation(self):
        corners, owners = face(1, 2, 'ae')
        index = {'a': 0, 'e': 4}
        with self.assertRaises(Refused):
            FixedTiles({'cut': (corners[:3], owners)}, index, None)
        watch = FixedTiles({'whole': (corners, owners)}, index, None)
        with self.assertRaises(Refused):
            watch(Step(0., 1., lambda f: -math.atan(3)*f))

    def test_continuation_walls_splits_and_refusals(self):
        interior = Interior(source())
        interior.step = np.full(3, 150e3)
        collar = {'c0': 0}
        self.assertEqual(continuation_walls({}, collar, interior, Q(0), Q(0)), ([], []))
        t1 = Q(-1, 10000)
        y_end = 6191000.*math.tan(float(t1))
        faces = {
            'x_cut': (
                np.array([[6191000., -150000., 0.], [6191000., y_end, 0.],
                          [6191000., y_end, 150000.], [6191000., -150000., 150000.]]),
                [('c0', 1), ('ext', -1)],
            ),
        }
        near, outside = continuation_walls(faces, collar, interior, Q(-1, 20000), t1)
        self.assertEqual(len(near), 1)
        self.assertEqual(near[0]['y_m'], (-60000., None))
        self.assertEqual(len(outside), 1)
        self.assertEqual(outside[0]['y_m'], (-150000., -60000.))
        near_ret, _ = continuation_walls(faces, collar, interior, Q(-1, 5000), t1)
        self.assertEqual(near_ret[0]['y_m'], (-60000., None))
        bad_cases = (
            (Q(-2, 1000), Q(-1, 1000), 'moving strip'),
            (Q(-1, 1000), Q(-2, 1000), 'moving strip'),
            (Q(-1, 500000), Q(1, 500000), 'reverses across Y=0'),
            (Q(-1, 500000), Q(0), 'retreats onto Y=0'),
            (math.pi/2, 0., 'moving strip'),
        )
        for start_t, end_t, pattern in bad_cases:
            with self.subTest(start=start_t, end=end_t), self.assertRaisesRegex(Refused, pattern):
                continuation_walls({}, collar, interior, start_t, end_t)


class LaterTrialTests(unittest.TestCase):
    def _fixture(self):
        from atlas_tectonics._private.integration.heat.contact_layer import birth_moving
        from .test_s8_resource_restart import _DummyInterior, _collar_box_faces

        record0 = birth_moving(
            'trench', Q(1500), Q(1600), low=Q(1500), high=Q(1600),
            inner_m=5711000, outer_m=6371000, opening=(5891000, 6191000, 300000),
        )
        faces, graph = _collar_box_faces()
        index = (set(), {}, {}, {}, {}, set())
        home = {'ext_x': 'R', 'ext_y': 'R'}
        contact = SimpleNamespace(faces=[])
        return record0, _DummyInterior(), faces, graph, index, home, contact

    def _profile(self, outer=60.):
        from atlas_tectonics._private.integration.heat import contact_field

        return dict(
            change=np.zeros((16, 16, 16), dtype=float),
            need={'x+': np.zeros((16, 8)), 'z-': np.zeros((8, 16)), 'z+': np.zeros((8, 16))},
            outer=outer,
            degree=contact_field.DEGREE,
        )

    def test_two_interval_birth_to_later_handoff_course_lifecycle_and_budget(self):
        import gc
        from unittest import mock
        from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
        from atlas_tectonics._private.integration.heat import contact_field, contact_outer, contact_rock, contact_tiles
        from atlas_tectonics._private.integration.heat.contact_interior import CarriedSheet

        record0, s0, faces, graph, index, home, contact = self._fixture()
        record1, s1 = dict(record0, age=1), self._fixture()[1]
        collar = {r['cell_id']: r['index'] for r in graph['cells'] if r['kind'] == 'collar'}
        birth = contact_tiles.BirthTrial(s0, (), lambda *_: ({}, {}), Q(100), None, None, plates='LR')
        rec_f = CarriedSheet(s1, [s0], record1, None).field_record(record1)
        max_pts = contact_tiles._max_tile_points(
            contact_tiles.FixedTiles(faces, collar, None), rec_f, contact_field.DEGREE,
        )
        one_prof = contact_field.profile_upper_bytes(rec_f, contact_field.DEGREE)
        birth_above = contact_field.collar_scratch_bytes(rec_f, max_tile_points=max_pts, has_carried_rock=True)
        later_above = contact_field.collar_scratch_bytes(
            rec_f, max_tile_points=max_pts, has_prior=True, has_carried_rock=True,
        )
        self.assertEqual(later_above-birth_above, one_prof)

        seen, target_res = [], []

        def fake_solve(rec, *, prior, since, top_m, turned, inner, rock, patches, watch, lease, cancel,
                       degree=contact_field.DEGREE, course=contact_field._UNSET):
            if lease is not None:
                lease.resize(contact_field.WORKSPACE)
            seen.append((prior, since, top_m, course, inner, turned(0.), turned(1.), active_budget.reserved_bytes))
            return contact_field.Solved({p['key']: 0. for p in patches}, self._profile(top_m))

        def spy_targets(sheet, tiles, streams):
            target_res.append(active_budget.reserved_bytes)
            if sheet.incoming is not None and sheet.since:
                self.assertIs(sheet.incoming.trench.course, seen[-1][3])
                x = sheet.interior.middle[0]
                points = np.array([[x, 10., 0.], [x, 10., 0.]])
                result = sheet.incoming(np.ones(2), points, np.array([.5, 1.5]), np.zeros(2))
                expected = [contact_outer.temperature(record0, x, 10., 60., .5, -5e-7),
                            contact_outer.temperature(record1, x, 10., 30., 1.5, -2e-6, seen[-1][3])]
                np.testing.assert_allclose(result, expected, atol=1e-10, rtol=0)
            return {}, {}

        # Interval 0: BirthTrial unchanged.
        active_budget = WorkBudget(contact_field.WORKSPACE+birth_above)
        birth.budget, birth.targets = active_budget, spy_targets
        with (mock.patch.object(contact_field, 'solve', side_effect=fake_solve),
              mock.patch.object(contact_outer, 'changed', wraps=contact_outer.changed) as spy_changed):
            booked0 = birth.solve(record0, Q(60), Q(-1, 1_000_000), contact, graph, index, home, faces, {},
                                  stock_outlet_k={})
        self.assertEqual(spy_changed.call_count, 0)
        self.assertEqual((seen[-1][1], seen[-1][0], seen[-1][3]), (0, None, None))
        self.assertEqual(set(booked0), {'W', 'dX', 'dS', 'm', 'stream_gap_j', 'I', 'dI', 'inner_j', 'share_bounds_k'})
        prior_profile = birth.solved.profile

        # Interval 1 (changed speed 60 -> 30): turns up to start, on appended as increment,
        # changed() called ONCE after field_lease reservation and shared through targets.
        exact_peak = contact_field.WORKSPACE+later_above
        active_budget = WorkBudget(exact_peak)
        later = contact_tiles.LaterTrial(
            s1, (), spy_targets, Q(100), None, None, plates='LR',
            prior_interiors=(s0,), prior_profile=prior_profile, turns=(0., -1e-6),
            prior_travel=60., budget=active_budget, birth_entry=birth.rock.sheet.incoming,
        )
        book_res = []
        orig_book = contact_rock.CarriedRock.book

        def spy_book(rock_self, before):
            book_res.append((active_budget.reserved_bytes, rock_self.course is not None))
            return orig_book(rock_self, before)

        with (mock.patch.object(contact_field, 'solve', side_effect=fake_solve),
              mock.patch.object(contact_outer, 'changed', wraps=contact_outer.changed) as spy_changed,
              mock.patch.object(contact_rock.CarriedRock, 'book', autospec=True, side_effect=spy_book)):
            booked1 = later.solve(record1, Q(30), Q(-2, 1_000_000), contact, graph, index, home, faces, {},
                                  stock_outlet_k={})
        self.assertEqual(spy_changed.call_count, 1)
        # The rock releases its reference after book. Targets still need the inlet.
        self.assertEqual(book_res, [(exact_peak, True)])
        prior_seen, since_seen, top_seen, course_seen, inner_seen, t0_seen, t1_seen, peak_seen = seen[-1]
        self.assertIs(prior_seen, prior_profile)
        self.assertEqual((since_seen, top_seen), (1, Q(30)))
        self.assertIsNotNone(course_seen)
        self.assertIsNone(later.rock.course)
        self.assertEqual((later.rock.since, later.rock.prior_travel), (1, 60.))
        self.assertEqual(later.outside.turn_span, (-3e-6, 0.))
        self.assertAlmostEqual(t0_seen, -1e-6, places=15)
        self.assertAlmostEqual(t1_seen, -3e-6, places=15)
        self.assertIsInstance(inner_seen, CarriedSheet)
        self.assertEqual(peak_seen, exact_peak)
        self.assertIsNone(inner_seen.incoming)
        self.assertEqual(target_res[-1], (exact_peak-one_prof)+contact_field.profile_bytes(later.solved.profile))
        self.assertEqual(set(booked1), set(booked0))
        del birth.solved, later.solved
        gc.collect()
        self.assertEqual(active_budget.reserved_bytes, 0)

        # Constant speed (60 -> 60): changed() called ONCE, course=None passed explicitly so
        # contact_field.solve's _UNSET sentinel skips a second call.
        active_budget = WorkBudget(exact_peak)
        later_const = contact_tiles.LaterTrial(
            s1, (), spy_targets, Q(100), None, None, plates='LR',
            prior_interiors=(s0,), prior_profile=prior_profile, turns=(0., 0.),
            prior_travel=60., budget=active_budget,
        )
        with (mock.patch.object(contact_field, 'solve', side_effect=fake_solve),
              mock.patch.object(contact_outer, 'changed', wraps=contact_outer.changed) as spy_changed):
            later_const.solve(record1, Q(60), Q(0), contact, graph, index, home, faces, {})
        self.assertEqual(spy_changed.call_count, 1)
        self.assertIsNone(seen[-1][3])
        self.assertIsNone(later_const.rock.course)
        del later_const.solved
        gc.collect()
        self.assertEqual(active_budget.reserved_bytes, 0)

        # exact_peak - 1 MUST fail BEFORE contact_outer.changed() runs, leaking 0 bytes.
        tight_budget = WorkBudget(exact_peak-1)
        later_tight = contact_tiles.LaterTrial(
            s1, (), spy_targets, Q(100), None, None, plates='LR',
            prior_interiors=(s0,), prior_profile=prior_profile, turns=(0., 0.),
            prior_travel=60., budget=tight_budget,
        )
        with (mock.patch.object(contact_field, 'solve', side_effect=fake_solve),
              mock.patch.object(contact_outer, 'changed', wraps=contact_outer.changed) as spy_changed):
            with self.assertRaises(MemoryLimitError):
                later_tight.solve(record1, Q(30), Q(0), contact, graph, index, home, faces, {})
        self.assertEqual(spy_changed.call_count, 0)
        self.assertEqual(tight_budget.reserved_bytes, 0)
        self.assertFalse(hasattr(later_tight, 'solved'))

        # Refusal inside solve leaks 0 bytes.
        def failing_solve(*args, **kwargs):
            if kwargs.get('lease') is not None:
                kwargs['lease'].resize(contact_field.WORKSPACE)
            raise Refused('synthetic continuation refusal')

        ref_budget = WorkBudget(exact_peak)
        later_ref = contact_tiles.LaterTrial(
            s1, (), spy_targets, Q(100), None, None, plates='LR',
            prior_interiors=(s0,), prior_profile=prior_profile, turns=(0., 0.),
            prior_travel=60., budget=ref_budget,
        )
        with mock.patch.object(contact_field, 'solve', side_effect=failing_solve):
            with self.assertRaisesRegex(Refused, 'synthetic continuation refusal'):
                later_ref.solve(record1, Q(30), Q(0), contact, graph, index, home, faces, {})
        self.assertIsNone(later_ref.rock.course)
        self.assertEqual(ref_budget.reserved_bytes, 0)
        self.assertFalse(hasattr(later_ref, 'solved'))

    def test_contact_field_course_unset_sentinel_and_required_prior_travel(self):
        from unittest import mock
        from atlas_tectonics._private.integration.heat import contact_field, contact_outer, contact_tiles

        record0, s0, faces, graph, index, home, contact = self._fixture()
        record1, s1 = dict(record0, age=1), self._fixture()[1]
        prof = self._profile(60.)

        # prior_travel is required keyword-only; course/turned options were removed.
        with self.assertRaises(TypeError):
            contact_tiles.LaterTrial(
                s1, (), lambda *_: ({}, {}), Q(100), None, None, plates='LR',
                prior_interiors=(s0,), prior_profile=prof, turns=(0., 0.),
            )
        for removed in ('course', 'turned'):
            with self.assertRaises(TypeError):
                contact_tiles.LaterTrial(
                    s1, (), lambda *_: ({}, {}), Q(100), None, None, plates='LR',
                    prior_interiors=(s0,), prior_profile=prof, turns=(0., 0.),
                    prior_travel=60., **{removed: None},
                )

        # Explicit course=None bypasses contact_outer.changed() inside contact_field.solve;
        # omitting course (default _UNSET) invokes contact_outer.changed() once.
        dummy_lease = SimpleNamespace(resize=lambda n: None)
        rec = dict(record1, opening=record0['opening'])
        with (mock.patch.object(contact_outer, 'changed', return_value=None) as spy_changed,
              mock.patch.object(contact_field, '_Case', side_effect=Refused('stop_after_changed'))):
            with self.assertRaisesRegex(Refused, 'stop_after_changed'):
                contact_field.solve(rec, prior=prof, since=1, top_m=60., turned=lambda f: 0.,
                                    inner=None, rock=None, patches=[], watch=None, lease=dummy_lease,
                                    cancel=None, course=None)
            self.assertEqual(spy_changed.call_count, 0)
            with self.assertRaisesRegex(Refused, 'stop_after_changed'):
                contact_field.solve(rec, prior=prof, since=1, top_m=60., turned=lambda f: 0.,
                                    inner=None, rock=None, patches=[], watch=None, lease=dummy_lease,
                                    cancel=None)
            self.assertEqual(spy_changed.call_count, 1)

    def test_later_trial_delegates_refusals_to_sheet_beyond_and_walls(self):
        from atlas_tectonics._private.integration.heat import contact_tiles

        record0, s0, faces, graph, index, home, contact = self._fixture()
        record1, s1 = dict(record0, age=1), self._fixture()[1]
        prof = self._profile(60.)
        cases = (
            (dict(prior_interiors=(s0,), prior_profile=prof, turns=(0., 0.), prior_travel=60.),
             record0, Q(0), 'BirthSheet'),
            (dict(prior_interiors=(), prior_profile=prof, turns=(0., 0.), prior_travel=60.),
             record1, Q(0), 'stage history'),
            (dict(prior_interiors=(s0,), prior_profile=prof, turns=(0.,), prior_travel=60.),
             record1, Q(0), 'turns must cover'),
            (dict(prior_interiors=(s0,), prior_profile=prof, turns=(), prior_travel=60.),
             record1, Q(0), 'turns must cover'),
            (dict(prior_interiors=(s0,), prior_profile=prof, turns=(0., -1e-5), prior_travel=60.),
             record1, Q(2, 100000), 'reverses across Y=0'),
            (dict(prior_interiors=(s0,), prior_profile=prof, turns=(0., 1e-5), prior_travel=60.),
             record1, Q(-1, 100000), 'retreats onto Y=0'),
        )
        for kwargs, rec, on, pattern in cases:
            trial = contact_tiles.LaterTrial(
                s1, (), lambda *_: ({}, {}), Q(100), None, None, plates='LR', **kwargs,
            )
            with self.subTest(pattern=pattern), self.assertRaisesRegex(Refused, pattern):
                trial.solve(rec, Q(30), on, contact, graph, index, home, faces, {})


class TrenchSinksReceiptSpan(unittest.TestCase):
    """Focused checks for the ReceiptSpan branch of trench_sinks."""

    @staticmethod
    def _q(value):
        frac = Q(value)
        return [hex(frac.numerator), hex(frac.denominator)]

    def _fixture(self):
        import json
        from atlas_shared.execution import budgets as R
        from atlas_tectonics.integration.geometry import volume as V
        from atlas_tectonics._private.integration.coupling.s8_layer import _STOCK_PREFIX

        budget = R.WorkBudget(64 * 1024 * 1024)
        box = V.CartesianCell((1, 0, -2), (4, 1, 2), budget=budget)
        layer = V.RadialLayer(1, 0, 10, budget=budget)
        prior = [dict(angular_velocity_rad_s=[self._q(0), self._q(0), self._q(1)],
                      duration_s=self._q(Q(1, 10)))]
        ray_a = dict(direction=[self._q(1), self._q(0), self._q(0)],
                     angular_velocity_rad_s=[self._q(0), self._q(0), self._q(0)],
                     prior_rotations=prior)
        ray_b = dict(direction=[self._q(0), self._q(0), self._q(1)],
                     angular_velocity_rad_s=[self._q(0), self._q(0), self._q(0)],
                     prior_rotations=prior)
        rec = dict(
            duration_s=self._q(10),
            voxel=box.record(),
            radial_layer=layer.record(),
            material_angular_velocity_rad_s=[self._q(0), self._q(0), self._q(Q(1, 20))],
            constraints=dict(
                edge=dict(kind='moving-ray-edge', rays=[ray_a, ray_b]),
                fixed=dict(kind='fixed-plane', normal=[self._q(0), self._q(0), self._q(1)], offset=self._q(0)),
            ),
            components=[dict(logical_cell_id='cell-1', constraints=[['edge', 1]])],
        )
        raw = json.dumps(rec, sort_keys=True, separators=(',', ':')).encode('utf-8')
        sup = SimpleNamespace(_json=raw, record=lambda: rec, _resource=budget)
        receipts = {
            'cert-1': dict(
                support_id='sup-1',
                logical_cell_id='cell-1',
                constraint_name='edge',
                extra_unused=dict(face=dict(ignored=True)),
            ),
            'cert-fixed': dict(
                support_id='sup-1',
                logical_cell_id='cell-1',
                constraint_name='fixed',
            ),
        }
        def stock(stock_id, *, plate='plate:L'):
            return dict(stock_id=stock_id, stock_lineage=dict(
                kind='declared-finite-trench-export', source_context=dict(plate_id=plate)))

        graph = dict(physical_measure_receipts=receipts, selected_finite_inventory_volumes=[
            stock('stock-9'), dict(stock_id='s0', stock_lineage=dict(kind='finite-basal-reservoir')),
            stock('s1', plate='plate:R'),
            stock('bare'), stock('prefixed'), stock('stock-1'),
        ])
        graph_bytes = json.dumps(graph, sort_keys=True, separators=(',', ':')).encode('utf-8')
        holder = SimpleNamespace(_json=graph_bytes, _resource=budget)
        row = dict(plates=('plate:L', 'plate:R'), layer=dict(opening=None))

        def exchange(cert, face_id, stock_id):
            return dict(
                physical_certificate_id=cert,
                face_id=face_id,
                physical_cell_id='pcell-1',
                stock_id=stock_id,
                direction='export',
                volume_m3=self._q(1),
            )

        return budget, sup, graph, holder, row, _STOCK_PREFIX, exchange

    def test_receipt_span_matches_dict_without_materializing(self):
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE
        from atlas_tectonics._private.integration.heat import contact_tiles

        budget, sup, graph, holder, row, _prefix, exchange = self._fixture()
        exchanges = [exchange('cert-1', 'face-1', 'stock-9')]
        expected = contact_tiles.trench_sinks(row, graph, exchanges, {'sup-1': sup}, budget, None)
        with LIVE.shared_read(holder):
            rec_graph = LIVE.open_record(holder)
            span = rec_graph['physical_measure_receipts']
            self.assertIsInstance(span, LIVE.ReceiptSpan)
            actual = contact_tiles.trench_sinks(row, rec_graph, exchanges, {'sup-1': sup}, budget, None)
            self.assertIsNone(span.full)
        import gc

        self.assertGreater(budget.reserved_bytes, 0)
        self.assertEqual(budget.reserved_bytes, budget.statistics()['categories'].get('s8-sink-cut', 0))
        self.assertEqual(len(actual), len(expected))
        for left, right in zip(expected, actual, strict=True):
            for key in ('kind', 'target', 'window', 'x_m', 'z_m'):
                self.assertEqual(left[key], right[key])
            self.assertEqual(left['section'](0.5), right['section'](0.5))
            self.assertAlmostEqual(right['section'](0.5)[3], math.cos(0.1), places=15)
        del expected, actual, left, right
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_receipt_span_selection_normalization_and_duplicate_cert(self):
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE
        from atlas_tectonics._private.integration.heat import contact_tiles

        budget, sup, _graph, holder, row, prefix, exchange = self._fixture()
        exchanges = [
            exchange('cert-fixed', 'face-ignored-kind', 's0'),
            exchange('cert-fixed', 'face-ignored-plate', 's1'),
            exchange('cert-1', 'face-a', 'bare'),
            exchange('cert-1', 'face-b', prefix + 'prefixed'),
        ]
        with LIVE.shared_read(holder):
            rec_graph = LIVE.open_record(holder)
            span = rec_graph['physical_measure_receipts']
            patches = contact_tiles.trench_sinks(row, rec_graph, exchanges, {'sup-1': sup}, budget, None)
            self.assertIsNone(span.full)
        import gc

        self.assertGreater(budget.reserved_bytes, 0)
        self.assertEqual(budget.reserved_bytes, budget.statistics()['categories'].get('s8-sink-cut', 0))
        self.assertEqual(
            [p['target'] for p in patches],
            [('face-a', 'pcell-1', prefix + 'bare'), ('face-b', 'pcell-1', prefix + 'prefixed')],
        )
        del patches
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_receipt_span_cancellation_is_polled_inside_read_object_members(self):
        from concurrent.futures import CancelledError
        from unittest import mock
        from atlas_tectonics._private.codecs import compact_restart_patch as codec
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE
        from atlas_tectonics._private.integration.heat import contact_tiles

        budget, sup, _graph, holder, row, _prefix, exchange = self._fixture()
        real_read = codec.read_object_members
        inside_read = False

        def wrap_read(*args, **kwargs):
            nonlocal inside_read
            inside_read = True
            try:
                return real_read(*args, **kwargs)
            finally:
                inside_read = False

        def cancel_inside_read():
            return inside_read

        with LIVE.shared_read(holder):
            rec_graph = LIVE.open_record(holder)
            span = rec_graph['physical_measure_receipts']
            span._ensure_spans({'face_intervals': [{'physical_certificate_id': 'cert-1'}]}, 'cert-1')
            with mock.patch.object(codec, 'read_object_members', side_effect=wrap_read):
                with self.assertRaises(CancelledError):
                    contact_tiles.trench_sinks(
                        row, rec_graph, [exchange('cert-1', 'face-1', 'stock-1')],
                        {'sup-1': sup}, budget, cancel_inside_read,
                    )
            self.assertIsNone(span.full)
        self.assertEqual(budget.reserved_bytes, 0)


class LaterSinks(unittest.TestCase):
    @staticmethod
    def windows(duration, spin, prior=()):
        from atlas_shared.execution.budgets import WorkBudget
        from atlas_tectonics._private.integration.heat.contact_tiles import posed_sink_windows
        from atlas_tectonics.integration.geometry import differential_geometry as D
        from atlas_tectonics.integration.geometry import volume as V
        from ..fixtures.shell_heat_fixtures import support

        budget = WorkBudget(1 << 28, max_predicate_work_units=1 << 40)
        rays = [dict(direction=D._store_vec(ray), angular_velocity_rad_s=D._store_vec((0, 0, spin)),
                     prior_rotations=D._history_record(prior)) for ray in ((1, 0, -2), (1, 0, 2))]
        issued, cell = support(V.CartesianCell((4, -3, -Q(41, 10)), (9, 3, 3), budget=budget),
                               V.RadialLayer(10, 0, 3, budget=budget),
                               dict(trench=dict(kind='moving-ray-edge', rays=rays)), (1,), budget,
                               duration=duration, spin=Q(1, 10))
        return posed_sink_windows(issued, dict(logical_cell_id=cell, constraint_name='trench'), 'out', budget)

    def test_the_second_half_of_a_steady_turn(self):
        spin = Q(-1, 10)
        whole, half = self.windows(2, spin), self.windows(1, spin, (((0, 0, spin), Q(1)),))
        # The rim passes a corner of the box in the second half.
        np.testing.assert_allclose([p['window'] for p in half],
                                   [(max(0., 2*a-1), 2*b-1) for a, b in (p['window'] for p in whole) if b > .5],
                                   rtol=0, atol=1e-13)
        self.assertGreater(len(half), 1)
        for f in (0., .3, .9):
            ring, *shell, cosine = half[0]['section'](f)
            expected, *same, other = whole[0]['section']((1+f)/2)
            self.assertEqual(shell, same)
            self.assertAlmostEqual(cosine, other, delta=1e-15)
            np.testing.assert_allclose(np.array(ring, float), np.array(expected, float), rtol=0, atol=1e-14)

    def test_a_turn_back_meets_the_same_corners(self):
        from atlas_tectonics._private.integration.heat.contact_tiles import _sink_windows

        box = (4, -3, -Q(41, 10)), (9, 3, 3), (1, 0, -2), (1, 0, 2), 49, 100
        on, back = _sink_windows(*box, -.1, -.1), _sink_windows(*box, -.2, .1)
        self.assertGreater(len(on), 1)
        np.testing.assert_allclose(back, [(1-b, 1-a) for a, b in reversed(on)], rtol=0, atol=1e-13)
