"""Scheduling rows in the stage-timing file: the pass's own books, a worker's piece times, and the file's limits."""
from collections import Counter
import gc
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import psutil

from atlas_shared.execution import profiling
from atlas_shared.machine import resources_monitor as MON
from atlas_tectonics.integration.parallel import dispatch as D
from atlas_tectonics.integration.parallel import selection as SEL
from atlas_tectonics.integration.parallel import worker_bootstrap as WB
from atlas_tectonics.integration.parallel.binding import BATCH_LIMIT

from . import test_schedule_parent_reasons as PLAN


def _recorder(folder, **options):
    record = {}
    return profiling.Recorder(folder, record, memory=lambda: None, **options), record['dev_stage_timing']


def _read(recorder):
    """The file's lines, and every row in order with its texts put back."""
    raw = recorder.path.read_bytes().splitlines(keepends=True)
    lines = [json.loads(line) for line in raw]
    texts, rows = {}, []
    for line in lines:
        for row in line.get('rows', ()):
            if row[1] == 'text':
                texts[row[2]] = row[3]
            else:
                rows.append(row)
    return raw, lines, rows, texts


class _Session(PLAN._HandbackSession):
    """The hand-back session double with the claims an interface pass makes of it."""
    waits, last_error = 0, None

    def claim(self, request, budget):
        outcome = request['outcome']
        if outcome is not None:
            self.stats[outcome] += 1
        return outcome


class ScheduleRows(unittest.TestCase):
    setUp = PLAN.HandbackScheduleTests.setUp
    tearDown = PLAN.HandbackScheduleTests.tearDown
    _rolling = PLAN.HandbackScheduleTests._rolling
    _wire = PLAN.HandbackScheduleTests._wire

    def _pass(self, *, known=True, serial=False):
        """One interface pass of twelve contacts and a stranger, with a cut batch, a restored contact and a decline."""
        MON._run.clear()
        policy = SEL.InterfaceParallelPolicy(workers=1, batch_jobs=8, horizon=64, keep_workers=True)
        session = _Session(workers=1, batch_seconds=10.0)
        session.keep, session.kept = True, [SimpleNamespace(batch=None)]
        ctrl = self._rolling(SEL._RollingInterfaces, policy, shared=session, extra=(lambda count=False: iter(()),))
        ctrl.parent.decision['mode'] = 'auto'
        ctrl._label = lambda key, paired: 'contact'
        if serial:
            ctrl.schedule = None
        else:
            self._wire(ctrl, session, lambda label: (1.0, 1.0) if known else None,
                       on_attach=lambda: setattr(ctrl, 'session', session))
            ctrl.schedule.clock = lambda: 0.0
            ctrl.schedule._times.add(('interface', 'kept', 'start'), 0.2)
            for index in range(12):
                ctrl.order.append((str(index), 'face', None))
                ctrl.schedule.offer(index, 0.0, 'contact')
        with patch.object(SEL, 'perf_counter', lambda: 0.0):
            for index in range(12):
                if index == 5:
                    ctrl.checkpoint_consumed('5', 'face', None)
                    continue
                if index == 3:
                    ctrl.claim(dict(logical_cell_id='new', constraint_name='face', other_logical_cell_id=None,
                                    outcome=None), None)
                    ctrl.observed('new', None, True, 0.5)
                # Contacts 1 and 2 are answered by the first batch, 8 is declined, the rest stay with the parent.
                outcome = {1: 'adopted', 2: 'adopted', 8: 'declined'}.get(index) if known and not serial else None
                ctrl.claim(dict(logical_cell_id=str(index), constraint_name='face', other_logical_cell_id=None,
                                outcome=outcome), None)
                if index == 0 and session.launched:
                    session.receive(session.launched[0], body_seconds=2.0, cut_at=2)
                ctrl.observed(str(index), None, index % 2 == 0, 0.001*(index+1))
        return ctrl, session

    def _recorded(self, **options):
        with tempfile.TemporaryDirectory() as folder:
            recorder, _ = _recorder(folder)
            token = profiling._CURRENT.set(recorder)
            try:
                ctrl, session = self._pass(**options)
            finally:
                profiling._CURRENT.reset(token)
            recorder.close('ok')
            return (ctrl, session, *_read(recorder)[2:])

    def test_rows_add_up_to_the_schedules_own_books_and_change_nothing(self):
        plain, plain_session = self._pass()
        ctrl, session, rows, texts = self._recorded()
        report = ctrl.schedule.report()
        self.assertEqual(report, plain.schedule.report())
        self.assertEqual([batch['jobs'] for batch in session.launched], [batch['jobs'] for batch in plain_session.launched])
        self.assertEqual(ctrl.rows, plain.rows)

        kinds = Counter(row[1] for row in rows)
        self.assertEqual((kinds['pass'], kinds['piece'], kinds['restored']), (1, 12, 1))
        self.assertEqual({row[0] for row in rows if row[1] != 'pause'}, {1})
        start, = (row[2] for row in rows if row[1] == 'pass')
        self.assertEqual((start['family'], start['binding'], start['workers']), ('interface', ctrl.digest, 1))
        self.assertEqual(start['times']['interface kept start'], None)

        pieces = [row[2:] for row in rows if row[1] == 'piece']    # position, class, integrator, who, us, reason, ...
        self.assertEqual({texts[piece[1]] for piece in pieces}, {'contact'})
        self.assertEqual([piece[0] for piece in pieces], [0, 1, 2, None, 3, 4, 6, 7, 8, 9, 10, 11])
        self.assertEqual([row[2] for row in rows if row[1] == 'restored'], [5])
        self.assertEqual([piece[0] for piece in pieces if piece[3] == 'worker'], [1, 2])
        self.assertEqual([piece[0] for piece in pieces if piece[3] == 'not rated'], [8])
        booked = {}
        for _, _, _, who, spent, reason, *_ in pieces:
            if who == 'parent':
                held = booked.setdefault(texts[reason], [0, 0])
                held[0], held[1] = held[0]+1, held[1]+spent
        self.assertEqual(booked, {reason: [count, round(1e6*seconds)]
                                  for reason, (count, seconds) in report['parent_reasons'].items()})
        self.assertEqual(booked['never offered'], [1, 500000])

        batches = []    # index, returned, positions
        for index, returned, runs in (row[2:] for row in rows if row[1] == 'batch'):
            positions, at = [], 0
            for skipped, taken in zip(runs[::2], runs[1::2], strict=True):
                positions += range(at+skipped, at+skipped+taken)
                at += skipped+taken
            batches.append((index, returned, positions))
        self.assertEqual(len(batches), report['batches'])
        self.assertEqual([len(batch[2]) for batch in batches],
                         [len(batch['jobs']) for batch in session.launched])
        self.assertEqual([batch[1] for batch in batches], [False, True])
        # The remainder of the cut batch is the one sent out a second time.
        self.assertLess(set(batches[1][2]), set(batches[0][2]))
        self.assertGreater(batches[1][2][0], batches[0][2][0])

    def test_a_pass_that_starts_no_batch_still_gives_its_pieces(self):
        ctrl, session, rows, texts = self._recorded(known=False)
        self.assertFalse(session.launched)
        self.assertEqual(Counter(row[1] for row in rows if row[1] != 'pause'), dict(piece=12, restored=1, **{'pass': 1}))
        self.assertEqual({row[5] for row in rows if row[1] == 'piece'}, {'parent'})
        # An interface pass with no schedule pays nothing into its estimates, so it gives its start and no pieces.
        _, _, rows, _ = self._recorded(serial=True)
        self.assertEqual({row[1] for row in rows if row[1] != 'pause'}, {'pass'})


class WorkerPieceTimes(unittest.TestCase):
    setUp = PLAN.EndpointVolumeScheduleTests.setUp
    _worker = PLAN.WallTimeBoxTests._worker

    def test_piece_times_add_up_to_the_batch_body(self):
        reports = []

        def kept(folder, binding, requests, inputs, record, observed, *, batch_seconds):
            # The kept worker's own loop over one batch folder, in this process.
            (folder/'binding.json').write_bytes(json.dumps(dict(requests=requests, batch_seconds=batch_seconds)).encode())
            process = psutil.Process()
            line = SimpleNamespace(buffer=[str(folder).encode()+b'\n'])
            with patch.object(D, '_read_inputs', lambda directory, requests: inputs), \
                    patch.object(D.sys, 'stdin', line), patch.object(D.sys, 'stdout', SimpleNamespace(buffer=io.BytesIO())):
                D._kept_worker(folder, process)
            worker = D._Child(folder, 60, 1 << 40, kept=True)
            worker._launched_at, worker._served_batch = process.create_time(), folder.resolve().name
            worker._worker_record()
            reports.append(worker)

        # 0.4 s, then a 0.7 s refusal: the cut batch stops there, the untimed one runs three more at 0.7 s.
        for cutoff, expected in ((1.0, [400000, 700000]), (None, [400000]+[700000]*4)):
            with self.subTest(cutoff=cutoff):
                with patch.dict(os.environ, {WB.PIECE_TIMES: '1'}):
                    self._worker(cutoff, complete_batch=kept)
                self.assertEqual(reports[-1].piece_us, expected)
                self.assertEqual(sum(expected), round(1e6*reports[-1].phase_seconds['body']))
                self._worker(cutoff, complete_batch=kept)
                self.assertIsNone(reports[-1].piece_us)
                self.assertIsNotNone(reports[-1].phase_seconds)

    def test_a_full_batchs_report_is_read_whole_and_cleared_for_the_next(self):
        process = psutil.Process()
        with tempfile.TemporaryDirectory() as folder:
            worker = D._Child(Path(folder), 60, 1 << 40, kept=True)
            worker._launched_at, worker._served_batch = process.create_time(), 'batch-0'
            names = D._exact_count_names()
            # The longest a piece may run is a batch's own 1,800 s.
            pieces = [1800*10**6]*BATCH_LIMIT
            D._resource_report(worker.directory, process, 1e9/3, (1 << 62)-1, batch='batch-0', leaf_route='x'*256,
                exact_counts=[(1 << 62)-1]*names, worker_cpu_seconds=1e9/3,
                phase_seconds={name: 1e9/3 for name in D._PHASES}, piece_us=pieces)
            self.assertGreater((worker.directory/'resource.json').stat().st_size, 4096)
            worker._worker_record()
            self.assertEqual(worker.piece_us, pieces)
            self.assertEqual(worker._worker_verified, (process.pid, process.create_time()))
            self.assertGreater(worker.rss, 0)
            self.assertEqual((worker.body_seconds, worker.ledger_peak), (1e9/3, (1 << 62)-1))
            worker._served_batch, worker._resource_applied, worker.piece_us = 'batch-1', None, None
            worker._worker_record()
            self.assertIsNone(worker.piece_us)

    def test_only_the_parents_recorder_asks_a_worker_for_them(self):
        with patch.dict(os.environ, {WB.PIECE_TIMES: '1'}):
            self.assertNotIn(WB.PIECE_TIMES, WB.clean_child_env())
            self.assertEqual(WB.clean_child_env(piece_times=True)[WB.PIECE_TIMES], '1')
        with tempfile.TemporaryDirectory() as folder:
            recorder, _ = _recorder(folder)
            self.assertFalse(D._Child(Path(folder), 60, 1 << 30, kept=True).piece_times)
            token = profiling._CURRENT.set(recorder)
            try:
                self.assertTrue(D._Child(Path(folder), 60, 1 << 30, kept=True).piece_times)
            finally:
                profiling._CURRENT.reset(token)
                recorder.close('ok')

    def test_a_finished_batch_gives_its_piece_times_to_its_pass(self):
        make, attach = PLAN.EndpointVolumeScheduleTests._make_batch_session, PLAN.EndpointVolumeScheduleTests._attach_batch
        for pieces, expected in (([5, 6], [('batch times', 0, [5, 6])]), (None, [])):
            with self.subTest(pieces=pieces):
                _, session = make(self, keep_workers=True, kind='wall')
                try:
                    batch, _, _ = attach(self, session, kind='wall')
                    rows = []
                    batch['log'] = lambda *row: rows.append(row)
                    batch['child'].piece_us = pieces
                    session._finish(batch)
                    self.assertEqual(rows, expected)
                finally:
                    session.close()


class RecorderLimits(unittest.TestCase):
    def test_the_block_count_joins_the_memory_reading_and_never_costs_the_rest_of_it(self):
        kept = {'parent_rss_bytes', 'parent_private_bytes', 'parent_os_peak_working_set_bytes',
                'parent_os_peak_pagefile_bytes', 'logical_reserved_bytes'}
        record = {}
        with tempfile.TemporaryDirectory() as folder:
            recorder = profiling.Recorder(folder, record)
            with patch.object(sys, 'getallocatedblocks', None):
                recorder.checkpoint('missing')
            with patch.object(sys, 'getallocatedblocks', side_effect=RuntimeError):
                recorder.close('ok')
            _, lines, _, _ = _read(recorder)
        self.assertEqual([line['event'] for line in lines], ['session_start', 'checkpoint', 'session_end'])
        self.assertNotIn('memory_error', record['dev_stage_timing'])
        self.assertEqual(record['dev_stage_timing']['status'], 'CLOSED')
        for line in lines:
            self.assertEqual(set(line['memory']), kept | {'python_allocated_blocks'})
            self.assertGreater(line['memory']['parent_rss_bytes'], 0)
        counts = [line['memory']['python_allocated_blocks'] for line in lines]
        self.assertIs(type(counts[0]), int)
        self.assertEqual(counts[1:], [None, None])

    def test_rows_stop_before_the_file_is_full_and_the_drops_are_counted(self):
        callbacks = list(gc.callbacks)
        with tempfile.TemporaryDirectory() as folder:
            recorder, status = _recorder(folder, max_bytes=profiling.MAX_LINE_BYTES*4)
            for index in range(20000):
                recorder.row(1, 'piece', index)
                recorder.flush(profiling.ROW_BYTES)
            self.assertTrue(recorder.active)
            gc.collect()    # a pause after the limit is dropped like any other row
            recorder.checkpoint('after-the-limit')
            recorder.close('ok')
            raw, lines, rows, _ = _read(recorder)
        self.assertEqual([line['event'] for line in lines if line['event'] != 'rows'],
                         ['session_start', 'checkpoint', 'session_end'])
        self.assertTrue(lines[0]['rows_present'])
        self.assertTrue(all(len(line) <= profiling.MAX_LINE_BYTES for line in raw))
        self.assertLessEqual(sum(map(len, raw)), profiling.MAX_LINE_BYTES*4)
        kept = [row[2] for row in rows if row[1] == 'piece']
        self.assertEqual(kept, list(range(len(kept))))    # everything up to one point, then nothing
        self.assertGreater(len(kept), 0)
        self.assertGreaterEqual(status['dropped_rows'], 20000-len(kept))
        self.assertEqual((status['status'], lines[-1]['dropped_rows']), ('CLOSED', status['dropped_rows']))
        self.assertEqual(gc.callbacks, callbacks)

    def test_a_full_collection_is_recorded_in_order_even_while_rows_are_written(self):
        with tempfile.TemporaryDirectory() as folder:
            recorder, _ = _recorder(folder)
            write, collected = recorder._write, []

            def collecting(raw):
                if not collected:
                    collected.append(True)
                    gc.collect()
                return write(raw)
            recorder._write = collecting
            recorder.row(1, 'piece', 0)
            gc.collect(1)    # a young collection is not a row
            recorder.flush()
            # A caller that never flushes loses nothing: a full buffer is written by the row that finds it so.
            count, held, names = 2*profiling.WORKSPACE_BYTES//len('[1,"piece",1],'), 0, []
            for index in range(count):
                names.append('%0100d' % (index//10))
                recorder.row(1, 'piece', recorder.text(names[-1]))
                held = max(held, sum(map(sys.getsizeof, (recorder.rows, recorder.texts, *recorder.rows,
                    *recorder.texts, *recorder.texts.values()))) if index % 100 == 0 else 0)
            recorder.close('ok')
            self.assertEqual(recorder.dropped, 0)
            # Beside the waiting rows and texts, a write needs four copies of its line.
            self.assertLess(held+4*profiling.MAX_LINE_BYTES, profiling.WORKSPACE_BYTES)
            _, _, rows, texts = _read(recorder)
            self.assertEqual([texts[row[2]] for row in rows if row[1] == 'piece'][1:], names)
            rows = [row for row in rows if row[1] == 'piece' or row[1] == 'pause']
        self.assertEqual([row[1] for row in rows[:3]], ['piece', 'pause', 'piece'])
        self.assertEqual(sum(row[1] == 'piece' for row in rows), count+1)
        self.assertTrue(all(type(value) is int and value >= 0 for value in rows[1][2:]))

    def test_the_collection_callback_goes_with_the_recorder(self):
        callbacks = list(gc.callbacks)
        guard = SimpleNamespace(budget=None)
        for name, body in (('normal', lambda recorder: None), ('interrupt', self._interrupt),
                           ('disable', lambda recorder: recorder.row(1, 'piece', object()))):
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                record = {}
                try:
                    with profiling.collect(guard, folder, enabled=True, record=record) as recorder:
                        self.assertEqual(len(gc.callbacks), len(callbacks)+1)
                        body(recorder)
                        if name == 'disable':
                            self.assertEqual(gc.callbacks, callbacks)
                except KeyboardInterrupt:
                    pass
                self.assertEqual(gc.callbacks, callbacks)
                self.assertEqual(record['dev_stage_timing']['status'], 'INCOMPLETE' if name == 'disable' else 'CLOSED')
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                profiling.Recorder(folder, {}, metadata={'bad': []})
            self.assertEqual(gc.callbacks, callbacks)

    @staticmethod
    def _interrupt(recorder):
        raise KeyboardInterrupt


if __name__ == '__main__':
    unittest.main()
