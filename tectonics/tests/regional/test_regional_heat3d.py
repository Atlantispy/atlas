"""The regional heat plan refuses bad grids and small budgets, and releases its booking.

SPDX-License-Identifier: AGPL-3.0-only
"""
import unittest
from unittest import mock

from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.regional import heat3d as regional_heat3d
from atlas_tectonics.regional.heat3d import PreparedRegionalHeat3D


class RegionalHeat3DTests(unittest.TestCase):
    def test_budget_refuses_before_preparation_and_failed_prepare_releases(self):
        budget = WorkBudget(1024)
        with mock.patch.object(regional_heat3d, '_factored_scale', side_effect=AssertionError('started')):
            with self.assertRaises(MemoryLimitError):
                PreparedRegionalHeat3D((64, 64, 64), (1., 1., 1.), 2., 3., budget=budget)
        self.assertEqual(budget.reserved_bytes, 0)
        budget = WorkBudget(32*1024**2)
        with self.assertRaises(TectonicsError):
            PreparedRegionalHeat3D((2, 2, 2), (1e200, 1e200, 1e200), 2., 3., budget=budget)
        self.assertEqual(budget.reserved_bytes, 0)
        for cells, capacity, conductivity in (((0, 2, 2), 2., 3.), ((True, 2, 2), 2., 3.)):
            with self.assertRaises(TectonicsError):
                PreparedRegionalHeat3D(cells, (1., 1., 1.), capacity, conductivity, budget=budget)
        self.assertEqual(budget.reserved_bytes, 0)
        with PreparedRegionalHeat3D((2, 2, 2), (2., 2., 2.), 1., 2., budget=budget) as plan:
            self.assertGreater(budget.reserved_bytes, 0)
        self.assertEqual(budget.reserved_bytes, 0)
        with self.assertRaisesRegex(TectonicsError, 'closed'):
            plan.descriptor()


if __name__ == '__main__':
    unittest.main()
