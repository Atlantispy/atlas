"""Discrete Stokes regression for an oblique 10,000-fold viscosity jump.

SPDX-License-Identifier: AGPL-3.0-only
"""
import unittest

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from tests.fixtures.regional_execution3d_fixtures import (
    _RegionalExecutionAssertions, jump_field, max_cell_outflow, pattern, prepare,
    quadrature, solve, traceless_deviatoric_stress, zeros,
)
from tests.regional.test_stokes3d_accuracy import _velocity_l2


def _oblique(points, *, velocity_only=False):
    """Rotate the centred jump into the box, keeping the pressure phase local."""
    axes = np.array([[-3., 0., 4.], [0., 5., 0.], [-4., 0., -3.]])
    # Divide after projection to keep dyadic nodes on the interface at xi = 0.
    xi, _, zeta = np.moveaxis(((points-.5) @ axes.T)/5, -1, 0)
    rotation = axes/5
    field = jump_field(xi, zeta, velocity_only=velocity_only)
    if velocity_only:
        return field @ rotation
    velocity, pressure, eta, force, stress = field
    return velocity @ rotation, pressure, eta, force @ rotation, rotation.T @ stress @ rotation


def _side_squares(tensor, w, side):
    squares = w*np.sum(tensor**2, axis=(-2, -1))
    return np.bincount(side, weights=squares.ravel())


class ObliqueJumpTests(_RegionalExecutionAssertions, unittest.TestCase):
    def _measure(self, n):
        cells = (n, 2, n)
        velocity, pressure, eta, force, exact = _oblique(quadrature(cells))
        sides, traction = pattern(), zeros()
        sides['z0'] = ('traction',)*3
        budget = WorkBudget(1 << 30)
        rows = {}
        for space in ('q1-p0', 'p1-disc'):
            with prepare(cells=cells, eta=eta, boundary=sides, pressure_space=space,
                         physical_mean_pressure_pa=None, method='direct', budget=budget) as plan:
                if not rows:
                    w = plan._mesh.quadrature_weights
                    volume = plan._mesh.nc*np.sum(w)
                    speed = _velocity_l2(velocity, w)
                    boundary = _oblique(plan.coordinates('velocity'), velocity_only=True)
                    _, p, _, _, face = _oblique(plan.coordinates('z0'))
                    # Outward normal -z, including the rotated tangential load.
                    traction['z0'] = -face[..., :, 2]
                    traction['z0'][..., 2] += p
                    side = (eta > 1).ravel()
                    reference = _side_squares(exact, w, side)
                    scale = np.sqrt(reference.sum()/volume)

                result = solve(plan, force, boundary, traction)
                self.assert_gates(result)
                self.assertLessEqual(max_cell_outflow(result, w), 1e-10)
                dev = traceless_deviatoric_stress(result)
                errors = _side_squares(dev-exact, w, side)
                # The stiff side dominates the whole-box scale. A pass cannot establish weak-side accuracy.
                weak, stiff = np.sqrt(errors/reference)
                rms = np.sqrt(errors.sum()/volume)
                dp = result.array('physical_pressure_q_pa')-pressure
                pressure_error = np.sqrt(np.sum(w*dp**2)/volume)/scale
                velocity_error = _velocity_l2(result.array('velocity_q_m_s')-velocity, w)
                relative = velocity_error/speed
                scaled = rms/scale
                rows[space] = rms, pressure_error, scaled, relative
                print(f'{cells} {space} S={scale} Pa, stress RMS={rms} Pa, stress/S={scaled}, '
                      f'weak relative={weak}, stiff relative={stiff}, pressure/S={pressure_error}, '
                      f'velocity L2={velocity_error}, relative={relative}')
            self.assertEqual(budget.reserved_bytes, 0)
        return rows

    def test_oblique_jump(self):
        coarse, fine = self._measure(4), self._measure(8)
        for space, (rms, pressure, stress, velocity) in fine.items():
            with self.subTest(space=space):
                self.assertLessEqual(pressure, .30, 'pressure RMS / S')
                self.assertLessEqual(stress, .28, 'deviatoric stress RMS / S')
                self.assertGreaterEqual(coarse[space][0]/rms, 1.3, 'raw stress RMS refinement')
                self.assertLessEqual(velocity, .50, 'relative velocity L2')
