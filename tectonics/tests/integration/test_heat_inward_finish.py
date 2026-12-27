"""Qualification of the private inward heat finish and its real ledger reader."""
from concurrent.futures import CancelledError
from contextlib import nullcontext
from fractions import Fraction as Q
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import psutil

from atlas_shared.execution.budgets import WorkBudget, MemoryLimitError, _drop_preserved_workspaces
from atlas_tectonics._private.integration.heat import (
    checkpoint_consumer as reader, finish_issue_owned, forward_kernel, gmp_resources,
    heat_interval_spec, hho_k2_finish as inward, low_geometry_kernel,
    meter_policy, native_projection, public_float)
from atlas_tectonics.integration.heat.mimetic_heat import MimeticGeometry
if __package__ == 'integration':
    from fixtures.heat_fixtures import sheared_grid as _sheared_grid
else:
    from ..fixtures.heat_fixtures import sheared_grid as _sheared_grid

TARGET = heat_interval_spec.TARGET


def _equations(projected, geometry, boundary, dt, budget, cancel=None):
    resources = reader.R
    meta = projected['metadata']
    arrays = {k: np.asarray(v, dtype=float) for k, v in projected['arrays'].items()}
    plan = dict(absolute_residual_target=Q(TARGET), boundary=boundary)
    with gmp_resources.OwnedWorkspace(budget, 65536, category='private-heat-restored-equations',
                                     cancelled=cancel) as workspace:
        ar = reader._HC._LedgerArithmetic(workspace, resources.A.exact_library(),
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


def _wall_case(t, c, side):
    # Unit wall conductance and duration. HIGH overshoots the fixed wall
    # from below (+1), above (-1) or the same temperature (0).
    old = [c*(t-side/8)]
    return dict(old=old, capacity=[c], dt=1., source=[0.],
                normalized_boundary={'a': ('temperature', t)},
                low_energy=old, low_T=[old[0]/c], low_faces=[(0, None, 0)],
                low_conductances=[1.], high_F=[-(side or -1)*c/4],
                face_ids=['a'], target=TARGET)


class InwardFinish(unittest.TestCase):
    def test_inward_at_wall_endpoints(self):
        budget = WorkBudget(1 << 30)
        for t in (1., 64., 300., 1e5):
            for c in (1., .3, 1.3):
                for side in (-1, 1, 0):
                    with self.subTest(t=t, c=c, side=side):
                        args = _wall_case(t, c, side)
                        owner, info = inward.finish(**args, budget=budget)
                        with owner:
                            self.assertEqual(info['active'], 1)
                            self.assertTrue(info['issued_1A'] and info['active_ok'])
                            record = owner.value.record()
                            self.assertTrue(record['exact_bounds_pass'] and record['projected_public_bounds_pass'])
                            lo, hi = sorted((Q(args['old'][0]), Q(c)*Q(t)))
                            self.assertTrue(public_float.enclosed(record['temperature_k'][0], Q(c), lo, hi))
                        self.assertEqual(budget.reserved_bytes, 0)

    def test_a_miss_too_small_for_the_rounded_temperature_is_corrected(self):
        # Two plates, each at one temperature, with their contact closed. Rounding in HIGH takes heat out of the
        # coldest cell or puts it into the hottest, too little for the rounded temperature to show.
        budget, cold, hot = WorkBudget(1 << 30), 300., 1601.
        warmer, cooler = math.nextafter(cold, hot), math.nextafter(hot, cold)
        faces = [(0, 1, 0), (1, 2, 0), (2, 3, 0)]
        # In the last case another cell misses by enough to show, so both kinds of miss need correcting at once.
        level = [cold, warmer, cooler, hot]
        for name, old, flux in (('cold', level, [1e-17, 0., 0.]), ('hot', level, [0., 0., 1e-17]),
                                ('both', level, [1e-17, 0., 1e-17]), ('beside', [cold, warmer, hot, 1500.], [1e-17, 0., -1e-3])):
            with self.subTest(name):
                owner, info = inward.finish(old, [1.]*4, 1., [0.]*4, {}, old, faces, [1e-5]*3, old, flux, ['a', 'b', 'c'],
                                            low_residual=[0]*4, target=TARGET, budget=budget,
                                            layers=forward_kernel.Layers(frozenset('b'), old, {}))
                with owner:
                    record = owner.value.record()
                    self.assertTrue(info['issued_1A'] and record['exact_bounds_pass'])
                    for got, want in zip(record['enthalpy_j'], old, strict=True):
                        self.assertAlmostEqual(got, want, delta=2*math.ulp(hot) if name == 'beside' else 0)
                self.assertEqual(budget.reserved_bytes, 0)

    def test_a_cell_held_for_a_hidden_miss_is_released_when_the_correction_warms_it(self):
        # Cell 3 needs an ordinary correction, and its heat reaches cell 0, which starts with a hidden miss.
        cold, near = 300., math.nextafter(300., 301.)
        old = [cold, 300.5, cold, near, near, cold, 300.5, 300.5]
        rows = [(0, 1, .3, -5e-19), (1, 2, .01, 8.296775312580891e-07), (2, 3, .01, -9e-18), (3, 4, .01, .06221519809270704),
                (4, 5, .3, 9e-19), (5, 6, 0., 0.), (0, 5, .01, -2.0400072402085724e-19), (6, 7, 1., -3e-18), (0, 5, 1., 8.97961886373542e-19)]
        names, budget = list('abcdefghi'), WorkBudget(1 << 30)
        owner, _ = inward.finish(old, [1.]*8, 1., [0.]*8, {}, old, [(i, j, 0) for i, j, _, _ in rows], [w for _, _, w, _ in rows],
                                 old, [q for _, _, _, q in rows], names, low_residual=[0]*8, target=TARGET, budget=budget,
                                 layers=forward_kernel.Layers(frozenset('f'), old, {}))
        with owner:
            self.assertGreater(owner.value.record()['temperature_k'][0], 300.01)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_fixed_inward_error_cannot_issue(self):
        budget = WorkBudget(1 << 30)

        def stalled(op, on, rhs):
            # The one active diagonal is 1. Leave a fixed inward error
            # inside the loaded hull but beyond the ideal endpoint tolerance.
            return {0: rhs[0]+5*max(inward.EPS, 2*Q(math.ulp(300.)))}

        with patch.object(inward._Laplacian, 'solve', stalled), \
                patch.object(finish_issue_owned, 'issue', side_effect=AssertionError) as issue:
            try:
                inward.finish(**_wall_case(300., 1., -1), budget=budget)
            except inward.Refused as error:
                self.assertEqual(str(error), 'no admissible inward issue')
                _drop_preserved_workspaces(error)
            else:
                self.fail('issued a stalled correction')
            issue.assert_not_called()
        self.assertEqual(budget.reserved_bytes, 0)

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
                    # #147: derived residuals are omitted from new records while physical checks & old saves remain valid.
                    meta = projected['metadata']
                    self.assertNotIn('exact_retained_solver_residual_j', meta)
                    self.assertNotIn('exact_stock_projection_residual_j', meta)
                    self.assertIn('exact_corrected_enthalpy_j', meta)
                    self.assertIn('exact_cell_storage_residual_j', meta)
                    legacy = dict(projected, metadata=dict(
                        meta,
                        exact_retained_solver_residual_j=[['0x0', '0x1']]*len(ordered),
                        exact_stock_projection_residual_j=[['0x0', '0x1']]*len(ordered),
                    ))
                    _equations(legacy, geo, boundary, 1., budget)
                    for mutate in (
                        lambda p: p['metadata'].update(exact_cell_storage_residual_j=[['0x1', '0x1'], *p['metadata']['exact_cell_storage_residual_j'][1:]]),
                        lambda p: p['metadata'].update(exact_corrected_enthalpy_j=[['0x1', '0x1'], *p['metadata']['exact_corrected_enthalpy_j'][1:]]),
                        lambda p: p['metadata'].update(exact_paired_face_energy_j=[['0x1', '0x1'] if k == f else v for k, v in enumerate(p['metadata']['exact_paired_face_energy_j'])]),
                        lambda p: p['arrays'].update(enthalpy_j=[p['arrays']['enthalpy_j'][0] + 1.0, *p['arrays']['enthalpy_j'][1:]]),
                    ):
                        bad = dict(metadata=dict(meta), arrays=dict(projected['arrays']))
                        mutate(bad)
                        with self.assertRaises(ValueError):
                            _equations(bad, geo, boundary, 1., budget)
            self.assertFalse(seals)
            self.assertEqual(budget.reserved_bytes, entry)
        self.assertEqual(replay[0], replay[1])

    def test_a_step_with_nothing_to_hold_issues_unchanged(self):
        # Both ends finish warmer than the middle, but every cell is inside its fixed limits and the energy decays.
        budget = WorkBudget(1 << 30)
        owner, info = inward.finish(
            old=[1., 5., 1.], capacity=[1.]*3, dt=1., source=[0.]*3, normalized_boundary={},
            low_energy=[2, 3, 2], low_T=[2., 3., 2.], low_residual=[0]*3,
            low_faces=[(0, 1, -1), (1, 2, 1)], low_conductances=[1., 1.], high_F=[-1.375, 1.375],
            face_ids=['a', 'b'], target=TARGET, budget=budget)
        with owner:
            self.assertEqual((info['arm'], info['edited_faces'], info['solves'], info['moving_misses']),
                             ('passthrough', 0, 0, 3))
            self.assertEqual(info['decay'], [True]*3)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_issued_and_exact_steering(self):
        budget = WorkBudget(1 << 30)
        for oracle in (False, True):
            args = _case()
            if oracle:
                # The nearest pair (+16,-16) hides a negative residual
                # under the public floor. An adjacent value must move.
                args['high_F'] = [16.5, -15.5, 0.]
            replay = []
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
                        replay.append(bundle.result_id)
                    finally:
                        finish_issue_owned._clear_sealed_output(seals)
                self.assertEqual(budget.reserved_bytes, 0)
            self.assertEqual(replay[0], replay[1])

    def test_the_slower_search_finishes_what_the_quick_one_cannot(self):
        # The quick search repeats itself on the first group of cells and holds every cell of the others. In the last,
        # the slower search must move every potential of the group together.
        groups = {
            'repeats': ([256., 14., 52.], [128., 8., 32.], [.5, 2.], [7., -6.]),
            'all held': ([32., 22., 256.], [16., 16., 256.], [8., 64.], [-24., 60.]),
            'moves together': ([72., .0018310546875, .1171875], [64., .0009765625, .0625], [.015625, 1., 1.],
                               [-.00390625, -.00048828125, .09375])}
        for name, (old, capacity, conductance, high) in groups.items():
            faces = [(0, 1, 0), (1, 2, 0), (0, 2, 0)][:len(high)]
            with self.subTest(name):
                a = np.diag(capacity)
                for (i, j, _), k in zip(faces, conductance, strict=True):
                    a[np.ix_([i, j], [i, j])] += [[k, -k], [-k, k]]
                low = np.linalg.solve(a, old)
                seals, budget = [], WorkBudget(1 << 30)
                owner, info = inward.finish(
                    old=old, capacity=capacity, dt=1., source=[0.]*3, normalized_boundary={},
                    low_energy=list(low*capacity), low_T=list(low), low_residual=[0]*3,
                    low_faces=faces, low_conductances=conductance, high_F=high,
                    face_ids=['a', 'b', 'c'][:len(faces)], target=TARGET, budget=budget, _sealed_output=seals)
                with owner:
                    try:
                        energy = seals[0].corrected_energy_exact
                        self.assertEqual(sum(map(Q, energy)), sum(map(Q, old)))
                        start = [Q(e)/Q(c) for e, c in zip(old, capacity, strict=True)]
                        for e, c in zip(energy, capacity, strict=True):
                            self.assertTrue(min(start) <= Q(e)/Q(c) <= max(start))
                        self.assertTrue(info['active_ok'])
                    finally:
                        finish_issue_owned._clear_sealed_output(seals)
                self.assertEqual(budget.reserved_bytes, 0)

    def test_a_cell_that_only_rounding_puts_past_its_limit_is_left_alone(self):
        # Cell 0 has the energy its lower limit asks for, but dividing by the capacity rounds it just below.
        low, capacity = 494.0316966010584, [1309800.1809817848, 1e9, 100., 100.]
        old = [float(Q(capacity[0])*(Q(low)+1)), 498.5e9, 50000., 50000.]
        limit = Q(capacity[0])*Q(low)
        target = limit+min(Q(math.ulp(float(limit))), Q(capacity[0])*inward.EPS/2)
        self.assertLess(float(target)/capacity[0], low)
        low_T, budget = [low, 499., 500., 500.], WorkBudget(1 << 30)
        owner, info = inward.finish(
            old=old, capacity=capacity, dt=1., source=[0.]*4, target=TARGET, budget=budget,
            normalized_boundary={'w': ('temperature', low), 'x': ('temperature', 499.)},
            low_energy=[Q(c)*Q(t) for c, t in zip(capacity, low_T, strict=True)], low_T=low_T, low_residual=[0]*4,
            low_faces=[(0, None, 0), (1, None, 0), (0, 1, 0), (2, 3, 0)], low_conductances=[1.]*4,
            high_F=[0., 0., math.nextafter(float(Q(old[0])-target), -math.inf), 1.], face_ids=['w', 'x', 'a', 'b'])
        with owner:
            self.assertTrue(info['active_ok'])
        self.assertEqual(budget.reserved_bytes, 0)

    def test_closed_decay_retry_with_nonzero_residual(self):
        # Balanced ~1e-41 J residuals make margin=0 fail rounded decay, while ulp(bound)/16 passes on the same matrix.
        residual = [Q(0), Q(-7, 10**41), Q(-9, 10**41), Q(16, 10**41)]
        args = dict(
            old=[0.001708984375, 0.00042724609375, 128.0, 0.203125],
            capacity=[0.0009765625, 0.000244140625, 64.0, 0.125],
            dt=1.0, source=[0.0]*4, normalized_boundary={},
            low_energy=[0.0019487001598483364, 0.000488110740681329, 127.95566327384425, 0.24716114572397843],
            low_T=[1.9954689636846965, 1.9993015938307235, 1.9993072386538164, 1.9772891657918275],
            low_residual=residual,
            low_faces=[(0, 1, 0), (0, 2, 0), (1, 2, 0), (2, 3, 0)],
            low_conductances=[0.03125, 0.03125, 32.0, 2.0],
            high_F=[0.000152587890625, 0.00390625, 0.000335693359375, -0.1015625],
            face_ids=['f0', 'f1', 'f2', 'f3'],
            target=TARGET)
        orig_target = inward._Finish.target
        orig_laplacian = inward._Laplacian

        def no_margin(self, i, side):
            if self._retry:
                return self.box[i][int(side > 0)]
            return orig_target(self, i, side)

        budget = WorkBudget(1 << 30)
        with patch.object(inward._Finish, 'target', no_margin):
            with self.assertRaisesRegex(inward.Refused, 'no admissible inward issue') as caught:
                inward.finish(**args, budget=budget)
            _drop_preserved_workspaces(caught.exception)
        self.assertEqual(budget.reserved_bytes, 0)

        builds = 0

        def count_laplacian(*a, **kw):
            nonlocal builds
            builds += 1
            return orig_laplacian(*a, **kw)

        seals = []
        with patch.object(inward, '_Laplacian', count_laplacian):
            owner, info = inward.finish(**args, budget=budget, _sealed_output=seals)
        with owner:
            try:
                self.assertEqual(builds, 1)
                self.assertEqual(info['arm'], 'exact_Q_flux')
                self.assertEqual(info['decay'], [True, True, True])
                self.assertTrue(info['issued_1A'] and info['active_ok'])
                bundle = seals[0]
                net = [Q(0)]*4
                for i, j, v in bundle.physical_faces:
                    net[i] += Q(v)
                    net[j] -= Q(v)
                self.assertEqual(sum(net), 0)
                for i, e in enumerate(bundle.corrected_energy_exact):
                    self.assertEqual(Q(e)-Q(args['old'][i])+net[i], residual[i])
                    self.assertEqual(Q(bundle.exact_cell_residual[i]), residual[i])
            finally:
                finish_issue_owned._clear_sealed_output(seals)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_closed_zero_conductance_case_solves_via_retry(self):
        # Previously refused in test_invalid_states because ulp(1.0) failed rounded decay.
        case = _case() | dict(high_F=[200., 0., 0.], low_conductances=[1., 0., 0.])
        budget = WorkBudget(1 << 30)
        seals = []
        owner, info = inward.finish(**case, budget=budget, _sealed_output=seals)
        with owner:
            try:
                self.assertEqual(info['arm'], 'exact_Q_flux')
                self.assertEqual(info['decay'], [True, True, True])
                self.assertTrue(info['issued_1A'] and info['active_ok'])
                bundle = seals[0]
                net = [Q(0)]*len(case['old'])
                for i, j, v in bundle.physical_faces:
                    net[i] += Q(v)
                    net[j] -= Q(v)
                self.assertEqual(sum(net), 0)
                for i, e in enumerate(bundle.corrected_energy_exact):
                    self.assertEqual(Q(e)-Q(case['old'][i])+net[i], case['low_residual'][i])
                    self.assertEqual(Q(bundle.exact_cell_residual[i]), case['low_residual'][i])
            finally:
                finish_issue_owned._clear_sealed_output(seals)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_closed_decay_single_pass_flip_and_toggle(self):
        cases = (
            (
                dict(
                    old=[0.03125, 0.0006103515625, 352.0],
                    capacity=[0.03125, 0.00048828125, 256.0],
                    dt=1.0, source=[0.0]*3, normalized_boundary={},
                    low_energy=[0.04279200398707464, 0.0006698785627694857, 351.9883984690127],
                    low_T=[1.3693441275863885, 1.3719112965519067, 1.3749546815195808],
                    low_residual=[0]*3,
                    low_faces=[(0, 1, 0), (0, 2, 0), (1, 2, 0)],
                    low_conductances=[0.125, 2.0, 0.125],
                    high_F=[-3.0517578125e-05, 0.04296875, 0.0008544921875],
                    face_ids=['f0', 'f1', 'f2'], target=TARGET),
                [], 2, 3, False,
            ),
            (
                dict(
                    old=[256.0, 0.017578125, 0.01953125, 0.00067138671875, 12.0],
                    capacity=[128.0, 0.015625, 0.015625, 0.00048828125, 8.0],
                    dt=1.0, source=[0.0]*5, normalized_boundary={},
                    low_energy=[254.7702869341551, 0.03043080130979789, 0.030425556531022788, 0.0009531892603385871, 13.20568428046247],
                    low_T=[1.9903928666730868, 1.947571283827065, 1.9472356179854584, 1.9521316051734263, 1.6507105350578088],
                    low_residual=[0]*5,
                    low_faces=[(0, 1, 0), (0, 3, 0), (1, 2, 0), (1, 3, 0), (2, 3, 0), (3, 4, 0)],
                    low_conductances=[0.125, 32.0, 32.0, 4.0, 0.03125, 4.0],
                    high_F=[-0.01171875, 0.0008544921875, -0.0625, 0.000244140625, -0.0010986328125, -0.0009765625],
                    face_ids=['f0', 'f1', 'f2', 'f3', 'f4', 'f5'], target=TARGET),
                [0, 2, 3], 4, 6, True,
            ),
        )
        orig_adjacent = inward._Finish.adjacent
        orig_laplacian = inward._Laplacian
        budget = WorkBudget(1 << 30)
        for args, want_adj, want_flips, want_edited, test_stale in cases:
            def no_post_flip(self, state):
                flips = orig_adjacent(self, state)
                state[4].clear()
                return flips

            with patch.object(inward._Finish, 'adjacent', no_post_flip):
                with self.assertRaisesRegex(inward.Refused, 'no admissible inward issue') as caught:
                    inward.finish(**args, budget=budget)
                _drop_preserved_workspaces(caught.exception)
            self.assertEqual(budget.reserved_bytes, 0)

            if test_stale:
                def stale_choices(self, state):
                    saved = dict(state[4])
                    flips = orig_adjacent(self, state)
                    state[4].update(saved)
                    return flips

                with patch.object(inward._Finish, 'adjacent', stale_choices):
                    with self.assertRaisesRegex(ValueError, 'exact per-cell ledger residual') as caught:
                        inward.finish(**args, budget=budget)
                    _drop_preserved_workspaces(caught.exception)
                self.assertEqual(budget.reserved_bytes, 0)

            builds = 0
            toggled = []

            def count_laplacian(*a, **kw):
                nonlocal builds
                builds += 1
                return orig_laplacian(*a, **kw)

            def check_toggle(finish_self, state):
                before_flux = state[0].copy()
                before_choices = dict(state[4])
                flips = orig_adjacent(finish_self, state)
                if finish_self._retry:
                    toggled.append(sorted(flips))
                    for f in flips:
                        _, delta, change = before_choices[f]
                        self.assertEqual(state[4][f], (before_flux[f], -delta, -change))
                return flips

            seals = []
            with patch.object(inward, '_Laplacian', count_laplacian), \
                 patch.object(inward._Finish, 'adjacent', check_toggle):
                owner, info = inward.finish(**args, budget=budget, _sealed_output=seals)
            with owner:
                try:
                    self.assertEqual(builds, 1)
                    self.assertEqual(toggled, [want_adj])
                    self.assertEqual(info['arm'], 'exact_Q_flux')
                    self.assertEqual(info['decay'], [True, True, True])
                    self.assertEqual(info['flips'], want_flips)
                    self.assertEqual(info['edited_faces'], want_edited)
                    self.assertTrue(info['issued_1A'] and info['active_ok'])
                    bundle = seals[0]
                    net = [Q(0)]*len(args['old'])
                    for i, j, v in bundle.physical_faces:
                        net[i] += Q(v)
                        net[j] -= Q(v)
                    self.assertEqual(sum(net), 0)
                    for i, e in enumerate(bundle.corrected_energy_exact):
                        self.assertEqual(Q(e)-Q(args['old'][i])+net[i], 0)
                        self.assertEqual(Q(bundle.exact_cell_residual[i]), 0)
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
            (dict(low_conductances=[0., 0., 1.]), 'floating'),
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
                case = _case(2600 if metered and not stop else 0)
                limit = 2 << 30 if stop else 1024
                if metered and not stop:
                    # Room to open the meter, but not for the 3.3 MB of matrix arrays 2,604 cells need.
                    used = psutil.Process().memory_info()
                    limit = max(used.private, used.rss)+inward.METER.MARGIN+(1 << 20)
                budget = WorkBudget(limit)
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
                        inward.finish(**case, cancel=cancel, budget=budget)
                    _drop_preserved_workspaces(caught.exception)
                finally:
                    inward.METER.finish(meter)
                self.assertEqual(budget.reserved_bytes, 0)

    def test_finish_init_stock_accumulation_and_guards(self):
        # Dyadic load + large residual widths; -0.0 exterior and 0.0 interior skip cleanly.
        old = [inward.Q(10), inward.Q(20), inward.Q(30)]
        cap = [inward.Q(1)]*3
        source = [inward.Q(0), inward.Q(1, 8), inward.Q(-1, 4)]
        fixed = {2: inward.Q(20)}
        faces = [(0, 1, Q(0)), (1, 2, Q(0)), (0, None, Q(0)), (2, None, Q(0)), (0, 2, Q(0))]
        high = [1.25, -0.375, 0.5, -0.0, 0.0]
        residual = [
            inward.Q(1, 3**1001 - 2),
            inward.Q(-7, 5**700 + 4),
            inward.Q(11, 7**500 + 2),
        ]
        ar = SimpleNamespace(check=lambda: None)
        step = inward._Finish(ar, old, cap, source, fixed, faces, [10., 20., 30.], high, residual)
        ref = [Q(int(e.numerator), int(e.denominator)) + Q(int(s.numerator), int(s.denominator))
               + Q(int(r.numerator), int(r.denominator))
               for e, s, r in zip(old, source, residual, strict=True)]
        for (i, j, _), amount in zip(faces, high, strict=True):
            ref[i] -= Q(amount)
            if j is not None:
                ref[j] += Q(amount)
        self.assertTrue(all(type(v) is type(inward.Q(0)) for v in step.stock))
        self.assertEqual(step.stock, ref)
        bad_high = [1.25, -0.375, 0.5, 0.25, 0.0]
        with self.assertRaisesRegex(inward.Refused, 'nonzero outward power'):
            inward._Finish(ar, old, cap, source, fixed, faces, [10., 20., 30.], bad_high, residual)

    def test_laplacian_refactor_books_active_slice_not_full_matrix(self):
        n = 40
        faces = [(i, i+1, Q(0)) for i in range(n-1)] + [(0, None, Q(0)), (n-1, None, Q(0))]
        weights = [Q(1)]*len(faces)
        budget = WorkBudget(1 << 24)
        op = inward._Laplacian(n, faces, weights, Q(1), lambda: None, None, budget)
        on = np.zeros(n, bool)
        on[10:12] = True
        peak = budget.peak_reserved_bytes
        op._refactor(on)
        delta = budget.peak_reserved_bytes - peak
        self.assertLess(delta, 64*op.matrix.nnz)
        self.assertEqual(op.largest[0], 2)
        op.drop()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_owned_plan_bytes_single_pass_small_and_large(self):
        from contextlib import ExitStack, nullcontext
        import json
        from atlas_tectonics._private.integration.heat import heat_cold_patch as HC
        resources = SimpleNamespace(codec_for_value=lambda *a, **kw: nullcontext())
        for count in (4, 5000):
            plan = {'rows': list(range(count)), 'label': 'atlas'}
            want = json.dumps(plan, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')
            budget = WorkBudget(1 << 24)
            with ExitStack() as stack:
                work = SimpleNamespace(stack=stack)
                calls = []
                orig = json.JSONEncoder.iterencode
                def spy(self_enc, obj, _one_shot=False):
                    calls.append(1)
                    return orig(self_enc, obj, _one_shot=_one_shot)
                with patch.object(json.JSONEncoder, 'iterencode', spy):
                    got = HC.owned_plan_bytes(plan, work, budget, None, resources)
                self.assertEqual(got, want)
                self.assertEqual(len(calls), 1)
                self.assertEqual(budget.reserved_bytes, len(want)+65536)
            self.assertEqual(budget.reserved_bytes, 0)
