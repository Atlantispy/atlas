"""R-11: the planner books each request the parent ran itself, with its seconds, under the reason that stood."""
from collections import deque
from fractions import Fraction as Q
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from atlas_shared.execution.schedule import Schedule
from atlas_shared.machine import resources_monitor as MON
from atlas_tectonics.integration import resources as R
from atlas_shared.execution import budgets as BUDGETS
from atlas_tectonics.integration.parallel import dispatch as D
from atlas_tectonics.integration.parallel.binding import OwnedBatchDispatch, VOLUME_SCHEMA
from atlas_tectonics.integration.parallel.initial_parallel import InitialParallelSession
from atlas_shared.execution.owner import RevocableOwner
from atlas_tectonics.integration.parallel.results import FitWitness, SlotLease


def _schedule():
    return Schedule(session=None, estimate=lambda label: None, beyond=lambda: 0, workers=2,
                    batch_seconds=1.0, batch_jobs=8, horizon=8, minimum_seconds=0.0, benefit_ratio=1.0,
                    timeout_seconds=60.0)


class _Busy:
    """A session whose every worker is busy: advance leaves its loop at once."""
    batches, log, seconds = [], [], {}

    def check(self):
        return True

    def running(self):
        return 2


class ParentReasons(unittest.TestCase):
    def test_never_offered_and_no_observations(self):
        schedule = _schedule()
        schedule.unlisted()
        schedule.ran(2.0)
        schedule.offer('job', 0.0, 'class')
        schedule.advance()
        schedule.reached()
        schedule.ran(1.5)
        report = schedule.report()
        self.assertEqual(report['parent_reasons'],
                         {'never offered': [1, 2.0], 'no compatible observations': [1, 1.5]})
        self.assertEqual(sum(seconds for _, seconds in report['parent_reasons'].values()), 3.5)
        self.assertEqual(report['reasons'], {'no compatible observations': 1})
        self.assertIsNone(report['stopped'])

    def test_every_worker_busy(self):
        schedule = _schedule()
        schedule.session = _Busy()
        schedule.offer('job', 0.0, 'class')
        schedule.advance()
        schedule.reached()
        schedule.ran(1.0)
        report = schedule.report()
        self.assertEqual(report['parent_reasons'], {'every worker busy': [1, 1.0]})
        self.assertIsNone(report['stopped'])


class _HandbackSession:
    """Minimal handback session double for scheduler calibration, trimming and post-stop settlement."""

    def __init__(self, *, workers=2, batch_seconds=20.0):
        self.workers, self.batch_seconds = workers, batch_seconds
        self.batches, self.log, self.launched, self._timings = [], [], [], []
        self.handbacks, self.returned = deque(), set()
        self.seconds = {'launch': 0.0, 'receive': 0.0, 'adopt': 0.0, 'waited': 0.0, 'recycle': 0.0}
        self.stats = {'refused': 0, 'returned': 0, 'adopted': 0, 'declined': 0}
        self.on_wait = self.on_finish = None
        self._active, self._next = True, 0

    def check(self):
        return self._active

    def active(self):
        return self._active

    def ended(self):
        return 'session ended', None

    def running(self):
        return sum(1 for batch in self.batches if not batch['done'])

    def done(self, batch):
        return batch['done']

    def can_hold_batch(self):
        return True

    def take_handbacks(self):
        cuts = list(self.handbacks)
        self.handbacks.clear()
        return cuts

    def take_timings(self):
        rows = list(self._timings)
        self._timings.clear()
        return rows

    def discard_returned(self, token):
        self.returned.discard(token)

    def retire(self, batch):
        self.batches = [item for item in self.batches if item is not batch]

    def launch(self, jobs, timeout):
        index = self._next
        self._next += 1
        tokens = [f'tok-{index}-{offset}' for offset in range(len(jobs))]
        batch = dict(index=index, jobs=list(jobs), tokens=tokens, left=len(jobs),
                     done=False, timeout=timeout, schedule=None)
        self.batches.append(batch)
        self.launched.append(batch)
        return batch

    def receive(self, batch, *, body_seconds, cut_at=None):
        batch['done'] = True
        held, rows = batch['schedule']
        returned = 0
        if cut_at is not None:
            for token in batch['tokens'][cut_at:]:
                self.returned.add(token)
                batch['left'] -= 1
                returned += 1
            self.stats['returned'] += returned
            self.handbacks.append((held, rows[cut_at - 1][1], rows[cut_at:]))
        batch['_body'] = body_seconds
        batch['_returned'] = returned
        self._timings.append(dict(index=batch['index'], body_seconds=body_seconds,
                                  total_seconds=body_seconds + 0.05, peak_rss=64 << 20,
                                  start_seconds=0.05, receive_seconds=0.01, returned=returned))

    def finish(self, batch, *, waited_seconds=0.0, avoided_seconds=0.0, overhead_seconds=0.05):
        batch['left'] = 0
        self.batches = [item for item in self.batches if item is not batch]
        row = dict(index=batch['index'], body_seconds=batch.get('_body', 0.0),
                   total_seconds=batch.get('_body', 0.0) + 0.05, peak_rss=64 << 20,
                   start_seconds=0.05, receive_seconds=0.01, waited_seconds=waited_seconds,
                   avoided_seconds=avoided_seconds, overhead_seconds=overhead_seconds,
                   returned=batch.get('_returned', 0))
        self.log.append(row)
        if self.on_finish is not None:
            self.on_finish(row)


class HandbackScheduleTests(unittest.TestCase):
    def setUp(self):
        MON._run.clear()
        MON._unsaved.clear()

    def tearDown(self):
        MON._run.clear()
        MON._unsaved.clear()

    def test_early_wave1_calibration_and_calibrated_frontier_trim(self):
        now = [0.0]
        session = _HandbackSession(workers=2, batch_seconds=20.0)
        per_job = 0.26 / 512.0
        schedule = Schedule(
            session=lambda: session, estimate=lambda label: (per_job, 1.25 * per_job),
            beyond=lambda: 0, workers=2, batch_seconds=20.0, batch_jobs=512, horizon=4096,
            minimum_seconds=0.5, benefit_ratio=1.0, timeout_seconds=1800.0,
            family='test_handback_cal', cutoff_seconds=20.0, clock=lambda: now[0],
        )
        for index in range(2500):
            schedule.offer(('job', index), 0.0, 'cls')
        schedule.advance()
        first = session.launched[0]
        self.assertEqual(len(first['jobs']), 512)
        now[0] = 25.0
        session.receive(first, body_seconds=25.0, cut_at=11)
        schedule.advance()
        self.assertEqual(schedule.scale, 32.0)

        # The parent keeps only the owed rows no worker could return first; the next goes out alone.
        session2 = _HandbackSession(workers=2, batch_seconds=20.0)
        schedule2 = Schedule(
            session=lambda: session2, estimate=lambda label: (1.0, 1.25),
            beyond=lambda: 0, workers=2, batch_seconds=20.0, batch_jobs=32, horizon=256,
            minimum_seconds=0.1, benefit_ratio=1.0, timeout_seconds=60.0,
            family='test_handback_trim', cutoff_seconds=20.0, clock=lambda: now[0],
        )
        schedule2._times.add(('test_handback_trim', 'new', 'start'), 0.5)
        schedule2._times.add(('test_handback_trim', 'new', 'hand'), 0.2)
        schedule2._times.add(('test_handback_trim', 'worker', 'slowdown'), 1.0)
        for index in range(120):
            schedule2.offer(('job', index), 0.1, 'cls')
        schedule2.advance()
        batch0 = session2.launched[0]
        first_pos = schedule2._spans[batch0['index']]['first']
        while schedule2.position <= first_pos + 2:
            schedule2.reached()
            schedule2.ran(1.0)
        session2.receive(batch0, body_seconds=3.0, cut_at=3)
        session2.finish(batch0)
        schedule2._cuts(session2)
        schedule2._retire_passed(session2)
        schedule2._later(session2, False, 0)
        self.assertIsNotNone(schedule2._again)
        owed = len(schedule2.pending)
        self.assertFalse(schedule2._dispatch_pending(session2))    # both workers are busy again
        self.assertEqual(len(session2.launched[-1]['jobs']), 1)
        self.assertLess(len(schedule2.pending), owed)

    def test_post_stop_negative_settlement_preserves_stop_reason_and_detail(self):
        now = [0.0]
        session = _HandbackSession(workers=2, batch_seconds=20.0)
        schedule = Schedule(
            session=lambda: session, estimate=lambda label: (1.0, 1.25),
            beyond=lambda: 0, workers=2, batch_seconds=20.0, batch_jobs=8, horizon=256,
            minimum_seconds=0.1, benefit_ratio=1.0, timeout_seconds=60.0,
            family='test_handback_stop', cutoff_seconds=20.0, clock=lambda: now[0],
        )
        for index in range(100):
            schedule.offer(('job', index), 0.0, 'cls')
        schedule.advance()
        batch0, batch1 = session.launched[0], session.launched[1]
        schedule._stop('timing binding changed', 'runtime changed')
        for batch in (batch0, batch1):
            session.receive(batch, body_seconds=1.0)
            session.finish(batch, waited_seconds=3.0, avoided_seconds=1.0, overhead_seconds=1.0)
        last_pos = schedule._spans[batch1['index']]['last']
        while schedule.position <= last_pos + 1:
            schedule.reached()
            schedule.ran(0.1)
        schedule._plans[99] = (1.0, 0.0, 0.0, 1.0)
        schedule._ready.append((99, None, (1.0, 3.0, 1.0, 1.0, False)))
        schedule.advance()
        report = schedule.report()
        self.assertEqual(report['finished'], 2)
        self.assertEqual(schedule.totals['judged'], 3)
        self.assertEqual(report['stopped'], 'timing binding changed')
        self.assertEqual(report['reason'], 'timing binding changed')
        self.assertEqual(report['detail'], 'runtime changed')
        self.assertFalse(report['paused'])


class _FakeFuture:
    def __init__(self, payload=b'{}', exc=None):
        self._done = False
        self._payload = payload
        self._exc = exc

    def finish(self, payload=None, exc=None):
        if payload is not None:
            self._payload = payload
        if exc is not None:
            self._exc = exc
        self._done = True

    def done(self):
        return self._done

    def exception(self):
        return self._exc

    def result(self, timeout=None):
        if self._exc is not None:
            raise self._exc
        return self._payload


class _FakeWorker:
    def __init__(self, slot=0, rss=64 << 20):
        self.slot = slot
        self.batch = None
        self.baseline = None
        self.rss = rss
        self.bad_end = None
        self._retire = False
        self.stopped = 0
        self.process = SimpleNamespace(poll=lambda: None)

    def stop(self):
        self.stopped += 1


class _FakeServed:
    def __init__(self, worker):
        self.worker = worker
        self.done = SimpleNamespace(is_set=lambda: self._done, set=lambda: setattr(self, '_done', True))
        self._done = False
        self.exited = False
        self.served = True
        self.peak_rss = worker.rss or (64 << 20)
        self.elapsed = 1.0
        self.body_seconds = 0.8
        self.ledger_peak = 1 << 20
        self.worker_cpu_seconds = 0.8
        self.leaf_route = None
        self.exact_counts = None
        self.stop_seconds = 0.0

    def stop(self):
        self.worker.stop()


class _FakeVolumeSession:
    """In-memory kept endpoint-volume session double to test Schedule without subprocesses."""

    def __init__(self, workers=2, *, keep=True, batch_seconds=None):
        self.workers = workers
        self.keep = keep
        self.batch_seconds = batch_seconds
        self.kept = [_FakeWorker(i) for i in range(workers)] if keep else []
        self.batches = []
        self.log = []
        self.seconds = {'launch': 0.0, 'receive': 0.0, 'adopt': 0.0, 'waited': 0.0, 'recycle': 0.0}
        self.stats = {'refused': 0}
        self.on_wait = None
        self.on_finish = None
        self._active = True
        self._next = 0
        self.can_hold = True
        self.check_calls = 0
        self.last_error = None

    def active(self):
        return self._active

    def ended(self):
        return 'ended', None

    def running(self):
        if self.keep:
            return sum(1 for b in self.batches if not b['done'] or b['worker'].batch is b)
        return sum(1 for b in self.batches if not b['done'])

    def done(self, batch):
        return batch['done']

    def can_hold_batch(self):
        return self.can_hold

    def check(self):
        self.check_calls += 1
        for b in self.batches:
            if b['done'] and not b['received']:
                b['received'] = True
                if self.keep and b['worker'].batch is b:
                    b['worker'].batch = None
        return self._active

    def launch(self, jobs, timeout):
        worker = next((w for w in self.kept if w.batch is None), None) if self.keep else None
        if self.keep and worker is None:
            return None
        idx = self._next
        self._next += 1
        batch = dict(index=idx, jobs=list(jobs), left=len(jobs), done=False, received=False, worker=worker)
        if worker is not None:
            worker.batch = batch
        self.batches.append(batch)
        return batch

    def complete_batch(self, batch):
        batch['done'] = True

    def finish_batch(self, batch):
        self.batches = [b for b in self.batches if b is not batch]
        row = dict(index=batch['index'], body_seconds=0.8, total_seconds=0.9, peak_rss=64 << 20,
                   start_seconds=0.05, receive_seconds=0.01, waited_seconds=0.0,
                   avoided_seconds=1.5, overhead_seconds=0.05)
        self.log.append(row)
        if self.on_finish is not None:
            self.on_finish(row)

    def retire(self, batch):
        self.batches = [b for b in self.batches if b is not batch]


class EndpointVolumeScheduleTests(unittest.TestCase):
    def setUp(self):
        MON._run.clear()
        MON._unsaved.clear()

    def tearDown(self):
        MON._run.clear()
        MON._unsaved.clear()

    def test_schedule_wakes_immediately_on_kept_volume_completion_and_allows_4x_held(self):
        now = [0.0]
        sess = _FakeVolumeSession(workers=2, keep=True)
        sched = Schedule(
            session=lambda: sess,
            estimate=lambda label: (2.0, 2.5),
            beyond=lambda: 0,
            workers=2,
            batch_seconds=1.0,
            batch_jobs=4,
            horizon=64,
            minimum_seconds=0.1,
            benefit_ratio=1.0,
            timeout_seconds=60.0,
            family='endpoint-volume',
            clock=lambda: now[0],
        )
        for i in range(60):
            sched.offer(('job', i), 0.0, 'cls')
        sched.advance()
        self.assertEqual(len(sess.batches), 2)
        self.assertEqual(sched._standing, 'every worker busy')
        self.assertIsNotNone(sched._again)

        saved_again = sched._again
        sched.reached()
        sched.advance()
        self.assertEqual(sched._again, saved_again)

        sess.complete_batch(sess.batches[0])
        sched.advance()
        self.assertEqual(len(sess.batches), 3)

        while len(sess.batches) < 8:
            for b in sess.batches:
                if not b['done']:
                    sess.complete_batch(b)
            sched.advance()
        self.assertEqual(len(sess.batches), 8)

        for b in sess.batches:
            if not b['done']:
                sess.complete_batch(b)
        sched.advance()
        self.assertEqual(len(sess.batches), 8)
        self.assertEqual(sched._standing, 'as much held as may be')

        sess.finish_batch(sess.batches[0])
        sess.can_hold = False
        sched.advance()
        self.assertEqual(len(sess.batches), 7)

        sess.can_hold = True
        sess.finish_batch(sess.batches[0])
        sched.advance()
        self.assertEqual(len(sess.batches), 8)

    def test_settle_while_sleeping_preserves_again_when_paying_and_stops_when_not_paying(self):
        sess = _FakeVolumeSession(workers=1, keep=True)
        sched = Schedule(
            session=lambda: sess,
            estimate=lambda label: (2.0, 2.5),
            beyond=lambda: 0,
            workers=1,
            batch_seconds=1.0,
            batch_jobs=1,
            horizon=64,
            minimum_seconds=0.1,
            benefit_ratio=1.0,
            timeout_seconds=60.0,
            family='endpoint-volume',
        )
        for i in range(20):
            sched.offer(('job', i), 0.0, 'cls')
        sched.advance()
        self.assertEqual(len(sess.batches), 1)
        self.assertIsNotNone(sched._again)

        sched._plans[99] = (2.0, 0.0, 0.0, 2.0)
        sched._ready.append((99, None, (2.0, 0.0, 2.0, 0.1, False)))
        saved_again = sched._again
        sched.advance()
        self.assertEqual(sched.totals['judged'], 1)
        self.assertEqual(sched._again, saved_again)
        self.assertIsNone(sched.stopped)

        for idx, avoided, waited in ((100, 0.1, 1.0), (101, 0.1, 1.0)):
            sched._plans[idx] = (2.0, 0.0, 0.0, 2.0)
            sched._ready.append((idx, None, (2.0, waited, avoided, 1.0, False)))
        sched.advance()
        self.assertEqual(sched.stopped, 'batches are not paying')

    def test_has_room_isolation_wall_and_unkept_and_stopped(self):
        wall_sess = _FakeVolumeSession(workers=2, keep=True)
        wall_sched = Schedule(
            session=lambda: wall_sess, estimate=lambda label: (2.0, 2.5), beyond=lambda: 0,
            workers=2, batch_seconds=1.0, batch_jobs=4, horizon=32,
            minimum_seconds=0.1, benefit_ratio=1.0, timeout_seconds=60.0, family='wall',
        )
        wall_sess.batches = [dict(done=True, left=1) for _ in range(4)]
        self.assertEqual(wall_sched._has_room(wall_sess, False), 0)
        wall_sess.batches.pop()
        self.assertEqual(wall_sched._has_room(wall_sess, False), 4)

        unkept_sess = _FakeVolumeSession(workers=2, keep=False)
        unkept_sched = Schedule(
            session=lambda: unkept_sess, estimate=lambda label: (2.0, 2.5), beyond=lambda: 0,
            workers=2, batch_seconds=1.0, batch_jobs=4, horizon=32,
            minimum_seconds=0.1, benefit_ratio=1.0, timeout_seconds=60.0, family='endpoint-volume',
        )
        unkept_sess.batches = [dict(done=True, left=1) for _ in range(4)]
        self.assertEqual(unkept_sched._has_room(unkept_sess, False), 0)

        wall_sched.session = wall_sess
        wall_sched._stop('test stop', 'reason')
        calls_before = wall_sess.check_calls
        wall_sched.advance()
        self.assertEqual(wall_sess.check_calls, calls_before)

    def _make_batch_session(self, *, cls=D.BatchParallelSession, keep_workers=True, kind='volume', **extra):
        budget = BUDGETS.WorkBudget(4 << 30, max_predicate_work_units=1 << 40)
        if cls is InitialParallelSession:
            sess = InitialParallelSession(
                budget=budget, max_width_m3=Q(1), max_leaves=8, workers=2,
                relative_error=Q(1, 10), keep_workers=keep_workers, **extra,
            )
        else:
            sess = cls(
                budget=budget, max_width_m3=Q(1), max_leaves=8, wall=(kind == 'wall'),
                workers=2, child_bytes=128 << 20, keep_workers=keep_workers, kind=kind, **extra,
            )
        owner = RevocableOwner((budget,), sess._stop)
        owner.__enter__()
        sess.owner = owner
        return budget, sess

    def _attach_batch(self, sess, *, index=0, kind='volume', rss=64 << 20, batch_seconds=None, token=None):
        fit = FitWitness.attempt(BUDGETS, sess.budget, sess.child_bytes, sess.units)
        worker = _FakeWorker(slot=index, rss=rss)
        worker.baseline = SlotLease.attempt(BUDGETS, sess.budget, D.CHILD_BASELINE)
        sess.kept.append(worker)
        child = _FakeServed(worker)
        child.done.set()
        fut = _FakeFuture()
        fut.finish(b'receipt')
        req = {'schema': VOLUME_SCHEMA}
        tok = token or ('tok-%d' % index)
        disp = OwnedBatchDispatch(binding=SimpleNamespace(
            encoded=b'{}',
            record=lambda: {'requests': [req], 'batch_seconds': batch_seconds},
            _verify_record=lambda *a, **k: None,
        ))
        disp._future = fut
        batch = dict(
            index=index, fit=fit, baseline=None, child=child, dispatch=disp,
            inputs={}, input_ids=(), requests=[req],
            tokens=[tok], binding=disp.binding, digest='0' * 64,
            path='C:/nonexistent/batch-%d' % index, timeout=60.0, kind=kind,
            width_text='0x1', batch_seconds=batch_seconds, pass_key=None,
            answers=None, left=1, failed=False, results=0, decided=0,
            adopted=0, declined=0, avoided_seconds=0.0, avoided_estimates=(0.1,),
            clock=[0.0, None, 0.0, None], worker_id=worker.slot,
            adopt_seconds=0.0, launch_seconds=0.0,
        )
        worker.batch = batch
        sess.batches.append(batch)
        sess.members[tok] = (batch, 0)
        return batch, worker, disp

    def test_dispatch_check_eager_receive_claim_recycle_failure_and_wall_isolation(self):
        budget, sess = self._make_batch_session(keep_workers=True, kind='volume')
        try:
            req0 = {
                'schema': VOLUME_SCHEMA, 'support_id': 'a' * 64, 'logical_cell_id': 'cell-0',
                'endpoint': 'end', 'time_s': ['0x0', '0x1'], 'max_width_m3': ['0x1', '0x1'], 'max_leaves': 8,
            }
            tok0 = R.canonical_json(req0)
            batch0, w0, disp0 = self._attach_batch(sess, index=0, kind='volume', rss=64 << 20, token=tok0)
            batch0['requests'] = [req0]
            with patch.object(OwnedBatchDispatch, '_measure_result', return_value=[(b'ans0', 'a' * 64)]) as mock_recv:
                self.assertTrue(sess.check())
                self.assertEqual(mock_recv.call_count, 1)
                self.assertTrue(sess.check())
                self.assertEqual(mock_recv.call_count, 1)

            self.assertIsNone(w0.batch)
            self.assertEqual(w0.stopped, 0)
            self.assertIn(w0, sess.kept)
            self.assertEqual(sess.running(), 0)
            self.assertIsNone(disp0._future)
            self.assertEqual(batch0['answers'], [b'ans0'])
            self.assertEqual(batch0['requests'], ['a' * 64])

            with patch.object(sess, '_receive', side_effect=AssertionError('already received')), \
                 patch.object(sess, '_adopt', return_value='ADOPTED_MEASURE') as mock_adopt:
                claimed = sess.claim(req0, budget)
            self.assertEqual(claimed, 'ADOPTED_MEASURE')
            self.assertEqual(mock_adopt.call_count, 1)
            self.assertEqual(sess.batches, [])
            self.assertEqual(w0.stopped, 0)
            self.assertIn(w0, sess.kept)

            batch1, w1, _ = self._attach_batch(sess, index=1, kind='volume', rss=64 << 20)
            with patch.object(OwnedBatchDispatch, '_measure_result', return_value=[(b'ans1', 'b' * 64)]):
                self.assertTrue(sess.check())
            sess.retire(batch1)
            self.assertEqual(w1.stopped, 0)
            self.assertIn(w1, sess.kept)

            batch2, w2, _ = self._attach_batch(sess, index=2, kind='volume', rss=D.RECYCLE_RSS_BYTES + 1)
            avail_before = budget.available_bytes
            with patch.object(OwnedBatchDispatch, '_measure_result', return_value=[(b'ans2', 'c' * 64)]):
                self.assertTrue(sess.check())
            self.assertEqual(w2.stopped, 1)
            self.assertNotIn(w2, sess.kept)
            self.assertEqual(budget.available_bytes, avail_before + D.CHILD_BASELINE)
            sess.retire(batch2)

            batch_w, w_wall, disp_w = self._attach_batch(sess, index=3, kind='wall', rss=64 << 20)
            with patch.object(OwnedBatchDispatch, '_measure_result', return_value=['decided']):
                self.assertTrue(sess.check())
            self.assertNotIn(batch_w, sess.batches)
            self.assertIsNone(w_wall.batch)
            self.assertIsNone(disp_w._future)

            batch_err, _, _ = self._attach_batch(sess, index=4, kind='volume', rss=64 << 20)
            with patch.object(OwnedBatchDispatch, '_measure_result', side_effect=ValueError('bad receipt')):
                self.assertFalse(sess.check())
            self.assertFalse(sess.active())
            self.assertEqual(sess.ended()[0], 'worker failure')
        finally:
            sess.kept.clear()
            sess.batches.clear()
            sess.close()

    def test_initial_parallel_session_keep_workers_must_not_be_killed_by_check(self):
        with patch('atlas_tectonics.integration.parallel.initial_parallel.initial_ceiling', return_value=2):
            budget, sess = self._make_batch_session(cls=InitialParallelSession, keep_workers=True)
        try:
            self.assertTrue(sess.keep)
            self.assertTrue(sess._immediate_reuse)
            batch0, w0, _ = self._attach_batch(sess, index=0, kind='volume', rss=64 << 20)
            batch0['baseline'], w0.baseline = w0.baseline, None
            with patch.object(OwnedBatchDispatch, '_measure_result', return_value=[(b'ans0', 'a' * 64)]):
                sess.check()
            self.assertEqual(w0.stopped, 0)
            self.assertIn(w0, sess.kept)
        finally:
            sess.kept.clear()
            sess.batches.clear()
            sess.close()


if __name__ == '__main__':
    unittest.main()
