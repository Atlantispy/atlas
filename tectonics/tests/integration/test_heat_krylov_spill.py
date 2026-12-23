"""Tests for OPT-H5 pre-decision meter tick and v_disk parity/unwinding."""
from concurrent.futures import CancelledError
from fractions import Fraction as Q
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import numpy as np

from atlas_shared.execution import temp_arrays
from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget, _drop_preserved_workspaces
from atlas_shared.machine import resources_monitor
from atlas_tectonics._private.integration.heat import hho_k2_solver as core
from atlas_tectonics.regional import multigrid3d
if __package__ == 'integration':
    from fixtures.heat_fixtures import heat_fixture
else:
    from ..fixtures.heat_fixtures import heat_fixture

DT = 1/3300


class _EmptyOverlap:
    group_faces = np.empty(0, dtype=np.int32)

    def __len__(self):
        return 0


class _MeteredBudget(WorkBudget):
    def __init__(self, initial, refreshed):
        super().__init__(max(initial, refreshed))
        self._initial = initial
        self._refreshed = refreshed
        self.ticked = False
        self.events = []

    @property
    def available_bytes(self):
        self.events.append('avail')
        return (self._refreshed if self.ticked else self._initial) - self.reserved_bytes


def _fake_prepared(budget):
    return NS(
        S=None,
        assembly=NS(budget=budget),
        factors=NS(
            record={'route': 'l2-sa-fgmres'},
            coarse=NS(total=1, is_multivec=False, inner=1),
            offsets=np.array([0, 1]),
            blocks=NS(overlap=_EmptyOverlap()),
        ),
    )


def _fake_store(stack, shape, *, budget=None, category=None, window_bytes=None, threshold_bytes=None):
    return NS(shape=shape, window_bytes=window_bytes, cancel=None)


class HeatKrylovSpillTests(unittest.TestCase):
    def _decide(self, n, initial_avail, refreshed_avail, *, z_threshold=None, v_threshold=None):
        budget = _MeteredBudget(initial_avail, refreshed_avail)
        p = _fake_prepared(budget)
        seen = {}
        basis_info = {'v': 'none', 'z': 'none'}

        def fake_tick(target):
            self.assertIs(target, budget)
            budget.ticked = True
            budget.events.append('tick')

        def fake_krylov(prepared, rhs, cancel, *, flexible, z_store, v_store):
            seen['z_disk'] = z_store is not None
            seen['v_disk'] = v_store is not None
            return np.zeros_like(rhs), 0.

        with (patch.object(core, '_Z_THRESHOLD', z_threshold),
              patch.object(core, '_V_THRESHOLD', v_threshold),
              patch.object(core.METER, 'tick', side_effect=fake_tick),
              patch.object(core, '_ZStore', side_effect=_fake_store),
              patch.object(core, '_krylov', side_effect=fake_krylov)):
            core._solve_schur(p, np.ones(n), None, basis_info)
        self.assertEqual(budget.reserved_bytes, 0)
        return seen['z_disk'], seen['v_disk'], basis_info, budget.events

    def test_ticks_before_z_decision_and_keeps_quarter_rule(self):
        # Z (16.78 MiB) exceeds the 16 MiB floor at stale 1 MiB, yet fits the
        # refreshed 25% share of 80 MiB (20 MiB); ticking first keeps Z in RAM.
        z_disk, v_disk, basis, events = self._decide(55_000, 1 << 20, 80 << 20)
        self.assertEqual(events[0], 'tick')
        self.assertEqual(events.count('tick'), 1)
        self.assertEqual((z_disk, v_disk), (False, False))
        self.assertEqual(basis, {'v': 'ram', 'z': 'ram'})

        # The 25% rule stays intact: at 60 MiB (16 MiB floor < 16.78 MiB), Z spills
        # even though V + Z + work (41.70 MiB) fits in 60 MiB.
        z_disk, v_disk, basis, events = self._decide(55_000, 1 << 20, 60 << 20)
        self.assertEqual(events[0], 'tick')
        self.assertEqual(events.count('tick'), 1)
        self.assertEqual((z_disk, v_disk), (True, False))
        self.assertEqual(basis, {'v': 'ram', 'z': 'disk'})

        # Automatic z_disk with explicit _V_THRESHOLD still ticks once before deciding.
        z_disk, v_disk, basis, events = self._decide(55_000, 1 << 20, 80 << 20,
                                                     z_threshold=None, v_threshold=1 << 40)
        self.assertEqual(events[0], 'tick')
        self.assertEqual(events.count('tick'), 1)
        self.assertEqual((z_disk, v_disk), (False, False))
        self.assertEqual(basis, {'v': 'ram', 'z': 'ram'})

        # Explicit overrides for both thresholds do not tick.
        z_disk, v_disk, basis, events = self._decide(55_000, 60 << 20, 60 << 20,
                                                     z_threshold=1, v_threshold=1 << 40)
        self.assertNotIn('tick', events)
        self.assertEqual((z_disk, v_disk), (True, False))
        self.assertEqual(basis, {'v': 'ram', 'z': 'disk'})

    def test_every_store_goes_to_disk_when_real_memory_is_short(self):
        _, geo, cap, _, budget = heat_fixture(2, Q(1, 4))
        budget.rss_cap_bytes = 8 << 30
        entry = budget.reserved_bytes
        old = np.arange(len(cap), dtype=float)
        files, answers = [], {}

        def opened(*args, **kwargs):
            files.append(temporary(*args, **kwargs))
            return files[-1]

        temporary = temp_arrays.TemporaryFile
        for place, used in (('ram', 0), ('disk', 8 << 30)):
            with (self.subTest(place=place), patch.object(resources_monitor, 'free_memory', return_value=64 << 30),
                  patch.object(resources_monitor, 'process_rss', return_value=(used, used)),
                  patch.object(temp_arrays, 'TemporaryFile', opened), patch.object(core, 'TemporaryFile', opened)):
                with (core.assemble(geo, 1., budget=budget) as a,
                      core.prepare(a, cap, DT, {}, coarse_policy=dict(force_l2=True)) as p,
                      core.solve(p, old, np.zeros_like(old), {}) as solved):
                    self.assertEqual(solved.heat_stores, dict.fromkeys(('k', 'idx', 'values'), place))
                    self.assertEqual(solved.krylov_basis, dict.fromkeys(('v', 'z'), place))
                    answers[place] = solved.F.copy(), solved.linear_T.copy()
                self.assertEqual(bool(files), place == 'disk')
                self.assertTrue(all(f.closed for f in files))
                self.assertEqual(budget.reserved_bytes, entry)
        for ram, disk in zip(answers['ram'], answers['disk'], strict=True):
            np.testing.assert_allclose(disk, ram, rtol=1e-12, atol=1e-14)

    def test_v_disk_parity_and_unwind(self):
        _, geo, cap, _, budget = heat_fixture(2, Q(1, 4))
        fixture_entry = budget.reserved_bytes
        old = np.arange(len(cap), dtype=float)
        files = []
        temporary = temp_arrays.TemporaryFile

        def opened(*args, **kwargs):
            files.append(temporary(*args, **kwargs))
            return files[-1]

        with (core.assemble(geo, 1., budget=budget) as a,
              core.prepare(a, cap, DT, {}, coarse_policy=dict(force_l2=True)) as p):
            entry = budget.reserved_bytes
            n = p.top.n
            v_window = 8*core._KRYLOV_RESTART*5
            self.assertLess(multigrid3d._v_chunk(core._KRYLOV_RESTART, v_window), n)

            with (patch.object(core, '_Z_THRESHOLD', 1 << 40),
                  patch.object(core, '_V_THRESHOLD', 1 << 40),
                  core.solve(p, old, np.zeros_like(old), {}) as reference):
                self.assertEqual(reference.krylov_basis, {'v': 'ram', 'z': 'ram'})
                flux, temperature = reference.F.copy(), reference.linear_T.copy()

            # v_disk only and z_disk + v_disk, both multi-chunk.
            modes = (
                (1 << 40, 1, {'v': 'disk', 'z': 'ram'}),
                (1, 1, {'v': 'disk', 'z': 'disk'}),
            )
            replay = core._ZStore.copy_into
            for z_thr, v_thr, expected_basis in modes:
                files.clear()
                read_calls = 0

                def count_copy(store, start, dest):
                    nonlocal read_calls
                    read_calls += 1
                    return replay(store, start, dest)

                with (patch.object(core, '_Z_THRESHOLD', z_thr),
                      patch.object(core, '_V_THRESHOLD', v_thr),
                      patch.object(core, '_Z_WINDOW', 8*(n-1)),
                      patch.object(core, '_V_WINDOW', v_window),
                      patch.object(temp_arrays, 'TemporaryFile', opened),
                      patch.object(core._ZStore, 'copy_into', count_copy),
                      core.solve(p, old, np.zeros_like(old), {}) as actual):
                    self.assertEqual(actual.krylov_basis, expected_basis)
                    np.testing.assert_allclose(actual.F, flux, rtol=1e-12, atol=1e-14)
                    np.testing.assert_allclose(actual.linear_T, temperature, rtol=1e-12, atol=1e-14)
                self.assertGreater(read_calls, 0)
                self.assertTrue(files and all(f.closed for f in files))
                self.assertEqual(budget.reserved_bytes, entry)

            # Negative controls under v_disk=True (cancel before start, mid-read cancel, tight OOM).
            with (patch.object(core, '_Z_THRESHOLD', 1 << 40),
                  patch.object(core, '_V_THRESHOLD', 1),
                  patch.object(core, '_V_WINDOW', v_window),
                  patch.object(temp_arrays, 'TemporaryFile', opened)):
                def stop(store, start, dest):
                    store.cancel = lambda: True
                    replay(store, start, dest)

                def refused(error, cancel=None):
                    files.clear()
                    before = budget.reserved_bytes
                    with self.assertRaises(error) as caught:
                        core._solve_schur(p, np.ones(n), cancel)
                    _drop_preserved_workspaces(caught.exception)
                    self.assertTrue(files and all(f.closed for f in files))
                    self.assertEqual(budget.reserved_bytes, before)

                refused(CancelledError, lambda: True)
                with patch.object(core._ZStore, 'copy_into', stop):
                    refused(CancelledError)
                # Leave just enough room for v_store basis so TemporaryFile opens before inner workspace fails.
                v_basis = 8*n + 8*core._KRYLOV_RESTART*n + 8*core._KRYLOV_RESTART*5
                with budget.reserve(budget.available_bytes - v_basis):
                    refused(MemoryLimitError)
            self.assertEqual(budget.reserved_bytes, entry)
        self.assertEqual(budget.reserved_bytes, fixture_entry)


if __name__ == '__main__':
    unittest.main()
