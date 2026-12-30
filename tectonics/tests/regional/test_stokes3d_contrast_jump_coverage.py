"""Regional Stokes regression on smooth viscosity and axis-parallel jumps.

SPDX-License-Identifier: AGPL-3.0-only
"""
import unittest

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from tests.fixtures.regional_execution3d_fixtures import (
    _RegionalExecutionAssertions, jump_field, max_cell_outflow, pattern, prepare,
    quadrature, solve, traceless_deviatoric_stress, zeros,
)
from tests.regional.test_stokes3d_accuracy import _smooth, _velocity_l2


def _smooth_stress(points, eta):
    sx, sy, sz = np.moveaxis(np.sin(np.pi*points), -1, 0)
    cx, cy, cz = np.moveaxis(np.cos(np.pi*points), -1, 0)
    d = 2*cx*cy*cz
    xy, xz, yz = -2*sx*sy*cz, sx*cy*sz, cx*sy*sz
    return (np.pi*eta)[..., None, None]*np.array(
        [[d, xy, xz], [xy, d, yz], [xz, yz, -2*d]]).transpose(2, 3, 0, 1)


def _jump(points, x0, *, velocity_only=False):
    """Shift the viscosity interface while keeping both traction components continuous."""
    x, _, z = np.moveaxis(points, -1, 0)
    return jump_field(x-x0, z, phase_x=x, velocity_only=velocity_only)


def _face_forces(stress):
    """Signed shear forces on the aligned 8x2x8 interface, both using the +x normal."""
    shear = stress[..., 0, 2].reshape(8, 2, 8, 3, 3, 3)
    # Quadratic Lagrange weights at +1 from (-g, 0, g). Reverse for -1.
    g = np.sqrt(3/5)
    right = np.array([1-g, 2*(g*g-1), 1+g])/(2*g*g)
    weights = np.array([5., 8., 5.])/9
    area_weights = np.outer(weights, weights)/(4*2*8)
    weak = np.einsum('ijxyz,x,yz->', shear[3], right, area_weights)
    stiff = np.einsum('ijxyz,x,yz->', shear[4], right[::-1], area_weights)
    return weak, stiff


class ContrastJumpTests(_RegionalExecutionAssertions, unittest.TestCase):
    def _measure(self, cells, *, contrast=None, x0=None):
        closed = x0 is not None
        points = quadrature(cells)
        sides, traction = pattern(), zeros()
        if closed:
            field, parameter = _jump, x0
            _, pressure, eta, force, exact = _jump(points, x0)
        else:
            field, parameter = _smooth, contrast
            velocity, pressure, eta, force = _smooth(points, contrast)
            exact = _smooth_stress(points, eta)
            sides['z0'] = ('traction',)*3

        budget = WorkBudget(1 << 30)
        rows = {}
        for space in (('q1-p0', 'p1-disc') if closed else ('q1-p0',)):
            with prepare(cells=cells, eta=eta, boundary=sides, pressure_space=space,
                         method='direct' if closed else 'multigrid', budget=budget,
                         physical_mean_pressure_pa=0. if closed else None) as plan:
                if not rows:
                    w = plan._mesh.quadrature_weights
                    volume = plan._mesh.nc*np.sum(w)
                    scale = np.sqrt(np.sum(w*np.sum(exact**2, axis=(-2, -1)))/volume)
                    boundary = field(plan.coordinates('velocity'), parameter, velocity_only=True)
                    if closed:
                        pressure = pressure-np.sum(pressure*w)/volume
                    else:
                        # Outward normal -z. Only pressure minus viscous zz contributes.
                        face = plan.coordinates('z0')
                        _, p, viscosity, _ = _smooth(face, contrast)
                        t = traction['z0'] = np.zeros_like(face)
                        t[..., 2] = p+4*np.pi*viscosity*np.prod(np.cos(np.pi*face), axis=-1)
                result = solve(plan, force, boundary, traction)
                self.assert_gates(result)
                outflow = max_cell_outflow(result, w)
                self.assertLessEqual(outflow, 1e-10 if closed else 1e-11)
                dev = traceless_deviatoric_stress(result)
                dp = result.array('physical_pressure_q_pa')-pressure
                ds2 = np.sum((dev-exact)**2, axis=(-2, -1))
                row = rows[space] = dict(pressure_rms=np.sqrt(np.sum(w*dp**2)/volume)/scale,
                                         dev_stress_rms=np.sqrt(np.sum(w*ds2)/volume)/scale)
                if not closed:
                    row.update(velocity_l2=_velocity_l2(result.array('velocity_q_m_s')-velocity, w),
                               pressure_max=np.max(abs(dp))/scale,
                               dev_stress_max=np.sqrt(np.max(ds2))/scale)
                print(cells, parameter, space, {key: float(value) for key, value in row.items()})
                if x0 == .5 and space == 'p1-disc':
                    weak, stiff = _face_forces(result.array('extra_plus_viscous_stress_pa'))
                    print(f'S={scale} Pa, weak={weak} N (delta {weak-2} N), stiff={stiff} N (delta {stiff-2} N)')
                    self.assertLessEqual(abs(weak-2)/2, .02)
                    # Stress-scale regression on 1 m² only. Does not guarantee force sign.
                    self.assertLessEqual(abs(stiff-2)/scale, .0025)
            self.assertEqual(budget.reserved_bytes, 0)
        return rows

    def test_smooth(self):
        for contrast in (30, 300):
            with self.subTest(contrast=contrast):
                coarse, fine = (self._measure((n, n, n), contrast=contrast)['q1-p0'] for n in (4, 8))
                for key, minimum in dict(velocity_l2=6, pressure_rms=5, pressure_max=4,
                                         dev_stress_rms=3.5, dev_stress_max=2.5).items():
                    self.assertGreaterEqual(coarse[key]/fine[key], minimum, key)

    def test_aligned(self):
        rows = self._measure((8, 2, 8), x0=.5)
        for key, limit in (('pressure_rms', .02), ('dev_stress_rms', .03)):
            self.assertLessEqual(2*rows['p1-disc'][key], rows['q1-p0'][key], key)
            self.assertLessEqual(rows['p1-disc'][key], limit, key)

    def test_cut(self):
        # Weak fraction 5/18 matches the first Gauss weight inside the cut cell.
        for space, row in self._measure((8, 2, 8), x0=77/144).items():
            self.assertLessEqual(row['pressure_rms'], .20, space)
            self.assertLessEqual(row['dev_stress_rms'], .15, space)
