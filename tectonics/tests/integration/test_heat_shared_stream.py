"""Heat workers' shared inputs by pipe (aiv343 IV2 worker start peak): the parent's booking and the meter's figures.

The booking of the queued shared frames is funded or refused (never unbooked), pool.stop() empties the outboxes,
and a call that fails returns the booking only after its workers are stopped. A meter refusal names its figures.
"""
from concurrent.futures import CancelledError
import queue
from types import SimpleNamespace
from unittest import TestCase, mock

from atlas_shared.execution import process_meter as METER
from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget

from atlas_tectonics._private.integration.heat import functionals_parallel as FP

FRAMES = (b'p'*4000, b'f'*3000)


class Booking(TestCase):
    def test_funded_until_released(self):
        budget = WorkBudget(1 << 20)
        with mock.patch.object(FP, '_shared', lambda prepared, ladder: iter(FRAMES)):
            lease = FP._book_shared(None, None, budget)
        self.assertEqual(budget.reserved_bytes, sum(map(len, FRAMES)))
        lease.__exit__(None, None, None)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_refused_is_raised_not_unbooked(self):
        with mock.patch.object(FP, '_shared', lambda prepared, ladder: iter(FRAMES)), \
                self.assertRaises(MemoryLimitError):
            FP._book_shared(None, None, WorkBudget(1000))


class _Meter:
    expected = 0

    def worker_stopped(self, pid):
        pass

    def unexpect_workers(self, left):
        pass


class Stop(TestCase):
    def test_stop_empties_every_outbox(self):
        workers = [SimpleNamespace(outbox=queue.SimpleQueue(), end=lambda psutil, wait: None) for _ in range(2)]
        for worker in workers:
            for frame in FRAMES:
                worker.outbox.put(frame)
        pool = SimpleNamespace(stopped=False, kept_base=None, affinity=[], workers=workers, started=[], allowances=0,
                               meter=_Meter(), psutil=None)
        FP._Pool.stop(pool, 0., quiet=True)
        for worker in workers:
            self.assertIsNone(worker.outbox.get_nowait())
            self.assertTrue(worker.outbox.empty())


class Unwind(TestCase):
    def test_a_failed_call_returns_the_booking_after_stop(self):
        events = []
        lease = mock.MagicMock()
        lease.__exit__.side_effect = lambda *a: events.append('released')
        pool = mock.Mock(stop=lambda wait, quiet: events.append('stopped') or [])

        def collect(*a, shared, **k):
            shared.append(lease)
            raise CancelledError('stopped in the shared stream')
        state = dict(FP._state, calls=[], totals=dict(FP._state['totals']))    # this call is not the process's own
        with mock.patch.object(FP, '_state', state), mock.patch.object(FP.METER, 'active', lambda *a: object()), \
                mock.patch('atlas_tectonics._private.integration.heat.check3_recording.reconstruction_entry',
                           lambda *a: None), \
                mock.patch.object(FP, 'workers', lambda budget, wanted: 2), \
                mock.patch.object(FP, '_to_reconstruct', lambda *a: 2), \
                mock.patch.object(FP, '_saved', lambda *a: None), \
                mock.patch.object(FP, '_kept', lambda *a: pool), \
                mock.patch.object(FP, '_collect', collect), \
                self.assertRaises(CancelledError):
            FP.reconstruct_faces(None, {}, ['a', 'b'], budget=WorkBudget(1 << 20), cancelled=None,
                                 certification_precisions=(64,), work=None, retain=None)
        self.assertEqual(events, ['stopped', 'released'])


class Refusal(TestCase):
    def test_the_error_names_its_figures(self):
        meter = SimpleNamespace(stages=[{'name': 'heat'}], resources=SimpleNamespace(MemoryLimitError=MemoryLimitError))
        with self.assertRaises(MemoryLimitError) as raised:
            METER.Meter._refuse(meter, test='a worker process started above its allowance',
                                worker_bytes=1, worker_peak_bytes=426999808, allowed_bytes=402653184)
        text = str(raised.exception)
        for part in ('started above its allowance', 'stage=heat', 'worker_peak_bytes=426999808',
                     'allowed_bytes=402653184'):
            self.assertIn(part, text)
        self.assertTrue(meter.failed)
