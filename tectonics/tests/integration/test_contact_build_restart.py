"""Restart persistence and lease accounting in contact_build.for_disposition (#138)."""
import json
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from atlas_shared.execution.budgets import WorkBudget, _ResizableLease
from atlas_tectonics._private.integration.heat import (
    contact_basal_entry,
    contact_build,
    contact_field,
    contact_history,
    contact_profile,
    contact_tiles,
)
from atlas_tectonics._private.integration.heat.contact_entrant import TrenchEntry
from atlas_tectonics.integration.coupling.regional_inventory import _width
from .test_contact_basal_entry import trial as make_basal_trial
from .test_contact_interior import source
from .test_contact_field import BASE, SPEED, TOP, TURN, trench
from .test_contact_wall_restart import _make_interior, _sample_limits, _sample_stock


def _json_roundtrip(obj):
    return json.loads(json.dumps(obj))


def _make_profile(degree=2):
    return dict(
        degree=degree,
        change=np.arange(12, dtype=np.float64).reshape(3, 4),
        need={'x+': np.array([1.25, -2.5], dtype=np.float64)},
        outer=np.array([0.5, 1.5], dtype=np.float64),
    )


def _make_birth_trial(*, incoming=None, limits=None, stock_history=None):
    trial = object.__new__(contact_tiles.BirthTrial)
    trial.interior = _make_interior(scale=1.0)
    trial.limits = limits
    trial.stock_history = stock_history
    trial.solved = SimpleNamespace(profile=_make_profile())
    trial.rock = SimpleNamespace(
        top=-SPEED,
        turned=lambda f: -TURN * f,
        shifts={'f0': (0.0, 2.5), 'f1': (0.0, -4.25)},
        sheet=SimpleNamespace(incoming=incoming),
    )
    return trial


def _opening_proof(age, **extra):
    opening = dict(layer=dict(opening=True, age=age), **extra)
    return dict(post_record=dict(layers={'open': opening}))


class ForDispositionRestartTests(unittest.TestCase):
    def test_birth_saves_profile_wall_restart_birth_entry_and_charges_lease(self):
        incoming = make_basal_trial()
        incoming.trench = TrenchEntry(trench(), -SPEED, lambda f: -TURN * f)
        limits = _sample_limits()
        stock_history = _sample_stock()
        trial = _make_birth_trial(incoming=incoming, limits=limits, stock_history=stock_history)
        proof = _opening_proof(1)
        captured = {}

        def fake_produce(layers, graph, *, walls, lease, cancel, **inputs):
            captured['attempt'] = walls['g']['field']
            return {'g': proof}, {}, None

        budget = WorkBudget(1 << 24)
        with _ResizableLease(budget, category='s8-moving-contacts') as lease:
            with mock.patch.object(contact_build, 'produce', side_effect=fake_produce):
                proved, refused, _ = contact_build.for_disposition(
                    {}, {}, walls={'g': {'field': trial}}, lease=lease, cancel=None,
                )
            self.assertEqual(refused, {})
            opening = _json_roundtrip(proved['g']['post_record']['layers']['open'])
            # Solved profile released on the retry copy, retained on caller's original trial.
            self.assertFalse(hasattr(captured['attempt'], 'solved'))
            self.assertTrue(hasattr(trial, 'solved'))

            # Exact lease charge covers profile + wall_restart + birth_entry.
            expected_lease = (
                4 * contact_field.profile_bytes(trial.solved.profile)
                + _width(opening['wall_restart'])
                + _width(opening['birth_entry'])
            )
            self.assertEqual(lease.count, expected_lease)

            # Profile, wall_restart, and birth_entry round-trip cleanly.
            dec_prof = contact_profile.decode(opening['profile'])
            np.testing.assert_array_equal(dec_prof['change'], trial.solved.profile['change'])
            np.testing.assert_array_equal(dec_prof['need']['x+'], trial.solved.profile['need']['x+'])
            np.testing.assert_array_equal(dec_prof['outer'], trial.solved.profile['outer'])

            wh = contact_history.restore_wall_restart(opening)
            self.assertEqual(wh.turns, (0.0, -TURN))
            self.assertEqual(wh.prior_travel, float(abs(-SPEED)))
            self.assertEqual(wh.prior_limits, limits)
            self.assertEqual(wh.prior_stock, stock_history)
            self.assertEqual(wh.before, 4.25)
            np.testing.assert_array_equal(wh.prior_interiors[0].nodes, trial.interior.nodes)

            be = contact_basal_entry.restore_birth_entry(
                opening['birth_entry'], wh.prior_interiors[0], wh.turns, None,
            )
            self.assertEqual(be.tiles, incoming.tiles)
            pts = np.array([[BASE, -25000., -90000.], [TOP, 10., 500.]])
            wall = np.array([-1, 1])
            f = np.array([0.5, 0.5])
            clk = np.array([1.0, 0.0])
            np.testing.assert_array_equal(be(wall, pts, f, clk), incoming(wall, pts, f, clk))

            later = contact_tiles.from_stage(dict(opening, plates=['L', 'R']), source(), 100, None, None,
                                             graph={}, exchanges=(), supports={})
            self.assertIsInstance(later, contact_tiles.LaterTrial)
            self.assertEqual((later.plates, later.turns, later.prior_travel, later.prior_limits, later.prior_stock, later.before),
                             (['L', 'R'], wh.turns, wh.prior_travel, limits, stock_history, 4.25))
            self.assertEqual((later.birth_entry.tiles, later.end_faces), (incoming.tiles, {}))
            self.assertIs(later.prior_profile, opening['profile'])
            np.testing.assert_array_equal(later.prior_interiors[0].nodes, trial.interior.nodes)

    def test_birth_without_birth_entry_stores_none_and_charges_restart(self):
        trial = _make_birth_trial(incoming=None, limits=None, stock_history=None)
        proof = _opening_proof(1)
        budget = WorkBudget(1 << 24)
        with _ResizableLease(budget, category='s8-moving-contacts') as lease:
            with mock.patch.object(contact_build, 'produce', return_value=({'g': proof}, {}, None)):
                proved, _, _ = contact_build.for_disposition(
                    {}, {}, walls={'g': {'field': trial}}, lease=lease, cancel=None,
                )
            opening = _json_roundtrip(proved['g']['post_record']['layers']['open'])
            self.assertIsNone(opening['birth_entry'])
            self.assertIsNone(contact_basal_entry.restore_birth_entry(opening['birth_entry'], None, None, None))
            wh = contact_history.restore_wall_restart(opening)
            self.assertIsNone(wh.prior_limits)
            self.assertIsNone(wh.prior_stock)
            expected = 4 * contact_field.profile_bytes(trial.solved.profile) + _width(opening['wall_restart'])
            self.assertEqual(lease.count, expected)

    def test_later_row_strips_stale_birth_history_with_or_without_field(self):
        stale = dict(wall_restart={'stale': True}, birth_entry={'stale': True})
        # Later row with a field: replaces profile, drops stale birth restart keys, charges profile only.
        trial = _make_birth_trial()
        proof_with_field = _opening_proof(2, **stale)
        budget = WorkBudget(1 << 24)
        with _ResizableLease(budget, category='s8-moving-contacts') as lease:
            with mock.patch.object(contact_build, 'produce', return_value=({'g': proof_with_field}, {}, None)):
                proved, _, _ = contact_build.for_disposition(
                    {}, {}, walls={'g': {'field': trial}}, lease=lease, cancel=None,
                )
            opening = proved['g']['post_record']['layers']['open']
            self.assertNotIn('wall_restart', opening)
            self.assertNotIn('birth_entry', opening)
            self.assertIn('profile', opening)
            self.assertEqual(lease.count, 4 * contact_field.profile_bytes(trial.solved.profile))

        # Later row without a field: also strips stale birth restart keys.
        proof_no_field = _opening_proof(2, **stale)
        with mock.patch.object(contact_build, 'produce', return_value=({'g': proof_no_field}, {}, None)):
            proved, _, _ = contact_build.for_disposition({}, {}, walls={}, lease=None, cancel=None)
        opening2 = proved['g']['post_record']['layers']['open']
        self.assertNotIn('wall_restart', opening2)
        self.assertNotIn('birth_entry', opening2)

    def test_refused_group_and_older_opening_without_restart_stay_unchanged(self):
        trial = _make_birth_trial()
        budget = WorkBudget(1 << 24)
        with _ResizableLease(budget, category='s8-moving-contacts') as lease:
            with mock.patch.object(contact_build, 'produce', return_value=({}, {'g': ['refused']}, None)):
                proved, refused, _ = contact_build.for_disposition(
                    {}, {}, walls={'g': {'field': trial}}, lease=lease, cancel=None,
                )
            self.assertEqual(proved, {})
            self.assertEqual(refused, {'g': ['refused']})
            self.assertEqual(lease.count, 0)
            self.assertTrue(hasattr(trial, 'solved'))

        old_opening = dict(layer=dict(opening=True, age=1))
        self.assertIsNone(contact_history.restore_wall_restart(old_opening))
        self.assertIsNone(contact_basal_entry.restore_birth_entry(old_opening.get('birth_entry'), None, None, None))


if __name__ == '__main__':
    unittest.main()
