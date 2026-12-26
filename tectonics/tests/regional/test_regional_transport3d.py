"""Focused face reconstruction and volume-conserving projection controls.

SPDX-License-Identifier: AGPL-3.0-only
"""
from concurrent.futures import CancelledError
import threading
import unittest
from unittest import mock

import numpy as np
from numpy.testing import assert_array_equal

from atlas_tectonics.regional import transport3d as transport
from atlas_tectonics._validation import TectonicsError
from atlas_shared.execution.budgets import WorkBudget, MemoryLimitError


def prepare(**kwargs):
    values = dict(divergence_rtol=1e-10, max_velocity_correction_m_s=2., max_relative_correction=2.)
    values.update(kwargs)
    return transport.PreparedRegionalTransport3D((2, 2, 2), (1., 1., 1.), **values)


def coordinates():
    return np.indices((5, 5, 5)).reshape(3, -1).T/4


class RegionalTransport3DTests(unittest.TestCase):
    def test_opposite_streams_through_one_face_are_both_kept(self):
        with prepare() as plan:
            xyz = coordinates(); v = np.zeros_like(xyz); v[:, 0] = xyz[:, 1]-.25
            flow = plan.project_velocity(v, source_result_id='face-counterflow')
            self.assertAlmostEqual(flow.array('net_x_m3_s')[1, 0, 0], 0., delta=2e-17)
            self.assertGreater(flow.array('positive_x_m3_s')[1, 0, 0], 0.)
            self.assertGreater(flow.array('negative_x_m3_s')[1, 0, 0], 0.)

    def test_projection_corrects_cells_and_preserves_every_boundary_sample(self):
        with prepare() as plan:
            xyz = coordinates(); x = xyz[:, 0]
            v = np.zeros_like(xyz); v[:, 0] = x*(1-x)
            flow = plan.project_velocity(v, source_result_id='interior-q2-bubble')
            d = flow.descriptor()
            self.assertGreater(d['raw_max_cell_net_m3_s'], .01)
            self.assertLess(d['corrected_max_cell_net_m3_s'], 1e-14)
            self.assertGreater(d['correction_max_m_s'], .01)
            for axis, label in enumerate('xyz'):
                for end in (0, -1):
                    assert_array_equal(np.take(flow.array('raw_normal_'+label+'_m_s'), end, axis=axis),
                        np.take(flow.array('normal_'+label+'_m_s'), end, axis=axis))
            self.assertEqual(plan.statistics()['factorizations'], 1)
            self.assertFalse(hasattr(plan, '_B'))
            for name in flow.array_names:
                with self.assertRaises(ValueError):
                    flow.array(name).setflags(write=True)
            with self.assertRaises(AttributeError):
                flow.result_id = 'changed'
            other = plan.project_velocity(v, source_result_id='same-flow-new-parent')
            assert_array_equal(other.array('net_x_m3_s'), flow.array('net_x_m3_s'))

    def test_q2_signed_face_integrals(self):
        with prepare() as plan:
            xyz = coordinates(); v = np.zeros_like(xyz); v[:, 0] = xyz[:, 1]**2+xyz[:, 2]**2
            flow = plan.project_velocity(v, source_result_id='q2-exact-face')
            # On y,z in [0,.5], integral(y²+z²) dy dz = 1/24.
            self.assertAlmostEqual(flow.array('net_x_m3_s')[0, 0, 0], 1/24, delta=2e-17)

    def test_projection_allowances_and_global_incompatibility_refuse(self):
        xyz = coordinates(); v = np.zeros_like(xyz); v[:, 0] = xyz[:, 0]*(1-xyz[:, 0])
        with prepare(max_velocity_correction_m_s=.01) as plan:
            with self.assertRaisesRegex(TectonicsError, 'correction exceeds'):
                plan.project_velocity(v, source_result_id='excess-correction')
        with prepare(max_relative_correction=.01) as plan:
            with self.assertRaisesRegex(TectonicsError, 'correction exceeds'):
                plan.project_velocity(v, source_result_id='excess-relative-correction')

    def test_cancellation_and_budget_cleanup(self):
        cancel = threading.Event(); cancel.set()
        with self.assertRaises(CancelledError):
            prepare(cancel=cancel)
        budget = WorkBudget(8*1024**2)
        with prepare(budget=budget) as plan:
            retained = budget.reserved_bytes
            with self.assertRaises(CancelledError):
                plan.project_velocity(np.zeros((125, 3)), source_result_id='cancelled', cancel=cancel)
            self.assertEqual(budget.reserved_bytes, retained)
            calls = 0
            def later():
                nonlocal calls
                calls += 1
                return calls >= 3
            with self.assertRaises(CancelledError):
                plan.project_velocity(np.zeros((125, 3)), source_result_id='cancelled-later', cancel=later)
            self.assertEqual(budget.reserved_bytes, retained)
        self.assertEqual(budget.reserved_bytes, 0)
        tiny = WorkBudget(100)
        with self.assertRaises(MemoryLimitError):
            prepare(budget=tiny)
        self.assertEqual(tiny.reserved_bytes, 0)

    def test_preparation_is_admitted_before_constructing_the_grid(self):
        def plan(budget):
            return transport.PreparedRegionalTransport3D((8, 80, 8), (1., 1., 1.), divergence_rtol=1e-10,
                max_velocity_correction_m_s=2., max_relative_correction=2., budget=budget)
        # 2 MiB, 1024 bytes a cell, and the solver: 6,528 vector entries, 6,400
        # for a second copy of the long axis, eight arrays of 5,120 cells and work.
        required = 2*1024**2+1024*5120+8*(6528+6400+8*5120+64*96)
        budget = WorkBudget(required-1)
        with mock.patch.object(transport, 'SeparableBoxSolver', side_effect=AssertionError('allocated')), \
                self.assertRaises(MemoryLimitError):
            plan(budget)
        self.assertEqual((budget.reserved_bytes, budget.peak_reserved_bytes), (0, 0))
        budget = WorkBudget(required)
        with plan(budget):
            self.assertEqual(budget.reserved_bytes, required)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_projection_with_an_axis_above_24_cells(self):
        cells, lengths = (3, 40, 2), (3., 20., 4.)
        xyz = np.stack(np.meshgrid(*(np.linspace(0., 1., 2*n+1) for n in cells), indexing='ij'), -1).reshape(-1, 3)
        v = np.zeros_like(xyz)
        v[:, 0] = xyz[:, 0]*(1-xyz[:, 0])*np.cos(5*xyz[:, 1])
        v[:, 1] = xyz[:, 1]*(1-xyz[:, 1])*xyz[:, 2]
        with transport.PreparedRegionalTransport3D(cells, lengths, divergence_rtol=1e-12,
                max_velocity_correction_m_s=2., max_relative_correction=2.) as plan:
            flow = plan.project_velocity(v, source_result_id='long-axis')
        d = flow.descriptor()
        self.assertGreater(d['raw_max_cell_net_m3_s'], .01)
        self.assertLess(d['corrected_max_cell_net_m3_s'], 1e-14)

    def test_fewer_than_two_cells_refuse(self):
        with self.assertRaisesRegex(TectonicsError, 'at least 2'):
            transport.PreparedRegionalTransport3D((1, 2, 2), (1., 1., 1.), divergence_rtol=1e-10,
                max_velocity_correction_m_s=2., max_relative_correction=2.)

    def test_invalid_support_and_policy(self):
        for invalid in (float('nan'),):
            with self.subTest(invalid=invalid), self.assertRaises(TectonicsError):
                prepare(divergence_rtol=invalid)


if __name__ == '__main__':
    unittest.main()
