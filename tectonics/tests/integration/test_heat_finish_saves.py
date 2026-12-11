"""#91 Slice B: heat FINISH sub-phase save points (correction -> closed_guard -> issue)."""
from concurrent.futures import CancelledError
from contextlib import contextmanager
from fractions import Fraction as Q
import json
import os
from pathlib import Path
import tempfile
from types import MethodType
from unittest import TestCase, mock

import numpy as np

from atlas_shared.execution import budgets as RES
from atlas_shared.execution import process_meter as METER
from atlas_shared.execution import save_points as SP
from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.integration.heat import closed_owned as CL
from atlas_tectonics._private.integration.heat import continuation_guard as CG
from atlas_tectonics._private.integration.heat import correction_owned as C
from atlas_tectonics._private.integration.heat import finish_issue_owned as FI
from atlas_tectonics._private.integration.heat import finish_kernel_owned as FKO
from atlas_tectonics._private.integration.heat import forward_kernel as F
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics._private.integration.heat import heat_interval_spec as HIS
from atlas_tectonics._private.integration.heat import native_issuer as NI
from atlas_tectonics._private.integration.heat import predictor_saves as SAVES
from atlas_tectonics._private.integration.heat.meter_policy import HEAT
from atlas_tectonics.integration.heat import mimetic_heat as MH
from atlas_tectonics.integration.reuse import ExecutionContext
from .test_heat_finish_serial import _synthetic_problem
from . import test_heat_predictor_saves as TPS
from .test_mpq_hot_paths import _sheared_grid


class _Stop(RuntimeError):
    pass


@contextmanager
def _folder():
    with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
        yield Path(folder)


def _overflow_problem():
    """Closed problem whose full_candidate_check contains float('inf') in temperature_k."""
    old = [1.0, 2.0**40]
    cap = [2.0**-1000, 1.0]
    dt = 1.0
    src = [0.0, 0.0]
    qh = -Q(2**30)
    low = {'energy': [str(Q(old[0])), str(Q(old[1]))],
           'evidence': {'absolute_target_decimal': '1e-12',
                        'raw_outward_energy_decimal': [[(0, 1, '0'), (1, -1, '0')]]}}
    high = {'energy': [str(Q(old[0]) - qh), str(Q(old[1]) + qh)],
            'evidence': {'absolute_target_decimal': '1e-12',
                         'raw_outward_energy_decimal': [[(0, 1, str(qh)), (1, -1, str(-qh))]]}}
    return old, cap, dt, src, {}, ['f_0'], low, high


def _run_finish(args, *, saves=None, budget=None, target=Q(1, 10**12), observe=None):
    b = WorkBudget(1 << 30) if budget is None else budget
    try:
        with FKO.finish(*args, target, budget=b, observe=observe, saves=saves) as owned:
            res, info = owned.value
            return res._sealed, res.result_id, info, b
    except BaseException as exc:
        RES._drop_preserved_workspaces(exc)
        raise


def _raise_stage(name):
    def fail(*_, **__):
        raise AssertionError(f'{name} must not run when restored from save')
    return fail


class FinishSubPhaseSavesTests(TestCase):
    def _assert_same_info(self, got, want):
        for key in ('phase', 'predictor_solves_performed', 'low_pair_defect', 'high_pair_defect',
                    'limited_nonzero_faces', 'stability', 'correction', 'closed_guard_selection',
                    'orchestration_accounted_bytes'):
            self.assertEqual(got[key], want[key], msg=key)
        self.assertEqual([(s['stage'], s['operations']) for s in got['stage_inventories']],
                         [(s['stage'], s['operations']) for s in want['stage_inventories']])
        self.assertEqual(got['input_conversion_custody']['visited_objects'],
                         want['input_conversion_custody']['visited_objects'])

    def test_stop_after_correction_then_guard_then_issue_closed_modes(self):
        for mode in ('complete', 'bisect', 'fct', 'theta_zero'):
            with self.subTest(mode=mode), _folder() as folder:
                args = _synthetic_problem(8, 24, closed=True, mode=mode)
                ref_seal, ref_id, ref_info, ref_b = _run_finish(args)
                self.assertEqual(ref_b.reserved_bytes, 0)

                # (a) Stop after correction (inside CL._guard): heat-finish-correction.json committed; guard & issue absent.
                saves1 = SAVES.open_saves(f'call-{mode}')
                b1 = WorkBudget(1 << 30)
                with mock.patch.object(CL, '_guard', side_effect=_Stop('stop in guard')):
                    with self.assertRaises(_Stop):
                        _run_finish(args, saves=saves1, budget=b1)
                self.assertEqual(b1.reserved_bytes, 0)
                self.assertEqual(saves1.finish_written, ['correction'])
                self.assertTrue(saves1._path('finish-correction').is_file())
                self.assertFalse(saves1._path('finish-guard').exists())
                self.assertFalse(saves1._path('finish').exists())

                # (b) Resume with C._correct poisoned; stop inside FI._issue (before heat-finish.json exists!).
                saves2 = SAVES.open_saves(f'call-{mode}')
                b2 = WorkBudget(1 << 30)
                with mock.patch.object(C, '_correct', _raise_stage('C._correct')), \
                        mock.patch.object(FI, '_issue', side_effect=_Stop('stop in issue')):
                    with self.assertRaises(_Stop):
                        _run_finish(args, saves=saves2, budget=b2)
                self.assertEqual(b2.reserved_bytes, 0)
                self.assertEqual(saves2.finish_taken, ['correction'])
                self.assertEqual(saves2.finish_written, ['guard'])
                self.assertTrue(saves2._path('finish-guard').is_file())
                self.assertFalse(saves2._path('finish').exists())

                # Resume from heat-finish-guard.json with BOTH C._correct AND CL._guard poisoned -> bit-for-bit parity!
                saves3 = SAVES.open_saves(f'call-{mode}')
                with mock.patch.object(C, '_correct', _raise_stage('C._correct')), \
                        mock.patch.object(CL, '_guard', _raise_stage('CL._guard')):
                    seal3, id3, info3, b3 = _run_finish(args, saves=saves3)
                self.assertEqual(b3.reserved_bytes, 0)
                self.assertEqual((id3, seal3), (ref_id, ref_seal))
                self._assert_same_info(info3, ref_info)
                self.assertEqual(saves3.finish_taken, ['guard'])
                self.assertEqual(saves3.finish_written, ['issue'])
                self.assertEqual(saves3.taken, [])
                self.assertTrue(saves3._path('finish').is_file())

                # (c) Resume from heat-finish.json with ALL THREE poisoned -> bit-for-bit parity!
                saves4 = SAVES.open_saves(f'call-{mode}')
                with mock.patch.object(C, '_correct', _raise_stage('C._correct')), \
                        mock.patch.object(CL, '_guard', _raise_stage('CL._guard')), \
                        mock.patch.object(FI, '_issue', _raise_stage('FI._issue')):
                    seal4, id4, info4, b4 = _run_finish(args, saves=saves4)
                self.assertEqual(b4.reserved_bytes, 0)
                self.assertEqual((id4, seal4), (ref_id, ref_seal))
                self._assert_same_info(info4, ref_info)
                self.assertEqual(info4['stage_inventories'], info3['stage_inventories'])
                self.assertEqual(info4['input_conversion_custody'], info3['input_conversion_custody'])
                self.assertEqual(saves4.finish_taken, ['issue'])
                self.assertEqual(saves4.finish_written, [])

                # Exact WriteCost accounting across saves1 + saves2 + saves3 matches bytes written on disk.
                expected_bytes = sum(saves1._path(s).stat().st_size
                                     for s in ('finish-correction', 'finish-guard', 'finish'))
                self.assertEqual(saves1.cost.bytes + saves2.cost.bytes + saves3.cost.bytes, expected_bytes)
                self.assertEqual(saves3.record()['written_bytes'], saves3.cost.bytes)
                self.assertGreaterEqual(saves3.record()['write_seconds'], 0.0)
                self.assertEqual(saves4.cost.bytes, 0)
                self.assertEqual(len(list(folder.glob('*.tmp'))), 0)

    def test_public_guard_inf_float_and_contraction_round_trip(self):
        with _folder():
            args = _overflow_problem()
            ref_seal, ref_id, ref_info, _ = _run_finish(args)
            self.assertEqual(ref_info['correction']['full_candidate_check']['actual_public_pass'], False)
            self.assertEqual(ref_info['correction']['full_candidate_check']['temperature_k'][0], float('inf'))

            saves1 = SAVES.open_saves('call-overflow')
            with mock.patch.object(CL, '_guard', side_effect=_Stop('stop after correction')):
                with self.assertRaises(_Stop):
                    _run_finish(args, saves=saves1)
            saves2 = SAVES.open_saves('call-overflow')
            with mock.patch.object(C, '_correct', _raise_stage('C._correct')):
                seal2, id2, info2, _ = _run_finish(args, saves=saves2)
            self.assertEqual((id2, seal2), (ref_id, ref_seal))
            self._assert_same_info(info2, ref_info)

            saves3 = SAVES.open_saves('call-overflow')
            with mock.patch.object(C, '_correct', _raise_stage('C._correct')), \
                    mock.patch.object(CL, '_guard', _raise_stage('CL._guard')), \
                    mock.patch.object(FI, '_issue', _raise_stage('FI._issue')):
                seal3, id3, info3, _ = _run_finish(args, saves=saves3)
            self.assertEqual((id3, seal3), (ref_id, ref_seal))
            self._assert_same_info(info3, ref_info)

            # Also verify public_rounding_contraction dict with selection/rationals round-trips cleanly.
            contraction = dict(
                schema='atlas.conservative-public-rounding-contraction.r1',
                theta=Q(1, 2**64),
                selection=dict(status='FEASIBLE_COMMON_SCALAR_CERTIFIED', refinements=64,
                               evaluations=[dict(theta=Q(1), passed=False), dict(theta=Q(1, 2), passed=True)],
                               final_upper=Q(2, 2**64), maximality_claimed=False, invariant='tested'),
                original_bounds=(Q(1), Q(2**1000)),
                clipping_used=False, tolerance_changed=False,
                exact_cell_ledger_preserved_by_common_face_scalar=True)
            corr = dict(ref_info['correction'], public_rounding_contraction=contraction)
            saves_c = SAVES.open_saves('call-contraction')
            b_c = WorkBudget(64 << 20)
            saves_c.save_finish('correction', dict(
                corrected=[Q(1), Q(2)], faces=[(0, 1, Q(0))],
                limited=1, correction=corr, stage_inventories=[]), b_c)
            taken_c = SAVES.open_saves('call-contraction').take_finish('correction', b_c)
            self.assertEqual(taken_c['correction']['public_rounding_contraction'], contraction)
            self.assertEqual(b_c.reserved_bytes, 0)

    def test_open_boundary_skips_closed_guard_and_resumes_from_correction_then_issue(self):
        with _folder():
            args = _synthetic_problem(8, 24, closed=False, mode='complete')
            ref_seal, ref_id, ref_info, _ = _run_finish(args)
            self.assertFalse(ref_info['stability']['closed_source_free'])
            self.assertIsNone(ref_info['closed_guard_selection'])

            # Stop during FI._issue: correction saved, guard never created.
            saves1 = SAVES.open_saves('call-open')
            with mock.patch.object(FI, '_issue', side_effect=_Stop('stop in issue')):
                with self.assertRaises(_Stop):
                    _run_finish(args, saves=saves1)
            self.assertEqual(saves1.finish_written, ['correction'])
            self.assertTrue(saves1._path('finish-correction').is_file())
            self.assertFalse(saves1._path('finish-guard').exists())

            # Resume: skips C._correct, runs FI._issue, writes heat-finish.json.
            saves2 = SAVES.open_saves('call-open')
            with mock.patch.object(C, '_correct', _raise_stage('C._correct')):
                seal2, id2, info2, b2 = _run_finish(args, saves=saves2)
            self.assertEqual(b2.reserved_bytes, 0)
            self.assertEqual((id2, seal2), (ref_id, ref_seal))
            self._assert_same_info(info2, ref_info)
            self.assertEqual(saves2.finish_taken, ['correction'])
            self.assertEqual(saves2.finish_written, ['issue'])
            self.assertFalse(saves2._path('finish-guard').exists())

            # Resume again: skips C._correct and FI._issue.
            saves3 = SAVES.open_saves('call-open')
            with mock.patch.object(C, '_correct', _raise_stage('C._correct')), \
                    mock.patch.object(FI, '_issue', _raise_stage('FI._issue')):
                seal3, id3, info3, b3 = _run_finish(args, saves=saves3)
            self.assertEqual(b3.reserved_bytes, 0)
            self.assertEqual((id3, seal3), (ref_id, ref_seal))
            self._assert_same_info(info3, ref_info)
            self.assertEqual(saves3.finish_taken, ['issue'])

    def test_corrupt_truncated_wrong_schema_symlink_and_unreadable_stop_without_recomputing(self):
        with _folder():
            args = _synthetic_problem(6, 18, closed=True, mode='bisect')
            saves = SAVES.open_saves('call-bad')
            _run_finish(args, saves=saves)

            for stage, suffix in (('correction', 'finish-correction'),
                                  ('guard', 'finish-guard'),
                                  ('issue', 'finish')):
                path = saves._path(suffix)
                original = path.read_bytes()
                parsed = json.loads(original)
                bad_schema = dict(parsed, schema='other.schema')
                bad_stage = dict(parsed, stage='wrong')
                extra_key = dict(parsed, unexpected=1)
                bad_limited = dict(parsed, limited=True)
                bad_stage_inv = dict(parsed, stage_inventories=[{'__q__': ['1', '2']}])
                samples = [
                    b'',
                    original[:-15],
                    b'\xff\xfe',
                    b'[]',
                    json.dumps(bad_schema).encode(),
                    json.dumps(bad_stage).encode(),
                    json.dumps(extra_key).encode(),
                    json.dumps(bad_limited).encode(),
                    json.dumps(bad_stage_inv).encode(),
                ]
                if stage in ('correction', 'guard'):
                    bad_denom = json.loads(original)
                    bad_denom['corrected'][0] = ['1', '0']
                    bad_len = json.loads(original)
                    bad_len['corrected'].pop()
                    bad_face = json.loads(original)
                    bad_face['faces'][0][0] = True
                    with_residual = dict(parsed, residual=[['0', '1']] * len(parsed['corrected']))
                    samples.extend(json.dumps(x).encode() for x in (bad_denom, bad_len, bad_face, with_residual))
                if stage == 'guard':
                    bad_cert = json.loads(original)
                    del bad_cert['certificate']['passed']
                    samples.append(json.dumps(bad_cert).encode())
                if stage == 'issue':
                    bad_rid = dict(parsed, result_id='z' * 64)
                    bad_sealed = dict(parsed, sealed='not-json')
                    bad_non_ascii = dict(parsed, sealed='{\u00e9}')
                    samples.extend(json.dumps(x).encode() for x in (bad_rid, bad_sealed, bad_non_ascii))

                for data in samples:
                    with self.subTest(stage=stage, sample=data[:40]):
                        path.write_bytes(data)
                        with mock.patch.object(C, '_correct', _raise_stage('C._correct')), \
                                mock.patch.object(CL, '_guard', _raise_stage('CL._guard')), \
                                mock.patch.object(FI, '_issue', _raise_stage('FI._issue')):
                            with self.assertRaises(ValueError):
                                SAVES.open_saves('call-bad').take_finish(stage, WorkBudget(64 << 20))
                        self.assertTrue(path.is_file())  # committed save preserved for inspection/resume

                # Restore valid file, then verify unreadable PermissionError and refused budget do not recompute.
                path.write_bytes(original)
                with mock.patch.object(Path, 'read_bytes', side_effect=PermissionError('denied')), \
                        self.assertRaises(OSError):
                    SAVES.open_saves('call-bad').take_finish(stage, WorkBudget(64 << 20))
                with self.assertRaises(MemoryLimitError):
                    SAVES.open_saves('call-bad').take_finish(stage, WorkBudget(16))

                # Directory in place of file is refused by plain_path.
                path.unlink()
                path.mkdir()
                with self.assertRaises(SP.SavePointRefused):
                    SAVES.open_saves('call-bad').take_finish(stage, WorkBudget(64 << 20))
                path.rmdir()
                path.write_bytes(original)

            # Corrupt heat-finish-guard.json or heat-finish.json refuses directly inside FKO.finish without recomputing.
            guard_path = saves._path('finish-guard')
            guard_orig = guard_path.read_bytes()
            issue_path = saves._path('finish')
            issue_orig = issue_path.read_bytes()
            issue_path.write_bytes(issue_orig[:-10])
            with mock.patch.object(C, '_correct', _raise_stage('C._correct')), \
                    mock.patch.object(CL, '_guard', _raise_stage('CL._guard')), \
                    mock.patch.object(FI, '_issue', _raise_stage('FI._issue')):
                with self.assertRaises(ValueError):
                    _run_finish(args, saves=SAVES.open_saves('call-bad'))
            issue_path.unlink()
            guard_path.write_bytes(b'{}')
            with mock.patch.object(C, '_correct', _raise_stage('C._correct')), \
                    mock.patch.object(CL, '_guard', _raise_stage('CL._guard')), \
                    mock.patch.object(FI, '_issue', _raise_stage('FI._issue')):
                with self.assertRaises(ValueError):
                    _run_finish(args, saves=SAVES.open_saves('call-bad'))
            guard_path.write_bytes(guard_orig)
            issue_path.write_bytes(issue_orig)

            # Real symlink test if permitted on this OS, plus explicit SavePointRefused check.
            link_path = saves._path('finish')
            target_file = saves.folder / 'real.json'
            target_file.write_bytes(link_path.read_bytes())
            link_path.unlink()
            try:
                os.symlink(target_file, link_path)
            except OSError:
                with mock.patch.object(SP, 'plain_path', side_effect=SP.SavePointRefused('linked')), \
                        self.assertRaises(SP.SavePointRefused):
                    SAVES.open_saves('call-bad').take_finish('issue', WorkBudget(64 << 20))
            else:
                with self.assertRaises(SP.SavePointRefused):
                    SAVES.open_saves('call-bad').take_finish('issue', WorkBudget(64 << 20))

    def test_refused_retained_booking_in_finish_stops_without_recomputing(self):
        with _folder():
            args = _synthetic_problem(6, 18, closed=True, mode='complete')
            for cat, remove_suffixes, stop_in, should_fail in (
                    ('heat-finish-saved-result', (), None, ()),
                    ('heat-finish-saved-guard', ('finish',), FI, ('C._correct', 'CL._guard')),
                    ('heat-finish-saved-correction', ('finish', 'finish-guard'), CL, ('C._correct',))):
                saves0 = SAVES.open_saves(f'call-{cat}')
                with mock.patch.object(stop_in, '_issue' if stop_in is FI else '_guard',
                                       side_effect=_Stop('stop')) if stop_in else mock.MagicMock():
                    try:
                        _run_finish(args, saves=saves0)
                    except _Stop:
                        pass
                for suf in remove_suffixes:
                    saves0._path(suf).unlink(missing_ok=True)
                reserve = WorkBudget.reserve

                def refuse(budget, count, *, category='work', target_cat=cat):
                    if category == target_cat:
                        raise MemoryLimitError('refused')
                    return reserve(budget, count, category=category)

                saves = SAVES.open_saves(f'call-{cat}')
                b = WorkBudget(1 << 30)
                patches = [mock.patch.object(WorkBudget, 'reserve', refuse),
                           mock.patch.object(C, '_correct', _raise_stage('C._correct'))]
                if 'CL._guard' in should_fail or stop_in is None:
                    patches.append(mock.patch.object(CL, '_guard', _raise_stage('CL._guard')))
                if stop_in is None:
                    patches.append(mock.patch.object(FI, '_issue', _raise_stage('FI._issue')))
                with self.subTest(category=cat):
                    try:
                        for p in patches:
                            p.start()
                        with self.assertRaises(MemoryLimitError):
                            _run_finish(args, saves=saves, budget=b)
                    finally:
                        for p in reversed(patches):
                            p.stop()
                    self.assertEqual(b.reserved_bytes, 0)
                    self.assertEqual(saves.finish_taken, [])

    def test_disk_error_and_budget_refusal_on_save_continue_cleanly_with_zero_tmp_and_zero_reserved(self):
        with _folder() as folder:
            args = _synthetic_problem(6, 18, closed=True, mode='bisect')
            ref_seal, ref_id, _, _ = _run_finish(args)

            # Disk error during atomic_write (after writing temp chunks): continues, 0 .tmp files, 0 reserved bytes.
            saves_disk = SAVES.open_saves('call-disk')

            def failing_replace(*_, **__):
                raise PermissionError('disk full or locked')

            with mock.patch.object(SP, 'replace_with_retry', side_effect=failing_replace):
                seal, rid, _, b = _run_finish(args, saves=saves_disk)
            self.assertEqual((rid, seal), (ref_id, ref_seal))
            self.assertEqual(b.reserved_bytes, 0)
            self.assertEqual(saves_disk.finish_written, [])
            self.assertEqual(len(saves_disk.notes), 3)
            self.assertEqual(len(list(folder.glob('*.tmp'))), 0)

            # Budget refusal during save text reservation (when not meter.failed): continues cleanly.
            saves_budget = SAVES.open_saves('call-save-refused')
            reserve = WorkBudget.reserve

            def refuse_text(budget, count, *, category='work'):
                if category == 'heat-finish-save-text':
                    raise MemoryLimitError('no room for save text')
                return reserve(budget, count, category=category)

            with mock.patch.object(WorkBudget, 'reserve', refuse_text):
                seal2, rid2, _, b2 = _run_finish(args, saves=saves_budget)
            self.assertEqual((rid2, seal2), (ref_id, ref_seal))
            self.assertEqual(b2.reserved_bytes, 0)
            self.assertEqual(saves_budget.finish_written, [])
            self.assertEqual(len(saves_budget.notes), 3)

            # Cancellation during streamed write cleans up temp file and releases budget.
            saves_cancel = SAVES.open_saves('call-cancel')
            with mock.patch.object(SAVES, 'CHUNK', 7):
                saved_calls = [0]

                def cancel_stream():
                    saved_calls[0] += 1
                    if saved_calls[0] >= 2:
                        raise CancelledError('cancelled mid-stream')
                    return False

                b_stream = WorkBudget(64 << 20)
                with self.assertRaises(CancelledError):
                    saves_cancel.save_finish(
                        'issue',
                        dict(result_id='a' * 64, sealed=b'{"x":1}', low_pair_defect=Q(0),
                             high_pair_defect=Q(0), limited=0,
                             stability=dict(kind='k', closed_source_free=False),
                             correction=dict(
                                 branch='B', unchanged_bounds=(Q(0), Q(1)), full_candidate=[Q(1)],
                                 full_candidate_check=dict(exact_pass=True, actual_public_pass=True,
                                                           enthalpy_j=[1.0], temperature_k=[1.0]),
                                 final_check=dict(exact_pass=True, actual_public_pass=True,
                                                  enthalpy_j=[1.0], temperature_k=[1.0]),
                                 public_rounding_contraction=None, public_edge_fallbacks=None,
                                 surviving_correction_share=None, exact_low_ledger_preserved=True,
                                 fixed_exterior_transfers_preserved=True,
                                 one_antisymmetric_transfer_per_physical_face=True,
                                 full_admission_preserves_all_permitted_high_face_transfers=True,
                                 no_change_to_reconstruction_or_exact_degree3_moments=True),
                             closed_guard_selection=None, stage_inventories=[], input_conversion_custody={}),
                        b_stream, check=cancel_stream)
                self.assertEqual(b_stream.reserved_bytes, 0)
                self.assertEqual(len(list(folder.glob('*.tmp'))), 0)

    def test_under_active_meter_sequential_bursts_and_meter_failed_propagation(self):
        with _folder():
            args = _synthetic_problem(6, 18, closed=True, mode='bisect')
            saves = SAVES.open_saves('call-meter')
            _run_finish(args, saves=saves)

            budget = WorkBudget(16 << 30)
            meter = METER.open(budget, HEAT)
            self.assertIsNotNone(meter, METER.runtime(budget))
            try:
                for stage, suffix in (('correction', 'finish-correction'),
                                      ('guard', 'finish-guard'),
                                      ('issue', 'finish')):
                    entered, max_bursts, guard = [], [0], []
                    orig_burst = METER.burst

                    @contextmanager
                    def tracked_burst(b, count):
                        self.assertEqual(meter.bursts, [])
                        with orig_burst(b, count):
                            max_bursts[0] = max(max_bursts[0], len(meter.bursts))
                            entered.append(count)
                            yield

                    with mock.patch.object(METER, 'burst', tracked_burst):
                        got = SAVES.open_saves('call-meter').take_finish(
                            stage, budget, check=lambda: guard.append(1))
                    self.assertIsNotNone(got)
                    self.assertEqual(max_bursts[0], 1)
                    self.assertEqual(len(entered), 2)
                    self.assertEqual(entered[0], saves._path(suffix).stat().st_size)
                    self.assertGreater(entered[1], entered[0])
                    self.assertTrue(guard)
                    self.assertEqual(meter.bursts, [])

                # Corrupt file leaves meter.bursts == [].
                saves._path('finish').write_bytes(b'[]')
                with self.assertRaises(ValueError):
                    SAVES.open_saves('call-meter').take_finish('issue', budget)
                self.assertEqual(meter.bursts, [])

                # meter.failed = True causes save_finish budget refusal to propagate MemoryLimitError.
                meter.failed = True
                with mock.patch.object(budget, 'reserve', side_effect=MemoryLimitError('meter refused')), \
                        self.assertRaises(MemoryLimitError):
                    SAVES.open_saves('call-meter-fail').save_finish(
                        'correction',
                        dict(corrected=[Q(1)], faces=[(0, None, Q(1))],
                             limited=0, correction={}, stage_inventories=[]),
                        budget)
                meter.failed = False
            finally:
                METER.finish(meter)

    def test_forward_kernel_threads_saves_preserving_predictor_taken_invariant(self):
        with _folder():
            kernel = TPS.KernelResume()
            saves1 = SAVES.open_saves('call-fk')
            calls1, seen1 = kernel._run(saves1)
            self.assertEqual(calls1['finish'], 1)
            self.assertEqual(saves1.written, ['low', 'low-high'])
            # On resume, forward_kernel takes 'low-high' into saves.taken and passes saves into FINISH.finish.
            seen_saves = []

            def fake_finish(old, capacity, dt, source, normalized, face_ids, low, high, target, **kw):
                seen_saves.append(kw.get('saves'))
                kw['saves'].finish_taken.append('issue')
                return mock.MagicMock(__enter__=lambda s: s, __exit__=lambda *a: False,
                                      value=('result', {}), close=lambda: None)

            saves2 = SAVES.open_saves('call-fk')
            with mock.patch.object(F.FINISH, 'finish', fake_finish):
                # Re-run kernel._run with real finish_kernel_owned.finish replaced by fake_finish
                # while keeping KernelResume's other mocks.
                calls2 = {'low': 0, 'reconstruct': 0, 'high': 0, 'finish': 0}

                def counted(name, value):
                    def stage(*_, **__):
                        calls2[name] += 1
                        return mock.MagicMock(value=value, __enter__=lambda s: s,
                                              __exit__=lambda *a: False, close=lambda: None)
                    return stage

                ordered = dict(prepared={'face_ids': ['f0', 'f1']}, payload='payload', old=[1.0, 2.0],
                               capacity=[3.0, 4.0], source=[0.0, 0.0],
                               canonical_to_original=TPS.ORDER, original_incidence=TPS.INCIDENCE,
                               original_inputs=([1.0, 2.0], [3.0, 4.0], [0.0, 0.0]))
                patches = [
                    mock.patch.object(F.GEOMETRY, 'prepare', lambda *a, **k: TPS._Own({'prepared': {'boundary': {
                        'f0': ('temperature', 1.0), 'f1': ('power', 0.0)}}})),
                    mock.patch.object(F.ORDER, '_prepare_issued', lambda *a, **k: TPS._Own(ordered)),
                    mock.patch.object(F.SMALL, 'shares', lambda *a, **k: {'exact_rows': None}),
                    mock.patch.object(F.SMALL, 'apply', lambda system, *a, **k: (system, {})),
                    mock.patch.object(F.METER, 'active', lambda *a, **k: None),
                    mock.patch.object(F.LOW, 'solve', counted('low', TPS._low())),
                    mock.patch.object(F.FUNCTIONS, 'reconstruct', counted('reconstruct', ([], {'census': {}}))),
                    mock.patch.object(F.LIFE, 'compact', lambda owner, **k: owner),
                    mock.patch.object(F.SPARSE, 'solve_rounded', counted('high', TPS._high())),
                    mock.patch.object(F.FINISH, 'finish', fake_finish),
                    mock.patch.object(F.SPARSE.P, 'OwnedSolve',
                                      lambda value, work: (work.__exit__(None, None, None), value)[1]),
                ]
                geometry = mock.Mock(_face_ids=['f0', 'f1'])
                with TPS._patched(patches):
                    F._run(geometry, [1.0, 2.0], [3.0, 4.0], 1.0, [0.0, 0.0], {}, Q(1), Q(1, 10**9),
                           WorkBudget(256 << 20), lambda: False, lambda name: None, None, saves=saves2)
            self.assertEqual(seen_saves, [saves2])
            self.assertEqual(saves2.record()['taken'], ['low-high'])
            self.assertEqual(saves2.record()['finish_taken'], ['issue'])

    def test_recomputed_residual_rejects_tampered_correction_and_guard_against_fresh_ledger(self):
        with _folder():
            # Closed problem: save correction -> save guard, verify neither stores 'residual', then tamper guard.
            args_c = _synthetic_problem(8, 24, closed=True, mode='complete')
            saves_c = SAVES.open_saves('call-tamper-closed')
            with mock.patch.object(FI, '_issue', side_effect=_Stop('stop before issue')):
                with self.assertRaises(_Stop):
                    _run_finish(args_c, saves=saves_c)
            for suffix in ('finish-correction', 'finish-guard'):
                raw = json.loads(saves_c._path(suffix).read_bytes())
                self.assertNotIn('residual', raw)
            guard_path = saves_c._path('finish-guard')
            guard_doc = json.loads(guard_path.read_bytes())
            # Shift corrected[0] within convex hull bounds without changing faces -> fresh residual catches it.
            guard_doc['corrected'][0] = [format(int(guard_doc['corrected'][0][0], 16) + 1, 'x'),
                                        guard_doc['corrected'][0][1]]
            guard_path.write_bytes(json.dumps(guard_doc).encode())
            b_tamper = WorkBudget(1 << 30)
            with mock.patch.object(C, '_correct', _raise_stage('C._correct')), \
                    mock.patch.object(CL, '_guard', _raise_stage('CL._guard')):
                with self.assertRaisesRegex(ValueError, 'exact per-cell ledger residual'):
                    _run_finish(args_c, saves=SAVES.open_saves('call-tamper-closed'), budget=b_tamper)
            self.assertEqual(b_tamper.reserved_bytes, 0)
            self.assertFalse(saves_c._path('finish').exists())

            # Open problem: stop before issue, tamper corrected[0] in correction save -> fresh residual catches it.
            args_o = _synthetic_problem(8, 24, closed=False, mode='complete')
            saves_o = SAVES.open_saves('call-tamper-open')
            with mock.patch.object(FI, '_issue', side_effect=_Stop('stop before issue')):
                with self.assertRaises(_Stop):
                    _run_finish(args_o, saves=saves_o)
            corr_path = saves_o._path('finish-correction')
            corr_doc = json.loads(corr_path.read_bytes())
            self.assertNotIn('residual', corr_doc)
            corr_doc['corrected'][0] = [format(int(corr_doc['corrected'][0][0], 16) + 1, 'x'),
                                        corr_doc['corrected'][0][1]]
            corr_path.write_bytes(json.dumps(corr_doc).encode())
            b_open = WorkBudget(1 << 30)
            with mock.patch.object(C, '_correct', _raise_stage('C._correct')):
                with self.assertRaisesRegex(ValueError, 'exact per-cell ledger residual'):
                    _run_finish(args_o, saves=SAVES.open_saves('call-tamper-open'), budget=b_open)
            self.assertEqual(b_open.reserved_bytes, 0)
            self.assertFalse(saves_o._path('finish').exists())

    def test_complete_issue_earliest_bypass_on_genuine_issued_call(self):
        with _folder() as folder:
            budget = WorkBudget(256 << 20)
            grid = _sheared_grid(2, Q(1, 4))
            geom = MH.MimeticGeometry(grid, budget=budget)
            old = [300.0 + float(i) for i in range(8)]
            cap = [2.0] * 8
            source = [0.0] * 8
            dt = 1.0
            k = 2.5
            target_text = '1e-12'
            target = Q(1, 10**12)
            outside = [row['face_id'] for row, inc in zip(grid['faces'], geom._incidence, strict=True) if len(inc) == 1]
            boundary = {fid: ['temperature', 300.0] for fid in outside}

            low_raw = [[(inc[0][0], inc[0][1], '0')] if len(inc) == 1
                       else [(inc[0][0], inc[0][1], '0'), (inc[1][0], inc[1][1], '0')]
                       for inc in geom._incidence]
            high_raw = []
            for inc in geom._incidence:
                if len(inc) == 1:
                    high_raw.append([(inc[0][0], inc[0][1], '0')])
                else:
                    i, si = inc[0]
                    j, sj = inc[1]
                    qh = Q(1, 100) if old[i] / cap[i] > old[j] / cap[j] else Q(-1, 100)
                    high_raw.append([(i, si, str(qh)), (j, sj, str(-qh))])
            low = {'energy': [str(Q(e)) for e in old],
                   'evidence': {'absolute_target_decimal': target_text, 'raw_outward_energy_decimal': low_raw}}
            high = {'energy': [str(Q(e)) for e in old],
                    'evidence': {'absolute_target_decimal': target_text, 'raw_outward_energy_decimal': high_raw}}

            scope = create_retained_scope(budget, process_epoch='issue-bypass-test')
            with ExecutionContext('scipy') as execution:
                plan = dict(schema='atlas.private.composed-heat-plan.r1', method_id=NI.METHOD,
                            geometry_id=geom.geometry_id, conductivity_w_m_k=[k] * 8,
                            absolute_residual_target=NI._enc(target), absolute_residual_target_decimal=target_text,
                            original_target=NI._target_provenance(target_text), boundary=boundary,
                            endpoint_face_trace_status=NI.N.A.TRACE_STATUS)
                meta = dict(schema='atlas.private.composed-owner-call.r1', state_id='state-0',
                            duration_s=dt, cell_ids=[c['cell_id'] for c in grid['cells']],
                            source_policy='already-booked-transport; zero added heat source')
                arrays = dict(enthalpy_j=np.asarray(old, dtype=np.float64),
                              capacity_j_k=np.asarray(cap, dtype=np.float64),
                              source_w=np.zeros(8, dtype=np.float64))
                call = NI._make_call(meta, arrays, geom, execution, plan, (), fixture=True, record_scope=scope)

                assessment = TPS._Own(None)
                assessment.value = mock.create_autospec(F.ASSEMBLY.CertifiedAssembly, instance=True)
                assessment.rounded_system = lambda normalized, cancel: 'system'
                ordered = dict(prepared={'face_ids': list(geom._face_ids)}, payload='payload', old=old,
                               capacity=cap, source=source, canonical_to_original=list(range(8)),
                               original_incidence=geom._incidence, original_inputs=(old, cap, source))
                seed_patches = [
                    mock.patch.object(F.GEOMETRY, 'prepare', lambda *a, **kw: TPS._Own({'prepared': {
                        'boundary': {fid: tuple(val) for fid, val in boundary.items()}}})),
                    mock.patch.object(F.ORDER, '_prepare_issued', lambda *a, **kw: TPS._Own(ordered)),
                    mock.patch.object(F.SMALL, 'shares', lambda *a, **kw: {'exact_rows': None}),
                    mock.patch.object(F.SMALL, 'apply', lambda system, *a, **kw: (system, {})),
                    mock.patch.object(F.METER, 'active', lambda *a, **kw: None),
                    mock.patch.object(F.LOW, 'solve', lambda *a, **kw: TPS._Own(low)),
                    mock.patch.object(F.FUNCTIONS, 'reconstruct', lambda *a, **kw: TPS._Own(([], {'census': {}}))),
                    mock.patch.object(F.ASSEMBLY, 'assess', lambda *a, **kw: assessment),
                    mock.patch.object(F.ASSEMBLY, '_assess_owned', lambda *a, **kw: assessment),
                    mock.patch.object(F.LIFE, 'compact_assessment', lambda owner, *a, **kw: owner),
                    mock.patch.object(F.SPARSE, 'solve_rounded', lambda *a, **kw: TPS._Own(high)),
                    mock.patch.object(F.SPARSE, '_solve_issued', lambda *a, **kw: TPS._Own(high)),
                ]
                def snap_field(res, name):
                    with res._snapshot.field(name) as owned_field:
                        return owned_field.value

                asked_stages = []
                orig_take_finish = SAVES.Saves.take_finish

                def checked_take_finish(self_saves, stage, b, check=None):
                    asked_stages.append(stage)
                    return orig_take_finish(self_saves, stage, b, check=check)

                with TPS._patched([*seed_patches,
                                   mock.patch.object(SAVES.Saves, 'take_finish', checked_take_finish)]):
                    ref_res = NI.advance(call)
                self.assertEqual(asked_stages, ['issue', 'correction'])
                asked_stages.clear()
                ref_id = ref_res.result_id
                ref_meta_sha = ref_res._snapshot.metadata_identity.sha256
                ref_exact_new = snap_field(ref_res, 'exact_corrected_enthalpy_j')
                ref_exact_faces = snap_field(ref_res, 'exact_paired_face_energy_j')
                ref_arrays = {name: ref_res.array(name).tolist() for name in ref_res.array_names}

                # Remove predictor and earlier sub-phase saves: ONLY heat-finish.json remains.
                saves_handle = SAVES.open_saves(call.call_id)
                for kind in ('low', 'low-high', 'finish-correction', 'finish-guard'):
                    saves_handle._path(kind).unlink(missing_ok=True)
                self.assertTrue(saves_handle._path('finish').is_file())
                self.assertEqual([p.name for p in folder.iterdir()], [saves_handle._path('finish').name])

                # Bypass with all geometry/order/predictor/finish-stage paths poisoned and guard recording enabled.
                guard = object.__new__(CG.ContinuationGuard)
                guard.record = {}
                guard._check_interval = 1.0
                guard._next_check = 0.0
                guard.abort_path = folder / 'missing.abort'
                guard.path = folder / 'missing.cancel'
                cancel = HIS._Cancel(MethodType(CG.ContinuationGuard.check, guard))

                forbid_patches = [
                    mock.patch.object(F.GEOMETRY, 'prepare', _raise_stage('GEOMETRY.prepare')),
                    mock.patch.object(F.ORDER, '_prepare_issued', _raise_stage('ORDER._prepare_issued')),
                    mock.patch.object(F.SMALL, 'shares', _raise_stage('SMALL.shares')),
                    mock.patch.object(F.SMALL, 'apply', _raise_stage('SMALL.apply')),
                    mock.patch.object(F.LOW, 'solve', _raise_stage('LOW.solve')),
                    mock.patch.object(F.FUNCTIONS, 'reconstruct', _raise_stage('FUNCTIONS.reconstruct')),
                    mock.patch.object(F.ASSEMBLY, 'assess', _raise_stage('ASSEMBLY.assess')),
                    mock.patch.object(F.ASSEMBLY, '_assess_owned', _raise_stage('ASSEMBLY._assess_owned')),
                    mock.patch.object(F.SPARSE, 'solve_rounded', _raise_stage('SPARSE.solve_rounded')),
                    mock.patch.object(F.SPARSE, '_solve_issued', _raise_stage('SPARSE._solve_issued')),
                    mock.patch.object(F.DOOR, 'offer', _raise_stage('DOOR.offer')),
                    mock.patch.object(F.FINISH, 'finish', _raise_stage('FINISH.finish')),
                    mock.patch.object(SAVES.Saves, 'take', _raise_stage('Saves.take')),
                    mock.patch.object(SAVES.Saves, 'take_finish', checked_take_finish),
                ]
                with TPS._patched(forbid_patches):
                    cand_res = NI.advance(call, cancel=cancel)

                self.assertEqual(asked_stages, ['issue'])
                self.assertEqual(cand_res.result_id, ref_id)
                self.assertEqual(cand_res._snapshot.verify_identity(), ref_id)
                self.assertEqual(cand_res._snapshot.metadata_identity.sha256, ref_meta_sha)
                self.assertEqual(snap_field(cand_res, 'exact_corrected_enthalpy_j'), ref_exact_new)
                self.assertEqual(snap_field(cand_res, 'exact_paired_face_energy_j'), ref_exact_faces)
                self.assertEqual(cand_res.plan_descriptor(), ref_res.plan_descriptor())
                self.assertEqual({name: cand_res.array(name).tolist() for name in cand_res.array_names}, ref_arrays)
                self.assertEqual(len(guard.record['f13_paths']), 1)
                ps = guard.record['f13_paths'][0]['predictor_saves']
                self.assertEqual(ps['taken'], [])
                self.assertEqual(ps['written'], [])
                self.assertEqual(ps['finish_taken'], ['issue'])
                self.assertEqual(ps['finish_written'], [])

                # Even when an unbookable/corrupt low-high exists alongside heat-finish.json, issue still wins.
                saves_handle._path('low-high').write_bytes(b'{corrupt-unused-predictor')
                with TPS._patched(forbid_patches):
                    cand_tight = NI.advance(call)
                self.assertEqual(cand_tight.result_id, ref_id)
                saves_handle._path('low-high').unlink()

                # Tight budget refusing predictor reservations still succeeds on issue restore alone.
                orig_reserve = WorkBudget.reserve

                def refuse_predictor_reserve(b_self, count, *, category='work'):
                    if category in ('heat-saved-predictors', 'heat-predictor-save-read',
                                    'heat-predictor-save-decode'):
                        raise MemoryLimitError('tight budget refuses predictors')
                    return orig_reserve(b_self, count, category=category)

                with mock.patch.object(WorkBudget, 'reserve', refuse_predictor_reserve), \
                        TPS._patched(forbid_patches):
                    cand_budget = NI.advance(call)
                self.assertEqual(cand_budget.result_id, ref_id)
                del cand_budget

                # Corrupt heat-finish.json stops directly without falling back to predictors or recomputing.
                finish_orig = saves_handle._path('finish').read_bytes()
                saves_handle._path('finish').write_bytes(b'[]')
                with TPS._patched(forbid_patches), self.assertRaises(ValueError):
                    NI.advance(call)
                saves_handle._path('finish').write_bytes(finish_orig)

                # Direct F._run observe check: only 'finish-conservative-ledger' stage fires on complete-issue bypass.
                observed = []
                saves_obs = SAVES.open_saves(call.call_id)
                with TPS._patched(forbid_patches):
                    with F._run(geom, old, cap, dt, source, boundary, Q(k), target_text, budget,
                                lambda: False, lambda name: observed.append(name), None,
                                saves=saves_obs) as owned_obs:
                        _, obs_info = owned_obs.value
                self.assertEqual(observed, ['finish-conservative-ledger'])
                self.assertIsNone(obs_info['reconstruction'])
                self.assertEqual(obs_info['selective_refinements'], [])
                self.assertIsNone(obs_info['small_cell_rule'])
                self.assertEqual(saves_obs.taken, [])
                self.assertEqual(saves_obs.finish_taken, ['issue'])

                # Distinct correction/guard sub-phase resume path still goes through predictors + FINISH.finish.
                saves_handle._path('finish').unlink()
                corr_dir_saves = SAVES.open_saves(call.call_id)
                # Write a clean low-high + correction save and remove issue; F._run must load low-high and enter FINISH.
                corr_dir_saves.save('low-high', dict(low=low, high=high), budget=budget)
                corr_seen = []

                def fake_finish_corr(*a, **kw):
                    corr_seen.append(kw.get('saves').taken[:])
                    return mock.MagicMock(__enter__=lambda s: s, __exit__=lambda *_: False,
                                          value=('res', {}), close=lambda: None)

                with TPS._patched([
                    mock.patch.object(F.GEOMETRY, 'prepare', lambda *a, **kw: TPS._Own({'prepared': {
                        'boundary': {fid: tuple(val) for fid, val in boundary.items()}}})),
                    mock.patch.object(F.ORDER, '_prepare_issued', lambda *a, **kw: TPS._Own(ordered)),
                    mock.patch.object(F.METER, 'active', lambda *a, **kw: None),
                    mock.patch.object(F.LOW, 'solve', _raise_stage('LOW.solve')),
                    mock.patch.object(F.FUNCTIONS, 'reconstruct', _raise_stage('FUNCTIONS.reconstruct')),
                    mock.patch.object(F.SPARSE, 'solve_rounded', _raise_stage('SPARSE.solve_rounded')),
                    mock.patch.object(F.FINISH, 'finish', fake_finish_corr),
                    mock.patch.object(F.SPARSE.P, 'OwnedSolve',
                                      lambda value, work: (work.__exit__(None, None, None), value)[1]),
                ]):
                    obs_corr = []
                    F._run(geom, old, cap, dt, source, boundary, Q(k), target_text, budget,
                           lambda: False, lambda name: obs_corr.append(name), None, saves=corr_dir_saves)
                self.assertEqual(obs_corr, ['prepare-issued-metric-low', 'finish-conservative-ledger'])
                self.assertEqual(corr_seen, [['low-high']])
                self.assertEqual(corr_dir_saves.taken, ['low-high'])
                del ref_res, cand_res, cand_tight, call, geom, arrays
            scope.close()
            self.assertEqual(budget.reserved_bytes, 0)
