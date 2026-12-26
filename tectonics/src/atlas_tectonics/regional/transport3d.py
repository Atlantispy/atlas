"""Volume-conserving cell-face flows from a solved 3D velocity on a fixed box.

Q2 face samples are reconstructed from actual nodal velocity. An explicitly
bounded interior-face projection supplies locally conservative volume fluxes;
boundary velocity samples never change. Opposite streams through one face are
kept separate. The joined route reads these samples and their correction
separately from the solved velocity, and works out its own balanced volumes.

SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

from contextlib import contextmanager
from concurrent.futures import CancelledError
import hashlib
import json
import math
from types import MappingProxyType

import numpy as np

from atlas_tectonics._validation import TectonicsError, frozen, scalar
from atlas_tectonics.integration.resources import canonical_json as _json, select_budget
from atlas_tectonics.integration.reuse import ExecutionContext, content_record
from atlas_tectonics.mechanics.stokes_execution import _native_lease
from atlas_tectonics.regional.separable3d import SeparableBoxSolver, separable_bytes

def _cancel(cancel):
    if cancel is None:
        return
    if cancel() if callable(cancel) else cancel.is_set():
        raise CancelledError('3D transport cancelled')


def _array(value, name):
    try:
        a = np.asarray(value, dtype=float)
    except (ValueError, TypeError, OverflowError) as exc:
        raise TectonicsError(name+' has incorrect numeric support') from exc
    return frozen(a)


def _sum(a):
    return math.fsum(np.asarray(a).flat)


class _Arrays:
    """Detached immutable arrays and a detached JSON descriptor."""
    def __init__(self, metadata, arrays):
        object.__setattr__(self, '_metadata', _json(metadata))
        object.__setattr__(self, '_arrays', MappingProxyType({k: frozen(v) for k, v in arrays.items()}))
        h = hashlib.sha256(self._metadata)
        for k, v in sorted(self._arrays.items()):
            h.update(_json([k, v.shape])); h.update(v.tobytes())
        object.__setattr__(self, 'result_id', h.hexdigest())

    def __setattr__(self, key, value):
        raise AttributeError('transport results are immutable')

    @property
    def array_names(self):
        return tuple(self._arrays)

    def array(self, name):
        return self._arrays[name]

    def descriptor(self):
        return json.loads(self._metadata)


class ConservativeFaceFlow3D(_Arrays):
    @property
    def flow_id(self):
        return self.result_id


class PreparedRegionalTransport3D:
    """Single-owner prepared projection; no evolving state or result cache.

    Cells and arrays use x,y,z order with z fastest. Correction allowances are
    caller-declared method controls, never inferred from the supplied velocity.
    The relative correction is max(abs(delta normal velocity))/max(abs(raw)).
    """
    def __init__(self, cells, lengths_m, *, divergence_rtol,
                 max_velocity_correction_m_s, max_relative_correction,
                 budget=None, cancel=None):
        if type(cells) not in (tuple, list) or len(cells) != 3 or any(type(n) is not int or n < 2 for n in cells):
            raise TectonicsError('three integer cell counts of at least 2 required')
        self.cells = tuple(cells)
        self.lengths_m = tuple(scalar(x, 'length', positive=True) for x in lengths_m)
        self.divergence_rtol = scalar(divergence_rtol, 'divergence tolerance', positive=True)
        self.max_velocity_correction_m_s = scalar(max_velocity_correction_m_s, 'absolute correction allowance', nonnegative=True)
        self.max_relative_correction = scalar(max_relative_correction, 'relative correction allowance', nonnegative=True)
        self._spacing = np.asarray(self.lengths_m)/cells
        self.volume_m3 = float(np.prod(self._spacing))
        self._areas = np.asarray([np.prod(np.delete(self._spacing, a)) for a in range(3)])
        self._budget = select_budget(budget)
        self._closed = False
        self._guard = self._factor = self._context = None
        self._nc = math.prod(cells)
        try:
            _cancel(cancel)
            guard = self._budget.reserve(2*1024**2+1024*self._nc+separable_bytes(cells),
                                         category='regional3d-transport-plan')
            guard.__enter__(); self._guard = guard
            self._context = ExecutionContext('scipy')
            self._weights = [area/h for area, h in zip(self._areas, self._spacing, strict=True)]
            with _native_lease():
                self._factor = SeparableBoxSolver(list(zip(cells, self._weights, strict=True)))
            points, weights = np.polynomial.legendre.leggauss(3)
            basis = np.stack((.5*points*(points-1), 1-points*points, .5*points*(points+1)), axis=1)
            self._face_basis = frozen(np.einsum('ai,bj->abij', basis, basis).reshape(9, 9))
            self._face_weights = frozen(np.outer(weights, weights).ravel()/4)
            self._definition = dict(schema='atlas.regional3d-transport-plan.v1', cells=self.cells,
                lengths_m=self.lengths_m, divergence_rtol=self.divergence_rtol,
                max_velocity_correction_m_s=self.max_velocity_correction_m_s,
                max_relative_correction=self.max_relative_correction,
                method='Q2 face Gauss; fixed-boundary weighted interior projection',
                # Saved plan IDs include these three; the step they described is gone.
                transport_method='donor-cell', reconstruction='piecewise-constant.v1', maximum_outgoing_courant=1.,
                execution=self._context.identity, field_order='x,y,z; z fastest',
                stress_evolution=False, moving_mesh=False)
            self.plan_id = hashlib.sha256(_json(content_record(self._definition))).hexdigest()
            self._verify()
        except BaseException:
            self.close(); raise

    def _verify(self):
        if self._closed:
            raise TectonicsError('transport plan is closed')

    @contextmanager
    def _operation(self, cancel):
        self._verify(); _cancel(cancel)
        with _native_lease():
            yield
        _cancel(cancel); self._verify()

    def descriptor(self):
        self._verify(); return json.loads(_json(self._definition))

    def statistics(self):
        return dict(factorizations=1, budget=self._budget.statistics())

    def _sample_faces(self, velocity):
        samples = []
        for axis in range(3):
            a = np.moveaxis(velocity[..., axis], axis, 0)[::2]
            # axis is now normal; the remaining directions retain x,y,z order.
            windows = np.lib.stride_tricks.sliding_window_view(a, (3, 3), axis=(1, 2))[:, ::2, ::2]
            values = windows.reshape(*windows.shape[:3], 9)@self._face_basis.T
            samples.append(np.moveaxis(values, 0, axis))
        return samples

    def project_velocity(self, velocity_nodes_m_s, *, source_result_id, cancel=None):
        shape = tuple(2*n+1 for n in self.cells)
        with self._operation(cancel), self._budget.reserve(4096*self._nc+65536, category='regional3d-face-projection'):
            v = _array(velocity_nodes_m_s, 'Q2 nodal velocity').reshape(*shape, 3)
            raw = self._sample_faces(v)
            flux = [np.sum(a*self._face_weights, axis=-1)*area for a, area in zip(raw, self._areas)]
            residual = sum(np.diff(f, axis=axis) for axis, f in enumerate(flux))
            boundary_abs = math.fsum(_sum(np.take(np.abs(a), j, axis=axis)*self._face_weights)*self._areas[axis]
                for axis, a in enumerate(raw) for j in (0, -1))
            raw_face_scale = max(float(np.max(np.sum(np.abs(a)*self._face_weights, axis=-1)*area))
                for a, area in zip(raw, self._areas))
            net = math.fsum(sign*_sum(np.take(f, j, axis=axis))
                for axis, f in enumerate(flux) for j, sign in ((0, -1.), (-1, 1.)))
            epsilon = np.finfo(float).eps
            # Interior corrections cannot remove global boundary roundoff. Keep
            # and report that mean instead of modifying boundary driving.
            rhs = -(residual-_sum(residual)/self._nc)
            potential = self._factor.solve(rhs)
            corrected = [a.copy() for a in raw]
            absolute = 0.
            for axis, weight in enumerate(self._weights):
                _cancel(cancel)
                at = [slice(None)]*3; at[axis] = slice(1, -1)
                delta = -weight*np.diff(potential, axis=axis)/self._areas[axis]
                corrected[axis][tuple(at)] += delta[..., None]
                absolute = max(absolute, float(np.max(np.abs(delta))))
            speed = max(float(np.max(np.abs(a))) for a in raw)
            relative = absolute/speed if speed else 0.
            if absolute > self.max_velocity_correction_m_s or relative > self.max_relative_correction:
                raise TectonicsError('transport velocity correction exceeds the declared allowance')
            arrays = {}; final_flux = []; sample_scale = 0.
            for axis, (old, new, area) in enumerate(zip(raw, corrected, self._areas)):
                label = 'xyz'[axis]
                positive = np.sum(np.maximum(new, 0)*self._face_weights, axis=-1)*area
                negative = np.sum(np.maximum(-new, 0)*self._face_weights, axis=-1)*area
                final_flux.append(positive-negative)
                sample_scale = max(sample_scale, float(np.max(positive+negative)))
                arrays.update({f'raw_normal_{label}_m_s': old, f'normal_{label}_m_s': new,
                    f'positive_{label}_m3_s': positive, f'negative_{label}_m3_s': negative,
                    f'net_{label}_m3_s': positive-negative})
            final_residual = sum(np.diff(f, axis=a) for a, f in enumerate(final_flux))
            maximum = float(np.max(np.abs(final_residual)))
            # A projected zero field still carries roundoff from the original
            # nonzero flux. Scale only the machine-precision floor by that work;
            # the caller's relative divergence allowance remains unchanged.
            roundoff_scale = max(boundary_abs, raw_face_scale)
            residual_limit = self.divergence_rtol*sample_scale+256*epsilon*roundoff_scale
            if not np.isfinite(final_residual).all() or maximum > residual_limit:
                raise TectonicsError('projected local volume continuity exceeds the declared tolerance')
            arrays['cell_net_volume_m3_s'] = final_residual
            meta = dict(schema='atlas.regional3d-face-flow.v1', plan_id=self.plan_id,
                source_result_id=source_result_id, raw_max_cell_net_m3_s=float(np.max(np.abs(residual))),
                corrected_max_cell_net_m3_s=maximum, corrected_max_divergence_s_inv=maximum/self.volume_m3,
                global_boundary_net_m3_s=net, boundary_absolute_flux_m3_s=boundary_abs,
                correction_max_m_s=absolute, correction_relative_max=relative,
                local_residual_limit_m3_s=residual_limit, roundoff_flux_scale_m3_s=roundoff_scale,
                boundary_samples_unchanged=True,
                signed_face_rule='exact Q2 integral; split opposite streams use 3x3 Gauss quadrature',
                source_status='WORKING NON-CANON', scientific_acceptance=False)
            return ConservativeFaceFlow3D(meta, arrays)

    def close(self):
        if getattr(self, '_closed', True):
            return
        self._closed = True; self._factor = self._context = None
        if self._guard is not None:
            self._guard.__exit__(None, None, None); self._guard = None

    def __enter__(self):
        self._verify(); return self

    def __exit__(self, *_):
        self.close()
