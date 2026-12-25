"""Slice 1 dynamic resource adaptation fixtures (DESIGN-r3 §7).

Three deterministic, untimed fixtures with injected monitor readings:
1. Pure ``resource_room`` arithmetic, ``aiv620`` reference case, ordered ``kept`` shrink,
   opening vs keeping cold floor, explicit ``rss_cap_bytes`` memory refusal in adaptive mode,
   and ``_leaf_prewarm_fits`` cap/tree-RSS handling.
2. Real ``Schedule`` + ``BatchParallelSession`` seam with fake worker handles, including
   first-open ``OSError`` and memory deferral retry, unconfirmed-stop escape, and
   ``_has_room`` reuse while width and session ownership are unchanged.
3. Matched ``manual`` (``set-mode``) pair with injected monitor readings exercising the
   real ``BatchParallelSession._receive``/``claim``/``_adopt`` path. Verifies synthetic
   payload parity, scheduling state, adoption/decline, JSON-serialisable summary counters
   (saved to ``differential-parallel-NN.json`` on live runs; round-tripped through a test
   ``run.json`` here) with profiling off, and ``#134`` ``workers`` rows with
   profiling on. Does not verify actual scientific output parity, actual restored
   checkpoint state, actual publication-envelope fields (e.g. ``checkpoint_hits``), or
   live worker-process peak RSS (all remain open §7 obligations).
"""
from collections import deque
import hashlib
import json
import os
from pathlib import Path
import psutil
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

from atlas_shared.execution import budgets as R
from atlas_shared.execution import profiling as PROFILING
from atlas_shared.execution import schedule as RB
from atlas_shared.machine import resources_gate as RG
from atlas_shared.machine import resources_monitor as MON
from atlas_tectonics._private.integration import run_fresh_interval as RUN
from atlas_tectonics._private.integration.parallel import interface_worker_selection as IWS
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.parallel import dispatch as D
from atlas_tectonics.integration.parallel import profile as PF
from atlas_tectonics.integration.parallel import selection as SEL
from atlas_tectonics.integration.parallel.binding import VOLUME_SCHEMA
from atlas_tectonics.integration.parallel.results import FitWitness, FundedMeasure
from atlas_tectonics.integration.resources import canonical_json

GIB = 1 << 30
MIB = 1 << 20


def _machine(available_bytes, *, physical=8, busy=0.0, total_bytes=32 * GIB):
    return {
        'physical_cores': physical,
        'logical_cpus': 2 * physical,
        'busy_cores': busy,
        'load_percent': 100.0 * busy / (2 * physical),
        'available_bytes': available_bytes,
        'total_bytes': total_bytes,
    }


def _fake_worker(rss, *, batch=None, retire=False):
    stopped = []
    closed = []
    worker = SimpleNamespace(
        rss=rss,
        batch=batch,
        _retire=retire,
        exited=False,
        cancelled=False,
        bad_end=None,
        baseline=SimpleNamespace(close=lambda: closed.append(True)),
        process=SimpleNamespace(poll=lambda: None),
        stop=lambda: stopped.append('worker'),
        _stopped=stopped,
        _closed=closed,
    )
    if batch is not None:
        batch['child'] = SimpleNamespace(stop=lambda: stopped.append('child'))
    return worker


class ResourceRoomArithmeticTest(unittest.TestCase):
    """Fixture 1: pure resource_room arithmetic, aiv620 iv2, ordered shrink, cold floor, prewarm."""

    def test_aiv620_reference_keeps_six_workers(self):
        # Reference aiv620 iv2: 8.00 GiB cap, 3.47 GiB prior whole-interval peak, 5.47 GiB heat peak
        # vs geometry worker phase peak, measured worker peak 0.12-0.23 GiB vs 0.797 + 0.002 GiB booked.
        policy_type = lambda: SEL.ALE_DEFAULT_POLICY
        machine = _machine(16 * GIB, physical=8, busy=0.0, total_bytes=32 * GIB)
        parent = {
            'real_peak_bytes': int(3.47 * GIB),
            'logical_peak_bytes': 0,
            'phase_parent_peak_bytes': int(3.47 * GIB),
        }
        decision = IWS.select(
            policy_type=policy_type,
            child_baseline_bytes=D.CHILD_BASELINE,
            parent_storage_bytes=D.PARENT_STORAGE,
            raw_result_bytes=0,
            parent=parent,
            machine=machine,
            logical_budget_bytes=32 * GIB,
            ceiling=6,
            cores=7,
            available_bytes=16 * GIB,
            mode='manual',
            rss_cap_bytes=8 * GIB,
            worker_bytes=int(0.23 * GIB),
            tree_rss_bytes=int(0.50 * GIB),
            current_rss_bytes=int(0.50 * GIB),
        )
        self.assertEqual(decision['chosen'], 6)
        self.assertGreaterEqual(decision['free_at_launch']['cap_room_bytes'], 6 * (int(0.23 * GIB) + RG.LAUNCHER_BYTES))

        # Contrast: ledger booking (0.797 GiB) + whole-interval heat peak (5.47 GiB) cuts below 6.
        overcharged = IWS.select(
            policy_type=policy_type,
            child_baseline_bytes=D.CHILD_BASELINE,
            parent_storage_bytes=D.PARENT_STORAGE,
            raw_result_bytes=0,
            parent={
                'real_peak_bytes': int(5.47 * GIB),
                'logical_peak_bytes': 0,
                'phase_parent_peak_bytes': int(5.47 * GIB),
            },
            machine=machine,
            logical_budget_bytes=32 * GIB,
            ceiling=6,
            cores=7,
            available_bytes=16 * GIB,
            mode='manual',
            rss_cap_bytes=8 * GIB,
            worker_bytes=int(0.797 * GIB),
            tree_rss_bytes=0,
            current_rss_bytes=0,
        )
        self.assertLess(overcharged['chosen'], 6)

    def test_phase_scoped_cap_growth_no_double_reserve_and_no_floor_tax(self):
        # OS side keeps RESERVE_BYTES + FLOOR_BYTES + os_parent_growth; cap side takes neither reserve nor floor tax.
        room = RG.resource_room(
            available_bytes=20 * GIB,
            worker_bytes=500 * MIB,
            tree_rss_bytes=2 * GIB,
            rss_cap_bytes=4 * GIB,
            os_parent_growth_bytes=3 * GIB,
            cap_parent_growth_bytes=1 * GIB,
        )
        self.assertEqual(room['os_base_bytes'], 17 * GIB)
        self.assertEqual(room['os_room_bytes'], 15 * GIB)
        self.assertEqual(room['os_admit_room_bytes'], 14 * GIB)
        self.assertEqual(room['cap_room_bytes'], 1 * GIB)
        self.assertEqual(room['cap_admit_room_bytes'], room['cap_room_bytes'])
        self.assertTrue(room['admit_open'](2))   # 2 * 502 MiB = 1004 MiB <= 1024 MiB cap room (no 1 GiB cap tax)
        self.assertFalse(room['admit_open'](3))  # 3 * 502 MiB > 1024 MiB cap room

        # Falling, steady, and recovering availability / tree RSS behave symmetrically across modes.
        unit = 400 * MIB + RG.LAUNCHER_BYTES
        for avail, tree, expected_fit in (
            (10 * GIB, 2 * GIB, True),
            (10 * GIB, 8 * GIB + 1, False),
            (2 * GIB, 1 * GIB, False),
            (10 * GIB, 1 * GIB, True),
        ):
            r = RG.resource_room(
                available_bytes=avail,
                worker_bytes=400 * MIB,
                tree_rss_bytes=tree,
                rss_cap_bytes=8 * GIB,
                kept=[(400 * MIB, False), (400 * MIB, False)],
            )
            self.assertEqual(r['fits_now'](2), expected_fit)
        # Concurrent commitment reduces both OS and cap room identically.
        base = RG.resource_room(available_bytes=10 * GIB, worker_bytes=400 * MIB, tree_rss_bytes=1 * GIB, rss_cap_bytes=4 * GIB)
        conc = RG.resource_room(available_bytes=10 * GIB, worker_bytes=400 * MIB, tree_rss_bytes=1 * GIB, rss_cap_bytes=4 * GIB,
                                concurrent_bytes=512 * MIB)
        self.assertEqual(base['os_room_bytes'] - conc['os_room_bytes'], 512 * MIB)
        self.assertEqual(base['cap_room_bytes'] - conc['cap_room_bytes'], 512 * MIB)
        self.assertEqual(conc['unit_bytes'], unit)
        self.assertNotIn('process_meter', RG.__dict__)

    def test_cold_floor_ram_reserve_saturation_and_live_n_check(self):
        worker = 1200 * MIB
        unit = worker + RG.LAUNCHER_BYTES
        # Cold launch with os_room == n * unit (zero FLOOR_BYTES slack) must fail admit_open(n), while 1 fits.
        cold = RG.resource_room(available_bytes=RG.RESERVE_BYTES + 2 * unit, worker_bytes=worker)
        self.assertEqual(cold['os_room_bytes'], 2 * unit)
        self.assertFalse(cold['admit_open'](2))
        self.assertTrue(cold['admit_open'](1))

        # Higher policy.ram_reserve_bytes stays enforced on the OS admission side.
        strict_reserve = RG.resource_room(
            available_bytes=RG.RESERVE_BYTES + RG.FLOOR_BYTES + 2 * unit,
            worker_bytes=worker,
            ram_reserve_bytes=RG.RESERVE_BYTES + RG.FLOOR_BYTES + unit,
        )
        self.assertFalse(strict_reserve['admit_open'](2))
        self.assertTrue(strict_reserve['admit_open'](1))

        # Exact-fit already-funded n stays running (saturated) across [RESERVE, RESERVE + FLOOR + unit).
        kept = [(unit, False), (unit, False)]
        for slack in (0, RG.FLOOR_BYTES // 2, RG.FLOOR_BYTES + unit - 1):
            sat = RG.resource_room(available_bytes=RG.RESERVE_BYTES + slack, worker_bytes=worker, kept=kept)
            self.assertTrue(sat['fits_now'](2))
            self.assertFalse(sat['admit_open'](3))
            self.assertEqual(sat['shrink_target'](2), (2, 'saturated', None))

        # fits_now rejects requested width != len(kept).
        with self.assertRaises(ValueError):
            sat['fits_now'](3)
        with self.assertRaises(ValueError):
            sat['shrink_target'](1)

    def test_ordered_kept_shrink_idle_vs_busy_retire_and_negative_room(self):
        # Six idle workers at 0.35 GiB, unit 0.45 GiB: room 0.30 GiB -> 5 (not 2); room 0.05 GiB -> 4 (not 0).
        worker = int(0.45 * GIB) - RG.LAUNCHER_BYTES
        six_idle = [(int(0.35 * GIB), True)] * 6
        room_030 = RG.resource_room(
            available_bytes=RG.RESERVE_BYTES + int(0.30 * GIB), worker_bytes=worker, kept=six_idle)
        self.assertEqual(room_030['shrink_target'](6), (5, 'shrink', 'available_ram'))
        room_005 = RG.resource_room(
            available_bytes=RG.RESERVE_BYTES + int(0.05 * GIB), worker_bytes=worker, kept=six_idle)
        self.assertEqual(room_005['shrink_target'](6), (4, 'shrink', 'available_ram'))

        # Negative room alone does not force zero when idle exits suffice.
        room_neg_idle = RG.resource_room(
            available_bytes=RG.RESERVE_BYTES - int(0.20 * GIB), worker_bytes=worker, kept=six_idle)
        self.assertEqual(room_neg_idle['shrink_target'](6), (4, 'shrink', 'available_ram'))

        # Reverse-kept order: busy 100 + idle 490 (unit 500) retains 100 (400 growth, not 10).
        w500 = 500 * MIB - RG.LAUNCHER_BYTES
        kept_mixed = [(100 * MIB, False), (490 * MIB, True)]
        mixed = RG.resource_room(available_bytes=RG.RESERVE_BYTES + 50 * MIB, worker_bytes=w500, kept=kept_mixed)
        self.assertEqual(mixed['open_need'](1), 400 * MIB)
        self.assertEqual(mixed['shrink_need'](1), (400 - 490) * MIB)
        self.assertEqual(mixed['shrink_target'](2), (1, 'shrink', 'available_ram'))

        # Busy retiring 490 gets zero RSS credit and retains residual growth 10 MiB.
        kept_busy = [(100 * MIB, False), (490 * MIB, False)]
        busy = RG.resource_room(available_bytes=RG.RESERVE_BYTES + 50 * MIB, worker_bytes=w500, kept=kept_busy)
        self.assertEqual(busy['shrink_need'](1), 410 * MIB)
        self.assertEqual(busy['shrink_need'](0), 410 * MIB)
        self.assertEqual(busy['shrink_target'](2), (0, 'parent_pressure', 'available_ram'))

        # Negative OS room and negative cap room with no reclaimable idle return 0 (never -1), parent_pressure.
        self.assertEqual(RG.step_down(2, lambda n: False, floor=1), 0)
        neg_os = RG.resource_room(available_bytes=RG.RESERVE_BYTES - 10 * MIB, worker_bytes=w500, kept=kept_busy)
        self.assertEqual(neg_os['shrink_target'](2), (0, 'parent_pressure', 'available_ram'))
        neg_cap = RG.resource_room(available_bytes=20 * GIB, tree_rss_bytes=5 * GIB, rss_cap_bytes=4 * GIB,
                                   worker_bytes=w500, kept=kept_busy)
        self.assertEqual(neg_cap['shrink_target'](2), (0, 'parent_pressure', 'rss_cap'))

        # zero_optional distinct from parent_pressure when ending idle satisfies shrink_fits(0).
        zero_opt = RG.resource_room(available_bytes=RG.RESERVE_BYTES + 5 * MIB, worker_bytes=w500,
                                    kept=[(490 * MIB, True)])
        self.assertEqual(zero_opt['shrink_target'](1), (0, 'zero_optional', 'available_ram'))

        # Pending unconfirmed exit blocks admit_open until cleared.
        pending = RG.resource_room(available_bytes=20 * GIB, worker_bytes=w500, kept=[(100 * MIB, False)],
                                   exits_pending=True)
        self.assertFalse(pending['admit_open'](2))
        cleared = RG.resource_room(available_bytes=20 * GIB, worker_bytes=w500, kept=[(100 * MIB, False)],
                                   exits_pending=False)
        self.assertTrue(cleared['admit_open'](2))

    def test_leaf_prewarm_fits_uses_launch_fixed_cap_and_full_tree_rss(self):
        # Live free RAM is ample (16 GiB), so recomputing memory_limits() would allow prewarm.
        # Launch-fixed cap (1 GiB) and full tree RSS (parent 200 MiB + child 200 MiB = 400 MiB) must refuse 2 x 386 MiB.
        machine = _machine(16 * GIB, physical=4, busy=0.0, total_bytes=32 * GIB)
        for env in ({RG.SETTING: 'manual,cores=4,memory_gib=16'}, {RG.SETTING: 'adaptive,cores=4,memory_gib=16'}):
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=False), \
                 mock.patch.object(RUN.MONITOR, 'reading', return_value=machine):
                os.environ.pop(RG.BOOKED, None)
                self.assertTrue(RUN._leaf_prewarm_fits(rss_cap_bytes=1 * GIB, tree_rss_bytes=200 * MIB))
                self.assertFalse(RUN._leaf_prewarm_fits(rss_cap_bytes=1 * GIB, tree_rss_bytes=400 * MIB))
                # Even if parent RSS alone (200 MiB) fits, full tree RSS (400 MiB) refuses.
                with mock.patch.object(RUN.MONITOR, 'process_rss', return_value=(200 * MIB, 400 * MIB)):
                    self.assertFalse(RUN._leaf_prewarm_fits(rss_cap_bytes=1 * GIB))
                # Incomplete process tree reading refuses optional prewarm.
                with mock.patch.object(RUN.MONITOR, 'process_rss', return_value=None):
                    self.assertFalse(RUN._leaf_prewarm_fits(rss_cap_bytes=1 * GIB))

    def test_process_rss_incomplete_reading_and_adaptive_no_double_subtraction(self):
        # AccessDenied on a child or children() failure returns None; NoSuchProcess skips exiting child.
        exiting = SimpleNamespace(memory_info=mock.Mock(side_effect=psutil.NoSuchProcess(2)))
        denied = SimpleNamespace(memory_info=mock.Mock(side_effect=psutil.AccessDenied(3)))
        alive = SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=150 * MIB))
        me_ok = SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=200 * MIB),
                                children=lambda recursive=True: [alive, exiting])
        me_denied = SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=200 * MIB),
                                    children=lambda recursive=True: [alive, denied])
        me_fail = SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=200 * MIB),
                                  children=mock.Mock(side_effect=psutil.AccessDenied(1)))
        with mock.patch.object(psutil, 'Process', return_value=me_ok):
            self.assertEqual(MON.process_rss(), (200 * MIB, 350 * MIB))
        with mock.patch.object(psutil, 'Process', return_value=me_denied):
            self.assertIsNone(MON.process_rss())
        with mock.patch.object(psutil, 'Process', return_value=me_fail):
            self.assertIsNone(MON.process_rss())

        # Real _Automatic in adaptive mode with NO cap passed must NOT invent free - 2 GiB
        # and double-subtract the run's own 5 GiB tree RSS (16 GiB machine, 8 GiB free, 5 GiB tree).
        budget = R.WorkBudget(32 * GIB, max_predicate_work_units=1 << 40)
        probe = SEL._Automatic()
        probe.policy = SEL.InterfaceParallelPolicy(mode='auto', workers=4, child_bytes=320 * MIB)
        probe.budget = budget
        probe.workers = 4
        with mock.patch.dict(os.environ, {RG.SETTING: 'adaptive,cores=8'}, clear=False), \
             mock.patch.object(MON, 'reading', return_value=_machine(8 * GIB, physical=8, total_bytes=16 * GIB)), \
             mock.patch.object(MON, 'process_rss', return_value=(5 * GIB, 5 * GIB)):
            os.environ.pop(RG.BOOKED, None)
            self.assertTrue(probe._resources())
        self.assertIsNone(probe._last_rss_cap)
        self.assertEqual(probe.workers, 4)

        # policy_from_selection carries rss_cap_bytes and phase_parent_peak_bytes and omits when absent.
        parent = {'real_peak_bytes': 3 * GIB, 'logical_peak_bytes': 0, 'phase_parent_peak_bytes': 2 * GIB}
        machine = _machine(16 * GIB, physical=8, total_bytes=32 * GIB)
        dec = IWS.select(
            policy_type=lambda: SEL.ALE_DEFAULT_POLICY,
            child_baseline_bytes=D.CHILD_BASELINE,
            parent_storage_bytes=D.PARENT_STORAGE,
            raw_result_bytes=0,
            parent=parent,
            machine=machine,
            logical_budget_bytes=32 * GIB,
            ceiling=4,
            cores=7,
            mode='adaptive',
            rss_cap_bytes=10 * GIB,
            worker_bytes=300 * MIB,
            tree_rss_bytes=1 * GIB,
            current_rss_bytes=1 * GIB,
        )
        pol_args = IWS.policy_from_selection({'decision': dec})
        self.assertEqual(pol_args['rss_cap_bytes'], 10 * GIB)
        self.assertEqual(pol_args['phase_parent_peak_bytes'], 2 * GIB)
        legacy_dec = {'chosen': 2, 'inputs': {'parent': {'real_peak_bytes': 1 * GIB, 'logical_peak_bytes': 0}}}
        legacy_args = IWS.policy_from_selection({'decision': legacy_dec})
        self.assertNotIn('rss_cap_bytes', legacy_args)
        self.assertNotIn('phase_parent_peak_bytes', legacy_args)

        # select_composed refuses memory when process_rss() is incomplete.
        with mock.patch.dict(os.environ, {RG.SETTING: 'adaptive,cores=8'}, clear=False), \
             mock.patch.object(MON, 'reading', return_value=machine), \
             mock.patch.object(MON, 'load_series', return_value={'median_percent': 0.0}), \
             mock.patch.object(MON, 'process_rss', return_value=None):
            os.environ.pop(RG.BOOKED, None)
            inc = IWS.select_composed(parent={'real_peak_bytes': 0, 'logical_peak_bytes': 0},
                                      logical_budget_bytes=32 * GIB, rss_cap_bytes=12 * GIB)
        self.assertEqual(inc['chosen'], 1)
        self.assertFalse(inc['checks']['1']['memory'])
        self.assertEqual(inc['inputs']['rss_cap_bytes'], 12 * GIB)

    def test_explicit_rss_cap_in_adaptive_mode_refuses_memory(self):
        # An explicitly supplied rss_cap_bytes enforces the cap in adaptive mode (vs uncapped admitting 7).

        budget = R.WorkBudget(32 * GIB, max_predicate_work_units=1 << 40)
        machine = _machine(20 * GIB, physical=8, busy=0.0, total_bytes=32 * GIB)
        with mock.patch.dict(os.environ, {RG.SETTING: 'adaptive,cores=8,memory_gib=4'}, clear=False), \
             mock.patch.object(MON, 'reading', return_value=machine), \
             mock.patch.object(MON, 'process_rss', return_value=(int(3.8 * GIB), int(3.8 * GIB))):
            os.environ.pop(RG.BOOKED, None)
            uncapped = SEL._Automatic()
            uncapped.family = 'interface'
            uncapped.policy = SEL.InterfaceParallelPolicy(mode='auto', workers=8, stage='pressure', child_bytes=320 * MIB)
            uncapped.budget = budget
            uncapped.workers = 8
            self.assertTrue(uncapped._resources())
            self.assertEqual(uncapped.workers, 7)

            capped = SEL._Automatic()
            capped.family = 'interface'
            capped.policy = SEL.InterfaceParallelPolicy(
                mode='auto', workers=8, stage='pressure', child_bytes=320 * MIB, rss_cap_bytes=4 * GIB)
            capped.budget = budget
            capped.workers = 8
            self.assertFalse(capped._resources())
            self.assertEqual(capped.decision['reason'], 'memory')


class ScheduleSessionSeamTest(unittest.TestCase):
    """Fixture 2: real Schedule + BatchParallelSession seam with fake workers."""

    def _make_session(self, workers_list):
        session = D.BatchParallelSession.__new__(D.BatchParallelSession)
        session.owner = SimpleNamespace(state='ACTIVE', condition=threading.Condition(), revoke=lambda: None)
        session.closed = False
        session.keep = True
        session.workers = len(workers_list)
        session.kept = list(workers_list)
        session.batches = []
        session.pool = None
        session._pool_workers = 0
        session._retired_pools = []
        session.cause = None
        session.last_error = None
        session._immediate_reuse = False
        session.stats = {'refused': 0, 'returned': 0, 'recycled': 0}
        session.seconds = {'recycle': 0.0}
        session.returned = set()
        session.rows = deque()
        session._received_timings = {}
        session.discard_returned = lambda token: session.returned.discard(token)
        session.active = lambda: not session.closed and session.cause is None
        session.check = lambda: True
        session.running = lambda: sum(1 for w in session.kept if w.batch is not None)
        session.take_handbacks = lambda: []
        session.can_hold_batch = lambda: True
        session.done = lambda batch: False
        session.retire = lambda batch: None
        session.settle = lambda: []
        session.batch_seconds = 10.0
        session.launches = []
        session._record_stat = lambda *a, **kw: None
        session._record_second = lambda *a, **kw: None

        def launch(jobs, timeout):
            index = len(session.launches)
            batch = {'index': index, 'left': len(jobs), 'tokens': list(range(len(jobs))), 'jobs': jobs}
            session.launches.append(batch)
            session.batches.append(batch)
            return batch

        session.launch = launch
        return session

    def test_admit_workers_completion_order_and_recovery_cancel_retire(self):
        # [w0 busy, w1 busy, w2 idle, w3 busy] in exact kept order.
        w0 = _fake_worker(100 * MIB, batch={'index': 0})
        w1 = _fake_worker(200 * MIB, batch={'index': 1})
        w2 = _fake_worker(490 * MIB, batch=None)
        w3 = _fake_worker(300 * MIB, batch={'index': 2})
        session = self._make_session([w0, w1, w2, w3])

        # Lowering to 2 ends idle w2 synchronously first, then marks busy w3 _retire=True while keeping w3 inside kept.
        live = session.admit_workers(2)
        self.assertEqual(live, 3)
        self.assertEqual(session.kept, [w0, w1, w3])
        self.assertEqual(w2._stopped, ['worker'])
        self.assertFalse(w0._retire)
        self.assertFalse(w1._retire)
        self.assertTrue(w3._retire)

        # Completion order: unmarked w0 finishes first while len(kept)==3 > workers==2 -> ended immediately.
        self.assertIsNone(session._release(w0))
        self.assertEqual(session.kept, [w1, w3])
        self.assertEqual(w0._stopped, ['child'])
        # Next flagged w3 finishes -> still ended because _retire is True.
        self.assertIsNone(session._release(w3))
        self.assertEqual(session.kept, [w1])
        self.assertEqual(w3._stopped, ['child'])
        # w1 finishes while len(kept)==1 <= workers==2 and unmarked -> stays idle.
        self.assertIs(session._release(w1), w1)
        self.assertIsNone(w1.batch)

        # Recovery cancels _retire on a live busy surplus worker without starting a new one.
        w1_busy = _fake_worker(200 * MIB, batch={'index': 4})
        w4 = _fake_worker(150 * MIB, batch={'index': 3})
        session2 = self._make_session([w1_busy, w4])
        session2.admit_workers(1)
        self.assertTrue(w4._retire)
        self.assertEqual(session2.admit_workers(2), 2)
        self.assertFalse(w4._retire)

    def test_same_launch_shrink_at_646_and_933_without_gate_refusal(self):
        # At both Schedule.advance (:646) and _dispatch_pending (:933), pre-submit adapt lowers workers
        # to == running and stops that very launch without returning a nonempty _gate refusal.
        w0 = _fake_worker(200 * MIB, batch={'index': 0})
        w1 = _fake_worker(200 * MIB, batch={'index': 1})
        session = self._make_session([w0, w1])
        gate_calls = []
        adapt_calls = []
        recovered = []
        clock_val = [100.0]

        def adapt(*, before_launch=False):
            adapt_calls.append(before_launch)
            if before_launch and sched.workers > 2:
                sched.set_workers(2, limiting_resource='rss_cap', pressure=True)
                session.admit_workers(2)

        sched = RB.Schedule(
            session=lambda: session,
            estimate=lambda label: (5.0, 6.25),
            beyond=lambda: 0,
            workers=3,
            batch_seconds=10.0,
            batch_jobs=8,
            horizon=64,
            minimum_seconds=0.1,
            benefit_ratio=1.0,
            timeout_seconds=60.0,
            gate=lambda: gate_calls.append('gate') or None,
            adapt=adapt,
            clock=lambda: clock_val[0],
        )
        sched.session = session
        orig_recover = sched._recover
        sched._recover = lambda *a, **kw: (recovered.append(a), orig_recover(*a, **kw))[1]
        for i in range(10):
            sched.offer(('j', i), 0.0, 'cls')
        # In-flight 2 batches stay running; shrinking 3 -> 2 before submit blocks the 3rd launch.
        sched.advance()
        self.assertTrue(adapt_calls)
        self.assertEqual(len(session.launches), 0)
        self.assertEqual(sched.workers, 2)
        self.assertIsNone(sched.stopped)
        self.assertEqual(recovered, [])
        self.assertEqual(gate_calls, [])

        # Same check inside _dispatch_pending (:933) with a pending owed row while running == 1 and workers starts at 2.
        w_one = _fake_worker(200 * MIB, batch={'index': 0})
        session2 = self._make_session([w_one])
        session2.returned = {99}
        adapt2_count = []

        def adapt2(*, before_launch=False):
            adapt2_count.append(before_launch)
            if before_launch and sched2.workers > 1:
                sched2.set_workers(1, limiting_resource='available_ram', pressure=True)
                session2.admit_workers(1)

        sched2 = RB.Schedule(
            session=lambda: session2,
            estimate=lambda label: (5.0, 6.25),
            beyond=lambda: 0,
            workers=2,
            batch_seconds=10.0,
            batch_jobs=8,
            horizon=64,
            minimum_seconds=0.1,
            benefit_ratio=1.0,
            timeout_seconds=60.0,
            gate=lambda: None,
            adapt=adapt2,
            clock=lambda: clock_val[0],
        )
        sched2.session = session2
        sched2.offer(('j', 0), 0.0, 'cls')
        sched2.offer(('j', 1), 0.0, 'cls')
        entry = sched2.ahead[1]
        entry[2] = {'batch': None, 'last': 1}
        sched2.pending.append((entry, 1, (0.0, 0.0, 0.0, 0.0, 5.0, 5.0), 99))
        self.assertFalse(sched2._dispatch_pending(session2, settled=True))
        self.assertEqual(len(session2.launches), 0)
        self.assertEqual(sched2.workers, 1)
        self.assertIsNone(sched2.stopped)
        self.assertTrue(adapt2_count)

    def test_zero_handback_settles_before_later_and_width_mark_stays_armed(self):
        # When workers == 0 and running == 0, pending rows are released via _release_row BEFORE _later runs.
        session = self._make_session([])
        session.returned = {7, 8}
        events = []
        clock_val = [10.0]

        sched = RB.Schedule(
            session=lambda: session,
            estimate=lambda label: (5.0, 6.25),
            beyond=lambda: 0,
            workers=2,
            batch_seconds=10.0,
            batch_jobs=8,
            horizon=64,
            minimum_seconds=0.1,
            benefit_ratio=1.0,
            timeout_seconds=60.0,
            clock=lambda: clock_val[0],
        )
        sched.session = session
        orig_release = sched._release_row
        orig_later = sched._later
        sched._release_row = lambda s, m: (events.append(('release', m)), orig_release(s, m))[1]
        sched._later = lambda s, d, r: (events.append(('later', r)), orig_later(s, d, r))[1]
        for i in range(3):
            sched.offer(('j', i), 0.0, 'cls')
        for idx, tok in ((1, 7), (2, 8)):
            e = sched.ahead[idx]
            e[2] = {'batch': None, 'last': idx}
            sched.pending.append((e, idx, (0.0, 0.0, 0.0, 0.0, 5.0, 5.0), tok))
        sched.set_workers(0, limiting_resource='rss_cap', pressure=True)
        self.assertFalse(sched._dispatch_pending(session, settled=True))
        self.assertEqual([k for k, _ in events], ['release', 'release', 'later'])
        self.assertEqual(len(sched.pending), 0)
        self.assertIsNone(sched.ahead[1][2])
        self.assertIsNone(sched.ahead[2][2])
        self.assertEqual(session.returned, set())

        # Recovery clears _again and advances +1 only after WIDTH_RECHECK_SECONDS; _width_mark stays armed at ceiling.
        clock_val[0] = 50.0
        sched._again = (999, 999, 0, 0, 0, None)
        sched.set_workers(1, pressure=False, throttled=False)
        self.assertIsNone(sched._again)
        self.assertEqual(sched.report()['throttled_seconds'], 40.0)

        budget = R.WorkBudget(32 * GIB, max_predicate_work_units=1 << 40)
        store = PF.open_store(None)[0]
        code = 'c' * 64
        record = PF.current_binding(budget, code=code, family='interface')
        fake_kept = []
        shared = SimpleNamespace(
            kept=fake_kept,
            budget=budget,
            active=lambda: True,
            held_bytes=lambda: 0,
            held_units=lambda: 0,
            admit_workers=lambda n: None,
            pass_view=lambda *a, **kw: SimpleNamespace(
                active=lambda: True, keep=True, admit_workers=lambda n: None,
                stats={'adopted': 0, 'declined': 0}, waits=0),
        )
        parent = SimpleNamespace(
            policy=SEL.InterfaceParallelPolicy(mode='auto', workers=2, child_bytes=320 * MIB,
                                               batch_seconds=10.0, horizon=64, batch_jobs=8),
            budget=budget, store=store, code=code, leaves=8, bucket=0, width_text='0x1',
            admitted=True, context=None, rss_cap_bytes=8 * GIB,
            observer=SimpleNamespace(instrumented=False, session=None),
            shared_session=shared,
            decision={'binding': dict(record, timing_changed=False), 'reason': None},
        )
        rolling = SEL._Rolling(parent)
        rolling.family = 'interface'
        fake_clock = [100.0]
        with mock.patch.dict(os.environ, {RG.SETTING: 'manual,cores=3,memory_gib=8'}, clear=False), \
             mock.patch.object(RG, 'setting', wraps=RG.setting) as setting_spy, \
             mock.patch.object(MON, 'reading', return_value=_machine(16 * GIB, physical=4)), \
             mock.patch.object(MON, 'process_rss', return_value=(300 * MIB, 300 * MIB)), \
             mock.patch.object(MON, 'tree_mark', side_effect=lambda: (fake_clock[0], 0.0, 0.0)), \
             mock.patch.object(MON, 'others_load', return_value=0.0), \
             mock.patch.object(SEL, 'perf_counter', side_effect=lambda: fake_clock[0]):
            os.environ.pop(RG.BOOKED, None)
            self.assertIsNotNone(rolling._open())
            self.assertEqual(rolling.workers, rolling._ceiling)
            self.assertIsNotNone(rolling._width_mark)  # armed even at ceiling

            # Drop to 0 with two live busy workers (both flagged _retire after admit_workers(0)).
            # Unit is 450 MiB, so keep_need = 100 MiB > 51 MiB cap room at tree_rss = 7.95 GiB.
            w_a = _fake_worker(400 * MIB, batch={'index': 0})
            w_b = _fake_worker(400 * MIB, batch={'index': 1})
            fake_kept[:] = [w_a, w_b]
            admit_log = []
            rolling.session.admit_workers = lambda n: (
                admit_log.append(n),
                setattr(w_a, '_retire', n < 1),
                setattr(w_b, '_retire', n < 2),
            )
            with mock.patch.object(MON, 'process_rss', return_value=(300 * MIB, int(7.95 * GIB))):
                rolling._adapt(before_launch=True)
            self.assertEqual(rolling.workers, 0)
            self.assertTrue(w_a._retire)
            self.assertTrue(w_b._retire)
            # Recover before 30 s elapsed -> stays at 0.
            fake_clock[0] = 120.0
            rolling._widen()
            self.assertEqual(rolling.workers, 0)
            # Recover after 30 s elapsed -> steps +1 to 1, cancels w_a._retire only, clears _again.
            fake_clock[0] = 131.0
            rolling.schedule._again = (50, 50, 0, 1, 0, None)
            rolling._widen()
            self.assertEqual(rolling.workers, 1)
            self.assertFalse(w_a._retire)
            self.assertTrue(w_b._retire)
            self.assertIsNone(rolling.schedule._again)
            self.assertEqual(admit_log, [0, 1])
            self.assertEqual(setting_spy.call_count, 1)

    def test_first_open_memory_refusal_retries_and_unconfirmed_stop_escapes(self):
        budget = R.WorkBudget(32 * GIB, max_predicate_work_units=1 << 40)
        store = PF.open_store(None)[0]
        code = 'e' * 64
        record = PF.current_binding(budget, code=code, family='interface')
        admit_calls = []
        fake_clock = [100.0]
        session_holder = []

        def make_shared():
            return SimpleNamespace(
                kept=[],
                keep=True,
                budget=budget,
                active=lambda: True,
                held_bytes=lambda: 0,
                held_units=lambda: 0,
                admit_workers=lambda n: admit_calls.append(n),
                pass_view=lambda *a, **kw: session_holder[0],
            )

        shared = make_shared()
        parent = SimpleNamespace(
            policy=SEL.InterfaceParallelPolicy(mode='auto', workers=2, child_bytes=320 * MIB,
                                               batch_seconds=10.0, horizon=64, batch_jobs=8,
                                               minimum_seconds=0.0, rss_cap_bytes=8 * GIB),
            budget=budget, store=store, code=code, leaves=8, bucket=0, width_text='0x1',
            admitted=True, context=None,
            observer=SimpleNamespace(instrumented=False, session=None),
            shared_session=shared,
            decision={'binding': dict(record, timing_changed=False), 'reason': None},
        )
        rolling = SEL._Rolling(parent)
        rolling.family = 'interface'
        sess = self._make_session([])
        sess.active = lambda: True
        sess.admit_workers = lambda n: admit_calls.append(n)
        session_holder.append(sess)
        rolling.schedule.clock = lambda: fake_clock[0]
        rolling.schedule._estimate = lambda label: (5.0, 6.25)
        rolling.schedule._gate = lambda: None
        rolling.schedule._shippable = lambda job: True
        rolling.schedule._weigh = lambda job: ()
        for i in range(6):
            rolling.schedule.offer(('j', i), 0.0, 'cls')

        with mock.patch.dict(os.environ, {RG.SETTING: 'manual,cores=3,memory_gib=8'}, clear=False), \
             mock.patch.object(MON, 'tree_mark', side_effect=lambda: (fake_clock[0], 0.0, 0.0)), \
             mock.patch.object(MON, 'others_load', return_value=0.0), \
             mock.patch.object(SEL, 'perf_counter', side_effect=lambda: fake_clock[0]):
            os.environ.pop(RG.BOOKED, None)
            # First open hitting OSError in MON.reading defers cleanly (RB.LATER); retry opens and launches.
            with mock.patch.object(MON, 'reading', side_effect=OSError('monitor unavailable')):
                rolling.schedule.advance()
            self.assertIsNone(rolling.session)
            self.assertTrue(rolling.notes and rolling.notes[-1].startswith('open: '))
            self.assertEqual(rolling.schedule.pressure_events, 0)

            # Next open after DEFER refused for memory: retry capacity stays at 2 while pressure is recorded with min=0.
            fake_clock[0] += RB.DEFER + 1.0
            with mock.patch.object(MON, 'reading', return_value=_machine(2500 * MIB, physical=4)), \
                 mock.patch.object(MON, 'process_rss', return_value=(300 * MIB, 300 * MIB)):
                rolling.schedule.advance()
            self.assertIsNone(rolling.session)
            self.assertEqual(rolling.schedule.workers, 2)
            self.assertEqual(rolling.schedule.pressure_events, 1)
            self.assertEqual(rolling.schedule.min_admitted_workers, 0)
            self.assertEqual(admit_calls, [0])

            # Retry after 2 * DEFER elapses (second deferral backoff) with memory restored: opens a session and launches!
            fake_clock[0] += 2 * RB.DEFER + 1.0
            with mock.patch.object(MON, 'reading', return_value=_machine(16 * GIB, physical=4)), \
                 mock.patch.object(MON, 'process_rss', return_value=(300 * MIB, 300 * MIB)):
                rolling.schedule.advance()
            self.assertIsNotNone(rolling.session)
            self.assertEqual(rolling.workers, 2)
            self.assertGreaterEqual(len(sess.launches), 1)

        # Unconfirmed stop raised by shared.admit_workers inside _Rolling._open escapes Schedule.advance().
        def fail_stop(n):
            raise RuntimeError('optional child tree shutdown unconfirmed')

        shared_stop = make_shared()
        shared_stop.admit_workers = fail_stop
        parent2 = SimpleNamespace(
            policy=SEL.InterfaceParallelPolicy(mode='auto', workers=2, child_bytes=320 * MIB,
                                               batch_seconds=10.0, horizon=64, batch_jobs=8,
                                               minimum_seconds=0.0, rss_cap_bytes=8 * GIB),
            budget=budget, store=store, code=code, leaves=8, bucket=0, width_text='0x1',
            admitted=True, context=None,
            observer=SimpleNamespace(instrumented=False, session=None),
            shared_session=shared_stop,
            decision={'binding': dict(record, timing_changed=False), 'reason': None},
        )
        rolling2 = SEL._Rolling(parent2)
        rolling2.family = 'interface'
        rolling2.schedule.clock = lambda: fake_clock[0]
        rolling2.schedule._estimate = lambda label: (5.0, 6.25)
        rolling2.schedule._gate = lambda: None
        rolling2.schedule._shippable = lambda job: True
        rolling2.schedule._weigh = lambda job: ()
        for i in range(4):
            rolling2.schedule.offer(('j', i), 0.0, 'cls')
        with mock.patch.dict(os.environ, {RG.SETTING: 'manual,cores=3,memory_gib=8'}, clear=False), \
             mock.patch.object(MON, 'reading', return_value=_machine(2500 * MIB, physical=4)), \
             mock.patch.object(MON, 'process_rss', return_value=(300 * MIB, 300 * MIB)):
            os.environ.pop(RG.BOOKED, None)
            with self.assertRaisesRegex(RuntimeError, 'unconfirmed'):
                rolling2.schedule.advance()

    def test_incomplete_rss_defers_non_kept_skips_and_full_skips_per_piece_poll(self):
        budget = R.WorkBudget(32 * GIB, max_predicate_work_units=1 << 40)
        store = PF.open_store(None)[0]
        code = 'f' * 64
        record = PF.current_binding(budget, code=code, family='interface')
        w_live = _fake_worker(300 * MIB, batch={'index': 0})
        fake_kept = [w_live]
        admit_calls = []
        sess = self._make_session(fake_kept)
        sess.keep = True
        sess.admit_workers = lambda n: admit_calls.append(n)
        shared = SimpleNamespace(
            kept=sess.kept, keep=True, budget=budget, active=lambda: True,
            held_bytes=lambda: 0, held_units=lambda: 0,
            admit_workers=lambda n: admit_calls.append(n),
            pass_view=lambda *a, **kw: sess,
        )
        parent = SimpleNamespace(
            policy=SEL.InterfaceParallelPolicy(mode='auto', workers=2, child_bytes=320 * MIB,
                                               batch_seconds=10.0, horizon=64, batch_jobs=8,
                                               minimum_seconds=0.0, rss_cap_bytes=8 * GIB),
            budget=budget, store=store, code=code, leaves=8, bucket=0, width_text='0x1',
            admitted=True, context=None,
            observer=SimpleNamespace(instrumented=False, session=None),
            shared_session=shared,
            decision={'binding': dict(record, timing_changed=False), 'reason': None},
        )
        rolling = SEL._Rolling(parent)
        rolling.family = 'interface'
        fake_clock = [200.0]
        rolling.schedule.clock = lambda: fake_clock[0]
        rolling.schedule._estimate = lambda label: (5.0, 6.25)
        rolling.schedule._gate = lambda: None
        with mock.patch.dict(os.environ, {RG.SETTING: 'manual,cores=3,memory_gib=8'}, clear=False), \
             mock.patch.object(MON, 'reading', return_value=_machine(16 * GIB, physical=4)), \
             mock.patch.object(MON, 'tree_mark', side_effect=lambda: (fake_clock[0], 0.0, 0.0)), \
             mock.patch.object(MON, 'others_load', return_value=0.0), \
             mock.patch.object(SEL, 'perf_counter', side_effect=lambda: fake_clock[0]):
            os.environ.pop(RG.BOOKED, None)
            with mock.patch.object(MON, 'process_rss', return_value=(300 * MIB, 300 * MIB)):
                self.assertIsNotNone(rolling._open())
            rolling.schedule.session = sess
            mark = rolling._width_mark
            # Incomplete process_rss() returns False, keeps _width_mark armed, and leaves live worker untouched.
            with mock.patch.object(MON, 'process_rss', return_value=None):
                self.assertIs(rolling._adapt(before_launch=True), False)
            self.assertEqual(rolling._width_mark, mark)
            self.assertEqual(rolling.workers, 2)
            self.assertEqual(admit_calls, [2])  # only _open

            # Subsequent complete reading succeeds cleanly.
            with mock.patch.object(MON, 'process_rss', return_value=(300 * MIB, 300 * MIB)):
                self.assertIsNone(rolling._adapt(before_launch=True))

            # Non-kept session skips adaptation without reading process_rss().
            sess.keep = False
            with mock.patch.object(MON, 'process_rss', side_effect=AssertionError('must skip non-kept')):
                self.assertIsNone(rolling._adapt(before_launch=True))
            sess.keep = True

            # Sleeping or full _dispatch_pending never calls process_rss() per piece.
            w_second = _fake_worker(300 * MIB, batch={'index': 1})
            sess.kept.append(w_second)
            rolling.schedule.offer(('j', 0), 0.0, 'cls')
            rolling.schedule.offer(('j', 1), 0.0, 'cls')
            entry = rolling.schedule.ahead[1]
            entry[2] = {'batch': None, 'last': 1}
            sess.returned = {55}
            rolling.schedule.pending.append((entry, 1, (0.0, 0.0, 0.0, 0.0, 5.0, 5.0), 55))
            with mock.patch.object(MON, 'process_rss', side_effect=AssertionError('must skip when full')):
                self.assertFalse(rolling.schedule._dispatch_pending(sess, settled=True))
            self.assertEqual(rolling.schedule.pending[0][3], 55)

    def test_has_room_reused_when_width_unchanged_and_rechecked_on_transition(self):
        # ahead + idle do not imply room; _has_room is called once while width and session stay unchanged.
        room_calls = [0]
        adapt_flags = []
        sess = self._make_session([])
        sess.batches.append({'index': 0, 'left': 1, 'tokens': [0], 'jobs': [('j', 0)]})

        def can_hold():
            room_calls[0] += 1
            return False

        sess.can_hold_batch = can_hold
        sched = RB.Schedule(
            session=lambda: sess,
            estimate=lambda label: (5.0, 6.25),
            beyond=lambda: 0,
            workers=2,
            batch_seconds=10.0,
            batch_jobs=8,
            horizon=64,
            minimum_seconds=0.1,
            benefit_ratio=1.0,
            timeout_seconds=60.0,
            gate=lambda: None,
            adapt=lambda *, before_launch=False: adapt_flags.append(before_launch) or None,
            clock=lambda: 100.0,
        )
        sched.session = sess
        sched.offer(('j', 0), 0.0, 'cls')
        sched.advance()
        self.assertEqual(adapt_flags, [False])
        self.assertEqual(room_calls[0], 1)
        self.assertEqual(sess.launches, [])

        # _dispatch_pending: width unchanged -> 1 can_hold_batch() call; width raised -> rechecked once.
        sched._again = None
        room_calls[0] = 0
        sess.returned = {7}
        sched.offer(('j', 1), 0.0, 'cls')
        entry = sched.ahead[1]
        entry[2] = {'batch': None, 'last': 1}
        sched.pending.append((entry, 1, (0.0, 0.0, 0.0, 0.0, 5.0, 5.0), 7))
        self.assertFalse(sched._dispatch_pending(sess, settled=True))
        self.assertEqual(room_calls[0], 1)

        sched._again = None
        room_calls[0] = 0
        sess.kept.append(_fake_worker(200 * MIB, batch={'index': 0}))
        sched.set_workers(1)
        sched._adapt = lambda *, before_launch=False: (sched.set_workers(2), None)[1]
        self.assertFalse(sched._dispatch_pending(sess, settled=True))
        self.assertEqual(room_calls[0], 1)  # skipped before adapt (running == workers), checked once after widen

        sched._again = None
        room_calls[0] = 0
        sched.set_workers(2)
        sched._adapt = lambda *, before_launch=False: (sched.set_workers(3), None)[1]
        self.assertFalse(sched._dispatch_pending(sess, settled=True))
        self.assertEqual(room_calls[0], 2)  # checked before adapt, rechecked once after width changed 2 -> 3


class ManualInjectedMonitorPairTest(unittest.TestCase):
    """Fixture 3: matched set-mode pair with injected monitor readings verifying synthetic payload parity, scheduling state, adoption/decline, and JSON-serialisable summary."""

    @staticmethod
    def _volume_request(item):
        return {
            'schema': VOLUME_SCHEMA,
            'support_id': 'a' * 64,
            'logical_cell_id': f'cell-{item}',
            'endpoint': 'end',
            'time_s': ['0x0', '0x1'],
            'max_width_m3': ['0x1', '0x1'],
            'max_leaves': 8,
        }

    @staticmethod
    def _compute_volume(req):
        idx = int(req['logical_cell_id'].split('-')[1])
        record = dict(
            req,
            lower_m3=[hex(idx), '0x1'],
            upper_m3=[hex(idx + 1), '0x1'],
            positive_witness_m3=[hex(idx), '0x1'],
            leaves=1,
            met=True,
            work_units=10,
        )
        return canonical_json(record)

    def _make_session(self, budget, *, corrupt_first=False):
        session = D.BatchParallelSession.__new__(D.BatchParallelSession)
        session.owner = SimpleNamespace(state='ACTIVE', condition=threading.Condition(), revoke=lambda: None)
        session.closed = False
        session.keep = True
        session._immediate_reuse = False
        session.workers = 4
        session.kept = []
        session.batches = []
        session.members = {}
        session.handbacks = deque()
        session.pool = None
        session._pool_workers = 0
        session._retired_pools = []
        session._pass_callbacks = {}
        session._pass_data = {}
        session._returned_pass = {}
        session._origin = 1000.0
        session._any_done = threading.Event()
        session._heartbeat = lambda: None
        session.directory = None
        session._retained_input_bytes = 0
        session._input_refs = {}
        session.on_wait = None
        session.on_finish = None
        session.cause = None
        session.last_error = None
        session.stats = {'refused': 0, 'returned': 0, 'recycled': 0, 'started': 0, 'jobs': 0,
                         'results': 0, 'decided': 0, 'adopted': 0, 'declined': 0, 'retired': 0,
                         'peak_child_rss': 0, 'peak_child_ledger': 0, 'leaf_route_missing_adopted': 0}
        session.seconds = {'recycle': 0.0, 'receive': 0.0, 'adopt': 0.0}
        session.returned = set()
        session.rows = deque()
        session._received_timings = {}
        session.worker_exact = [0, 0, None]
        session.worker_phases = {}
        session.waits = 0
        session.wait_cpu = 0.0
        session.plan = {}
        session.budget = budget
        session.batch_seconds = 10.0
        session.held_bytes = lambda: 0
        session.held_units = lambda: 0
        session.discard_returned = lambda token: session.returned.discard(token)
        session.active = lambda: not session.closed and session.cause is None
        session.check = lambda: True
        session.running = lambda: sum(1 for w in session.kept if w.batch is not None)
        session.take_handbacks = lambda: []
        session.can_hold_batch = lambda: True
        session.done = lambda batch: batch.get('answers') is not None
        session.retire = lambda batch: None
        session.retire_pass = lambda pass_key: None
        session.clear_pass_callbacks = lambda pass_key: None
        session.settle = lambda: []
        session.pass_view = lambda *a, **kw: session
        max_workers_seen = [0]
        next_index = [0]

        def launch(jobs, timeout):
            index = next_index[0]
            next_index[0] += 1
            worker = next((w for w in session.kept if w.batch is None), None)
            if worker is None:
                worker = _fake_worker(300 * MIB, batch=None)
                session.kept.append(worker)
            tokens = [canonical_json(req) for req in jobs]
            answers = []
            for pos, req in enumerate(jobs):
                payload = self._compute_volume(req)
                digest = hashlib.sha256(payload).hexdigest()
                if corrupt_first and index == 0 and pos == 0:
                    payload = payload.replace(b'"0x0"', b'"0x9"', 1)
                answers.append((payload, digest))
            batch_digest = hashlib.sha256(f'batch-{index}'.encode('ascii')).hexdigest()
            fit = FitWitness.attempt(R, budget, D.CHILD_BASELINE, 1 << 20)
            self.assertIsNotNone(fit)
            child = SimpleNamespace(
                exited=True, served=True, worker=worker, peak_rss=300 * MIB, ledger_peak=0,
                body_seconds=5.0, elapsed=5.5, stop_seconds=0.0, done=threading.Event(),
                stop=lambda: None,
            )
            batch = dict(
                index=index, left=len(jobs), tokens=tokens, requests=list(jobs), jobs=jobs,
                digest=batch_digest, member_prefix=b'{"batch":"' + batch_digest.encode('ascii') + b'","index":',
                fit=fit, baseline=None, child=child, path='nonexistent-test-batch',
                dispatch=SimpleNamespace(result=lambda *a, **kw: answers, _future=SimpleNamespace(done=lambda: True)),
                timeout=timeout, kind='volume', batch_seconds=10.0, pass_key=None,
                answers=None, failed=False, results=0, decided=0, adopted=0, declined=0,
                answer_bytes=0, avoided_seconds=0.0, avoided_estimates=None,
                clock=[0.0, None, 0.0, None], worker_id=index, adopt_seconds=0.0, launch_seconds=0.0,
            )
            worker.batch = batch
            session.batches.append(batch)
            for pos, tok in enumerate(tokens):
                session.members[tok] = (batch, pos)
            session.stats['started'] += 1
            session.stats['jobs'] += len(jobs)
            max_workers_seen[0] = max(max_workers_seen[0], session.running())
            return batch

        session.launch = launch
        return session, max_workers_seen

    def _run_case(self, *, tree_rss_fn, enable_logging, clock_step=5.0):
        budget = R.WorkBudget(32 * GIB, max_predicate_work_units=1 << 40)
        store = PF.open_store(None)[0]
        code = 'd' * 64
        record = PF.current_binding(budget, code=code, family='interface')
        rss_cap = 6 * GIB
        fake_clock = [1000.0]
        peak_tree = [0]

        def next_tree_rss():
            tree = tree_rss_fn(fake_clock[0])
            peak_tree[0] = max(peak_tree[0], tree)
            return 300 * MIB, tree

        session, max_workers_seen = self._make_session(budget)
        jobs_data = [self._volume_request(i) for i in range(12)]
        consumed = [None] * len(jobs_data)
        sources = [None] * len(jobs_data)

        # Real cap and phase peak threaded through select() -> policy_from_selection() -> InterfaceParallelPolicy.
        machine_ok = _machine(16 * GIB, physical=8)
        sel_decision = IWS.select(
            policy_type=lambda: SEL.ALE_DEFAULT_POLICY,
            child_baseline_bytes=D.CHILD_BASELINE,
            parent_storage_bytes=D.PARENT_STORAGE,
            raw_result_bytes=0,
            parent={'real_peak_bytes': 1 * GIB, 'logical_peak_bytes': 0, 'phase_parent_peak_bytes': 1 * GIB},
            machine=machine_ok,
            logical_budget_bytes=32 * GIB,
            ceiling=4,
            cores=7,
            available_bytes=16 * GIB,
            mode='manual',
            rss_cap_bytes=rss_cap,
            worker_bytes=320 * MIB,
            tree_rss_bytes=300 * MIB,
            current_rss_bytes=300 * MIB,
        )
        policy_kwargs = IWS.policy_from_selection({'decision': sel_decision})
        policy = SEL.InterfaceParallelPolicy(
            **dict(policy_kwargs, batch_seconds=10.0, horizon=64, batch_jobs=2, minimum_seconds=0.0))
        parent = SimpleNamespace(
            policy=policy, budget=budget, store=store, code=code, leaves=8, bucket=0, width_text='0x1',
            admitted=True, context=None,
            observer=SimpleNamespace(instrumented=False, session=None),
            shared_session=session,
            decision={'binding': dict(record, timing_changed=False), 'reason': None},
        )
        worker_rows = []
        timing_exists = False

        def receive_one_batch():
            batch = next((b for b in session.batches if b['answers'] is None), None)
            if batch is not None:
                session._receive(batch)

        with tempfile.TemporaryDirectory() as tmpdir, \
             mock.patch.dict(os.environ, {RG.SETTING: 'manual,cores=5,memory_gib=6'}, clear=False), \
             mock.patch.object(MON, 'reading', return_value=machine_ok), \
             mock.patch.object(MON, 'process_rss', side_effect=next_tree_rss), \
             mock.patch.object(MON, 'tree_mark', side_effect=lambda: (fake_clock[0], 0.0, 0.0)), \
             mock.patch.object(MON, 'others_load', return_value=0.0), \
             mock.patch.object(SEL, 'perf_counter', side_effect=lambda: fake_clock[0]):
            os.environ.pop(RG.BOOKED, None)
            rec_record = {}
            recorder = PROFILING.Recorder(tmpdir, rec_record, clock=lambda: int(fake_clock[0] * 1e9)) if enable_logging else None
            token = PROFILING._CURRENT.set(recorder) if recorder is not None else None
            try:
                # Recorder must be active before _Rolling.__init__ so #134 binds self._log.
                rolling = SEL._Rolling(parent)
                rolling.family = 'interface'
                rolling.schedule.clock = lambda: fake_clock[0]
                rolling.schedule._estimate = lambda label: (5.0, 6.25)
                rolling.schedule._gate = lambda: None
                rolling.schedule._shippable = lambda job: True
                rolling.schedule._weigh = lambda job: ()
                for req in jobs_data:
                    rolling.schedule.offer(req, 0.0, 'cls')
                for step, req in enumerate(jobs_data):
                    fake_clock[0] += clock_step
                    rolling.schedule.advance()
                    if step in (1, 3, 5, 7, 9):
                        receive_one_batch()
                    rolling.schedule.reached()
                    claimed = session.claim(req, budget)
                    if claimed is not None:
                        self.assertIs(type(claimed), FundedMeasure)
                        self.assertIs(claimed.cls, G.DifferentialMeasure)
                        consumed[step] = claimed.encoded
                        sources[step] = 'worker'
                    else:
                        consumed[step] = self._compute_volume(req)
                        sources[step] = 'parent'
                while any(b['answers'] is None for b in session.batches):
                    receive_one_batch()
                fake_clock[0] += 35.0
                rolling._widen()
                rolling.close()
                # Test-local run.json envelope (live runs save these counters in differential-parallel-NN.json)
                # and scheduler-state dict (not actual _RollingInterfaces.finish or restored checkpoint state).
                run_path = Path(tmpdir) / 'run.json'
                run_path.write_text(
                    json.dumps({'interface_batches': rolling.summary()}), encoding='utf-8')
                recorded = json.loads(run_path.read_text(encoding='utf-8'))
                checkpoint = {
                    'last_position': rolling.schedule.position,
                    'pending_left': len(rolling.schedule.pending),
                    'committed_count': sum(1 for item in consumed if item is not None),
                }
                notes_count = len(rolling.notes)
            finally:
                if token is not None:
                    PROFILING._CURRENT.reset(token)
                if recorder is not None:
                    recorder.close('ok')
                log_path = Path(tmpdir) / PROFILING.FILENAME
                timing_exists = log_path.exists()
                if timing_exists:
                    for line in log_path.read_text(encoding='utf-8').splitlines():
                        entry = json.loads(line)
                        for row in entry.get('rows', ()):
                            if row[1] == 'workers':
                                worker_rows.append(row)
        expected = [self._compute_volume(req) for req in jobs_data]
        self.assertEqual(consumed, expected)
        return (recorded['interface_batches'], worker_rows, timing_exists, consumed, checkpoint,
                peak_tree[0], rss_cap, sources.count('worker'), sources.count('parent'),
                max_workers_seen[0], notes_count)

    def test_ample_vs_tight_manual_counters_rows_and_synthetic_payloads(self):
        # Verifies synthetic payload parity, scheduling state, adoption/decline, and JSON-serialisable
        # summary counters only (not actual science, restored checkpoint state, or live worker peak RSS).
        # Negative control: altered worker payload is declined by real BatchParallelSession._adopt().
        neg_budget = R.WorkBudget(32 * GIB, max_predicate_work_units=1 << 40)
        neg_session, _ = self._make_session(neg_budget, corrupt_first=True)
        neg_req = self._volume_request(0)
        neg_batch = neg_session.launch([neg_req], 60.0)
        neg_session._receive(neg_batch)
        self.assertIsNone(neg_session.claim(neg_req, neg_budget))
        self.assertEqual(neg_session.stats['declined'], 1)
        self.assertEqual(neg_session.cause, 'adoption declined')

        # Clock-driven injected readings; peak_tree <= rss_cap checks injected input only (not live worker peak).
        ample_fn = lambda now: 1 * GIB
        tight_fn = lambda now: int(5.95 * GIB) if 1010.0 <= now < 1090.0 else 1 * GIB
        for logging_on in (False, True):
            with self.subTest(logging_on=logging_on):
                (sum_a, rows_a, exists_a, bytes_a, ckpt_a, peak_a, cap_a,
                 wdone_a, pdone_a, maxw_a, notes_a) = self._run_case(
                    tree_rss_fn=ample_fn, enable_logging=logging_on)
                (sum_b, rows_b, exists_b, bytes_b, ckpt_b, peak_b, cap_b,
                 wdone_b, pdone_b, maxw_b, notes_b) = self._run_case(
                    tree_rss_fn=tight_fn, enable_logging=logging_on)
                rep_a, rep_b = sum_a['schedule'], sum_b['schedule']
                self.assertIsNone(rep_a['stopped'])
                self.assertIsNone(rep_b['stopped'])
                self.assertGreater(wdone_a, 0)
                self.assertEqual(sum_a['adopted'], wdone_a)
                self.assertEqual(sum_b['adopted'], wdone_b)
                self.assertGreater(maxw_a, 1)
                self.assertGreater(pdone_b, pdone_a)
                self.assertLessEqual(notes_a, PF.MAX_DECISIONS)
                self.assertLessEqual(notes_b, PF.MAX_DECISIONS)

                # JSON-serialisable summary counters round-tripped in test run.json even with profiling off
                # (live runs persist the four schedule counters in differential-parallel-NN.json).
                self.assertEqual(rep_a['pressure_events'], 0)
                self.assertEqual(rep_a['min_admitted_workers'], 4)
                self.assertIsNone(rep_a['last_limiting_resource'])
                self.assertEqual(rep_a['throttled_seconds'], 0.0)

                self.assertGreater(rep_b['pressure_events'], 0)
                self.assertLess(rep_b['min_admitted_workers'], 4)
                self.assertEqual(rep_b['last_limiting_resource'], 'rss_cap')
                self.assertGreater(rep_b['throttled_seconds'], 0.0)
                self.assertLessEqual(peak_a, cap_a)
                self.assertLessEqual(peak_b, cap_b)

                self.assertEqual(bytes_a, bytes_b)
                self.assertEqual(ckpt_a, ckpt_b)

                if logging_on:
                    self.assertTrue(exists_a and exists_b)
                    self.assertTrue(rows_a)
                    self.assertEqual(rows_a[0][3], 'set_mode_admission')
                    self.assertTrue(all(not r[3].startswith('pressure_') for r in rows_a))
                    self.assertTrue(any(r[3] == 'pressure_shrink' and r[5] == 'rss_cap' for r in rows_b))
                    self.assertTrue(any(r[3] == 'pressure_recover' for r in rows_b))
                else:
                    self.assertFalse(exists_a or exists_b)
                    self.assertEqual(rows_a, [])
                    self.assertEqual(rows_b, [])


if __name__ == '__main__':
    unittest.main()
