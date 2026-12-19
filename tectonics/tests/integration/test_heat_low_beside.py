"""Atlas-120: the direct heat step's LOW predictor computed by one child beside the high assembly."""
from fractions import Fraction as Q
import glob
import json
import os
from pathlib import Path
import sys
import tempfile
from types import MethodType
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
        beside, info, solves = self.step(2, observe=beside_stages.append)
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
        receipt = json.loads(json.dumps(dict(heat_first_pass=FP.report(), f13_paths=guard.record['f13_paths'],
            heat_workers_strict=True, observed_stages=[iv1_chain.FALLBACK_STAGE])))
        self.assertEqual(iv1_chain.check_pool(receipt, None)['direct_calls'], 1)
        iv1_chain.check_heat_record(receipt, 'interval')
        self.left_clean()

    def test_a_call_that_cannot_use_a_child_computes_low_itself(self):
        expected = self.step(1)[0]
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
            def admitted(pool, worker, facts, sent=None):
                problem = admit(pool, worker, facts, sent)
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


if __name__ == '__main__':
    unittest.main()
