"""Qualification of the private inward heat finish and its real ledger reader."""
from concurrent.futures import CancelledError
from contextlib import nullcontext
from fractions import Fraction as Q
import unittest
from unittest.mock import patch

import numpy as np

from atlas_shared.execution.budgets import WorkBudget, MemoryLimitError, _drop_preserved_workspaces
from atlas_tectonics._private.integration.heat import (
    checkpoint_consumer as reader, finish_issue_owned, gmp_resources,
    heat_interval_spec, hho_k2_finish as inward, low_geometry_kernel,
    meter_policy, native_projection)
from atlas_tectonics.integration.heat.mimetic_heat import MimeticGeometry
from .test_mpq_hot_paths import _sheared_grid

TARGET = heat_interval_spec.TARGET


def _equations(projected, geometry, boundary, dt, budget, cancel=None):
    resources = reader.R
    meta = projected['metadata']
    arrays = {k: np.asarray(v, dtype=float) for k, v in projected['arrays'].items()}
    plan = dict(absolute_residual_target=Q(TARGET), boundary=boundary)
    with gmp_resources.OwnedWorkspace(budget, 65536, category='private-heat-restored-equations',
                                     cancelled=cancel) as workspace:
        ar = reader._HC.ledger_arithmetic(resources)(workspace, resources.A.exact_library(),
            gmp_resources, len(geometry._cells), len(geometry._face_ids), 1075,
            lambda: resources.check(cancel))
        reader._equations(ar, meta, geometry, arrays, plan, dt)
        ar.settle(())


def _case(extra=0):
    # One outward excess at the lower endpoint. The two larger cells
    # straddle the receiving stocks, so the whole graph need not be active.
    tiny = Q(1, 10**50)
    old = [1., 64., 96., 128.]+[64.]*extra
    n = len(old)
    return dict(old=old, capacity=[1.]*n, dt=1., source=[0.]*n, normalized_boundary={},
                low_energy=[2-tiny, 64, 95, 128]+[64]*extra, low_T=[2., 64., 95., 128.]+[64.]*extra,
                low_residual=[-tiny]+[0]*(n-1), low_faces=[(0, 1, 0), (0, 2, -1), (1, 3, 0)],
                low_conductances=[1., 1., 1.], high_F=[1., 0., -0.], face_ids=['a', 'b', 'c'],
                target=TARGET)


class InwardFinish(unittest.TestCase):
    def test_signed_passthrough_and_consumer(self):
        budget = WorkBudget(2 << 30)
        grid = _sheared_grid(indexed=True)
        geo = MimeticGeometry(grid, budget=budget)
        ordered = [cell['cell_id'] for cell in grid['cells']]
        # Choose a face with negative first incidence. Its
        # temperature boundary contributes nonzero outward joules.
        ids = list(geo._face_ids)
        f = next(k for k, linked in enumerate(geo._incidence)
                 if len(linked) == 1 and linked[0][1] == -1)
        i = geo._incidence[f][0][0]
        boundary = {ids[f]: ('temperature', 290.)}
        low = low_geometry_kernel.prepare_geometry(geo, 1., boundary)
        cap, old, src = [1.]*8, [300.]*8, [0.]*8
        T = old.copy()
        T[i] -= 1.
        high = np.zeros(len(ids))
        high[f] = 1.
        faces = [(linked[0][0], linked[1][0] if len(linked) == 2 else None, Q(float(v)))
                 for linked, v in zip(geo._incidence, high, strict=True)]
        entry = budget.reserved_bytes
        replay = []
        for decline in (False, True):
            seals = []
            with (patch.object(budget, 'try_reserve', return_value=nullcontext(False))
                  if decline else nullcontext()):
                owner, info = inward.finish(old, cap, 1., src, low['boundary'], T, faces,
                    [row['conductance'] for row in low['rows']], T, high, ids,
                    target=TARGET, budget=budget, _sealed_output=seals)
            with owner:
                self.assertEqual(bool(seals), not decline)
                self.assertEqual((info['arm'], info['edited_faces']), ('passthrough', 0))
                replay.append(owner.value.result_id)
                with native_projection._project(owner.value, geo, cell_ids=ordered,
                        enthalpy_j=old, capacity_j_k=cap, source_w=src, duration_s=1.,
                        state_id='0'*64, absolute_residual_target=Q(TARGET), budget=budget,
                        sealed_output=seals) as projection:
                    projected, _ = projection.value
                    _equations(projected, geo, boundary, 1., budget)
                    self.assertEqual(projected['arrays']['temperature_k'][i], 299.)
            self.assertFalse(seals)
            self.assertEqual(budget.reserved_bytes, entry)
        self.assertEqual(replay[0], replay[1])

    def test_issued_and_exact_steering(self):
        budget = WorkBudget(1 << 30)
        for oracle in (False, True):
            args = _case()
            if oracle:
                # The nearest pair (+16,-16) hides a negative residual
                # under the public floor. An adjacent value must move.
                args['high_F'] = [16.5, -15.5, 0.]
            for restore in (False, True):
                seals = []
                inputs = dict(args)
                if restore:
                    inputs.pop('low_residual')
                owner, info = inward.finish(**inputs, budget=budget, _sealed_output=seals)
                with owner:
                    try:
                        bundle = seals[0]
                        self.assertEqual(info['arm'], 'exact_Q_flux' if oracle else 'issued_F')
                        self.assertTrue(info['active_ok'] and info['issued_1A'])
                        self.assertEqual(info['decay'], [True]*3)
                        if oracle:
                            self.assertGreater(info['trees'], 0)
                            self.assertGreater(info['flips'], 0)
                        self.assertLessEqual(owner.value.record()['public_global_relative'], 1e-11)
                        net = [Q(0)]*4
                        for i, j, v in bundle.physical_faces:
                            net[i] += Q(v)
                            net[j] -= Q(v)
                        self.assertEqual(sum(net), 0)
                        for i, e in enumerate(bundle.corrected_energy_exact):
                            r = args['low_residual'][i]
                            self.assertEqual(Q(e)-Q(args['old'][i])+net[i], r)
                            self.assertEqual(Q(bundle.exact_cell_residual[i]), r)
                            self.assertLessEqual(abs(r), Q(TARGET))
                            self.assertTrue(1 <= e <= 128)
                        if restore:
                            self.assertEqual(bundle.result_id, identity)
                        else:
                            identity = bundle.result_id
                    finally:
                        finish_issue_owned._clear_sealed_output(seals)
                self.assertEqual(budget.reserved_bytes, 0)

    def test_parallel_edges_and_incompatible_ties(self):
        stats = dict(nodes=0, trees=0, cycles=0)
        # Exactly one of two parallel faces must move for both owners.
        rows = {0: (1, 1, [(1, 2, 1), (1, 1, 1)]),
                1: (1, 1, [(1, 2, 0), (1, 1, 0)])}
        self.assertEqual(len(inward._adjacent(rows, stats, lambda: None)), 1)
        self.assertEqual(stats['cycles'], 1)
        stats['nodes'] = 100_000
        with self.assertRaisesRegex(inward.Refused, 'unresolved'):
            inward._adjacent(rows, stats, lambda: None)
        with self.assertRaisesRegex(inward.Refused, 'incompatible'):
            inward._adjacent({0: (0, 0, [(1, 0, 1)]), 1: (0, 0, [(1, 0, 0)])}, stats, lambda: None)

    def test_invalid_states(self):
        for change, reason in [
            (dict(low_conductances=[0., 0., 1.]), 'zero diagonal'),
            (dict(high_F=[200., 0., 0.], low_conductances=[1., 0., 0.]), 'floating'),
            (dict(normalized_boundary={'a': ('power', 1.)}), 'outward power'),
            (dict(source=[200.]*4), 'empty clamped box')]:
            budget = WorkBudget(1 << 30)
            with self.assertRaisesRegex(inward.Refused, reason) as caught:
                inward.finish(**(_case() | change), budget=budget)
            _drop_preserved_workspaces(caught.exception)
            self.assertEqual(budget.reserved_bytes, 0)

    def test_lifetime(self):
        for metered in (False, True):
            for stop in (True, False):
                budget = WorkBudget(2 << 30 if metered or stop else 1024)
                meter = inward.METER.open(budget, meter_policy.HEAT) if metered else None
                if metered:
                    self.assertIsNotNone(meter)
                count = 0

                def cancel():
                    nonlocal count
                    count += 1
                    return stop and count == 18

                try:
                    with self.assertRaises(CancelledError if stop else MemoryLimitError) as caught:
                        inward.finish(**_case(2600 if metered and not stop else 0),
                                      cancel=cancel, budget=budget)
                    _drop_preserved_workspaces(caught.exception)
                finally:
                    inward.METER.finish(meter)
                self.assertEqual(budget.reserved_bytes, 0)
