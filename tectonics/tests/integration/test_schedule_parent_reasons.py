"""R-11: the planner books each request the parent ran itself, with its seconds, under the reason that stood."""
from collections import deque
from concurrent.futures import Future
from fractions import Fraction as Q
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from atlas_shared.execution.schedule import Schedule
from atlas_shared.execution import budgets as BUDGETS
from atlas_shared.execution import schedule as RB
from atlas_shared.execution.owner import RevocableOwner
from atlas_shared.machine import resources_monitor as MON
from atlas_tectonics.integration import resources as R
from atlas_tectonics.integration.geometry import component_volume_auto as A
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.parallel import dispatch as D
from atlas_tectonics.integration.parallel import profile as PF
from atlas_tectonics.integration.parallel import selection as SEL
from atlas_tectonics.integration.parallel.binding import OwnedBatchDispatch, VOLUME_SCHEMA
from atlas_tectonics.integration.parallel.initial_parallel import InitialParallel, InitialParallelSession
from atlas_tectonics.integration.parallel.results import FitWitness, SlotLease, raw_capacity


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

    def _rolling(self, cls, policy, *, shared=None, extra=()):
        budget = BUDGETS.WorkBudget(64 << 20, max_predicate_work_units=1 << 30)
        parent = SimpleNamespace(
            policy=policy, budget=budget, store=PF.open_store(None)[0], code='a' * 64,
            admitted=True, observer=SimpleNamespace(instrumented=False, session=None, components={}, boxes={}),
            decision={'notes': []}, shared_session=shared, leaves=128, bucket=0,
        )
        return cls(parent, *extra)

    def _wire(self, ctrl, session, estimate, *, on_attach=None):
        def attach():
            if on_attach is not None:
                on_attach()
            ctrl._attached(session)
            return session
        ctrl.schedule._open = attach
        ctrl.schedule._estimate = estimate
        ctrl.schedule._gate = None
        ctrl.schedule._weigh = lambda job: ()
        ctrl.schedule._shippable = lambda job: True

    def test_adaptive_interface_admission_and_policy_wiring(self):
        with patch.object(MON, '_stored', None):
            # (a) Default adaptive + warm idle pool admits < 20 s work and _attached reprices pool changes.
            for drop_before_attach, expected in ((False, 'kept'), (True, 'new')):
                with self.subTest(case='adaptive_warm', drop_before_attach=drop_before_attach):
                    MON._run.clear()
                    session = _HandbackSession(workers=1, batch_seconds=10.0)
                    session.keep = True
                    session.kept = [SimpleNamespace(batch=None)]
                    policy = SEL.InterfaceParallelPolicy(workers=1, batch_jobs=8, horizon=64, keep_workers=True)
                    ctrl = self._rolling(SEL._RollingInterfaces, policy, shared=session,
                                         extra=(lambda count=False: iter(()),))
                    self.assertIsInstance(ctrl.schedule, SEL._RollingSchedule)
                    self.assertEqual(ctrl.batch_minimum, 0.0)
                    self.assertEqual(ctrl.schedule._kept_session, ctrl._kept_session)
                    on_attach = session.kept.clear if drop_before_attach else None
                    self._wire(ctrl, session, lambda label: (1.0, 1.0), on_attach=on_attach)
                    ctrl.schedule._times.add(('interface', 'kept', 'start'), 0.2)
                    for index in range(12):
                        ctrl.schedule.offer(index, 0.0, 'contact')
                    ctrl.schedule.advance()
                    self.assertIsNone(ctrl.schedule.stopped)
                    self.assertEqual(len(session.launched), 1)
                    self.assertEqual(ctrl.schedule._kinds[0], expected)
                    if drop_before_attach:
                        self.assertEqual(ctrl.schedule.startup, 3.0)
                        self.assertEqual(ctrl.schedule.worth, 3.05)
                    session.receive(session.launched[0], body_seconds=8.0)
                    ctrl.schedule.advance()
                    self.assertAlmostEqual(ctrl.schedule._figure(expected, 'hand'), 0.06)
                    if drop_before_attach:
                        self.assertIsNone(ctrl.schedule._figure('kept', 'hand'))

            # (b) Explicit high minimum (40 s) is never bypassed by an idle warm pool; wall keeps its callback.
            MON._run.clear()
            session = _HandbackSession(workers=1, batch_seconds=10.0)
            session.keep = True
            session.kept = [SimpleNamespace(batch=None)]
            high = SEL.InterfaceParallelPolicy(workers=1, batch_jobs=8, horizon=64,
                                               minimum_seconds=40.0, keep_workers=True)
            ctrl = self._rolling(SEL._RollingInterfaces, high, shared=session,
                                 extra=(lambda count=False: iter(()),))
            self.assertIs(type(ctrl.schedule), RB.Schedule)
            self.assertEqual(ctrl.batch_minimum, 40.0)
            self.assertIsNone(ctrl.schedule._kept_session)
            self._wire(ctrl, session, lambda label: (1.0, 1.0))
            ctrl.schedule._times.add(('interface', 'kept', 'start'), 0.2)
            for index in range(32):
                ctrl.schedule.offer(index, 0.0, 'contact')
            ctrl.schedule.advance()
            self.assertIsNone(ctrl.schedule.stopped)
            self.assertFalse(session.launched)
            self.assertEqual(ctrl.schedule._kind, 'new')
            self.assertEqual(ctrl.schedule.reason, 'eligible work below threshold')
            wall_ctrl = self._rolling(SEL._RollingWalls, high, shared=session)
            self.assertIs(type(wall_ctrl.schedule), RB.Schedule)
            self.assertEqual(wall_ctrl.batch_minimum, 40.0)
            self.assertEqual(wall_ctrl.schedule._kept_session, wall_ctrl._kept_session)

            # (c) Explicit 0.0 and keep_workers=False preserve plain Schedule and legacy 0.0 overhead.
            for minimum, keep, jobs, cost in ((0.0, True, 2, 0.1), (0.0, False, 2, 0.1), (120.0, False, 125, 1.0)):
                with self.subTest(case='legacy_zero_overhead', minimum=minimum, keep=keep):
                    MON._run.clear()
                    session = _HandbackSession(workers=1, batch_seconds=20.0)
                    session.keep = keep
                    session.kept = []
                    policy = SEL.InterfaceParallelPolicy(workers=1, batch_jobs=8, horizon=256,
                                                         minimum_seconds=minimum, keep_workers=keep)
                    ctrl = self._rolling(SEL._RollingInterfaces, policy, shared=session,
                                         extra=(lambda count=False: iter(()),))
                    self.assertIs(type(ctrl.schedule), RB.Schedule)
                    self.assertEqual(ctrl.batch_minimum, minimum)
                    self.assertIsNone(ctrl.schedule._kept_session)
                    self._wire(ctrl, session, lambda label, c=cost: (c, c))
                    for index in range(jobs):
                        ctrl.schedule.offer(index, 0.0, 'contact')
                    ctrl.schedule.advance()
                    self.assertIsNone(ctrl.schedule.stopped)
                    self.assertEqual((ctrl.schedule.startup, ctrl.schedule.transfer, ctrl.schedule.worth),
                                     (0.0, 0.0, 0.0))
                    self.assertTrue(session.launched)

            # (c2) A custom minimum with enough work and a worker waiting: opening doesn't reprice its first launch.
            for minimum, jobs in ((0.0, 2), (40.0, 125)):
                with self.subTest(case='custom_waiting', minimum=minimum):
                    MON._run.clear()
                    session = _HandbackSession(workers=1, batch_seconds=20.0)
                    session.keep = True
                    session.kept = [SimpleNamespace(batch=None)]
                    policy = SEL.InterfaceParallelPolicy(workers=1, batch_jobs=8, horizon=256,
                                                         minimum_seconds=minimum, keep_workers=True)
                    ctrl = self._rolling(SEL._RollingInterfaces, policy, shared=session,
                                         extra=(lambda count=False: iter(()),))
                    self._wire(ctrl, session, lambda label: (1.0, 1.0))
                    ctrl.schedule._times.add(('interface', 'kept', 'start'), 0.2)
                    for index in range(jobs):
                        ctrl.schedule.offer(index, 0.0, 'contact')
                    ctrl.schedule.advance()
                    self.assertIsNone(ctrl.schedule.stopped)
                    self.assertTrue(session.launched)
                    self.assertEqual(ctrl.schedule._kinds[0], 'new')

            # (g) Tiny/fast negative controls stay local under adaptive default (cold and warm).
            for idle in (False, True):
                with self.subTest(case='tiny_local', idle=idle):
                    MON._run.clear()
                    session = _HandbackSession(workers=1, batch_seconds=10.0)
                    session.keep = True
                    session.kept = [SimpleNamespace(batch=None)] if idle else []
                    policy = SEL.InterfaceParallelPolicy(workers=1, batch_jobs=8, horizon=64, keep_workers=True)
                    ctrl = self._rolling(SEL._RollingInterfaces, policy, shared=session,
                                         extra=(lambda count=False: iter(()),))
                    self._wire(ctrl, session, lambda label: (12.0, 12.0) if label == 'slow' else (0.005, 0.005))
                    ctrl.schedule.offer(('parent', 0), 0.0, 'slow')
                    ctrl.schedule.ahead[0][6] = True
                    for index in range(16):
                        ctrl.schedule.offer(('tiny', index), 0.0, 'tiny')
                    ctrl.schedule.advance()
                    self.assertIsNone(ctrl.schedule.stopped)
                    self.assertFalse(session.launched)
                    self.assertEqual(ctrl.schedule.reason, 'predicted saving does not cover overheads')

    def test_interface_estimates_include_the_shortcut_seconds_a_worker_saves(self):
        policy = SEL.InterfaceParallelPolicy(workers=2, batch_jobs=512, horizon=4096, keep_workers=True)

        def rolling(shared=None):
            return self._rolling(SEL._RollingInterfaces, policy, shared=shared,
                                 extra=(lambda count=False: iter(()),))
        slow, five = 0.05, deque([0.05]*5)
        ctrl = rolling()
        ctrl.prefix = [10, 0.03]
        ctrl.rows = {'mixed': [495, 5, five], 'shortcuts': [10, 0, deque()], 'integrators': [0, 10, five],
                     'unknown': [1, 0, deque()], 'one integrator': [0, 1, deque([slow])],
                     'one shortcut': [1, 0, deque()]}
        # A class with too few contacts of its own takes both the estimate and the shortcut share it borrows.
        ctrl.borrowed = {'one integrator': [10, 0, deque()], 'one shortcut': [0, 10, five]}
        for label, seconds, high in (('mixed', 0.01*slow+0.99*0.003, 1.25*slow), ('shortcuts', 0.003, 0.00375),
                                     ('integrators', slow, 1.25*slow), ('one integrator', 0.003, 0.00375),
                                     ('one shortcut', slow, 1.25*slow)):
            with self.subTest(label=label):
                expected, longest = ctrl._expect(label)
                self.assertAlmostEqual(expected, seconds)
                self.assertAlmostEqual(longest, high)
        self.assertIsNone(ctrl._expect('unknown'))
        ctrl._learn('other', False, 0.014)      # the typical shortcut is now 4 ms for every class
        self.assertAlmostEqual(ctrl._expect('shortcuts')[0], 0.004)

        # A contact remembered as a shortcut costs its seconds as well.
        ctrl.exact, ctrl.left = True, 1
        ctrl.jobs = iter([(SimpleNamespace(support_id='s0'), 'c0', 'f0', {})])
        ctrl.parent.width_text = '0x1'
        with patch.object(PF, 'exact_row', return_value=('shortcut', 0.0)), patch.object(
                ctrl, '_label', return_value='shortcuts'):
            ctrl._fill()
        self.assertIsNone(ctrl.schedule.stopped)
        plain, _, _, high, expected = ctrl.schedule._price_member(ctrl.schedule.ahead[-1])[:5]
        self.assertEqual(plain, 0.0)        # known on its own, so it never rates the class estimates
        self.assertAlmostEqual(expected, 0.004)
        self.assertAlmostEqual(high, 0.005)

        # Mostly shortcut contacts now pay for a warm worker. Without a shortcut time they don't.
        for seconds, launched in ((0.0, False), (22.0, True)):
            with self.subTest(prefix=seconds), patch.object(MON, '_stored', None):
                MON._run.clear()
                session = _HandbackSession(workers=2, batch_seconds=10.0)
                session.keep, session.kept = True, [SimpleNamespace(batch=None) for _ in range(2)]
                ctrl = rolling(session)
                ctrl.rows, ctrl.prefix = {'mixed': [4995, 5, five]}, [10000, seconds]
                self._wire(ctrl, session, ctrl._expect)
                for name, value in (('start', 0.08), ('hand', 0.01)):
                    ctrl.schedule._times.add(('interface', 'kept', name), value)
                for index in range(4096):
                    ctrl.schedule.offer(index, 0.0, 'mixed')
                ctrl.schedule.advance()
                self.assertIsNone(ctrl.schedule.stopped)
                self.assertEqual([len(batch['jobs']) for batch in session.launched], [512, 512] if launched else [])

    def test_adaptive_fallback_siblings_no_mutation_and_dispatch_lead(self):
        with patch.object(MON, '_stored', None):
            # (d) Trial constants when empty; unfloored sibling verbatim (including 0.0); no Timings mutation.
            MON._run.clear()
            MON._unsaved.clear()
            idle = _HandbackSession(workers=1, batch_seconds=10.0)
            idle.keep = True
            idle.kept = [SimpleNamespace(batch=None)]
            policy = SEL.InterfaceParallelPolicy(workers=1, batch_jobs=8, horizon=64, keep_workers=True)
            ctrl = self._rolling(SEL._RollingInterfaces, policy, shared=idle,
                                 extra=(lambda count=False: iter(()),))
            sched = ctrl.schedule
            self.assertEqual(sched._price(None), (None, None))
            self.assertEqual((sched._kind, sched.startup, sched.transfer, sched.worth), ('kept', 0.5, 0.05, 0.55))
            self.assertEqual(MON._unsaved, {})
            empty = _HandbackSession(workers=1, batch_seconds=10.0)
            empty.keep = True
            empty.kept = []
            self.assertEqual(sched._price(empty), (None, None))
            self.assertEqual((sched._kind, sched.startup, sched.transfer, sched.worth), ('new', 3.0, 0.05, 3.05))
            self.assertEqual(MON._unsaved, {})
            added = (
                (('endpoint-volume', 'kept', 'start'), 0.25),
                (('wall', 'kept', 'start'), 0.15),
            )
            for key, value in added:
                sched._times.add(key, value)
            self.assertEqual(sched._price(idle), (None, None))
            self.assertAlmostEqual(sched.startup, 0.25)
            self.assertAlmostEqual(sched.transfer, 0.05)
            self.assertAlmostEqual(sched.worth, 0.30)
            sched._times.add(('endpoint-volume', 'kept', 'hand'), 0.0)
            self.assertEqual(sched._price(idle), (None, None))
            self.assertEqual((sched.startup, sched.transfer, sched.worth), (0.25, 0.0, 0.25))
            sched._times.add(('interface', 'kept', 'start'), 0.2)
            sched._times.add(('interface', 'kept', 'hand'), 0.01)
            self.assertEqual(sched._price(idle), (0.2, 0.01))
            self.assertEqual((sched.startup, sched.transfer), (0.2, 0.01))
            self.assertEqual(set(MON._unsaved), {
                ('endpoint-volume', 'kept', 'start'), ('wall', 'kept', 'start'),
                ('endpoint-volume', 'kept', 'hand'), ('interface', 'kept', 'start'),
                ('interface', 'kept', 'hand'),
            })
            zero_ratio = SEL.InterfaceParallelPolicy(workers=1, batch_jobs=8, horizon=64,
                                                     keep_workers=True, benefit_ratio=0.0)
            ctrl0 = self._rolling(SEL._RollingInterfaces, zero_ratio, shared=empty,
                                  extra=(lambda count=False: iter(()),))
            self.assertEqual(ctrl0.schedule._price(empty), (None, None))
            self.assertEqual((ctrl0.schedule.startup, ctrl0.schedule.transfer, ctrl0.schedule.worth),
                             (3.0, 0.05, 0.0))

            # (e) _dispatch_pending keeps original (None, None) -> lead=0.0 while applying fallback worth=0.55.
            for row1_cost, expected_jobs, expected_flag in ((0.4, [('j', 2)], 'lead-time frontier'),
                                                            (0.65, [('j', 1)], False)):
                with self.subTest(case='dispatch_lead', row1_cost=row1_cost):
                    MON._run.clear()
                    session = _HandbackSession(workers=1, batch_seconds=10.0)
                    session.keep = True
                    session.kept = [SimpleNamespace(batch=None)]
                    ctrl_p = self._rolling(SEL._RollingInterfaces, policy, shared=session,
                                           extra=(lambda count=False: iter(()),))
                    costs = {'p0': 0.8, 'r1': row1_cost, 'r2': 0.5}
                    self._wire(ctrl_p, session, lambda label, m=costs: (m[label], 1.25 * m[label]))
                    sp = ctrl_p.schedule
                    sp.clock = lambda: 0.0
                    sp.session = session
                    sp.offer(('j', 0), 0.0, 'p0')
                    sp.offer(('j', 1), 0.0, 'r1')
                    sp.offer(('j', 2), 0.0, 'r2')
                    for pos, label, tok in ((1, 'r1', 't1'), (2, 'r2', 't2')):
                        c = costs[label]
                        entry = sp.ahead[pos]
                        entry[2] = {'batch': None}
                        session.returned.add(tok)
                        sp.pending.append((entry, pos, (c, 0.0, 0.0, 1.25 * c, c, c), tok))
                    sp._dispatch_pending(session, settled=True)
                    self.assertIsNone(sp.stopped)
                    self.assertEqual(sp.ahead[1][6], expected_flag)
                    self.assertEqual(session.launched[0]['jobs'], expected_jobs)

            # (f) AutomaticEndpoints cold slow first sample (0.5 s + 4 x 1 ms, 16 remaining -> 1.6128 s < 3.10 s).
            MON._run.clear()
            ep_session = _HandbackSession(workers=1, batch_seconds=20.0)
            ep_session.keep = True
            ep_session.kept = []
            ep_policy = SEL.InterfaceParallelPolicy(workers=1, batch_jobs=16, horizon=64, keep_workers=True)
            ae = self._rolling(A.AutomaticEndpoints, ep_policy, shared=ep_session,
                               extra=(Q(1, 1000), None, ('start', 'end')))
            self.assertIsInstance(ae.schedule, SEL._RollingSchedule)
            self.assertEqual(ae.batch_minimum, 0.0)
            self.assertIsNone(ae.schedule._kept_session)
            for sample in (0.5, 0.001, 0.001, 0.001, 0.001):
                ae._learn('cls', True, sample)
            ae.schedule._open = lambda: ep_session
            ae.schedule._gate = None
            ae.schedule._weigh = lambda job: ()
            ae.schedule._shippable = lambda job: True
            for index in range(16):
                ae.schedule.offer(('ep', index), 0.0, 'cls')
            ae.schedule.advance()
            self.assertIsNone(ae.schedule.stopped)
            self.assertFalse(ep_session.launched)
            self.assertAlmostEqual(ae.schedule.totals['projected_seconds'], 1.6128)
            self.assertEqual(ae.schedule.reason, 'predicted saving does not cover overheads')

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
        self._pose_memo_version = None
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
                budget=budget, max_width_m3=Q(1), max_leaves=8,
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
            budget, sess = self._make_batch_session(cls=InitialParallelSession, workers=2, keep_workers=True)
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

    def _initial_session(self, finished):
        """An initial session holding `finished` returned batches, each with its own process booking."""
        with patch('atlas_tectonics.integration.parallel.initial_parallel.initial_ceiling', return_value=2):
            budget, sess = self._make_batch_session(cls=InitialParallelSession, workers=2)
        sess.directory = tempfile.TemporaryDirectory()
        self.addCleanup(sess.close)
        sess.pool = SimpleNamespace(submit=lambda *_: Future(), shutdown=lambda **_: None)
        for index in range(finished):
            batch, worker, _ = self._attach_batch(sess, index=index)
            batch['baseline'], worker.baseline = worker.baseline, None
        sess.stats['started'] = finished
        return budget, sess

    def _launch_on_finished_worker(self, sess):
        """The real _start on the first finished worker; only the worker's receipt and the binding are made up."""
        token = 'tok-%d' % sess.stats['started']
        binding = SimpleNamespace(encoded=b'{}', record=lambda: {'requests': [{}], 'batch_seconds': None},
                                  _verify_record=lambda *_, **__: None)
        with sess.owner.condition, patch.object(D.BatchBinding, '_create_validated', return_value=binding), \
                patch.object(OwnedBatchDispatch, '_measure_result', side_effect=lambda **_: [(b'answer', 'a'*64)]):
            return sess._start([{'schema': VOLUME_SCHEMA}], [token], {}, 60.0)

    def test_a_finished_batch_returns_its_process_booking_once_its_successor_is_registered(self):
        for rss in (64 << 20, D.RECYCLE_RSS_BYTES+1):       # the worker is reused, or stopped and replaced
            with self.subTest(rss=rss):
                budget, sess = self._initial_session(1)
                previous, worker = sess.batches[0], sess.kept[0]
                worker.rss = rss
                before = budget.reserved_bytes
                started = self._launch_on_finished_worker(sess)
                self.assertEqual(started['child'].worker is worker, rss == 64 << 20)
                self.assertEqual(previous['baseline'].count, 0)
                self.assertEqual(budget.reserved_bytes-before, sess.child_bytes)

    def test_a_launch_that_fails_before_registration_leaves_the_finished_batch_its_booking(self):
        budget, sess = self._initial_session(1)
        previous, before = sess.batches[0], budget.reserved_bytes
        with patch.object(sess, '_sync_pose_memo', side_effect=OSError('disk full')), self.assertRaises(OSError):
            self._launch_on_finished_worker(sess)
        self.assertEqual(sess.batches, [previous])
        self.assertEqual(previous['baseline'].count, D.CHILD_BASELINE)
        self.assertEqual(budget.reserved_bytes, before)

    def test_the_initial_window_opens_after_two_returned_process_bookings(self):
        _, sess = self._initial_session(3)
        self.assertTrue(sess.has_room(4))
        self.assertFalse(sess.has_room(3))
        sess.batches[0]['baseline'].close()
        self.assertFalse(sess.has_room(3))      # 496 MiB returned, 624 MiB needed
        sess.batches[1]['baseline'].close()
        self.assertTrue(sess.has_room(3))

    def test_initial_read_ahead_waits_for_budget_and_then_resumes(self):
        budget, sess = self._initial_session(3)
        for batch in sess.batches[:2]:
            batch['baseline'].close()
        with patch('atlas_tectonics.integration.parallel.initial_parallel.initial_ceiling', return_value=2):
            ahead = InitialParallel(workers=2, budget=budget, context=None, batch_jobs=1, outstanding=3)
        ahead.session, ahead.cursor = sess, 3
        ahead.jobs = ahead._jobs([SimpleNamespace(support_id='s')], [('a', 'b', 'c', 'd')], lambda: ahead.cursor)
        launched = []

        def launch(_, taken):
            launched.extend(index for index, _, _ in taken)

        with patch.object(sess, 'check', return_value=True), patch.object(ahead, '_launch', side_effect=launch):
            other = budget.reserve(budget.available_bytes-sess.child_bytes)
            with other:
                ahead._fill()
                self.assertEqual((launched, ahead.cursor), ([], 3))
                self.assertIsNotNone(ahead.jobs)
            ahead._fill()
        self.assertEqual(launched, [3])


class ColdPlannerTests(unittest.TestCase):
    def setUp(self):
        MON._run.clear()
        MON._unsaved.clear()
        self._saved_stored = MON._stored
        MON._stored = {}

    def tearDown(self):
        MON._run.clear()
        MON._unsaved.clear()
        MON._stored = self._saved_stored

    def _machine(self, available_bytes, *, physical_cores=8, busy_cores=0.0):
        return {
            'physical_cores': physical_cores,
            'logical_cpus': physical_cores,
            'load_percent': 0.0,
            'busy_cores': busy_cores,
            'available_bytes': available_bytes,
            'total_bytes': max(available_bytes, 16 << 30),
        }

    def test_cold_peak_kept_rss_credit_oom_guards_and_cpu_non_kill(self):
        import psutil
        budget = BUDGETS.WorkBudget(16 << 30, max_predicate_work_units=1 << 40)
        policy = SEL.InterfaceParallelPolicy(
            mode='auto', workers=4, child_bytes=320 << 20, ram_reserve_bytes=2 << 30,
        )
        # Cold fallback is 448 MiB (320 + 128 MiB), while budget gate keeps one = 320 + 496 MiB.
        # Under 4000 MiB free: 2 workers fit at 448 MiB (under_guard: 2*450 = 900 <= 4000 - 3072 = 928),
        # whereas old 816 MiB fallback would admit at most 1 worker (2*818 = 1636 > 928).
        probe = SEL._Automatic()
        probe.policy, probe.budget, probe.workers = policy, budget, 2
        with patch.object(MON, 'reading', return_value=self._machine(4000 << 20)):
            self.assertTrue(probe._resources())
        self.assertEqual(probe.workers, 2)
        mem_gate = next(g for g in probe.decision['gates'] if g['gate'] == 'memory')
        bud_gate = next(g for g in probe.decision['gates'] if g['gate'] == 'budget')
        self.assertEqual(mem_gate['value']['per_worker_bytes'], (320 + 128) << 20)
        self.assertEqual(bud_gate['value']['per_worker_bytes'], (320 << 20) + D.CHILD_BASELINE + raw_capacity(0))

        # Cold interface peak uses max(child_bytes + 128 MiB, wall peak).
        probe_wall = SEL._Automatic()
        probe_wall.policy, probe_wall.budget, probe_wall.workers = policy, budget, 2
        probe_wall._times.add(('wall', 'worker', 'peak'), 460 << 20)
        with patch.object(MON, 'reading', return_value=self._machine(4500 << 20)):
            self.assertTrue(probe_wall._resources())
        mem_gate_wall = next(g for g in probe_wall.decision['gates'] if g['gate'] == 'memory')
        self.assertEqual(mem_gate_wall['value']['per_worker_bytes'], 460 << 20)

        # Already-resident shared.kept RSS in exact reverse-kept order (admit_workers ends the trailing
        # 300 MiB worker first, keeping [300, 100] MiB): at unit = 450 MiB and 3450 MiB free
        # (os_admit_room = 378 MiB), 2 workers need 150 + 350 = 500 MiB > 378, so 1 worker is admitted
        # (need 150 MiB <= 378).
        shared = SimpleNamespace(
            active=lambda: True, budget=budget, held_bytes=lambda: 0, held_units=lambda: 0,
            kept=[SimpleNamespace(rss=300 << 20), SimpleNamespace(rss=100 << 20), SimpleNamespace(rss=300 << 20)],
        )
        probe_kept = SEL._Automatic()
        probe_kept.policy, probe_kept.budget, probe_kept.workers = policy, budget, 3
        probe_kept._times.add(('wall', 'worker', 'peak'), 300 << 20)
        probe_kept.shared_session = shared
        with patch.object(MON, 'reading', return_value=self._machine(3450 << 20)):
            self.assertTrue(probe_kept._resources())
        self.assertEqual(probe_kept.workers, 1)

        # Live _owned processes take live RSS and ignore dead entries (never trusting stale .rss).
        live_worker = SimpleNamespace(
            rss=50 << 20,
            _owned={(1, 1.0): SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=300 << 20)),
                    (2, 1.0): SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=900 << 20))},
            _alive=lambda ident, proc: ident[0] == 1,
        )
        dead_worker = SimpleNamespace(
            rss=300 << 20,
            _owned={(3, 1.0): SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=300 << 20))},
            _alive=lambda ident, proc: False,
        )
        self.assertEqual(SEL._kept_rss(live_worker), 300 << 20)
        self.assertEqual(SEL._kept_rss(dead_worker), 0)

        # OOM guards: credit is capped at unit (a 900 MiB worker cannot subsidize RESERVE/FLOOR/LAUNCHER
        # or another worker), and parent_peaks further growth still constrains avail before clamping at zero.
        fake_proc = SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=1000 << 20),
                                    children=lambda recursive=True: [])
        oom_policy = SEL.InterfaceParallelPolicy(
            mode='auto', workers=2, child_bytes=320 << 20, ram_reserve_bytes=2 << 30,
            parent_peaks=(2000 << 20, 0),
        )
        oom_shared = SimpleNamespace(
            active=lambda: True, budget=budget, held_bytes=lambda: 0, held_units=lambda: 0,
            kept=[SimpleNamespace(rss=900 << 20)],
        )
        probe_oom = SEL._Automatic()
        probe_oom.policy, probe_oom.budget, probe_oom.workers = oom_policy, budget, 1
        probe_oom.shared_session = oom_shared
        with patch.object(psutil, 'Process', return_value=fake_proc), \
             patch.object(MON, 'reading', return_value=self._machine(3700 << 20)):
            # os_base=3700-1000=2700, os_admit_room=-372 < open_need(1)=0 -> False.
            self.assertFalse(probe_oom._resources())
        # Even without parent growth, 900 MiB resident cannot pay for a second 450 MiB worker (450 > 428 MiB).
        probe_oom2 = SEL._Automatic()
        probe_oom2.policy = SEL.InterfaceParallelPolicy(
            mode='auto', workers=2, child_bytes=320 << 20, ram_reserve_bytes=2 << 30,
        )
        probe_oom2.budget, probe_oom2.workers, probe_oom2.shared_session = budget, 2, oom_shared
        with patch.object(psutil, 'Process', return_value=fake_proc), \
             patch.object(MON, 'reading', return_value=self._machine(3500 << 20)):
            self.assertTrue(probe_oom2._resources())
            self.assertEqual(probe_oom2.workers, 1)

        # _Rolling._open keeps warm workers across 'cpu' deferrals and only admits 0 on 'memory'.
        store = PF.open_store(None)[0]
        code = 'b' * 64
        record = PF.current_binding(budget, code=code, family='interface')
        admit_calls = []
        warm_shared = SimpleNamespace(
            active=lambda: True, admit_workers=lambda n: admit_calls.append(n),
        )
        parent = SimpleNamespace(
            policy=SEL.InterfaceParallelPolicy(mode='auto', workers=2, batch_seconds=10.0, horizon=64, batch_jobs=8),
            budget=budget, store=store, code=code, leaves=8, bucket=0, width_text='0x1',
            admitted=True, observer=SimpleNamespace(instrumented=False, session=None),
            decision={'binding': dict(record, timing_changed=False), 'reason': None},
            shared_session=warm_shared,
        )
        rolling = SEL._Rolling(parent)
        rolling.family = 'interface'
        with patch.object(rolling, '_machine', return_value=('cpu', 'busy')):
            self.assertIs(rolling._open(), RB.LATER)
        self.assertEqual(admit_calls, [])
        with patch.object(rolling, '_machine', return_value=('memory', 'tight')):
            self.assertIs(rolling._open(), RB.LATER)
        self.assertEqual(admit_calls, [0])

    def test_complementary_cut_shortcut_and_zero_adoption_pricing(self):
        observer = SEL._Observer(8, 0, 16)
        self.assertFalse(observer._integrator({'rule': 'exact-zero-area-from-complementary-moving-cuts'}))
        self.assertTrue(observer._integrator({'moving_interface_moments': {}}))
        self.assertFalse(observer._integrator({'rule': 'exact-zero-area-from-actual-halfspace-pair'}))
        self.assertFalse(observer._integrator({'rule': 'exact-zero-relative-flux-on-material-transported-plane'}))

        # End-to-end through _Observer.interface -> recorded as shortcut, not integrator.
        budget = BUDGETS.WorkBudget(64 << 20, max_predicate_work_units=1 << 30)
        box = V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget)
        observer.lookahead({'c0': (None, {'voxel_index': [0, 0, 0]}, None)}, {(0, 0, 0): box})
        observer.begin_interface()
        observer.interface('c0', 'f0', None, {
            'support_id': 's0', 'max_width_m3': ['0x1', '0x1'], 'max_leaves': 8, 'leaves': 1,
            'work_units': 256, 'rule': 'exact-zero-area-from-complementary-moving-cuts',
        }, 1.25)
        self.assertIsNone(observer.error)
        observed, _ = observer.collect()
        cls_row = next(iter(observed['classes'].values()))
        self.assertEqual(cls_row['integrator'], 0)
        self.assertEqual(cls_row['shortcut'], 1)

        # _RollingInterfaces offers 0.0 prefix and adoption == 0.0.
        self.assertEqual(SEL._RollingInterfaces.adoption, 0.0)
        store = PF.open_store(None)[0]
        code = 'c' * 64
        record = PF.current_binding(budget, code=code, family='interface')
        parent = SimpleNamespace(
            policy=SEL.InterfaceParallelPolicy(mode='auto', workers=2, batch_seconds=10.0, batch_jobs=8, horizon=64),
            budget=budget, store=store, code=code, leaves=8, bucket=0, width_text='0x1',
            admitted=True,
            observer=SimpleNamespace(instrumented=False, session=None,
                                     components={'c0': (None, {'voxel_index': [0, 0, 0]}, None)},
                                     boxes={(0, 0, 0): box}),
            decision={'binding': dict(record, timing_changed=False), 'reason': None},
        )
        jobs = [(SimpleNamespace(support_id='s0'), 'c0', 'f0', {})]
        rolling_if = SEL._RollingInterfaces(parent, lambda count_only=False: iter(jobs))
        rolling_if.prefix = [10, 5.0]  # _typical_prefix() is 0.5, yet offers 0.0
        rolling_if.jobs = iter(jobs)
        rolling_if.left = 1
        rolling_if.schedule.ahead.clear()
        rolling_if._fill()
        self.assertEqual(rolling_if.schedule.ahead[-1][1], 0.0)

        # More contacts than the horizon: the total comes from one count-only instance, the rest is read lazily.
        modes = []
        short = SimpleNamespace(**{**vars(parent), 'policy': SEL.InterfaceParallelPolicy(
            mode='auto', workers=2, batch_seconds=10.0, batch_jobs=4, horizon=4)})

        def lookahead(count_only=False):
            modes.append(count_only)
            return iter([None]*40 if count_only else jobs*40)
        counted = SEL._RollingInterfaces(short, lookahead)
        self.assertEqual(modes, [True, False])
        self.assertGreater(counted.left, 0)
        self.assertEqual((counted.left+counted.total, counted._beyond()), (40, counted.left))

        # Schedule._price_member: adoption == 0.0 never divides expected by s.
        sched_zero = RB.Schedule(
            session=None, estimate=lambda label: (0.05, 1.0), beyond=lambda: 0,
            workers=2, batch_seconds=10.0, batch_jobs=100, horizon=256,
            minimum_seconds=0.1, benefit_ratio=1.0, timeout_seconds=60.0,
            adoption=0.0, share=lambda label: 0.05,
        )
        sched_zero.offer('j0', 0.0, 'mixed')
        priced = sched_zero._price_member(sched_zero.ahead[0])
        self.assertAlmostEqual(priced[5], 0.05)  # not 0.05 / 0.05 = 1.0
        sched_zero.offer('j1', 0.4, 'mixed-pref')
        priced_pref = sched_zero._price_member(sched_zero.ahead[1])
        self.assertAlmostEqual(priced_pref[5], 0.05 + 0.95 * 0.4)
        # Positive adoption (e.g. walls at 1.0) still divides expected by s.
        sched_wall = RB.Schedule(
            session=None, estimate=lambda label: (0.5, 1.0), beyond=lambda: 0,
            workers=2, batch_seconds=10.0, batch_jobs=100, horizon=256,
            minimum_seconds=0.1, benefit_ratio=1.0, timeout_seconds=60.0,
            adoption=1.0, share=lambda label: 0.25,
        )
        sched_wall.offer('w0', 0.4, 'wall-cls')
        self.assertAlmostEqual(sched_wall._price_member(sched_wall.ahead[0])[5], 2.0)
        sched_wall.offer('w1', 0.4, 'wall-cls', screened=True)
        entry = sched_wall.ahead[-1]
        priced = sched_wall._price_member(entry)
        self.assertIsNone(entry[4])    # still calibrates against the class
        self.assertEqual((entry[5], priced[4], priced[5], priced[7]), (2.0, 2.0, 2.0, 0.0))
        self.assertEqual(sched_wall._price_member(entry, priced), priced)

    def test_interface_lookahead_counts_its_jobs_without_reading_components(self):
        from atlas_tectonics.integration.geometry import differential_ale as DA

        class Unread(dict):
            def __getitem__(self, key):
                raise AssertionError('the count read a component')

        pair = [('a', 'fa', 1), ('b', 'fb', -1)]
        groups = {
            'empty': [], 'solo': [('s', 'fs', 1)], 'pair': pair, 'reversed': pair[::-1],
            'repeated key': [('a', 'f1', 1), ('a', 'f2', 1), ('b', 'f3', -1), ('c', 'f4', -1)],
            'at the scan bound': [(f'p{i}', 'f', 1) for i in range(63)] + [('n', 'f', -1)],
            'past the scan bound': [(f'q{i}', 'f', 1) for i in range(64)] + [('n', 'f', -1)],
            'owned after its pair': [('a', 'fa', 1), ('b', 'owned', -1), ('c', 'fc', 1)],
            'never reached': pair,
        }
        components = {key: (key.upper(),) for entries in groups.values() for key, _, _ in entries}
        for owned in (set(), {('b', 'owned')}, {('a', 'fa')}):
            jobs = list(DA._exterior_interface_jobs(components, groups, owned))
            counted = list(DA._exterior_interface_jobs(Unread(), groups, owned, True))
            self.assertEqual(counted, [None]*len(jobs))
        self.assertEqual([len(list(DA._exterior_interface_jobs(components, groups, owned)))
                          for owned in (set(), {('b', 'owned')}, {('a', 'fa')})], [71, 69, 1])

    def test_hungry_tail_sight_forward_span_packing_and_micro_batch_deferral(self):
        # 1. hungry() keeps filling when tail behind last held batch has < target sight.
        sched_h = RB.Schedule(
            session=None, estimate=lambda label: (1.0, 1.25), beyond=lambda: 0,
            workers=2, batch_seconds=10.0, batch_jobs=8, horizon=256,
            minimum_seconds=0.1, benefit_ratio=1.0, timeout_seconds=60.0,
        )
        for i in range(44):
            sched_h.offer(('job', i), 0.0, 'cls')
        held_members = [sched_h.ahead[i] for i in range(35, 40)]
        sched_h._launched({'index': 0}, held_members, 5.0, 0.0, 5.0, 35, 39, 60.0)
        # Front has 35 s >= lanes*target (30 s) and _free = 39 >= 2*lanes (6), but tail has only 4 s < 10 s.
        self.assertTrue(sched_h.hungry())
        for i in range(44, 50):
            sched_h.offer(('job', i), 0.0, 'cls')
        self.assertFalse(sched_h.hungry())
        for _ in range(40):
            sched_h.reached()
        self.assertAlmostEqual(sched_h._tail_sight_seconds(), 10.0)

        # 2. Earliest zero-wait span packs forward even when a held batch sits behind it.
        now = [0.0]
        sess = _HandbackSession(workers=2, batch_seconds=10.0)
        sched_f = RB.Schedule(
            session=lambda: sess, estimate=lambda label: (1.0, 1.25), beyond=lambda: 0,
            workers=2, batch_seconds=10.0, batch_jobs=10, horizon=256,
            minimum_seconds=0.1, benefit_ratio=1.0, timeout_seconds=60.0,
            cutoff_seconds=10.0, clock=lambda: now[0],
        )
        sched_f.session = sess
        # 10s of earlier work (0..9), 10s zero-wait batch candidate (10..19), more work (20..34),
        # running batch B0 at 35..44 (finish 20.0 <= reached 35.0), and tail batch candidate (45..54).
        for i in range(55):
            sched_f.offer(('job', i), 0.0, 'cls')
        b0 = sess.launch([('job', i) for i in range(35, 45)], 60.0)
        sched_f._launched(b0, [sched_f.ahead[i] for i in range(35, 45)], 10.0, 0.0, 20.0, 35, 44, 60.0)
        chosen = sched_f._choose(0.0, 10)
        self.assertIsNotNone(chosen)
        self.assertEqual((chosen[5], chosen[6]), (10, 19))

        # Negative control: if B0 finishes late (estimate=40.0 > reached=35.0), span 10..19 is blocked by gates.
        sched_f._spans[b0['index']]['estimate'] = 40.0
        sched_f.live[0]['estimate'] = 40.0
        chosen_blocked = sched_f._choose(0.0, 10)
        self.assertIsNotNone(chosen_blocked)
        self.assertGreater(chosen_blocked[5], 44)

        # 3. Micro-batch deferral when cutoff is set, beyond > 0, and len(ahead) < _full_window.
        beyond = [500]
        sess_m = _HandbackSession(workers=2, batch_seconds=10.0)
        sched_m = RB.Schedule(
            session=lambda: sess_m, estimate=lambda label: (0.2, 0.25), beyond=lambda: beyond[0],
            workers=2, batch_seconds=10.0, batch_jobs=8, horizon=256,
            minimum_seconds=0.0, benefit_ratio=1.0, timeout_seconds=60.0,
            cutoff_seconds=10.0,
        )
        sched_m.session = sess_m
        for i in range(5):
            sched_m.offer(('job', i), 0.0, 'cls')
        # Simulate a held batch blocking positions 1..4 so only a 1-job 0.2s span precedes it.
        b_m = sess_m.launch([('job', i) for i in range(1, 5)], 60.0)
        sched_m._launched(b_m, [sched_m.ahead[i] for i in range(1, 5)], 0.8, 0.0, 0.8, 1, 4, 60.0)
        self.assertIsNone(sched_m._choose(0.0, 8))
        self.assertEqual(sched_m.reason, 'lookahead still growing')
        # At end of pass (_beyond == 0), the small remaining batch is no longer deferred.
        beyond[0] = 0
        chosen_end = sched_m._choose(0.0, 8)
        self.assertIsNotNone(chosen_end)
        self.assertEqual((chosen_end[5], chosen_end[6]), (0, 0))

    def test_kept_rss_per_worker_cap_and_child_lifecycle(self):
        budget = BUDGETS.WorkBudget(16 << 30, max_predicate_work_units=1 << 40)
        policy = SEL.InterfaceParallelPolicy(
            mode='auto', workers=2, child_bytes=320 << 20, ram_reserve_bytes=2 << 30,
        )
        shared = SimpleNamespace(
            active=lambda: True, budget=budget, held_bytes=lambda: 0, held_units=lambda: 0,
            kept=[SimpleNamespace(rss=700 << 20)],
        )
        probe = SEL._Automatic()
        probe.policy, probe.budget, probe.workers = policy, budget, 2
        probe.shared_session = shared
        with patch.object(MON, 'reading', return_value=self._machine(3400 << 20)):
            self.assertTrue(probe._resources())
        # One 700 MiB kept worker credits at most 1*peak (448 MiB), not 700 MiB:
        # 3400 + 448 = 3848 MiB fits 1 worker (3522 MiB) but cannot admit 2 (3972 MiB).
        self.assertEqual(probe.workers, 1)
        mem_gate = next(g for g in probe.decision['gates'] if g['gate'] == 'memory')
        self.assertEqual(mem_gate['value']['per_worker_bytes'], 448 << 20)

        exited_child = SimpleNamespace(rss=300 << 20, exited=True, cancelled=False)
        cancelled_child = SimpleNamespace(rss=300 << 20, exited=False, cancelled=True)
        empty_owned_child = SimpleNamespace(rss=300 << 20, exited=False, cancelled=False, _owned={})
        simple_mock = SimpleNamespace(rss=300 << 20)
        self.assertEqual(SEL._kept_rss(exited_child), 0)
        self.assertEqual(SEL._kept_rss(cancelled_child), 0)
        self.assertEqual(SEL._kept_rss(empty_owned_child), 0)
        self.assertEqual(SEL._kept_rss(simple_mock), 300 << 20)

    def test_cut_handback_with_holes_preserves_tail_sight(self):
        sess = _HandbackSession(workers=2, batch_seconds=20.0)
        sched = RB.Schedule(
            session=lambda: sess,
            estimate=lambda label: (50.0, 62.5) if label == 'hole' else (1.0, 1.25),
            beyond=lambda: 0,
            workers=2,
            batch_seconds=20.0,
            batch_jobs=8,
            horizon=64,
            minimum_seconds=0.1,
            benefit_ratio=1.0,
            timeout_seconds=60.0,
            cutoff_seconds=20.0,
        )
        sched.session = sess
        for job, label in (('j0', 'cls'), ('j1', 'cls'), ('j2', 'cls'),
                           ('j3', 'hole'), ('j4', 'cls'), ('j5', 'cls')):
            sched.offer(job, 0.0, label)
        batch = sess.launch(['j0', 'j4'], 60.0)
        sched._launched(
            batch, [sched.ahead[0], sched.ahead[4]], 2.0, 0.0, 2.0, 0, 4, 60.0,
            positions=[0, 4],
        )
        self.assertAlmostEqual(sched._tail_sight_seconds(), 1.0)

        # Cut after j0: held['last'] drops to 0 while j4 remains in self.pending ahead of j5.
        sess.receive(batch, body_seconds=1.0, cut_at=1)
        sched._cuts(sess)
        self.assertEqual(len(sched.pending), 1)
        self.assertAlmostEqual(sched._tail_sight_seconds(), 1.0)

        # Consume j0 (pos 0), then j1 (pos 1): live empties after pos 1 while j4 is still pending.
        self.assertFalse(sched.reached())
        self.assertAlmostEqual(sched._tail_sight_seconds(), 1.0)
        self.assertTrue(sched.reached())
        self.assertFalse(sched.live)
        self.assertEqual(len(sched.pending), 1)

        # Reaching hole j2 (pos 2) must not reset _tail_sight to self._sight (51.0).
        self.assertTrue(sched.reached())
        self.assertAlmostEqual(sched._tail_sight, 1.0)
        self.assertAlmostEqual(sched._tail_sight_seconds(), 1.0)

    def test_combined_cpu_and_memory_refusal_retires_kept_workers(self):
        # When both CPU and physical memory fail on the same sample, _resources reports 'memory'
        # so _Rolling._open retires idle kept workers instead of masking RAM pressure behind 'cpu'.
        budget = BUDGETS.WorkBudget(16 << 30, max_predicate_work_units=1 << 40)
        policy = SEL.InterfaceParallelPolicy(mode='auto', workers=4, child_bytes=320 << 20, ram_reserve_bytes=2 << 30)
        shared = SimpleNamespace(
            active=lambda: True, budget=budget, held_bytes=lambda: 0, held_units=lambda: 0,
            kept=[SimpleNamespace(rss=200 << 20)],
        )
        probe = SEL._Automatic()
        probe.policy, probe.budget, probe.workers = policy, budget, 4
        probe.shared_session = shared
        with patch.object(MON, 'reading', return_value={
            'physical_cores': 8, 'logical_cpus': 16, 'busy_cores': 7.8, 'load_percent': 97.5,
            'available_bytes': 1 << 30, 'total_bytes': 32 << 30,
        }):
            ok = probe._resources(retry_sample=False)
        self.assertFalse(ok)
        self.assertEqual(probe.decision['gates'][-1]['gate'], 'memory')
        self.assertIn('memory', probe.decision['reason'])

    def test_reached_across_held_batch_keeps_tail_sight_cached_and_adoption_zero_declines(self):
        # Consuming front members of a held batch while later held members remain leaves _tail_sight cached (not None).
        sched = RB.Schedule(
            session=None, estimate=lambda label: (1.0, 1.25), beyond=lambda: 0,
            workers=2, batch_seconds=10.0, batch_jobs=8, horizon=64,
            minimum_seconds=0.1, benefit_ratio=1.0, timeout_seconds=60.0,
        )
        for i in range(6):
            sched.offer(('j', i), 0.0, 'cls')
        sched._launched({'index': 0}, [sched.ahead[0], sched.ahead[1], sched.ahead[2]], 3.0, 0.0, 3.0, 0, 2, 60.0)
        self.assertAlmostEqual(sched._tail_sight_seconds(), 3.0)
        self.assertFalse(sched.reached())  # pos 0 (held; pos 1,2 still held)
        self.assertIsNotNone(sched._tail_sight)
        self.assertAlmostEqual(sched._tail_sight, 3.0)
        self.assertFalse(sched.reached())  # pos 1 (held; pos 2 still held)
        self.assertAlmostEqual(sched._tail_sight, 3.0)
        self.assertFalse(sched.reached())  # pos 2 (last held -> tail becomes remaining unheld _sight)
        self.assertAlmostEqual(sched._tail_sight, 3.0)
        self.assertTrue(sched.reached())   # pos 3 (first unheld pop after last held -> retires batch & syncs tail)
        self.assertAlmostEqual(sched._tail_sight, 2.0)
        self.assertAlmostEqual(sched._tail_sight_seconds(), 2.0)

        # adoption == 0.0: parent adopts 100% of every shipped item so avoided = expected (not expected/s),
        # preventing a low-share class with tiny expected work from over-inflating avoided and starting a losing batch.
        sched_low = RB.Schedule(
            session=None, estimate=lambda label: (0.05, 1.0), beyond=lambda: 0,
            workers=2, batch_seconds=10.0, batch_jobs=8, horizon=64,
            minimum_seconds=0.1, benefit_ratio=2.0, timeout_seconds=60.0,
            adoption=0.0, share=lambda label: 0.01,
        )
        for i in range(4):
            sched_low.offer(('m', i), 0.0, 'tiny-share')
        # With expected=0.05 and s=0.01: avoided is 0.05 (not 5.0), so 4 items give 0.20s avoided vs overhead -> declined.
        self.assertAlmostEqual(sched_low._price_member(sched_low.ahead[0])[5], 0.05)

    def test_unscreened_low_share_wall_ran_and_full_window_stride(self):
        # H1: unscreened low-share wall integrator jobs must divide found[0] by share in ran()
        # so scale stays ~1.0 rather than inflating by 1/share up to 2.0.
        sched_wall = RB.Schedule(
            session=None, estimate=lambda label: (0.2, 1.25), beyond=lambda: 0,
            workers=2, batch_seconds=10.0, batch_jobs=8, horizon=128,
            minimum_seconds=0.1, benefit_ratio=1.0, timeout_seconds=60.0,
            family='wall', share=lambda label: 0.2,
        )
        self.assertEqual(sched_wall._full_window, 128)
        for i in range(60):
            sched_wall.offer(('w', i), 0.0, 'low-share', screened=False)
            sched_wall.reached()
            if i % 5 == 0:
                sched_wall.ran(1.0, integrator=True)
            else:
                sched_wall.ran(0.0, integrator=False)
        self.assertEqual(sched_wall.scale, 1.0)
        self.assertEqual(sched_wall.totals['stretches'], 1)

        # M3: _full_window = max(1, horizon - window_stride) keeps stride=0/64 unchanged and avoids starving
        # when window_stride is large (e.g. batch_jobs=1024, horizon=1024, limit=512).
        sess = _HandbackSession(workers=2, batch_seconds=20.0)
        beyond = [1000]
        sched_stride = RB.Schedule(
            session=lambda: sess, estimate=lambda label: (0.01, 0.02), beyond=lambda: beyond[0],
            workers=2, batch_seconds=20.0, batch_jobs=1024, horizon=1024,
            minimum_seconds=0.0, benefit_ratio=1.0, timeout_seconds=60.0,
            family='wall', window_stride=512,
        )
        self.assertEqual(sched_stride._full_window, 512)
        for i in range(600):
            sched_stride.offer(('w', i), 0.0, 'cls')
        chosen = sched_stride._choose(0.0, 1024)
        self.assertIsNotNone(chosen)
        self.assertEqual((chosen[5], chosen[6]), (334, 599))
        self.assertIsNone(sched_stride.reason)

        # Cutoff micro-batch deferral also stops starving once len(ahead) >= _full_window,
        # and window_stride >= horizon clamps _full_window to 1.
        sched_cut = RB.Schedule(
            session=lambda: sess, estimate=lambda label: (0.2, 0.25), beyond=lambda: 1000,
            workers=2, batch_seconds=20.0, batch_jobs=1024, horizon=1024,
            minimum_seconds=0.0, benefit_ratio=1.0, timeout_seconds=60.0,
            family='wall', cutoff_seconds=20.0, window_stride=512,
        )
        sched_cut.session = sess
        for i in range(600):
            sched_cut.offer(('w', i), 0.0, 'cls')
        b_hold = sess.launch([('w', i) for i in range(1, 600)], 60.0)
        sched_cut._launched(b_hold, [sched_cut.ahead[i] for i in range(1, 600)], 119.8, 0.0, 119.8, 1, 599, 60.0)
        chosen_cut = sched_cut._choose(0.0, 1024)
        self.assertIsNotNone(chosen_cut)
        self.assertEqual((chosen_cut[5], chosen_cut[6]), (0, 0))
        sched_clamped = RB.Schedule(
            session=None, estimate=lambda label: (1.0, 1.25), beyond=lambda: 0,
            workers=2, batch_seconds=20.0, batch_jobs=1024, horizon=1024,
            minimum_seconds=0.0, benefit_ratio=1.0, timeout_seconds=60.0,
            family='wall', window_stride=1024,
        )
        self.assertEqual(sched_clamped._full_window, 1)


class WallTimeBoxTests(unittest.TestCase):
    """A wall batch takes the worker time box and suffix hand-back that interface batches have."""
    setUp = EndpointVolumeScheduleTests.setUp    # its fixtures, without running its tests again
    _make_batch_session = EndpointVolumeScheduleTests._make_batch_session
    _attach_batch = EndpointVolumeScheduleTests._attach_batch

    def _worker(self, batch_seconds, *, complete_batch=D._complete):
        import tempfile
        from pathlib import Path
        requests = [dict(kind=D.WALL_KIND, support_id='s', logical_cell_id=str(i)) for i in range(5)]
        clock, calls, answers = [0.0], [], []
        zero, plain = b'{"exact_zero_wall_measure":{}}', b'{"met":true}'

        def call(support, other, request, ledger, *, _box_owner=None):
            calls.append(request['logical_cell_id'])
            clock[0] += 0.4 if len(calls) == 1 else 0.7
            if len(calls) == 2:
                raise ValueError('refused')
            return SimpleNamespace(_json=zero if len(calls) == 1 else plain)

        def complete(_record, *, requests, run, _echo_binding):
            ledger = SimpleNamespace(reserved_bytes=0, statistics=lambda: dict(peak_reserved_bytes=0))
            answers.extend(run(lambda: ledger))
            return b'{}'

        observed = dict(body=0.0, peak=0)
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(D, '_call', call), patch.object(D, '_support', lambda *a: object()), \
                patch.object(D, '_bound_batch_complete', complete), \
                patch.object(D.W, 'load_pose_memo', lambda path: None), \
                patch.object(D.W, 'save_pose_memo', lambda path, held: None), \
                patch.object(D.time, 'perf_counter', lambda: clock[0]):
            complete_batch(Path(folder), b'{}', requests, {'s': None}, {}, observed, batch_seconds=batch_seconds)
        return answers, calls, observed

    def test_worker_stops_a_wall_batch_at_its_time_box(self):
        answers, calls, observed = self._worker(1.0)
        # 0.4 s decided, then a 0.7 s refusal that counts towards the box: nothing after it is started.
        self.assertEqual(answers, ['decided', 'declined', 'returned', 'returned', 'returned'])
        self.assertEqual(calls, ['0', '1'])
        self.assertAlmostEqual(observed['body'], 1.1)
        answers, calls, observed = self._worker(None)
        self.assertEqual(answers, ['decided', 'declined', b'{"met":true}', b'{"met":true}', b'{"met":true}'])
        self.assertAlmostEqual(observed['refused'], 0.7)     # an untimed wall batch is as before

    def test_only_shared_volume_batches_take_an_explicit_cutoff(self):
        self.assertTrue(D._timed_batch('wall', 4.0) and D._timed_batch('interface', 4.0))
        self.assertTrue(D._timed_batch('volume', 4.0))
        self.assertFalse(D._timed_batch('wall', None))
        budget, sess = self._make_batch_session(keep_workers=True, kind='wall')
        try:
            self.assertEqual(sess._resolve_batch_seconds('wall', 4.0), 4.0)
            self.assertIsNone(sess._resolve_batch_seconds('wall', D._UNSET))
            self.assertIsNone(sess.pass_view('untimed', kind='volume').batch_seconds)
            self.assertEqual(sess.pass_view('volumes', kind='volume', batch_seconds=4.0).batch_seconds, 4.0)
            self.assertEqual(sess.pass_view('p', kind='wall', batch_seconds=4.0).batch_seconds, 4.0)
        finally:
            sess.close()
        budget, initial = self._make_batch_session(cls=InitialParallelSession)
        try:
            with self.assertRaisesRegex(ValueError, 'shared batch session'):
                initial.pass_view('p', kind='volume', batch_seconds=4.0)
        finally:
            initial.close()

    def test_endpoint_claim_keeps_the_last_member_until_collection(self):
        self._endpoint_claim(('end',), 4.0, 'returned', None)
        self._endpoint_claim(('start', 'end'), None, (b'c', 'c'*64), 'adopted')

    def _endpoint_claim(self, passes, cutoff, last_answer, expected):
        from .test_endpoint_carry import _automatic
        budget, session = self._make_batch_session()
        try:
            endpoints = _automatic(budget, passes, keep_workers=True)
            plan = endpoints.schedule
            kind, width, seconds = endpoints._batch_spec()
            self.assertEqual((kind, seconds, plan.cutoff), ('volume', cutoff, cutoff))
            self.assertEqual((plan.target, plan.minimum), (4., 8.) if cutoff else (20., 0.))
            self.assertIs(type(plan), RB.Schedule if cutoff else SEL._RollingSchedule)
            key = endpoints.pass_key
            endpoints.session = plan.session = session.pass_view(
                key, kind=kind, width_text=width, batch_seconds=seconds)
            requests = [dict(schema=VOLUME_SCHEMA, logical_cell_id=str(i), endpoint='end') for i in range(3)]
            tokens = [R.canonical_json(req) for req in requests]
            batch, _, _ = self._attach_batch(session, batch_seconds=seconds, token=tokens[0])
            batch.update(requests=requests.copy(), tokens=tokens, left=3, pass_key=key)
            session.stats['returned'] = 0
            for i, token in enumerate(tokens):
                session.members[token] = batch, i
                endpoints.order.append((i, str(i), 'end', 'label'))
                plan.offer(requests[i], 0.0, 'label', exact=(1.0, 1.0))
            plan._launched(batch, list(plan.ahead), 3.0, 0.0, 3.0, 0, 2, 60.0)
            # After a restored query only the timed pass can hand the last query back.
            endpoints.checkpoint_consumed('0', 'end')
            with patch.object(OwnedBatchDispatch, '_measure_result',
                              return_value=[(b'a', 'a'*64), (b'b', 'b'*64), last_answer]), \
                    patch.object(session, '_adopt', return_value='adopted'):
                self.assertEqual(endpoints.claim(requests[1], budget), 'adopted')
                self.assertEqual(endpoints.claim(requests[2], budget), expected)
            self.assertEqual(plan.position, 3)
            self.assertFalse(plan.pending or session.returned or endpoints.order)
            if cutoff is None:
                # Untimed passes retain the restored member until the next advance past it or close.
                self.assertEqual(len(session.batches), 1)
                self.assertEqual(batch['left'], 1)
                self.assertEqual(batch['answers'], [b'a', None, None])
            else:
                self.assertFalse(session.batches)
            self.assertIsNone(plan.stopped)
        finally:
            session.close()
        self.assertFalse(session.batches)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_parent_receives_a_cut_wall_batch(self):
        budget, sess = self._make_batch_session(keep_workers=True, kind='wall')
        try:
            requests = [dict(kind=D.WALL_KIND, logical_cell_id=str(i)) for i in range(3)]
            tokens = [R.canonical_json(request) for request in requests]
            batch, worker, _ = self._attach_batch(sess, kind='wall', batch_seconds=4.0, token=tokens[0])
            batch.update(requests=list(requests), tokens=tokens, left=3, pass_key='walls',
                         schedule=({}, [(None, position, (0.0,)*6, token) for position, token in enumerate(tokens, 7)]))
            sess.members.update({token: (batch, index) for index, token in enumerate(tokens)})
            sess._pass_bucket('walls', batch_seconds=4.0)
            sess.stats.setdefault('returned', 0)
            with patch.object(OwnedBatchDispatch, '_measure_result', return_value=['decided', 'returned', 'returned']) as receive:
                self.assertTrue(sess.check())       # eager: the kept worker is free before the parent claims
            self.assertEqual(receive.call_args.kwargs['batch_seconds'], 4.0)
            self.assertEqual((batch['decided'], batch['returned'], sess.stats['returned']), (1, 2, 2))
            self.assertEqual(sess.returned, set(tokens[1:]))
            (held, last, rows), = sess.take_handbacks()
            self.assertEqual((last, [row[1] for row in rows]), (7, [8, 9]))
            timing, = sess.take_timings('walls')
            self.assertEqual(timing['returned'], 2)
            self.assertNotIn(batch, sess.batches)       # nothing of it is left to claim
            # A returned wall at the frontier goes back to the parent, which computes it itself.
            self.assertIsNone(sess.claim(requests[1], budget))
            self.assertEqual(sess.returned, {tokens[2]})
            self.assertEqual((sess.stats['adopted'], sess.stats['declined'], sess.waits), (0, 0, 0))
        finally:
            sess.close()


class StopEveryChildTests(unittest.TestCase):
    def test_an_interface_session_stops_the_second_child_when_the_first_cannot_be_confirmed(self):
        stopped = []

        def child(name, error=None):
            def stop():
                stopped.append(name)
                if error is not None:
                    raise error
            return SimpleNamespace(stop=stop)

        session = object.__new__(D.InterfaceParallelSession)
        session.jobs = {1: dict(child=child('first', OSError('unconfirmed'))), 2: dict(child=child('second'))}
        session.pool = None
        with self.assertRaisesRegex(OSError, 'unconfirmed'):
            session._stop()
        self.assertEqual(stopped, ['first', 'second'])
        self.assertEqual(len(session.jobs), 2)      # nothing is released while a stop is unconfirmed


if __name__ == '__main__':
    unittest.main()
