"""#126: a pool's launch width under a core booking or ceiling counts the machine's free cores, not the booking's.

In set mode the processor load never cuts a pool, and whatever else does is reported with the count asked for."""
import os
from types import SimpleNamespace
import unittest
from unittest import mock

from atlas_shared.execution import budgets as R
from atlas_shared.machine import resources_gate as RG
from atlas_shared.machine import resources_monitor as MON
from atlas_tectonics._private.integration import prepared_interval_driver as PID
from atlas_tectonics._private.integration.geometry import partition_parallel as PP
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics._private.integration.parallel import interface_worker_selection as IWS
from atlas_tectonics.integration.coupling import pressure_walls as PW
from atlas_tectonics.integration.parallel import dispatch as D
from atlas_tectonics.integration.parallel import profile as PF
from atlas_tectonics.integration.parallel import selection as SEL

GIB = 1 << 30


def _machine(busy, physical=8):
    return {'physical_cores': physical, 'logical_cpus': 2*physical, 'busy_cores': busy, 'load_percent': 0.0,
            'available_bytes': 24*GIB, 'total_bytes': 32*GIB}


def _width(busy, environ, physical=8):
    machine = _machine(busy, physical)
    chosen = RG.setting(machine, environ)
    real, RG.os.environ = RG.os.environ, environ     # run_cores reads the booking from the environment
    try:
        return RG.launch_width(machine, chosen, 256 << 20)
    finally:
        RG.os.environ = real


class LaunchWidth(unittest.TestCase):
    def test_other_work_on_the_machine_does_not_empty_a_booking(self):
        # 8 cores, 1.712 busy with other work: 6.8 are free, so four booked cores keep their three workers
        self.assertEqual(_width(1.712, {RG.BOOKED: '4'}), 3)
        self.assertEqual(_width(1.712, {RG.SETTING: 'adaptive,cores=4'}), 3)

    def test_the_booking_is_still_a_ceiling_and_a_busy_machine_still_steps_down(self):
        self.assertEqual(_width(0.0, {RG.BOOKED: '4'}), 3)
        self.assertEqual(_width(5.5, {RG.BOOKED: '4'}), 2)      # 8-5 = 3 free: the parent and two workers
        self.assertEqual(_width(7.9, {RG.BOOKED: '4'}), 1)      # never below one

    def test_without_a_booking_the_width_is_unchanged(self):
        self.assertEqual(_width(1.712, {}), 5)                  # 8-1.212 = 6.8 free: the parent and five workers
        self.assertEqual(_width(0.0, {}), 7)

    def test_select_composed_and_automatic_resources_use_available_cores(self):
        parent = {'real_peak_bytes': 0, 'logical_peak_bytes': 0}
        series = {'median_percent': 0.0}
        for env, busy, iws_expected, auto_ok, auto_workers in (
            ({RG.BOOKED: '4'}, 1.712, 3, True, 3),
            ({RG.SETTING: 'adaptive,cores=4'}, 1.712, 3, True, 3),
            ({RG.BOOKED: '4'}, 5.5, 2, True, 2),
            ({RG.BOOKED: '4'}, 7.9, 1, False, 0),
        ):
            machine = _machine(busy)
            self.assertAlmostEqual(RG.available_cores(machine, 4), min(4, RG.free_cores(machine, 8)))
            with mock.patch.dict(os.environ, env, clear=False), \
                 mock.patch.object(MON, 'reading', return_value=machine), \
                 mock.patch.object(MON, 'process_rss', return_value=(0, 0)), \
                 mock.patch.object(MON, 'load_series', return_value=series):
                os.environ.pop(RG.BOOKED if RG.BOOKED not in env else RG.SETTING, None)
                decision = IWS.select_composed(parent=parent, logical_budget_bytes=32*GIB)
                self.assertEqual(decision['chosen'], iws_expected)

                probe = SEL._Automatic()
                probe.policy = SEL.InterfaceParallelPolicy(mode='auto', workers=4, stage='ale', child_bytes=320 << 20)
                probe.budget = R.WorkBudget(32*GIB, max_predicate_work_units=1 << 40)
                probe.workers = 4
                self.assertIs(probe._resources(), auto_ok)
                if auto_ok:
                    self.assertEqual(probe.workers, auto_workers)
                else:
                    self.assertEqual(probe.decision['gates'][0]['value']['workers'], auto_workers)


class SetMode(unittest.TestCase):
    SET = 'manual,cores=7,memory_gib=8'

    def setUp(self):
        self.series = mock.Mock(return_value={'median_percent': 0.0})
        for patch in (mock.patch.dict(os.environ), mock.patch.object(MON, 'load_series', self.series),
                      mock.patch.object(MON, 'process_rss', return_value=(0, 0)),
                      mock.patch.object(MON, '_run', {}), mock.patch.object(MON, '_stored', {})):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop(RG.BOOKED, None)
        self.budget = R.WorkBudget(32*GIB, max_predicate_work_units=1 << 40)

    def machine(self, setting, *, busy=1.65, free=24*GIB):
        os.environ[RG.SETTING] = setting
        patch = mock.patch.object(MON, 'reading', return_value=dict(_machine(busy), available_bytes=free))
        patch.start()
        self.addCleanup(patch.stop)

    def policy(self, workers=6, **fields):
        return SEL.InterfaceParallelPolicy(mode='auto', workers=workers, child_bytes=320 << 20, **fields)

    def admit(self, policy, **options):
        probe = SEL._Automatic()
        probe.policy, probe.budget = policy, self.budget
        return probe, probe._resources(**options)

    def select(self):
        return IWS.select_composed(parent={'real_peak_bytes': 0, 'logical_peak_bytes': 0},
                                   logical_budget_bytes=32*GIB)

    def test_load_cuts_adaptive_mode_only(self):
        for setting, stage, first, expected in (('adaptive,cores=7', None, False, 5), (self.SET, None, True, 6),
                                                (self.SET, 'ale', True, 6), (self.SET+',ale=7', 'ale', True, 7),
                                                ('manual,cores=4,memory_gib=8,ale=4', 'ale', True, 4)):
            for busy in (1.65,) if setting.startswith('adaptive') else (1.65, 7.9):
                with self.subTest(setting=setting, stage=stage, busy=busy):
                    self.machine(setting, busy=busy)
                    probe, admitted = self.admit(self.policy(stage=stage), first_sample=first, retry_sample=not first)
                    self.assertTrue(admitted)
                    self.assertEqual(probe.workers, expected)
                    self.assertEqual(probe.decision['notes'], [])
                    cpu = probe.decision['gates'][0]['value']
                    self.assertEqual('cpu_load_applied' in cpu, setting.startswith('manual'))
                    self.assertEqual(self.select()['chosen'], expected)
        self.series.reset_mock()
        self.admit(self.policy(), first_sample=True)
        self.admit(self.policy(), retry_sample=True)
        self.series.assert_not_called()

    def test_a_policy_with_no_stage_stops_at_the_set_cores(self):
        self.machine('manual,cores=4,memory_gib=8')
        probe, admitted = self.admit(self.policy())
        self.assertTrue(admitted)
        self.assertEqual((probe.workers, probe.decision['notes']), (3, ['cpu: 3 of 6 requested workers admitted']))

    def test_one_set_core_starts_none_and_says_so(self):
        self.machine('manual,cores=1,memory_gib=8', busy=0.0)
        probe, admitted = self.admit(self.policy(stage='ale'))
        self.assertFalse(admitted)
        self.assertEqual(probe.decision['reason'], 'cpu')
        self.assertEqual(probe.decision['detail'],
                         'the parent needs the one set core; 0 of 1 requested workers admitted')
        self.assertEqual(self.select()['reason'], 'one: no count fits: cores')

    def test_memory_shortfall_names_the_count_asked_for(self):
        self.machine(self.SET, free=4000 << 20)      # 2 x 450 MiB below 4,000-3,072, three are not
        probe, admitted = self.admit(self.policy())
        self.assertTrue(admitted)
        self.assertEqual((probe.workers, probe.decision['notes']), (2, ['memory: 2 of 6 requested workers admitted']))
        self.machine('adaptive,cores=7', busy=0.0, free=4000 << 20)
        probe, _ = self.admit(self.policy())
        self.assertEqual((probe.workers, probe.decision['notes']), (2, []))
        self.machine(self.SET, free=3000 << 20)
        probe, admitted = self.admit(self.policy())
        self.assertFalse(admitted)
        self.assertEqual(probe.decision['reason'], 'memory')
        self.assertIn('0 of 6 requested workers admitted', probe.decision['detail'])

    def test_later_interval_selection_keeps_each_stage_width(self):
        self.machine(self.SET+',ale=2,pressure=4')
        selection = {'decision': self.select()}
        self.assertEqual(IWS.policy_from_selection(selection)['workers'], 2)
        self.assertEqual(PID.selected_pressure_policy(worker_selection=selection)['workers'], 4)
        self.machine(self.SET, free=5*GIB)           # physical cold fallback 448 MiB (+2 MiB launcher): 5*450 > 2048 MiB room
        decision = self.select()
        self.assertLess(decision['chosen'], 6)
        self.assertIn('6 requested, refused by: memory', decision['reason'])
        self.machine('adaptive,cores=7')
        decision = self.select()
        self.assertNotIn('stage_widths', decision)
        self.assertNotIn('requested', decision['reason'])
        self.assertEqual(PID.selected_pressure_policy(worker_selection={'decision': decision})['workers'], 5)

    def test_rolling_pass_reports_a_cut_a_refusal_and_a_session_that_did_not_open(self):
        store, code = PF.open_store(None)[0], 'b'*64
        record = PF.current_binding(self.budget, code=code, family='interface')
        shared = mock.Mock(kept=(), budget=None, **{'active.return_value': True})
        parent = SimpleNamespace(policy=self.policy(batch_seconds=10.0, horizon=64, batch_jobs=8), budget=self.budget,
            store=store, code=code, leaves=8, bucket=0, width_text=('0x1', '0x1'), admitted=True, context=None,
            observer=SimpleNamespace(instrumented=False, session=None), shared_session=shared,
            decision={'binding': dict(record, timing_changed=False), 'reason': None})
        rolling = SEL._Rolling(parent)
        rolling.family = 'interface'
        self.machine(self.SET, free=3000 << 20)
        rolling._open()
        rolling._open()
        self.assertEqual(len(rolling.notes), 1)
        self.assertIn('0 of 6 requested workers admitted', rolling.notes[0])
        shared.admit_workers.assert_called_with(0)
        self.machine(self.SET, free=4000 << 20)
        self.assertIsNotNone(rolling._open())
        self.assertEqual(rolling.notes[1:], ['memory: 2 of 6 requested workers admitted'])
        shared.admit_workers.assert_called_with(2)
        for setting, tail in ((self.SET, '; 6 of 6 requested workers admitted, none started'), ('adaptive', '')):
            self.machine(setting, busy=0.0)
            parent.shared_session = None
            closed = mock.Mock(plan={'funding': 'parent storage refused'}, **{'open.return_value': False})
            with mock.patch.object(D, 'BatchParallelSession', return_value=closed):
                self.assertIsNone(rolling._open())
            self.assertEqual(rolling.notes[-1], 'session: parent storage refused'+tail)
            parent.shared_session = mock.Mock(kept=(), **{'active.return_value': False, 'ended.return_value': ('lost', None)})
            self.assertIsNone(rolling._open())
            self.assertEqual(rolling.notes[-1], 'session: lost'+tail)

    def partition(self, budget=None, opened=True):
        """What a moving partition with enough missing rows says when it tries to start workers."""
        bundle = dict(geometry=SimpleNamespace(interval_id='i'), current='c', regions=[], max_components=1,
                      grid=SimpleNamespace(lines=[], origin=(), basis=()))
        arena = mock.MagicMock(resource=budget or self.budget)
        ahead = PP.LookAhead(iter(()), None, arena, (self.policy(), None, None), bundle)
        session = mock.Mock(plan={}, last_error='no process', **{'open.return_value': opened})
        with mock.patch.object(PP, 'PartitionSupportSession', return_value=session) as made, \
             mock.patch.object(PP, 'emit') as emit:
            self.assertIs(ahead._session(), session if made.called and opened else None)
        return [call.args[1] for call in emit.call_args_list]

    def test_partition_reports_why_it_has_fewer_workers(self):
        self.machine(self.SET)
        self.assertEqual(self.partition(), [])
        self.assertEqual(self.partition(opened=False),
                         ['partition workers: session: no process; 6 of 6 requested workers admitted, none started'])
        none = '; 0 of 6 requested workers admitted, none started'
        self.assertEqual(self.partition(R.WorkBudget(32*GIB)),
                         ['partition workers: the legacy byte-charged work ledger cannot fund a worker'+none])
        with mock.patch.object(PP.SlotLease, 'attempt', return_value=None):
            self.assertEqual(self.partition(), ['partition workers: budget: no room for the shared inputs'+none])
        with mock.patch.object(PW, '_transport_fits', return_value=False):
            self.assertEqual(self.partition(),
                             ['partition workers: the shared inputs exceed the transport envelope'+none])
        self.machine(self.SET, free=4000 << 20)
        self.assertEqual(self.partition(), ['partition workers: memory: 2 of 6 requested workers admitted'])
        self.machine(self.SET, free=3000 << 20)
        self.assertEqual(self.partition(), ['partition workers: memory'+none])
        self.machine('adaptive', free=3000 << 20)
        self.assertEqual(self.partition(), [])

    def test_pressure_walls_report_a_cut_and_a_session_that_did_not_open(self):
        for free, opened, expected in ((4000 << 20, True, 'memory: 2 of 6 requested workers admitted'),
                                       (24*GIB, True, None),
                                       (24*GIB, False, 'no process; 6 of 6 requested workers admitted, none started')):
            with self.subTest(free=free, opened=opened):
                self.machine(self.SET, free=free)
                walls = PW._Run.__new__(PW._Run)
                walls.budget, walls.todo, walls.report, walls.session = self.budget, range(PW.MIN_WALLS), {'gates': []}, None
                session = mock.Mock(plan={}, last_error='no process', **{'open.return_value': opened})
                with mock.patch.object(PW, 'interpreter_seed'), mock.patch.object(PW, '_ParentSharedInputs') as shared, \
                     mock.patch.object(PW, '_transport_fits', return_value=True), \
                     mock.patch.object(PW, 'PressureWallSession', return_value=session), \
                     mock.patch.object(walls, 'top_up'):
                    shared.return_value.ids = []
                    self.assertIs(walls._open(self.policy(stage='pressure'), None, [], [], [], None, [],
                                              dict(width=1, max_leaves=1)), opened)
                self.assertEqual(walls.report['detail'], expected)

    def test_heat_call_names_the_ledger_when_it_cuts_the_workers(self):
        for asked, free_workers, expected in ((6, 3, 'ledger'), (6, 6, None), (200, 200, None)):    # 100 faces
            budget = SimpleNamespace(available_bytes=FP.LEDGER_HEADROOM+free_workers*FP.METER.CHILD_START)
            state = dict(FP._state, workers=asked, again=None, calls=[], totals=dict(FP._state['totals']))
            with mock.patch.object(FP, '_state', state), \
                 mock.patch.object(FP.METER, 'active', return_value=SimpleNamespace(categories=None, failed=False)), \
                 mock.patch('atlas_tectonics._private.integration.heat.check3_recording.reconstruction_entry'), \
                 mock.patch.object(FP, '_saved', side_effect=InterruptedError):
                with self.assertRaises(InterruptedError):
                    FP.reconstruct_faces(None, None, [], budget=budget, cancelled=None, certification_precisions=None,
                                         work=None, retain=None, _wanted=100)
            self.assertEqual(state['calls'][0]['workers'], min(free_workers, 100))
            self.assertEqual(state['calls'][0].get('limited_by'), expected)

    def test_heat_retry_names_what_cut_its_workers(self):
        def worker_fails_once(pool, kernel, prepared, face_ids, order, count, rows, census, done, seen, call, **_):
            if call['restarted']:
                return None
            budget.available_bytes = FP.LEDGER_HEADROOM+room*FP.METER.CHILD_START
            return 0, 'worker lost'

        def serial(kernel, prepared, face_ids, order, rows, census, done, *_, **__):
            for index in order:
                done[index] = True

        faces = FP.MIN_FACES+1       # one fails, so the rest still qualify for workers
        for asked, room, left, restarted, workers, limit in (
                (6, 3, faces, True, 3, 'ledger'), (6, 6, faces, True, None, None), (faces, faces, faces, True, None, None),
                (6, 1, faces, False, 0, 'the ledger affords 1'), (6, 1, FP.MIN_FACES, False, None, None)):
            with self.subTest(asked=asked, room=room, faces=left):
                budget = SimpleNamespace(available_bytes=FP.LEDGER_HEADROOM+asked*FP.METER.CHILD_START)
                state = dict(FP._state, workers=asked, again=None, hold=None, calls=[], events=[], fallbacks=[], problems=0,
                             totals=dict.fromkeys(FP._state['totals'], 0))
                pool = SimpleNamespace(workers=[], stop=lambda *_, **__: None)
                with mock.patch.object(FP, '_state', state), \
                     mock.patch.object(FP.METER, 'active', return_value=SimpleNamespace(categories=None, failed=False)), \
                     mock.patch('atlas_tectonics._private.integration.heat.check3_recording.reconstruction_entry'), \
                     mock.patch.multiple(FP, _saved=mock.Mock(return_value=None), _kept=mock.Mock(return_value=pool),
                                         _collect=worker_fails_once, _serial=serial):
                    FP.reconstruct_faces(None, {'neumann': ()}, list(range(left)), budget=budget, cancelled=None,
                                         certification_precisions=None, work=None, retain=None)
                call, short = state['calls'][0], state['fallbacks'][0]
                self.assertEqual((call['workers'], call['fallback'], call['restarted']), (asked, 'worker lost', restarted))
                self.assertNotIn('limited_by', call)
                for record in (call, short):
                    self.assertEqual(record.get('retry_workers'), workers)
                    self.assertEqual((record.get('retry_limited_by') or '')[:len(limit or '')], limit or '')
                    self.assertEqual('retry_limited_by' in record, limit is not None)

    def test_certification_rejects_oversize_before_mkdir_and_cleans_partial_folder(self):
        from pathlib import Path
        import tempfile
        budget = R.WorkBudget(1 << 24)
        solution = SimpleNamespace(proposal=SimpleNamespace(
            native_faces=SimpleNamespace(_json=b'0123456789abcdef', _resource=budget)))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(ValueError, 'before write'):
                PID.P26ReceivingCapture.certification(
                    solution, output_directory=root, limits={'max_store_bytes': 8}, bounds_chunks=(b'ok',))
            self.assertFalse((root/'receiving-certification').exists())
            with self.assertRaisesRegex(ValueError, 'max_store_bytes'):
                PID.P26ReceivingCapture.certification(
                    solution, output_directory=root, limits={'max_store_bytes': 16},
                    bounds_chunks=(b'x'*20,))
            self.assertFalse((root/'receiving-certification').exists())

    def test_receiving_capture_accepts_paths_past_max_path(self):
        import shutil
        import tempfile
        from atlas_shared.execution import save_points as SP

        budget = R.WorkBudget(1 << 24)
        solution = SimpleNamespace(proposal=SimpleNamespace(
            native_faces=SimpleNamespace(_json=b'0123456789abcdef', _resource=budget)))
        flow = SimpleNamespace(_metadata=b'{}', _arrays={'a': b'abcdefgh'})
        tmp = tempfile.mkdtemp()
        root = SP.absolute_path(tmp)
        try:
            deep = root.joinpath(*('d'*56 for _ in range(5)))
            deep.mkdir(parents=True)
            self.assertGreater(len(str(deep).removeprefix('\\\\?\\')), 260)
            output, destination = PID.P26ReceivingCapture._output(deep)
            captured = PID.P26ReceivingCapture._flow(
                flow, 'native_flow', output, destination, {'max_array_bytes': 64})
            flow_file = output/captured['arrays']['a']['file']
            self.assertGreater(len(str(flow_file).removeprefix('\\\\?\\')), 260)
            self.assertTrue(flow_file.is_file())
            cert = PID.P26ReceivingCapture.certification(
                solution, output_directory=deep, limits={'max_store_bytes': 64},
                bounds_chunks=(b'ok',))
            cert_file = output/cert['bounds']['preimage_file']['file']
            self.assertGreater(len(str(cert_file).removeprefix('\\\\?\\')), 260)
            self.assertTrue(cert_file.is_file())
        finally:
            shutil.rmtree(root)


if __name__ == '__main__':
    unittest.main()
