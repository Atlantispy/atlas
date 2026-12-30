"""Shared regional 3D Stokes verification builders and process-memory helper.

SPDX-License-Identifier: AGPL-3.0-only
"""
import sys

import numpy as np

from atlas_tectonics.regional.execution import RegionalMechanicsScales
from atlas_tectonics.regional.execution3d import PreparedRegionalStokes3D, SIDES


def pattern():
    return {side: ('velocity',)*3 for side in SIDES}


def quadrature(cells=(2, 2, 2), lengths=(1., 1., 1.)):
    """Sample the declared tensor Gauss rule without preparing a solver."""
    index = np.indices(cells).reshape(3, -1).T
    points, _ = np.polynomial.legendre.leggauss(3)
    reference = points[np.indices((3, 3, 3)).reshape(3, -1).T]
    spacing = np.asarray(lengths)/cells
    return (index[:, None, :]+(reference[None, :, :]+1)/2)*spacing


def jump_field(xi, z_local, *, contrast=10_000., phase_x=None, velocity_only=False):
    """Continuous traction at xi=0, with pressure phase in local or box coordinates."""
    pi = np.pi
    eta = np.where(xi < 0, 1., contrast)
    a, b = pi*xi, pi*z_local
    sx, cx = np.sin(a), np.cos(a)
    sz, cz = np.sin(b), np.cos(b)
    phi = sx/pi+(cx-1)/eta
    derivative = cx-pi*sx/eta
    zero = np.zeros_like(xi)
    velocity = np.stack((phi*cz, zero, -derivative*sz/pi), axis=-1)
    if velocity_only:
        return velocity
    if phase_x is not None:
        phase = pi*phase_x
        sx, cx = np.sin(phase), np.cos(phase)
    amplitude = 2*eta*derivative
    normal = amplitude*cz
    pressure = normal+cx*sz
    force = np.stack((-pi**2*cz-pi*sx*sz, zero,
                      -2*pi*amplitude*sz+pi*cx*cz), axis=-1)
    # phi'' + pi^2 phi = -pi^2/eta, so the shear is independent of viscosity.
    stress = np.zeros((*xi.shape, 3, 3))
    stress[..., 0, 0] = normal
    stress[..., 2, 2] = -normal
    stress[..., 0, 2] = stress[..., 2, 0] = pi*sz
    return velocity, pressure, eta, force, stress


def traceless_deviatoric_stress(result):
    stress = result.array('extra_plus_viscous_stress_pa')
    trace = np.trace(stress, axis1=-2, axis2=-1)
    return stress-(trace/3)[..., None, None]*np.eye(3)


def max_cell_outflow(result, weights):
    div = np.trace(result.array('velocity_gradient_s_inv'), axis1=-2, axis2=-1)
    return float(np.max(abs(div @ weights)))


def prepare(*, cells=(2, 2, 2), lengths=(1., 1., 1.), eta=2., boundary=None, **kwargs):
    defaults = dict(scales=RegionalMechanicsScales(1., 1.), reference_viscosity_pa_s=2.,
                    frame_id='synthetic-Cartesian-right-handed', vertical_datum='box-bottom-z-zero',
                    material_source='analytical-test-material', physical_mean_pressure_pa=0.)
    defaults.update(kwargs)
    return PreparedRegionalStokes3D(cells, lengths, eta, pattern() if boundary is None else boundary, **defaults)


def request(**kwargs):
    values = dict(parent_state_id='analytical-parent', epoch_id='same-time', time_s=0.,
                  force_source='continuous-analytical-force', boundary_source='analytical-trace')
    values.update(kwargs)
    return values


def zeros():
    return {side: 0. for side in SIDES}


def solve(plan, force=0., velocity=0., tractions=None, **kwargs):
    return plan.solve(force, velocity, zeros() if tractions is None else tractions, **request(**kwargs))


class _RegionalExecutionAssertions:
    def assert_gates(self, result):
        d = result.descriptor()
        self.assertLessEqual(d['linear_relative_residual'], 2e-9)
        self.assertLessEqual(d['work_relative_residual'], 5e-9)
        self.assertLess(d['weak_divergence_max'], 2e-8)
        self.assertFalse(d['scientific_acceptance'])


def _process_memory():
    """Current and peak process memory in bytes, from the operating system."""
    if sys.platform == 'win32':
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD),
                        ('PeakWorkingSetSize', ctypes.c_size_t), ('WorkingSetSize', ctypes.c_size_t),
                        ('QuotaPeakPagedPoolUsage', ctypes.c_size_t), ('QuotaPagedPoolUsage', ctypes.c_size_t),
                        ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                        ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
                        ('PagefileUsage', ctypes.c_size_t), ('PeakPagefileUsage', ctypes.c_size_t),
                        ('PrivateUsage', ctypes.c_size_t)]
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        query = kernel.K32GetProcessMemoryInfo
        query.argtypes = (wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD)
        query.restype = wintypes.BOOL
        if not query(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            raise OSError(ctypes.get_last_error(), 'GetProcessMemoryInfo failed')
        return dict(private_bytes=int(counters.PrivateUsage),
                    peak_private_bytes=int(counters.PeakPagefileUsage),
                    working_set_bytes=int(counters.WorkingSetSize),
                    peak_working_set_bytes=int(counters.PeakWorkingSetSize))
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak *= 1 if sys.platform == 'darwin' else 1024
    return dict(peak_working_set_bytes=int(peak))
