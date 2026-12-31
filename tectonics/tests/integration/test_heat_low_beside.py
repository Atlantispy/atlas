"""Atlas-120: the direct heat step's LOW predictor computed by one child beside the high assembly."""
from fractions import Fraction as Q
import glob
from contextlib import contextmanager
import json
import os
import struct
import subprocess
from pathlib import Path
import sys
import tempfile
import time
from types import MethodType, SimpleNamespace
import unittest
from unittest import mock

import psutil

from atlas_tectonics._private.integration.heat.forward_kernel import CancelledError
from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget, _drop_preserved_workspaces
from atlas_tectonics._private.integration.heat import continuation_guard as CG
from atlas_tectonics._private.integration.heat import forward_kernel as F
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics._private.integration.heat import heat_interval_spec as HIS

sys.path[:0] = [str(Path(__file__).resolve().parents[3]/'tools'), str(Path(__file__).resolve().parents[2])]
from tests.fixtures.heat_fixtures import heat_fixture as _fixture  # noqa: E402
from runs import iv1_chain  # noqa: E402

OLD, DT = [50.]+[37.5]*7, 2.**-12


def _children():
    pids = []
    for child in psutil.Process().children(recursive=True):
        try:
            cmdline = child.cmdline()
        except psutil.NoSuchProcess:        # it exited after the listing: nothing is left over
            continue
        except psutil.AccessDenied:
            if not child.is_running():
                continue
            raise
        if 'low-worker' in ' '.join(cmdline):
            pids.append(child.pid)
    return pids


def _folders():
    return set(glob.glob(os.path.join(tempfile.gettempdir(), 'atlas-heat-low-*')))


class LowBeside(unittest.TestCase):
    def setUp(self):
        self.fixture, self.budget = _fixture(2, Q(0)), WorkBudget(4 << 30)
        if not (F.METER.supported(self.budget) and F.METER.fits(self.budget)):
            self.skipTest('requires a supported heat process meter that fits the budget')
        self.addCleanup(FP.configure, workers=FP.configure())
        self.folders = _folders()
        for patch in (mock.patch.object(FP, 'LOW_MIN_CELLS', 1),
                      mock.patch.dict(os.environ, {'ATLAS_HEAT_WORKERS_STRICT': ''})):
            patch.start()
            self.addCleanup(patch.stop)

    def step(self, workers, budget=None, **options):
        """One direct step: its result record, its diagnostics and how many LOW solves this process counted."""
        _, geometry, capacity, walls, _ = self.fixture
        FP.configure(workers=workers)
        solves = F.LOW.report()['sparse_solves']
        with F.advance(geometry, OLD, capacity, DT, [0.]*len(OLD), walls, conductivity=1.,
                       absolute_residual_target=HIS.TARGET, budget=budget or self.budget, **options) as owner:
            result, info = owner.value
            found = json.dumps(result.record(), sort_keys=True, default=str), info
        return (*found, F.LOW.report()['sparse_solves']-solves)

    def left_clean(self, error=None):
        if error is not None:                  # a failed call's meter keeps its share until it is settled
            _drop_preserved_workspaces(error)
            self.assertTrue(F.METER.settle(self.budget, F.METER_POLICY))
        self.assertEqual((_children(), _folders()-self.folders, self.budget.reserved_bytes), ([], set(), 0))

    def test_beside_gives_the_inline_result_through_the_same_stages(self):
        inline_stages, beside_stages = [], []
        inline, inline_info, inline_solves = self.step(1, observe=inline_stages.append)
        shares, started = [], F.METER.Meter.worker_started

        def register(meter, pid, allowance=0):
            started(meter, pid, allowance)
            shares.append((allowance, meter.worker_share))
        with mock.patch.object(F.METER.Meter, 'worker_started', register):
            beside, info, solves = self.step(2, observe=beside_stages.append)
        # Its start estimate, charged before it is told to load its inputs.
        self.assertEqual(shares, [(FP.METER.CHILD_START+FP.METER.CHILD_MARGIN,)*2])
        self.assertEqual((inline_info['low_beside']['mode'], inline_info['low_beside']['reason']),
                         ('inline', 'one worker or one core'))
        self.assertEqual({name: info['low_beside'][name] for name in ('mode', 'admitted', 'consumed', 'reason')},
                         dict(mode='beside_process', admitted=True, consumed=True, reason=None))
        self.assertEqual((beside, beside_stages, solves, info['workers']), (inline, inline_stages, inline_solves, 1))
        self.assertIn('heat-low-predictor', beside_stages)
        self.left_clean()

    def test_the_issued_guard_record_passes_the_pool_check(self):
        _, geometry, capacity, walls, _ = self.fixture
        guard = object.__new__(CG.ContinuationGuard)
        guard.record, guard._check_interval, guard._next_check = {}, 1., 0.
        guard.abort_path = guard.path = Path(tempfile.gettempdir())/'atlas-heat-low-no-such-file'
        source, FP_workers = [0.]*len(OLD), 2
        FP.configure(workers=FP_workers)
        with mock.patch.dict(os.environ, {'ATLAS_HEAT_WORKERS_STRICT': '1'}), \
                F.advance(geometry, OLD, capacity, DT, source, walls, conductivity=1.,
                          absolute_residual_target=HIS.TARGET, budget=self.budget,
                          cancelled=HIS._Cancel(MethodType(CG.ContinuationGuard.check, guard)),
                          _issued_inputs=F._IssuedInputs((geometry, OLD, capacity, DT, source, walls, 1., HIS.TARGET,
                                                          self.budget))):
            pass
        row, = guard.record['f13_paths']
        self.assertEqual((row['route'], row['workers'], row['face_rows_reused'], row['low_beside']['admitted'],
                          row['low_beside']['consumed']), ('direct_hho_k2', 1, 0, True, True))
        self.assertIn(row['k_used'], range(5))
        self.assertEqual((row['inward']['arm'], row['inward']['factor']), ('issued_F', (4, 2, 96)))
        self.assertEqual((row['direct_coarse_solver']['route'], row['krylov_basis']), ('splu', dict(v='ram', z='none')))
        receipt = json.loads(json.dumps(dict(heat_first_pass=FP.report(), f13_paths=guard.record['f13_paths'],
            heat_workers_strict=True, observed_stages=[iv1_chain.FALLBACK_STAGE])))
        self.assertEqual(iv1_chain.check_pool(receipt, None)['direct_calls'], 1)
        iv1_chain.check_heat_record(receipt, 'interval')
        self.left_clean()

    def test_a_call_that_cannot_use_a_child_computes_low_itself(self):
        expected, info, _ = self.step(1)
        self.assertEqual(info['inward'], dict(arm='issued_F', active=4, solves=1, fallbacks=0, factor=(4, 2, 96),
                                              slow_bytes=0, oracle_source=None))
        used = psutil.Process().memory_info()
        # Room for the step's meter and no more, whatever this process already holds.
        tight = WorkBudget(min(self.budget.max_bytes, max(used.private, used.rss)+F.METER.MARGIN+(256 << 20)))
        for reason, patch, budget in (
                ('small mesh', mock.patch.object(FP, 'LOW_MIN_CELLS', FP.LOW_MIN_FACES), None),
                ('not a metered forward call', mock.patch.object(FP.METER, 'active', return_value=None), None),
                ('an assembly observer is bound', mock.patch.object(FP, '_observer_bound', return_value=True), None),
                ('no room on the ledger', mock.patch.object(FP, 'POLL', FP.POLL), tight),
                ('no free memory', mock.patch('atlas_shared.machine.resources_monitor.free_memory', return_value=0),
                 None)):
            with self.subTest(reason=reason), patch, mock.patch.object(FP._Pool, 'start') as start:
                record, info, _ = self.step(2, budget)
                self.assertEqual((record, info['low_beside']['mode'], info['low_beside']['reason'], start.called),
                                 (expected, 'inline', reason, False))
        self.assertEqual(tight.reserved_bytes, 0)
        self.left_clean()

    def test_a_worker_problem_is_recorded_and_low_computed_here_or_strict_raises(self):
        expected = self.step(1)[0]
        settings, admit, take = FP._settings, FP._Pool.admit, FP._LowBeside.take

        def after_admission(action):
            def admitted(pool, worker, facts, sent=None, **options):
                problem = admit(pool, worker, facts, sent, **options)
                if problem is None:
                    action(worker)
                return problem
            return mock.patch.object(FP._Pool, 'admit', admitted)

        def unreadable(side, *inputs):
            Path(side.result).write_bytes(b'short')
            return take(side, *inputs)

        def no_disk(*inputs, **options):
            raise OSError('no space')

        for reason, admitted, patches in (
                ('a worker is not set as this process is', False,
                 [mock.patch.object(FP, '_settings', lambda *a: dict(settings(*a), other=1))]),
                ('it was not ready in time', False, [mock.patch.object(FP, 'START_SECONDS', 0.)]),
                ('its inputs could not be written: OSError: no space', False, [mock.patch('tempfile.TemporaryDirectory', no_disk)]),
                ('it ended before it had finished', True, [after_admission(lambda worker: worker.process.kill())]),
                ('it stopped using processor time', True,
                 [after_admission(lambda worker: worker.real.suspend()), mock.patch.object(FP, 'STALL_LOOKS', 2),
                  mock.patch.object(FP, 'STALL_LOOK_SECONDS', .05)]),
                ('its result could not be read: error', True, [mock.patch.object(FP._LowBeside, 'take', unreadable)])):
            with self.subTest(reason=reason):
                for patch in patches:
                    patch.start()
                try:
                    record, info, _ = self.step(2)
                finally:
                    for patch in patches:
                        patch.stop()
                self.assertEqual((record, *(info['low_beside'][name] for name in ('mode', 'admitted', 'consumed'))),
                                 (expected, 'inline', admitted, False))
                self.assertIn(reason, info['low_beside']['reason'])
                self.left_clean()
        # An issued call gives its cells back, but keeps them until LOW is known, here too.
        _, geometry, capacity, walls, _ = self.fixture
        budget, source = self.budget, [0.]*len(OLD)
        with mock.patch.object(FP._LowBeside, 'take', unreadable), \
                F.advance(geometry, OLD, capacity, DT, source, walls, conductivity=1.,
                          absolute_residual_target=HIS.TARGET, budget=budget,
                          _issued_inputs=F._IssuedInputs((geometry, OLD, capacity, DT, source, walls, 1., HIS.TARGET,
                                                          budget))) as owner:
            result, info = owner.value
            self.assertEqual((json.dumps(result.record(), sort_keys=True, default=str), info['low_beside']['mode']),
                             (expected, 'inline'))
        self.assertIsNone(geometry._cells)
        self.fixture = _fixture(2, Q(0))
        with mock.patch.object(FP, 'START_SECONDS', 0.), mock.patch.dict(os.environ, {'ATLAS_HEAT_WORKERS_STRICT': '1'}):
            with self.assertRaisesRegex(RuntimeError, 'low-beside worker required') as raised:
                self.step(2)
        self.left_clean(raised.exception)

    def test_the_childs_own_memory_refusal_ends_the_call(self):
        with mock.patch.object(FP, 'WORKER_LEDGER', 1), mock.patch.object(F.LOW, 'solve', wraps=F.LOW.solve) as here:
            with self.assertRaisesRegex(MemoryLimitError, 'heat low-beside child') as raised:
                self.step(2)
        self.assertFalse(here.called)
        self.left_clean(raised.exception)

    def test_the_callers_own_guard_error_during_a_transfer_is_not_a_worker_problem(self):
        rows, reading = FP._rows, []

        def read(*inputs):
            reading.append(True)
            return rows(*inputs)

        def guard():
            if reading:
                reading.pop()                  # once: swallowed, the call would go on and return
                raise PermissionError('guard file')
            return False

        with mock.patch.object(FP, '_rows', read), mock.patch.object(F.LOW, 'solve', wraps=F.LOW.solve) as here:
            with self.assertRaisesRegex(PermissionError, 'guard file') as raised:
                self.step(2, cancelled=guard)
        self.assertFalse(here.called)
        self.left_clean(raised.exception)

    def test_a_stop_after_the_child_is_admitted_is_final(self):
        low = F.LOW.solve
        for error in (CancelledError('stop'), MemoryLimitError('over')):
            sides = []

            def beside(*inputs, real=FP.low_beside, sides=sides):
                sides.append(real(*inputs))
                return sides[0]

            def stop(error=error, sides=sides):
                if sides and sides[0].worker.admitted:
                    raise error
                return False

            with self.subTest(error=type(error).__name__), mock.patch.object(FP, 'low_beside', beside), \
                    mock.patch.object(F.LOW, 'solve', wraps=low) as here:
                with self.assertRaises(type(error)) as raised:
                    self.step(2, cancelled=stop)
                self.assertEqual((here.called, sides[0].record['consumed']), (False, False))
                self.left_clean(raised.exception)

    def test_put_rows_declares_meter_burst_for_head_and_oversized_row_before_dump(self):
        from atlas_shared.execution import process_meter as METER
        from atlas_tectonics._private.integration.heat.meter_policy import HEAT
        events, orig_dump, orig_burst = [], FP._dump, METER.burst
        head = [dict(k=Q(1), old=[1.] * 32, capacity=[2.] * 32, dt=Q(1, 2),
                     source=[0.] * 32, target=Q(1, 10**11), geometry_id='g')]
        huge = [((0,), ((Q((1 << 18000) + 1, (1 << 18000) + 3),) * 3,), (Q(1),))]

        @contextmanager
        def spy_burst(budget, count):
            events.append(('burst_enter', count))
            with orig_burst(budget, count):
                yield
            events.append(('burst_exit', count))

        def spy_dump(value):
            encoded = orig_dump(value)
            events.append(('dump', value[0], len(encoded)))
            return encoded

        meter = METER.open(self.budget, HEAT)
        self.assertIsNotNone(meter)
        try:
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / 'metered.bin'
                with (mock.patch.object(FP, 'LOW_FRAME_BYTES', 4096),
                      mock.patch.object(METER, 'burst', spy_burst),
                      mock.patch.object(FP, '_dump', spy_dump)):
                    with out.open('wb') as stream:
                        FP._put_rows(stream, 'head', head, lambda: None, budget=self.budget)
                        FP._put_rows(stream, 'cells', huge, lambda: None, budget=self.budget)
                self.assertEqual([e[0] for e in events],
                                 ['burst_enter', 'dump', 'burst_exit', 'burst_enter', 'dump', 'burst_exit'])
                self.assertGreaterEqual(events[0][1], FP.RESULT_SCALE * events[1][2])
                self.assertGreaterEqual(events[3][1], FP.RESULT_SCALE * events[4][2])
                self.assertEqual(meter.bursts, [])
                self.assertEqual(FP._rows(out, lambda: None)['head'], head)
                self.assertEqual(FP._rows(out, lambda: None, budget=self.budget)['cells'], huge)

            # Burst refusal stops BEFORE _dump allocates and propagates MemoryLimitError outside _LowFile.
            events.clear()
            with tempfile.TemporaryDirectory() as td:
                out = Path(td) / 'refused.bin'
                with (mock.patch.object(METER, 'burst', side_effect=MemoryLimitError('burst refused')),
                      mock.patch.object(FP, '_dump', spy_dump),
                      self.assertRaises(MemoryLimitError)):
                    with out.open('wb') as stream:
                        FP._put_rows(stream, 'cells', huge, lambda: None, budget=self.budget)
                self.assertEqual(events, [])
        finally:
            METER.finish(meter)
        self.assertEqual(self.budget.reserved_bytes, 0)


class PutRows(unittest.TestCase):
    def test_put_rows_presizes_skewed_frames_and_frees_rejected_buffer(self):
        # Row 0 is tiny while later rows pack multi-kilobyte rationals and exceed the frame cap.
        tiny = ((0, 1), ((Q(1, 3), Q(2, 5), Q(3, 7)),), (Q(1, 11),))
        large = ((2, 3), ((Q((1 << 18000) + 1, (1 << 18000) + 3),) * 3,), (Q((1 << 18000) + 5, 7),))
        rows = [tiny, tiny, tiny, large, tiny, large, tiny]
        dumped, check_data = [], []
        orig_dump = FP._dump

        def tracked_dump(value):
            encoded = orig_dump(value)
            dumped.append(len(encoded))
            return encoded

        def check():
            check_data.append(sys._getframe(1).f_locals.get('data'))

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'rows.bin'
            with mock.patch.object(FP, 'LOW_FRAME_BYTES', 4096), mock.patch.object(FP, '_dump', tracked_dump):
                with out.open('wb') as stream:
                    FP._put_rows(stream, 'cells', rows, check)
            self.assertEqual(len(dumped), 5)             # [tiny*3], [large], [tiny], [large], [tiny] — 0 halving retries
            self.assertEqual(check_data, [None] * 5)
            frame_sizes = []
            with out.open('rb') as stream:
                while hdr := stream.read(8):
                    frame_sizes.append(struct.unpack('>Q', hdr)[0])
                    stream.seek(frame_sizes[-1], 1)
            self.assertEqual(frame_sizes, dumped)
            self.assertLessEqual(frame_sizes[0], 4096)
            self.assertGreater(frame_sizes[1], 4096)     # single oversized row written alone
            self.assertEqual(FP._rows(out, lambda: None)['cells'], rows)

        # Forced fallback retry (when _row_bytes is mocked tiny) clears rejected data before check() runs.
        retry_dumped, retry_data = [], []

        def retry_dump(value):
            encoded = orig_dump(value)
            retry_dumped.append(len(encoded))
            return encoded

        def retry_check():
            retry_data.append(sys._getframe(1).f_locals.get('data'))

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'retry.bin'
            with (mock.patch.object(FP, 'LOW_FRAME_BYTES', 4096),
                  mock.patch.object(FP, '_row_bytes', return_value=16),
                  mock.patch.object(FP, '_dump', retry_dump)):
                with out.open('wb') as stream:
                    FP._put_rows(stream, 'cells', [large, large], retry_check)
            self.assertEqual(len(retry_dumped), 3)       # [large, large] rejected -> [large], [large]
            self.assertEqual(retry_data, [None] * 3)
            self.assertEqual(FP._rows(out, lambda: None)['cells'], [large, large])

    def test_dump_reduces_fractions_without_gcd_and_preserves_gmpy2_from_binary(self):
        import subprocess
        big = (1 << 18000) + 1
        samples = [Q(0), Q(1), Q(-1), Q(-128), Q(128), Q(-(1 << 200), (1 << 200) + 5), Q(big, big + 2)]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / 'fractions.bin'
            with out.open('wb') as stream:
                FP._put_rows(stream, 'residual_exact', samples, lambda: None)
            orig_coprime = Q._from_coprime_ints
            with (mock.patch('math.gcd', side_effect=AssertionError('unexpected gcd on load')),
                  mock.patch.object(Q, '_from_coprime_ints', wraps=orig_coprime) as spy):
                decoded = FP._rows(out, lambda: None)['residual_exact']
            self.assertEqual(decoded, samples)
            self.assertEqual(spy.call_count, len(samples))
            for value in decoded:
                self.assertIs(type(value), Q)
                self.assertIs(type(value.numerator), int)
                self.assertIs(type(value.denominator), int)
        # Cached bound classmethod is memoized once per frame rather than repeated per row.
        raw = FP._dump(('energy', samples))
        self.assertEqual(raw.count(b'_from_coprime_ints'), 1)
        # Verify gmpy2.mpq still dispatches via copyreg -> from_binary even when gmpy2 loads AFTER FP.
        from atlas_tectonics._exact_runtime import selected
        if selected.library() is None:
            return
        script = (
            'import pickle, sys; '
            'from fractions import Fraction; '
            'from atlas_tectonics._private.integration.heat import functionals_parallel as FP; '
            'assert "gmpy2" not in sys.modules; '
            'import gmpy2; '
            'q = gmpy2.mpq(-3, 5); '
            'f = Fraction(-7, 11); '
            'raw = FP._dump(("conductances", [q, f])); '
            'assert b"from_binary" in raw and b"_from_coprime_ints" in raw; '
            'name, vals = pickle.loads(raw); '
            'assert name == "conductances" and vals == [q, f] and type(vals[0]) is gmpy2.mpq; '
            'assert type(vals[1]) is Fraction and type(vals[1].numerator) is int and type(vals[1].denominator) is int'
        )
        done = subprocess.run([sys.executable, '-B', '-c', script], check=False, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


class LowConductances(unittest.TestCase):
    def test_low_worker_emits_binary64_conductances_and_keeps_exact_solve(self):
        import decimal
        import io
        import numpy as np
        from atlas_tectonics._exact_runtime import selected
        from atlas_tectonics._private.integration.heat import low_geometry_kernel, low_solver_kernel

        lib = selected.library()
        q_type = Q if lib is None else lib.mpq
        exact = [q_type(0), q_type(1, 3), q_type((1 << 53) + 1, 1), q_type(3, 2**1076),
                 q_type((1 << 2000) + 1, (1 << 2000) + 3), q_type(1 << 1024, 1)]
        prepared = dict(boundary={}, rows=[dict(conductance=val) for val in exact])
        seen_solve = []

        @contextmanager
        def fake_solve(prep, *_args, **_kwargs):
            seen_solve.extend(row['conductance'] for row in prep['rows'])
            yield SimpleNamespace(value=dict(
                residual_exact=[Q(0)], temperature=np.zeros(4), energy=[Q(0)], faces=[]))

        with tempfile.TemporaryDirectory() as td:
            inputs, result = Path(td)/'inputs', Path(td)/'result'
            with inputs.open('wb') as stream:
                FP._put_rows(stream, 'head', [dict(
                    k=1., old=[0.]*4, capacity=[1.]*4, dt=DT, source=[0.]*4,
                    target=HIS.TARGET, geometry_id='g', closed=frozenset())], lambda: None)
                for name, rows in (('face_ids', ['f0']), ('incidence', [[(0, 1)]]),
                                   ('cells', [((0,), ((1., 0., 0.),), (1.,))])):
                    FP._put_rows(stream, name, rows, lambda: None)
            hello = dict(clone=FP._clone(), shared=FP._shared_root(), caller=os.getpid(),
                         context=decimal.getcontext().copy(), settings=FP._settings(),
                         ledger=FP.WORKER_LEDGER, inputs=str(inputs), result=str(result))
            in_buf = io.BytesIO(FP._pack(('hello', hello)) + FP._pack(('go',)))
            out_buf = io.BytesIO()
            with (decimal.localcontext(),
                  mock.patch.object(FP.threading, 'Thread'),
                  mock.patch.object(sys, 'stdin', SimpleNamespace(buffer=in_buf)),
                  mock.patch.object(sys, 'stdout', SimpleNamespace(buffer=out_buf)),
                  mock.patch.object(sys, 'path', list(sys.path)),
                  mock.patch.object(low_geometry_kernel, 'prepare_geometry', return_value=prepared),
                  mock.patch.object(low_solver_kernel, 'solve', fake_solve)):
                self.assertEqual(FP._low_worker(), 0)
            out_buf.seek(0)
            self.assertEqual(FP._unpack(FP._receive(out_buf))[0][0], 'ready')
            self.assertEqual(FP._unpack(FP._receive(out_buf))[0][0], 'done')
            emitted = FP._rows(result, lambda: None)['conductances']

        self.assertEqual([(type(v), v) for v in seen_solve], [(q_type, v) for v in exact])
        self.assertEqual([type(v) for v in emitted[:5]], [float]*5)
        self.assertEqual([v.hex() for v in emitted[:5]], [float(v).hex() for v in exact[:5]])
        self.assertIs(type(emitted[5]), q_type)
        self.assertEqual(emitted[5], exact[5])

        if lib is None:
            return
        from atlas_tectonics._private.integration.heat import hho_k2_finish as inward
        faces = [(0, 1, 0), (0, 2, 0), (1, 3, 0), (2, 3, 0), (0, None, 0)]
        got = inward._Laplacian(4, faces, emitted[:5], DT, lambda: None, None, WorkBudget(1 << 20))
        want = inward._Laplacian(4, faces, exact[:5], DT, lambda: None, None, WorkBudget(1 << 20))
        self.assertEqual(got.edges, want.edges)
        for attr in ('indptr', 'indices', 'data'):
            self.assertTrue(np.array_equal(getattr(got.matrix, attr), getattr(want.matrix, attr)))
        for attr in ('diag', 'labels', 'floating'):
            self.assertTrue(np.array_equal(getattr(got, attr), getattr(want, attr)))

        budget = WorkBudget(1 << 30)
        owner, info = inward.finish(
            [300.], [1.], 1., [0.], {'a': ('temperature', 300.)}, [300.], [(0, None, 0)],
            [emitted[5]], [300.], [0.], ['a'], low_residual=[0.], target=HIS.TARGET, budget=budget)
        with owner:
            self.assertEqual(info['arm'], 'passthrough')
            self.assertTrue(owner.value.record()['exact_bounds_pass'])
        self.assertEqual(budget.reserved_bytes, 0)


class LowAdmission(unittest.TestCase):
    def test_iv2_sized_mesh_books_calibrated_item_bytes_and_refuses_short_ledger(self):
        # An IV2-sized mesh (1,224 cells, 28,130 faces) must cover the measured worker peak plus CHILD_MARGIN.
        from atlas_shared.machine import resources_gate as RG
        geom = SimpleNamespace(_cells=[()] * 1224, _face_ids=[0] * 28130, _incidence=[])
        meter = mock.Mock(categories=None, failed=False)
        expected = FP.LOW_CHILD_BYTES + 40_960 * (1224 + 28130) + FP.METER.CHILD_MARGIN
        os_need = FP.LOW_CALLER_BYTES + expected + RG.LAUNCHER_BYTES + RG.RESERVE_BYTES + RG.FLOOR_BYTES

        def start(budget):
            side = FP._LowBeside()
            reason = side.start(geom, 1., {}, [], [], 1., [], Q(1, 10**11), budget, lambda: None)
            return reason, side.record

        with (mock.patch.object(FP.METER, 'active', return_value=meter),
              mock.patch.object(FP, 'starting', return_value=2),
              mock.patch.object(FP, '_observer_bound', return_value=False),
              mock.patch('os.cpu_count', return_value=4),
              mock.patch('atlas_shared.machine.resources_monitor.free_memory',
                         return_value=os_need - 1) as free_mock):
            reason, record = start(WorkBudget(16 << 30))
            self.assertEqual(reason, 'no free memory')
            self.assertEqual((record['free_memory_bytes'], record['needed_bytes']), (os_need - 1, os_need))
            self.assertGreaterEqual(expected, 1_035_542_528)   # dev587 worker, saved IV2 mesh: 901,324,800 held + 134,217,728 margin
            self.assertEqual(free_mock.call_count, 1)
            tight = WorkBudget(FP.LOW_CALLER_BYTES + expected + FP.LEDGER_HEADROOM - 1)
            reason, record = start(tight)
            self.assertEqual(reason, 'no room on the ledger')
            self.assertEqual((record['free_memory_bytes'], record['needed_bytes']),
                             (None, FP.LOW_CALLER_BYTES + expected + FP.LEDGER_HEADROOM))
            self.assertEqual(free_mock.call_count, 1)


class WorkerAllowance(unittest.TestCase):
    def grow(self, allowance, code):
        """Read a real worker, let it run ``code`` with no reading between, then read it again."""
        budget = WorkBudget(4 << 30)
        if not (F.METER.supported(budget) and F.METER.fits(budget)):
            self.skipTest('requires a supported heat process meter that fits the budget')
        script = (
            'import os, sys\n'
            'print(os.getpid(), flush=True)\n'
            "if sys.stdin.readline() != 'go\\n':\n"
            '    raise SystemExit(0)\n'
            f'{code}\n'
            'print("grown", flush=True)\n'
            'sys.stdin.readline()'
        )
        with F.METER.scope(budget, F.METER_POLICY, frozenset(), 'worker-allowance') as meter:
            meter.expect_workers(1)
            child = subprocess.Popen([sys.executable, '-S', '-c', script], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            pid = None
            try:
                pid = int(child.stdout.readline())
                meter.worker_started(pid, allowance)
                before = meter.worker_share
                child.stdin.write(b'go\n')
                child.stdin.flush()
                self.assertEqual(child.stdout.readline().strip(), b'grown')
                try:
                    meter.read()
                except MemoryLimitError:
                    pass
                return before, dict(meter.refusal or {}, pid=pid)
            finally:
                child.communicate()
                registered = None if pid is None else meter.children.get(pid)
                if registered is not None:
                    # Windows venv stubs and post-exit handle teardown can leave the worker running briefly.
                    worker = registered['process']
                    deadline = time.monotonic() + 5.
                    while worker.is_running() and time.monotonic() < deadline:
                        time.sleep(.005)
                    meter.worker_stopped(pid)
                meter.failed = False

    def test_a_declared_worker_may_grow_to_its_allowance_and_no_further(self):
        kept, returned = 'data = bytearray(b"x")*(170 << 20)', 'data = bytearray(b"x")*(170 << 20); del data'
        for code, test in ((kept, 'rose'), (returned, 'peaked')):
            with self.subTest(test=test):
                _, refusal = self.grow(0, code)
                self.assertIn(test, refusal['test'])
                self.assertEqual(refusal['worker_pid'], refusal['pid'])
                self.assertGreater(refusal['seconds_since_last_reading'], 0)
                share, refusal = self.grow(384 << 20, code)
                self.assertEqual((share, refusal.get('test')), (384 << 20, None))
                _, refusal = self.grow(384 << 20, code.replace('170', '400'))
                self.assertIn(test, refusal['test'])


class GeometryCellRelease(unittest.TestCase):
    def test_direct_releases_geometry_cells_only_when_issued(self):
        from atlas_tectonics._private.integration.heat import hho_k2_solver as high
        from atlas_tectonics.integration.heat.mimetic_heat import MimeticGeometry

        fixture = _fixture(2, Q(0))
        record, _, capacity, walls, _ = fixture
        budget = WorkBudget(4 << 30)
        src = [0.] * 8
        # Non-issued call preserves reusable geometry._cells.
        geom_keep = MimeticGeometry(record, budget=budget)
        self.assertEqual(geom_keep.cell_count, 8)
        with F.advance(geom_keep, OLD, capacity, DT, src, walls, conductivity=1.,
                       absolute_residual_target=HIS.TARGET, budget=budget):
            pass
        self.assertIsNotNone(geom_keep._cells)
        self.assertEqual(geom_keep.cell_count, 8)
        del geom_keep

        # Issued serial fallback (workers=1) keeps _cells through prepare_low, then releases and shrinks lease.
        geom_serial = MimeticGeometry(record, budget=budget)
        before_serial = budget.reserved_bytes
        prev_workers = FP.configure(workers=1)
        try:
            issued_serial = F._IssuedInputs((geom_serial, OLD, capacity, DT, src, walls, 1., HIS.TARGET, budget))
            with F.advance(geom_serial, OLD, capacity, DT, src, walls, conductivity=1.,
                           absolute_residual_target=HIS.TARGET, budget=budget, _issued_inputs=issued_serial):
                pass
        finally:
            FP.configure(workers=prev_workers)
        self.assertIsNone(geom_serial._cells)
        self.assertEqual(geom_serial.cell_count, 8)
        self.assertLess(budget.reserved_bytes, before_serial)
        del geom_serial

        # A strict issued beside path releases _cells BEFORE high.prepare runs (before the heat solve peak).
        geom_beside = MimeticGeometry(record, budget=budget)
        seen_cells_at_prepare = []
        orig_prepare = high.prepare

        def spy_prepare(*args, geom=geom_beside, **kwargs):
            seen_cells_at_prepare.append(geom._cells)
            return orig_prepare(*args, **kwargs)

        if F.METER.supported(budget) and F.METER.fits(budget):
            prev_workers = FP.configure(workers=2)
            try:
                issued_beside = F._IssuedInputs((geom_beside, OLD, capacity, DT, src, walls, 1., HIS.TARGET, budget))
                with (mock.patch.object(FP, 'LOW_MIN_CELLS', 1),
                      mock.patch.dict(os.environ, {'ATLAS_HEAT_WORKERS_STRICT': '1'}),
                      mock.patch.object(high, 'prepare', spy_prepare)):
                    with F.advance(geom_beside, OLD, capacity, DT, src, walls, conductivity=1.,
                                   absolute_residual_target=HIS.TARGET, budget=budget,
                                   _issued_inputs=issued_beside) as solved:
                        _, info = solved.value
                if info['low_beside']['consumed']:
                    self.assertEqual(seen_cells_at_prepare, [None])
                self.assertIsNone(geom_beside._cells)
                self.assertEqual(geom_beside.cell_count, 8)
            finally:
                FP.configure(workers=prev_workers)

    def test_release_cells_over_meter_margin_uses_burst(self):
        from atlas_shared.execution import process_meter as METER
        from atlas_shared.execution.budgets import _ResizableLease
        from atlas_tectonics._private.integration.heat.meter_policy import HEAT
        from atlas_tectonics.integration.heat.mimetic_heat import MimeticGeometry

        budget = WorkBudget(4 << 30)
        if not (METER.supported(budget) and METER.fits(budget)):
            self.skipTest('requires a supported heat process meter that fits the budget')
        meter = METER.open(budget, HEAT)
        self.assertIsNotNone(meter)
        try:
            drop = 320 << 20                       # exceeds the 256 MiB meter margin without shrinking RSS
            kept = 1 << 20
            with _ResizableLease(budget, category='mimetic-heat-retained') as live:
                live.resize(kept + drop)
                meter.read()
                geom = object.__new__(MimeticGeometry)
                geom._cells = ((),)
                geom._cell_count = 1
                geom._cells_lease = (live, kept)
                bursts = []
                orig_burst = METER.burst

                @contextmanager
                def spy_burst(b, count):
                    bursts.append(count)
                    with orig_burst(b, count):
                        yield

                with mock.patch.object(METER, 'burst', spy_burst):
                    geom._release_cells()
                meter.read()
                self.assertEqual(bursts, [drop])
                self.assertIsNone(geom._cells)
                self.assertEqual(live.count, kept)
        finally:
            METER.finish(meter)
        self.assertEqual(budget.reserved_bytes, 0)


if __name__ == '__main__':
    unittest.main()
