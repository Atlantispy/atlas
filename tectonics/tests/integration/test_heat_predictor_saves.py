"""#91 Slice 2: the forward kernel's saved LOW and LOW+HIGH FINISH views (predictor_saves).

The save point on its own (a hit gives the same bytes, a torn file or another call's file is a miss), then the
kernel's own control flow (_run) with its stages replaced by counters: a stop after LOW resumes without LOW, a
stop after HIGH resumes without LOW or HIGH, and FINISH sees the same exact numbers as the unbroken call. A committed
file that is damaged, of the wrong shape or that the budget cannot hold stops the heat; it is never redone.
"""
from contextlib import contextmanager
from fractions import Fraction as Q
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase, mock

from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget, _drop_preserved_workspaces

from atlas_tectonics._private.integration.heat import door as DOOR
from atlas_tectonics._private.integration.heat import finish_arithmetic as ARITHMETIC
from atlas_tectonics._private.integration.heat import functionals_parallel as FP
from atlas_tectonics._private.integration.heat import forward_kernel as F
from atlas_tectonics._private.integration.heat import predictor_saves as SAVES

ORDER, INCIDENCE = [1, 0], [[(0, 1)], [(1, 1), (0, -1)]]       # canonical cell i is original cell ORDER[i]


def _low():
    return {'energy': [Q(1, 3), Q(-7, 5)],
            'evidence': {'absolute_target_decimal': Q(1, 10**9),
                         'raw_outward_energy_decimal': [[(1, 1, Q(2, 7))], [(0, 1, Q(5, 11)), (1, -1, Q(-5, 11))]]}}


def _high():
    low = _low()
    low['energy'] = [Q(1, 4), Q(-3, 2)]
    low['evidence']['raw_outward_energy_decimal'][0][0] = (1, 1, Q(3, 7))
    return low


def _exact(view):
    """A FINISH view's numbers as FINISH reads them (finish_arithmetic.rational), for comparing live and decoded."""
    e = view['evidence']
    return (ARITHMETIC.rational(e['absolute_target_decimal']),
            [[(i, s, ARITHMETIC.rational(v)) for i, s, v in raw] for raw in e['raw_outward_energy_decimal']],
            [ARITHMETIC.rational(v) for v in view.get('energy', ())])


@contextmanager
def _folder():
    with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {FP.FACES_VARIABLE: folder}):
        yield Path(folder)


class SavePoint(TestCase):
    def test_a_hit_returns_what_was_saved(self):
        with _folder():
            saves = SAVES.open_saves('call-a')
            views = dict(low=_low(), high=_high())
            del views['high']['energy']
            saves.save('low-high', views, budget=WorkBudget(64 << 20))
            data = saves._path('low-high').read_bytes()
            taken = SAVES.open_saves('call-a').take('low-high', budget=WorkBudget(64 << 20))
            self.assertEqual({n: _exact(v) for n, v in taken.items()}, {n: _exact(v) for n, v in views.items()})
            again = SAVES.open_saves('call-a')
            again.save('low-high', taken, budget=WorkBudget(64 << 20))
            self.assertEqual(again._path('low-high').read_bytes(), data)

    def test_the_streamed_file_is_the_whole_text(self):
        views = dict(low=_low(), high=_high())
        whole = json.dumps(dict(schema=SAVES.SCHEMA, views={n: DOOR._view(v, n == 'low') for n, v in views.items()}),
                           sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
        for chunk in (1, 7, 1 << 20):
            with self.subTest(chunk=chunk), _folder(), mock.patch.object(SAVES, 'CHUNK', chunk):
                saves = SAVES.open_saves('call-a')
                saves.save('low-high', views, budget=WorkBudget(64 << 20))
                self.assertEqual((saves.written, saves.notes), (['low-high'], []))
                self.assertEqual(saves._path('low-high').read_bytes(), whole)

    def test_the_guard_reads_through_a_save_and_its_refusal_stops(self):
        calls = []
        with _folder(), mock.patch.object(SAVES, 'CHUNK', 7):
            saves = SAVES.open_saves('call-a')
            saves.save('low', dict(low=_low()), budget=WorkBudget(64 << 20), check=lambda: calls.append(1))
            self.assertGreater(len(calls), 3)
            self.assertEqual(saves.written, ['low'])

            def refuse():
                raise MemoryLimitError('the meter refused')
            other, budget = SAVES.open_saves('call-b'), WorkBudget(64 << 20)
            with self.assertRaises(MemoryLimitError):
                other.save('low', dict(low=_low()), budget=budget, check=refuse)
            with self.assertRaises(MemoryLimitError):                   # the guard inside views() stops too
                other.save('low', lambda: refuse(), budget=budget, view_bytes=1)
            self.assertEqual(budget.reserved_bytes, 0)
            self.assertEqual([p.name for p in other.folder.iterdir() if 'call' not in p.name
                              and not p.name.startswith(saves.key)], [])  # nothing half written, no temporary

    def test_under_a_meter(self):
        from atlas_shared.execution import process_meter as METER
        from atlas_tectonics._private.integration.heat.meter_policy import HEAT
        with _folder():
            SAVES.open_saves('call-a').save('low', dict(low=_low()), budget=WorkBudget(64 << 20))
            budget = WorkBudget(16 << 30)
            meter = METER.open(budget, HEAT)
            self.assertIsNotNone(meter, METER.runtime(budget))
            try:
                entered, burst, guard = [], METER.burst, []

                def counted(budget, count):
                    self.assertEqual(meter.bursts, [])                          # one step at a time
                    entered.append(count)
                    return burst(budget, count)
                with mock.patch.object(METER, 'burst', counted):                   # the text, then its parse
                    taken = SAVES.open_saves('call-a').take('low', budget=budget, check=lambda: guard.append(1))
                self.assertEqual(entered[0], SAVES.open_saves('call-a')._path('low').stat().st_size)
                self.assertEqual(len(entered), 2)
                self.assertGreater(entered[1], entered[0])
                self.assertTrue(guard)                                             # the guard ran through the scan
                self.assertEqual(_exact(taken['low']), _exact(_low()))
                self.assertEqual(meter.bursts, [])
                saves = SAVES.open_saves('call-a')
                saves._path('low').write_bytes(b'[]')
                with self.assertRaises(ValueError):                             # a failed step leaves no burst
                    saves.take('low', budget=budget)
                self.assertEqual(meter.bursts, [])
                meter.failed = True                         # the meter's own refusal stops a save
                with mock.patch.object(budget, 'reserve', side_effect=MemoryLimitError('refused')), \
                        self.assertRaises(MemoryLimitError):
                    SAVES.open_saves('call-b').save('low', dict(low=_low()), budget=budget)
                meter.failed = False
            finally:
                METER.finish(meter)

    def test_each_energy_is_its_own_piece(self):
        low = _low()
        low['energy'] = [Q(k, 3) for k in range(1, 2001)]
        pieces = []
        DOOR.write_view(pieces.append, low, True)
        self.assertLess(max(map(len, pieces)), 128)      # not one ~20,000-character array
        self.assertEqual(''.join(pieces), json.dumps(DOOR._view(low, True), sort_keys=True, separators=(',', ':')))

    def test_another_call_is_unfinished_and_a_committed_file_that_does_not_read_stops(self):
        with _folder():
            saves = SAVES.open_saves('call-a')
            saves.save('low', dict(low=_low()), budget=WorkBudget(64 << 20))
            self.assertIsNone(SAVES.open_saves('call-b').take('low', budget=WorkBudget(64 << 20)))   # no file: compute
            path = saves._path('low')
            path.write_bytes(path.read_bytes()[:-20])
            with self.assertRaises(ValueError):
                SAVES.open_saves('call-a').take('low', budget=WorkBudget(64 << 20))
            self.assertTrue(path.is_file())                             # the save stays for the next resume

    def test_bad_content_or_no_room_stops(self):
        with _folder():
            SAVES.open_saves('call-a').save('low', dict(low=_low()), budget=WorkBudget(64 << 20))
            saves = SAVES.open_saves('call-a')
            with self.assertRaises(MemoryLimitError):                   # the read booking is refused
                saves.take('low', budget=WorkBudget(16))
            no_energy = DOOR._view(_low(), False)
            zero = DOOR._view(_low(), True)
            zero['energy'][0] = ['1', '0']
            for data in (b'', b'[]', json.dumps(dict(schema='other', views={})).encode(),
                         json.dumps(dict(schema=SAVES.SCHEMA, views=[])).encode(),
                         json.dumps(dict(schema=SAVES.SCHEMA, views=dict(low=5))).encode(),
                         json.dumps(dict(schema=SAVES.SCHEMA, views=dict(low=no_energy))).encode(),
                         json.dumps(dict(schema=SAVES.SCHEMA, views=dict(low=zero))).encode()):
                saves._path('low').write_bytes(data)
                with self.assertRaises(ValueError, msg=data[:40]):
                    saves.take('low', budget=WorkBudget(64 << 20))

    def test_save_makes_the_folder(self):
        with _folder() as folder:
            os.environ[FP.FACES_VARIABLE] = str(folder/'made')
            saves = SAVES.open_saves('call-a')
            self.assertIsNone(saves.take('low', budget=WorkBudget(64 << 20)))     # no folder yet: unfinished
            saves.save('low', dict(low=_low()), budget=WorkBudget(64 << 20))
            self.assertEqual((saves.written, saves.notes), (['low'], []))

    def test_no_folder_no_saves(self):
        with mock.patch.dict(os.environ, {FP.FACES_VARIABLE: ''}):
            self.assertIsNone(SAVES.open_saves('call-a'))
        with _folder():
            self.assertIsNone(SAVES.open_saves(None))


class _Own:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def close(self):
        pass


class _Stop(Exception):
    pass


class KernelResume(TestCase):
    """_run with every stage a counter; the control flow, the save points and the FINISH inputs are the kernel's."""

    def _run(self, saves, stop_at=None):
        calls = {'low': 0, 'reconstruct': 0, 'high': 0, 'finish': 0}
        seen = {}

        def counted(name, value):
            def stage(*_, **__):
                calls[name] += 1
                if stop_at == name:
                    raise _Stop(name)
                return _Own(value() if callable(value) else value)
            return stage

        def finish(old, capacity, dt, source, normalized, face_ids, low, high, target, **_):
            calls['finish'] += 1
            seen.update(low=_exact(low), high=_exact(high))
            return _Own(('result', {}))

        assessment = _Own(None)
        assessment.value = mock.create_autospec(F.ASSEMBLY.CertifiedAssembly, instance=True)
        assessment.rounded_system = lambda normalized, cancel: 'system'
        ordered = dict(prepared={'face_ids': ['f0', 'f1']}, payload='payload', old=[1.0, 2.0], capacity=[3.0, 4.0],
                       source=[0.0, 0.0], canonical_to_original=ORDER, original_incidence=INCIDENCE,
                       original_inputs=([1.0, 2.0], [3.0, 4.0], [0.0, 0.0]))
        patches = [
            mock.patch.object(F, '_direct_boundary', return_value=False),
            mock.patch.object(F.GEOMETRY, 'prepare', lambda *a, **k: _Own({'prepared': {'boundary': {
                'f0': ('temperature', 1.0), 'f1': ('power', 0.0)}}})),
            mock.patch.object(F.ORDER, '_prepare_issued', lambda *a, **k: _Own(ordered)),
            mock.patch.object(F.SMALL, 'shares', lambda *a, **k: {'exact_rows': None}),
            mock.patch.object(F.SMALL, 'apply', lambda system, *a, **k: (system, {})),
            mock.patch.object(F.METER, 'active', lambda *a, **k: None),
            mock.patch.object(F.LOW, 'solve', counted('low', _low)),
            mock.patch.object(F.FUNCTIONS, 'reconstruct', counted('reconstruct', ([], {'census': {}}))),
            mock.patch.object(F.ASSEMBLY, 'assess', lambda *a, **k: assessment),
            mock.patch.object(F.LIFE, 'compact', lambda owner, **k: owner),
            mock.patch.object(F.LIFE, 'compact_assessment', lambda owner, *a, **k: owner),
            mock.patch.object(F.SPARSE, 'solve_rounded', counted('high', _high)),
            mock.patch.object(F.FINISH, 'finish', finish),
            # the real views, without the owned workspace (whose custody needs the issued native objects)
            mock.patch.object(F.ORDER, '_finish_issued_inputs', lambda order_owner, low, high, **k: _Own(dict(
                low=F.ORDER._finish_view(low.value, ORDER, INCIDENCE, None),
                high=F.ORDER._restore_high_without_energy(high.value, ORDER, INCIDENCE, None)))),
            mock.patch.object(F.SPARSE.P, 'OwnedSolve', lambda value, work: (work.__exit__(None, None, None), value)[1]),
        ]
        geometry = mock.Mock(_face_ids=['f0', 'f1'], _incidence=INCIDENCE)
        with _patched(patches):
            try:
                F._run(geometry, [1.0, 2.0], [3.0, 4.0], 1.0, [0.0, 0.0], {}, Q(1), Q(1, 10**9),
                       WorkBudget(256 << 20), lambda: False, lambda name: None, None, saves=saves)
            except _Stop:
                pass
        return calls, seen

    def test_stop_after_low_and_after_high(self):
        with _folder():
            _, unbroken = self._run(None)
            calls, _ = self._run(SAVES.open_saves('call-a'), stop_at='high')
            self.assertEqual((calls['low'], calls['finish']), (1, 0))
            calls, after_low = self._run(SAVES.open_saves('call-a'))
            self.assertEqual((calls['low'], calls['high'], calls['finish']), (0, 1, 1))
            self.assertEqual(after_low, unbroken)
            saves = SAVES.open_saves('call-a')
            calls, after_high = self._run(saves)
            self.assertEqual((calls['low'], calls['reconstruct'], calls['high'], calls['finish']), (0, 0, 0, 1))
            self.assertEqual(saves.taken, ['low-high'])
            self.assertEqual(after_high, unbroken)

    def test_normalised_boundary_uses_only_exposed_faces(self):
        geometry = mock.Mock(_face_ids=['a', 'inside', 'b'], _incidence=[*INCIDENCE, [(1, 1)]])
        result = F.LOW_GEOMETRY.normalised_boundary(geometry, {'a': ('temperature', Q(1, 3)), 'inside': ('power', 1)})
        self.assertEqual(result, {'a': ('temperature', 1/3), 'b': ('power', 0.)})
        self.assertIsInstance(result['a'][1], float)

    def test_a_refused_or_corrupt_pair_stops_before_preparation(self):
        with _folder():
            self._run(SAVES.open_saves('call-a'))
            reserve = WorkBudget.reserve

            def refuse(budget, count, *, category='work'):
                if category == 'heat-saved-predictors':
                    raise MemoryLimitError('refused')
                return reserve(budget, count, category=category)
            saves = SAVES.open_saves('call-a')
            budget = WorkBudget(256 << 20)
            geometry = mock.Mock(_face_ids=['f0', 'f1'], _incidence=INCIDENCE)
            for failure in (MemoryLimitError, ValueError):
                if failure is ValueError:
                    saves._path('low-high').write_bytes(b'{')
                with mock.patch.object(WorkBudget, 'reserve', refuse), \
                        mock.patch.object(F.GEOMETRY, 'prepare', side_effect=AssertionError('recomputed')), \
                        self.assertRaises(failure) as caught:
                    F._run(geometry, [1., 2.], [3., 4.], 1., [0., 0.], {}, Q(1), Q(1, 10**9),
                           budget, lambda: False, lambda name: None, None, saves=saves)
                _drop_preserved_workspaces(caught.exception)
                self.assertEqual(budget.reserved_bytes, 0)
                self.assertEqual(saves.taken, [])
                self.assertTrue(saves._path('low-high').is_file())

    def test_without_saves_every_stage_runs(self):
        calls, _ = self._run(None)
        self.assertEqual((calls['low'], calls['high'], calls['finish']), (1, 1, 1))


@contextmanager
def _patched(patches):
    for p in patches:
        p.start()
    try:
        yield
    finally:
        for p in reversed(patches):
            p.stop()
