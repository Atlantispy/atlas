"""R-11: the planner books each request the parent ran itself, with its seconds, under the reason that stood."""
from collections import deque
import unittest

from atlas_shared.execution.schedule import Schedule
from atlas_shared.machine import resources_monitor as MON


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

        # Calibrated pending frontier trims startup + transfer + target ahead and clears _again.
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
        self.assertTrue(schedule2._dispatch_pending(session2))
        self.assertIsNone(schedule2._again)
        self.assertEqual(len(schedule2.pending), 0)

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


if __name__ == '__main__':
    unittest.main()
