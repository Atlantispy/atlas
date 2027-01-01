"""Source-bound finite-region 3D full-stress Stokes mechanics.

SPDX-License-Identifier: AGPL-3.0-only

Q2/Q1 hexahedra; SI at the public boundary, dimensionless linear algebra.
This is an actual regional mechanical solve, not a geological evolution loop.
Viscosity and an optional symmetric deviatoric extra stress are supplied by the
material producer. No fracture, thermal evolution, remap or pressure-dependent
constitutive law is inferred. Mixed velocity/traction conditions use outward
traction of sigma=2*eta*symgrad(u)+extra_stress-p*I.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import asdict
import hashlib
import json
import math
import threading
from typing import Any
from time import perf_counter

import numpy as np
from scipy import sparse
from scipy.sparse.linalg import LinearOperator, gmres, spilu, splu

from . import conservative3d
from . import elements3d as elements3d
from . import multigrid3d as multigrid3d
from . import solver_selection3d as selection3d
from atlas_tectonics._validation import TectonicsError, scalar, frozen
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
from atlas_tectonics.integration.resources import (
    canonical_json as _json,
    check_event_or_callable,
    json_sha256 as _hash,
    select_budget,
)
from atlas_shared.execution.budgets import MemoryLimitError
from atlas_tectonics.integration.reuse import ExecutionContext, content_record
from atlas_tectonics.mechanics.stokes_execution import _native_lease, _factored_scale

SIDES = ('x0', 'x1', 'y0', 'y1', 'z0', 'z1')
_EPS = float(np.finfo(float).eps)
_TINY = float(np.finfo(float).tiny)
_LINEAR_RTOL = 1e-11
_COUPLED_RTOL = 1e-12          # force balance that iterative solves aim for, with at most two corrections
_RHS_FLOOR = _TINY/(_EPS*_LINEAR_RTOL)


def _cancel(cancel):
    check_event_or_callable(cancel, '3D regional mechanics cancelled')


def _name(value, label):
    if type(value) is not str or not value.strip() or len(value) > 512:
        raise TectonicsError(label+' must be a nonempty bounded identifier')
    return value


def _array(value, shape, *, scalar_ok=False):
    a = np.asarray(value)
    if scalar_ok and a.ndim == 0:
        return frozen(np.full(shape, float(a), dtype=float))
    return frozen(np.asarray(a, dtype=float))


def _digest_array(a):
    return hashlib.sha256(a.tobytes()).hexdigest()


def _checked_traction_binding(binding, tractions, pattern):
    """Bind the literal physical natural load, before reference subtraction."""
    _name(binding['source'], 'natural traction source')
    return dict(binding)


def _sparse_bytes(a):
    return a.data.nbytes+a.indices.nbytes+a.indptr.nbytes


def _magnitude(m):
    """|m| sharing the sparse structure; only the data array is new."""
    return sparse.csr_matrix((np.abs(m.data), m.indices, m.indptr), shape=m.shape)


def _mesh_counts(cells):
    """Cells, Q2 velocity nodes and Q1 pressure nodes of a brick mesh, as exact integers."""
    return math.prod(cells), math.prod(2*n+1 for n in cells), math.prod(n+1 for n in cells)


def _assembly_bytes(nc, nv, np_):
    """Conservative sparse assembly, work arrays and result envelope of the assembled routes.

    Allocator overhead and caller buffers are not an operating-system RSS guarantee.
    """
    return 8*1024**2+420000*nc+3000*(3*nv+np_)


# SuperLU commits its L/U working arrays before factoring: two float64 value and
# two int32 index arrays of fill*nnz entries each, 24*fill bytes per input entry
# whatever the realised fill. The ILU fill is the fill_factor passed to spilu;
# the complete LU uses SuperLU's initial estimate (measured 720-724 bytes per
# entry of K after warm-up: fill 30). The per-unknown term covers permutation,
# supernode and work arrays; these remain accounting bounds, not process RSS.
_ILU_FILL, _LU_FILL = 8, 30


def _ilu_allowance(nnz, n):
    """Admitted bytes for the incomplete factor of the free velocity block (checked after)."""
    return 24*_ILU_FILL*nnz+1024*n


def _lu_allowance(nnz, n):
    """Complete factor's initial working storage or dense fill bound, plus O(n) work."""
    return max(24*_LU_FILL*nnz, 16*n*n)+1024*n


def _selection(cells, lengths, scales, pattern, viscosity_pa_s, available, pressure_space='q1'):
    """The ``auto`` selection record for a validated box, pattern and scales.

    Both methods' complete reservations are predicted with their own formulas
    (``_assembly_bytes``/``_ilu_allowance`` and the multigrid projections),
    without assembling, factoring or solving anything.
    """
    if pressure_space not in ('q1', 'q1-p0', 'p1-disc'):
        raise TectonicsError("pressure_space must be 'q1', 'q1-p0', or 'p1-disc'")
    nc, nv, np_ = _mesh_counts(cells)
    eta = np.asarray(viscosity_pa_s)        # neither copied nor filled out: nothing is admitted yet
    dimension = _factored_scale(np.asarray(lengths), (), (scales.length_m,), 'scaled box')
    features = selection3d.workload_features(cells, np.asarray(lengths)/np.asarray(cells), eta, pattern)
    nnz, free = selection3d.assembled_free_nonzeros(cells, pattern)
    needs = dict(gmres=_assembly_bytes(nc, nv, np_)+_ilu_allowance(nnz, free),
                 multigrid=selection3d.multigrid_bytes(cells, np.asarray(dimension, dtype=float)/np.asarray(cells),
                                                       pattern, pressure_space))
    if pressure_space == 'q1-p0':
        needs['gmres'] += conservative3d.assembly_bytes(nc)+multigrid3d.pressure_mass_allowance(np_)
    elif pressure_space == 'p1-disc':
        needs['gmres'] += conservative3d.p1_disc_assembly_bytes(nc)
    try:
        return selection3d.select(features, needs, available, pressure_space)
    except ValueError as exc:
        raise TectonicsError(str(exc)) from exc


class _SharedPreparation:
    """Viscosity-independent preparation a changed-viscosity plan may reuse.

    Holds only geometry-bound data (mesh tables, the divergence matrix and, for
    the multigrid candidate, masks, patterns and transfers). Its key is checked
    against the new plan's cells, scaled dimensions, boundary pattern and method.
    """
    __slots__ = ('key', 'mesh', 'B', 'geometry', 'pressure_constant')

    def __init__(self, key, mesh, B, geometry, pressure_constant):
        self.key, self.mesh, self.B, self.geometry = key, mesh, B, geometry
        self.pressure_constant = pressure_constant


class PreparedRegionalStokes3D:
    """Prepared heterogeneous finite-box solver with bounded reusable factors.

    ``boundary_types`` explicitly maps each side to three velocity/traction
    strings, in x,y,z order. Velocity input is one shared nodal array, so corners
    cannot acquire conflicting copies. Traction input uses face Gauss samples.
    Only the latest immutable solution is cached. Caller-held results are caller
    storage, not retained by an unbounded history. A changed material needs a new
    plan; ``with_viscosity`` prepares one that reuses only viscosity-independent
    structure. ``auto`` (the default) chooses ``multigrid`` or ``gmres`` for this
    workload before anything is reserved (see ``regional_solver_selection3d``)
    and records the request, the resolved method and the reason in the plan
    definition. ``gmres`` (assembled operator, incomplete factor) is the reference
    path; ``direct`` is an explicitly bounded check. ``multigrid`` is the
    matrix-free method (see ``regional_multigrid3d``): the same equations, gates
    and outputs without an assembled velocity block. ``auto`` never chooses it for
    enriched pressure, which has to ask for it by name.
    """
    def __init__(self, cells, lengths_m, viscosity_pa_s, boundary_types, *,
                 scales, reference_viscosity_pa_s, frame_id, vertical_datum,
                 material_source, physical_mean_pressure_pa=None, method='auto',
                 budget=None, cancel=None, _shared=None, _selection_available_bytes=None,
                 pressure_reference_pa=None, pressure_reference_source=None, pressure_load_partition=None,
                 pressure_space='q1', _pressure_prototype=False):
        start = perf_counter()
        if (type(cells) not in (tuple, list) or len(cells) != 3
                or any(type(n) is not int or n < 2 for n in cells)):
            raise TectonicsError('3D grid needs three integer cell counts of at least 2')
        lengths = tuple(scalar(x, 'length', positive=True) for x in lengths_m)
        eta0 = scalar(reference_viscosity_pa_s, 'reference viscosity', positive=True)
        for value, name in ((frame_id, 'frame'), (vertical_datum, 'vertical datum'),
                            (material_source, 'material source')):
            _name(value, name)
        pattern = {}
        for side in SIDES:
            kinds = boundary_types[side]
            pattern[side] = tuple(kinds)
        self._closed = False
        self._active = False
        self._owner = threading.get_ident()
        self._context = self._latest = self._latest_key = self._mode_cache = None
        self._mg = self._shared = self._pressure_mass = self._Hw = self._wHw = None
        self._reservations = []
        self._resource = select_budget(budget)
        self._scales, self._eta0 = scales, eta0
        self._cells, self._lengths, self._pattern = tuple(cells), lengths, pattern
        self._identity = dict(frame_id=frame_id, vertical_datum=vertical_datum,
                              physical_mean_pressure_pa=physical_mean_pressure_pa)
        if pressure_space not in ('q1', 'q1-p0', 'p1-disc'):
            raise TectonicsError("pressure_space must be 'q1', 'q1-p0', or 'p1-disc'")
        self._pressure_space = pressure_space
        if pressure_space != 'q1':
            self._identity['pressure_space'] = pressure_space
        self._pressure_reference = None
        if pressure_reference_pa is not None:
            _name(pressure_reference_source, 'reference pressure source')
        elif pressure_reference_source is not None or pressure_load_partition is not None:
            raise TectonicsError('pressure reference source/partition requires the actual Q1 field')
        if type(_shared) is list:
            # Handed over by with_viscosity: take the only reference, so structure
            # this plan does not reuse is freed rather than held unreserved.
            _shared = _shared.pop() if _shared else None
        self._requested_method, self._selection = method, None
        self._selection_available_bytes = _selection_available_bytes
        if method == 'auto':
            # Decided before anything is reserved; nothing is solved or timed to decide.
            clock = perf_counter()
            self._selection, available = self._select(viscosity_pa_s)
            method = self._selection['method']
            clock = perf_counter()-clock
            if type(_shared) is _SharedPreparation and _shared.key[-1] != method:
                _shared = None                  # prepared for the other method: nothing is shared
        self._method = method
        self._reused = _shared is not None
        self._stats = dict(solves=0, result_hits=0, coupling_response_hits=0,
                           factorizations=0, krylov_iterations=0)
        if method == 'multigrid':
            self._stats.update(preconditioner_applications=0, geometry_reused=_shared is not None)
        if self._selection is not None:
            self._stats['solver_selection'] = dict(requested='auto', method=method,
                reason=self._selection['reason'], seconds=clock, available_bytes=available,
                selection_available_bytes=(available if self._selection_available_bytes is None
                                           else self._selection_available_bytes))
        nc, nv, np_ = _mesh_counts(cells)
        if method != 'multigrid':
            self._retain(_assembly_bytes(nc, nv, np_), 'regional3d-assembly')
        try:
            if method == 'multigrid':
                # Geometry tables, operators, Krylov/level work and the result
                # envelope; factors are admitted separately once their sizes are
                # known. Inside the try, so a refusal returns every reservation.
                projected = multigrid3d.projected_bytes(cells)
                self._retain(projected['structure'], 'regional3d-multigrid')
                self._retain(projected['work'], 'regional3d-multigrid-work')
            _cancel(cancel)
            if pressure_space == 'q1-p0':
                cell_bytes = conservative3d.assembly_bytes(nc)
                self._retain(cell_bytes, 'regional3d-cell-pressure')
                if method == 'multigrid':
                    projected['structure'] += cell_bytes            # what the realised structure may use
            elif pressure_space == 'p1-disc':
                cell_bytes = conservative3d.p1_disc_assembly_bytes(nc)
                self._retain(cell_bytes, 'regional3d-cell-pressure')
                if method == 'multigrid':
                    projected['structure'] += cell_bytes
            entries = 3*math.prod(5*n+1 for n in cells)             # divergence matrix
            if pressure_space == 'q1-p0':
                entries += 81*nc                                    # and its cell rows
            if method != 'multigrid':
                entries = 9*math.prod(8*n+1 for n in cells)         # assembled velocity block: always more
            if entries > np.iinfo(np.int32).max:
                raise TectonicsError('3D grid needs more sparse entries than 32-bit indices can address')
            self._context = ExecutionContext('numba' if method == 'multigrid' else 'scipy')
            self._context_id = self._context.identity
            dimension = _factored_scale(np.asarray(lengths), (), (scales.length_m,), 'scaled box')
            key = (tuple(cells), tuple(float(x) for x in dimension),
                   tuple((side, pattern[side]) for side in SIDES), method)
            if pressure_space != 'q1':
                key = key[:-1]+(pressure_space, method)
            self._mesh = elements3d.TaylorHoodBox(tuple(cells), tuple(dimension)) if _shared is None else _shared.mesh
            mesh = self._mesh
            self._eta = _array(viscosity_pa_s, (nc, 27), scalar_ok=True)
            if not _pressure_prototype:
                eta = _factored_scale(self._eta, (), (eta0,), 'scaled viscosity')
            if method == 'multigrid' or _pressure_prototype:
                # No assembled velocity block: the divergence matrix is geometric.
                self._A = self._pd = None
                if _shared is not None:
                    self._B = _shared.B
                elif pressure_space != 'p1-disc':
                    self._B = sparse.csr_matrix((mesh._b_data, mesh._b_indices, mesh._b_ptr),
                                                shape=(mesh.np, 3*mesh.nv))
                if pressure_space != 'p1-disc':
                    self._pw = np.array(mesh._pressure_weights)
            else:
                with _native_lease():
                    self._A, self._B, self._pw, self._pd = mesh.assemble(eta, cancel=cancel)
            if pressure_space == 'q1':
                self._pressure_constant = np.ones(mesh.np)
            elif pressure_space == 'q1-p0':
                if method == 'multigrid' and _shared is not None:
                    # The shared divergence matrix already has its cell rows.
                    self._pw, self._pressure_constant = conservative3d.pressure_basis(mesh, self._pw)
                else:
                    self._B, self._pw, self._pressure_constant = conservative3d.enrich(mesh, self._B, self._pw)
                self._pd = None
            elif pressure_space == 'p1-disc':
                if method == 'multigrid' and _shared is not None:
                    self._pressure_constant = _shared.pressure_constant
                else:
                    self._B, self._pw, self._pressure_constant = conservative3d.p1_disc_divergence(mesh)
                self._pd = None
            self._pressure_dofs = self._B.shape[0]
            coord = mesh.velocity_coordinates
            mask = np.zeros((mesh.nv, 3), dtype=bool)
            for side in SIDES:
                axis = 'xyz'.index(side[0])
                # The generated endpoint may differ from the requested length
                # by one rounding unit. Select the actual endpoint layer.
                on = coord[:, axis] == (0. if side[1] == '0' else np.max(coord[:, axis]))
                for component, kind in enumerate(pattern[side]):
                    if kind == 'velocity':
                        mask[on, component] = True
            self._mask = mask
            if not _pressure_prototype:
                self._fixed = np.flatnonzero(mask.ravel())
            self._free = np.flatnonzero(~mask.ravel())
            if method == 'multigrid':
                # B_f^T 1 is (B^T 1) on the free columns; no second copy of B.
                self._Bf = None
                pressure_leak = np.asarray(self._B.T@self._pressure_constant).ravel()[self._free]
            else:
                if not _pressure_prototype:
                    Af = self._A[self._free][:, self._free].tocsc()
                self._Bf = self._B[:, self._free].tocsr()
                pressure_leak = np.asarray(self._Bf.T@self._pressure_constant).ravel()
            # Relative to the divergence entries themselves (they scale as the
            # squared dimensionless spacing); an absolute floor would mistake a
            # small traction box for a closed one.
            self._gauge = bool(np.linalg.norm(pressure_leak, np.inf) < 1e-12*np.max(np.abs(self._B.data)))
            self._faces = {side: mesh._face(side)[:3] for side in SIDES}
            if physical_mean_pressure_pa is not None:
                physical_mean_pressure_pa = scalar(physical_mean_pressure_pa, 'physical mean pressure')
            self._physical = not self._gauge or physical_mean_pressure_pa is not None
            self._mean = physical_mean_pressure_pa
            # q1-p0: the physical integral of a function, not a sum of coefficients.
            if _pressure_prototype:
                self._Bf = self._free = None
            elif pressure_space == 'p1-disc' and method == 'multigrid' and _shared is not None:
                self._w = _shared.geometry.w
            else:
                self._w = self._pw/np.sum(self._pw[:mesh.np] if pressure_space == 'q1-p0' else self._pw)
            if method == 'multigrid':
                self._prepare_multigrid(eta, pattern, projected, _shared, cancel)
            elif not _pressure_prototype:
                if self._gauge:
                    w = sparse.csc_matrix(self._w[:, None])
                    self._K = sparse.bmat([[Af, self._Bf.T, None],
                                          [self._Bf, None, w], [None, w.T, None]], format='csc')
                else:
                    self._K = sparse.bmat([[Af, self._Bf.T], [self._Bf, None]], format='csc')
                if method == 'direct':
                    del Af
                    allowance = _lu_allowance(self._K.nnz, self._K.shape[0])
                else:
                    allowance = _ilu_allowance(Af.nnz, Af.shape[0])
                self._retain(allowance, 'regional3d-factor')
                with _native_lease():
                    _cancel(cancel)
                    if method == 'direct':
                        self._factor = splu(self._K, permc_spec='COLAMD')
                    else:
                        self._factor = spilu(Af, drop_tol=1e-4, fill_factor=float(_ILU_FILL),
                                             permc_spec='COLAMD')
                        del Af
                # Reading L/U builds CSC copies retained by SciPy. Use SuperLU's
                # stored-entry count for the same realised-factor check instead.
                if 12*self._factor.nnz+8*(self._factor.shape[0]+1) > allowance:
                    raise MemoryLimitError('realised factor exceeded admitted factor allowance')
                if method == 'gmres' and pressure_space == 'q1-p0':
                    mass_allowance = multigrid3d.pressure_mass_allowance(mesh.np)
                    self._retain(mass_allowance, 'regional3d-pressure-factor')
                    with _native_lease():
                        _cancel(cancel)
                        self._pressure_mass = multigrid3d.PressureMass(
                            mesh.quadrature_weights, mesh._shape_p, eta, mesh.cells,
                            np.repeat(mesh.pressure_cells, 8, axis=1).ravel(),
                            np.tile(mesh.pressure_cells, (1, 8)).ravel(), True)
                        if self._pressure_mass.factor_bytes > mass_allowance:
                            raise MemoryLimitError('realised pressure-mass factor exceeded admitted factor allowance')
                        if self._gauge:
                            self._Hw = self._pressure_mass.solve(self._w)
                            self._wHw = float(self._w@self._Hw)
                elif method == 'gmres' and pressure_space == 'p1-disc':
                    with _native_lease():
                        _cancel(cancel)
                        try:
                            self._pressure_mass = conservative3d.P1DiscMass(mesh.quadrature_weights, eta)
                        except (np.linalg.LinAlgError, ValueError) as exc:
                            raise TectonicsError('3D p1-disc pressure mass refused: '+str(exc)) from exc
                        if self._gauge:
                            self._Hw = self._pressure_mass.solve(self._w)
                            self._wHw = float(self._w@self._Hw)
                self._P = LinearOperator(self._K.shape, matvec=self._precondition, dtype=float) if method == 'gmres' else None
            if not _pressure_prototype:
                self._stats['factorizations'] = 1
                self._shared = _SharedPreparation(key, mesh, self._B if method == 'multigrid' else None,
                                                  self._mg.geometry if method == 'multigrid' else None,
                                                  self._pressure_constant if method == 'multigrid' and pressure_space == 'p1-disc' else None)
            self._definition = dict(schema='atlas.regional3d-plan.v1', cells=list(cells),
                lengths_m=list(lengths), scales=asdict(scales), reference_viscosity_pa_s=eta0,
                viscosity_sha256=_digest_array(self._eta), boundary_types=pattern,
                frame_id=frame_id, vertical_datum=vertical_datum, material_source=material_source,
                physical_mean_pressure_pa=physical_mean_pressure_pa, method=method,
                linear_rtol=_LINEAR_RTOL, pressure_gauge_required=self._gauge,
                acceptance_scaling='relative to own operands; no absolute floor except representability',
                element='Q2/Q1 tensor-product hexahedron; 3-point Gauss in each direction',
                coordinates='Cartesian right-handed x,y horizontal; z up from box bottom',
                execution=self._context_id)
            if method != 'direct':
                self._definition['coupled_force_rtol'] = _COUPLED_RTOL
            if pressure_space == 'q1-p0':
                self._definition.update(pressure_space=pressure_space,
                    element='Q2/(Q1+P0) tensor-product hexahedron; 3-point Gauss in each direction',
                    pressure_basis='continuous Q1 plus cell indicators except final C-order cell')
            elif pressure_space == 'p1-disc':
                self._definition.update(pressure_space=pressure_space,
                    element='Q2/P1^disc tensor-product hexahedron; 3-point Gauss in each direction',
                    pressure_basis='cellwise discontinuous linear {1, xi, eta, zeta} on each brick')
            if pressure_reference_pa is not None:
                self._prepare_pressure_reference(pressure_reference_pa, pressure_reference_source,
                                                 pressure_load_partition)
            if self._selection is not None:
                self._definition.update(requested_method='auto', solver_selection=self._selection)
            if method == 'multigrid':
                self._definition['solver'] = dict(multigrid3d.SETTINGS, max_iterations=1200,
                                                  levels=self._mg.levels())
                if pressure_space == 'q1-p0':
                    self._definition['solver']['schur'] = multigrid3d.CELL_PRESSURE_SCHUR
                elif pressure_space == 'p1-disc':
                    self._definition['solver']['schur'] = multigrid3d.P1_DISC_SCHUR
            self.plan_id = _hash(content_record(self._definition))
            self._verify()
            self._stats['prepare_seconds'] = perf_counter()-start
        except BaseException:
            self.close()
            raise

    def _prepare_pressure_reference(self, values, source, partition):
        """One Q1 pressure, matching exact weak body and surface trace.

        B.T*p = integral grad(p)*v - integral_boundary p*n*v. The weak
        reference body below uses this identity in the SAME assembled space;
        no independently differentiated/averaged radial pressure is inserted.
        """
        from atlas_tectonics.regional.elements3d import _shape
        self._retain(65536+512*self._mesh.nv+256*self._mesh.np,
                     'regional3d-pressure-reference')
        pressure = _array(values, (self._mesh.np,))
        pressure_d = _factored_scale(pressure, (self._scales.length_m,),
                                     (self._eta0, self._scales.velocity_m_s), 'reference pressure')
        # A constant pressure has exactly zero body gradient. Evaluate its
        # deviation before weak differentiation so cancelling large body/face
        # terms cannot manufacture a velocity at rest. Full face traction and
        # constraint reaction still include the complete physical pressure.
        deviation = pressure-pressure[0]
        deviation_d = _factored_scale(deviation, (self._scales.length_m,),
                                      (self._eta0, self._scales.velocity_m_s), 'reference pressure deviation')
        all_faces = np.zeros(3*self._mesh.nv)
        deviation_faces = np.zeros_like(all_faces)
        natural = np.zeros_like(all_faces)
        for index, side in enumerate(SIDES):
            cells, _, _ = self._faces[side]
            axis, high = index//2, index%2
            points = np.polynomial.legendre.leggauss(3)[0]
            pairs = np.indices((3, 3)).reshape(2, -1).T
            ref = np.empty((9, 3)); ref[:, axis] = 1. if high else -1.
            ref[:, [j for j in range(3) if j != axis]] = points[pairs]
            shape, _ = _shape(ref, 1)
            delta = np.einsum('qa,ea->eq', shape, deviation_d[self._mesh.pressure_cells[cells]])
            value = pressure_d[0]+delta
            traction = np.zeros((len(cells), 9, 3))
            traction[..., axis] = delta*(1 if high == 0 else -1)
            deviation_faces += self._integrate_traction(side, traction)
            traction[..., axis] = value*(1 if high == 0 else -1)
            full = self._integrate_traction(side, traction)
            all_faces += full
            for component, kind in enumerate(self._pattern[side]):
                if kind == 'velocity':
                    traction[..., component] = 0
            if all(kind == 'traction' for kind in self._pattern[side]):
                natural += full
            elif all(kind == 'velocity' for kind in self._pattern[side]):
                natural += np.zeros_like(full)
            else:
                natural += self._integrate_traction(side, traction)
        if self._pressure_space == 'p1-disc':
            B_q1 = sparse.csr_matrix((self._mesh._b_data, self._mesh._b_indices, self._mesh._b_ptr),
                                     shape=(self._mesh.np, 3*self._mesh.nv))
            pw_q1 = self._mesh._pressure_weights
        else:
            B_q1 = self._B[:self._mesh.np]
            pw_q1 = self._pw[:self._mesh.np]
        body = B_q1.T@deviation_d-deviation_faces
        reaction = all_faces-natural
        reference_mean = float(pressure[0]+np.sum(deviation*pw_q1)/np.sum(pw_q1))
        if self._gauge and self._mean is not None:
            self._mean -= reference_mean
        self._pressure_reference = dict(pressure=frozen(pressure), body=frozen(body),
            natural=frozen(natural), reaction=frozen(reaction), partition=partition, source=source)
        descriptor = dict(schema='atlas.regional-q1-pressure-reference.v1', source=source,
            pressure_sha256=_digest_array(pressure), load_partition=partition,
            reference_mean_pa=reference_mean,
            reference_weak_body_sha256=_digest_array(body),
            reference_natural_force_sha256=_digest_array(natural),
            reaction='incremental for coupling/work; full reaction is published separately',
            representation='Q1 full face trace; constant-exact mean and weak gradient of p-p[0]')
        descriptor['reference_id'] = _hash(descriptor)
        self._definition['pressure_reference'] = descriptor
        self._identity.update(pressure_reference_pa=frozen(pressure),
            pressure_reference_source=source, pressure_load_partition=partition)

    def _prepare_multigrid(self, eta, pattern, projected, shared, cancel):
        """Matrix-free operator, hierarchy and factors for the candidate method."""
        mesh = self._mesh
        with _native_lease():
            _cancel(cancel)
            geometry = (multigrid3d.StructuredGeometry(mesh, pattern, self._fixed, self._free, self._B, cancel,
                                                       self._w, self._pressure_space)
                        if shared is None else shared.geometry)
            allowance = multigrid3d.factor_allowance(geometry)
            self._retain(allowance, 'regional3d-multigrid-factor')
            try:
                self._mg = multigrid3d.MultigridStokes(geometry, eta, cancel=cancel)
            except ValueError as exc:
                raise TectonicsError('3D multigrid preparation refused: '+str(exc)) from exc
        if self._mg.factor_bytes() > allowance:
            raise MemoryLimitError('realised multigrid factors exceeded admitted factor allowance')
        structure = self._mg.structure_bytes()+sum(a.nbytes for a in (
            mesh.velocity_coordinates, mesh.velocity_cells, mesh.pressure_cells,
            mesh.quadrature_coordinates, self._eta, self._fixed, self._free))
        if self._pressure_dofs > mesh.np:       # enriched B is a copy; the mesh keeps its own
            structure += mesh._b_data.nbytes+mesh._b_indices.nbytes+mesh._b_ptr.nbytes
        if structure > projected['structure']:
            raise MemoryLimitError('realised multigrid structure exceeded admitted allowance')
        self._K = self._factor = self._P = None

    def _select(self, viscosity_pa_s):
        """Resolve ``auto`` before any reservation; refuse when neither method fits."""
        available = self._resource.available_bytes
        # Evolution passes the allowance it had when it was prepared. It can only refuse
        # the chosen method. Every actual reservation still charges the live shared budget
        # and may refuse, never silently choose a fallback.
        decision_available = (available if self._selection_available_bytes is None
                              else self._selection_available_bytes)
        # Both methods reserve far more than 128 bytes a cell. Refuse a hopeless grid here, in exact
        # integers, before the full prices need NumPy products and coordinate lines.
        least, space = 128*math.prod(self._cells), min(available, decision_available)
        if least > space:
            raise MemoryLimitError('automatic 3D solver selection refused: neither method is admitted by the budget '
                                   '(each needs more than %d bytes, %d bytes available); '
                                   'no limit was raised' % (least, space))
        record = _selection(self._cells, self._lengths, self._scales, self._pattern,
                            viscosity_pa_s, decision_available, self._pressure_space)
        if record['method'] is None:
            needs = record['admission']
            raise MemoryLimitError('automatic 3D solver selection refused: %s (gmres %d bytes, multigrid %d '
                                   'bytes, %d bytes available); no limit was raised'
                                   % (record['reason'], needs['gmres']['bytes'], needs['multigrid']['bytes'],
                                      decision_available))
        return record, available

    def with_viscosity(self, viscosity_pa_s, *, material_source, cancel=None, release=False):
        """Prepare a new plan for changed viscosity, reusing geometry-bound structure.

        Cells, lengths, boundary pattern, scales, reference viscosity, frame,
        datum, mean pressure, requested method and budget are carried over. Only viscosity-independent data are shared
        (mesh tables, divergence matrix, masks, sparsity patterns and multigrid
        transfers); operators, factors, caches and identity are new. With
        ``release`` this plan is closed first, so its operators and reservations
        are returned before the new plan is admitted (the same peak as closing and
        preparing afresh); otherwise it remains open and unchanged.

        An ``auto`` plan selects again for the new viscosity exactly as a fresh
        plan with the same selection allowance would. If that changes the method, nothing is shared and the plan
        is prepared afresh; the old structure is released with the old plan.
        """
        self._verify()
        arguments: dict[str, Any] = dict(scales=self._scales, reference_viscosity_pa_s=self._eta0, material_source=material_source,
                         method=self._requested_method, budget=self._resource, cancel=cancel,
                         _selection_available_bytes=self._selection_available_bytes,
                         _shared=[self._shared], **self._identity)
        cells, lengths, pattern = list(self._cells), self._lengths, dict(self._pattern)
        if release:
            self.close()
        return PreparedRegionalStokes3D(cells, lengths, viscosity_pa_s, pattern, **arguments)

    def _retain(self, count, category):
        guard = self._resource.reserve(int(count), category=category)
        guard.__enter__()
        self._reservations.append(guard)

    def _verify(self):
        if self._closed:
            raise TectonicsError('3D plan is closed')

    @contextmanager
    def _operation(self, cancel):
        self._verify()
        _cancel(cancel)
        self._active = True
        try:
            with _native_lease():
                yield
            _cancel(cancel)
            self._verify()
        finally:
            self._active = False

    def coordinates(self, site='quadrature'):
        with self._operation(None):
            if site in SIDES:
                points = self._mesh.boundary_quadrature(site)
            elif site == 'quadrature':
                points = self._mesh.quadrature_coordinates
            elif site == 'velocity':
                points = self._mesh.velocity_coordinates
            elif site == 'pressure':
                points = self._mesh.pressure_coordinates
            else:
                raise TectonicsError('unknown 3D sampling location')
            return frozen(_factored_scale(points, (self._scales.length_m,), (), 'coordinates'))

    def velocity_mask(self):
        self._verify()
        return self._mask.copy()

    def descriptor(self):
        self._verify()
        return json.loads(_json(self._definition))

    @property
    def method(self):
        """The method that prepared this plan (``auto`` already resolved)."""
        return self._method

    @property
    def requested_method(self):
        return self._requested_method

    def solver_selection(self):
        """A copy of the automatic selection record; None for an explicit method."""
        return None if self._selection is None else json.loads(_json(self._selection))

    def statistics(self):
        if self._mg is not None:
            self._stats['preconditioner_applications'] = self._mg.applications
        return dict(self._stats, budget=self._resource.statistics())

    def _precondition(self, rhs):
        nf, np_ = len(self._free), self._pressure_dofs
        zv = self._factor.solve(rhs[:nf])
        rp = rhs[nf:nf+np_]-self._Bf@zv
        if self._pressure_space in ('q1-p0', 'p1-disc'):
            zp = -self._pressure_mass.solve(rp)
            if self._gauge:
                lam = (rhs[-1]-self._w@zp)/self._wHw
                zp = zp+lam*self._Hw
            else:
                lam = None
        elif self._gauge:
            wdiv = self._w/self._pd
            lam = (rhs[-1]+wdiv@rp)/(wdiv@self._w)
            zp = (self._w*lam-rp)/self._pd
        else:
            lam = None
            zp = -rp/self._pd
        zv -= self._factor.solve(self._Bf.T@zp)
        return np.r_[zv, zp, lam] if self._gauge else np.r_[zv, zp]

    def _absolute_boundary_flux(self, lift):
        """Integrated |u.n| over all six faces (exact 3x3 Gauss for Q2 traces)."""
        nodal = lift.reshape(-1, 3)
        total = []
        for side in SIDES:
            cells, shape, weights = self._faces[side]
            normal = nodal[self._mesh.velocity_cells[cells], 'xyz'.index(side[0])]
            total.append(float(np.sum(np.abs(normal@shape.T)*weights)))
        return math.fsum(total)

    def _integrate_traction(self, side, traction):
        cells, shape, weights = self._faces[side]
        traction = elements3d._field(traction, (len(cells), 9, 3), 'traction')
        rhs = np.zeros((self._mesh.nv, 3))
        for face, cell in enumerate(cells):
            rhs[self._mesh.velocity_cells[cell]] += shape.T @ (traction[face]*weights[:, None])
        return rhs.ravel()

    def _body_and_stress_load(self, force, stress):
        mesh = self._mesh
        force = elements3d._field(force, (mesh.nc, 27, 3), 'force')
        stress = elements3d._field(stress, (mesh.nc, 27, 3, 3), 'extra_stress')
        body = np.zeros((mesh.nv, 3))
        combined = np.zeros_like(body)
        for cell in range(mesh.nc):
            local = mesh._shape_v.T @ (force[cell]*mesh.quadrature_weights[:, None])
            body[mesh.velocity_cells[cell]] += local
            symmetric = .5*stress[cell]+.5*stress[cell].swapaxes(-1, -2)
            local -= np.einsum('q,qaj,qij->ai', mesh.quadrature_weights, mesh._grad_v, symmetric)
            combined[mesh.velocity_cells[cell]] += local
        return body.ravel(), combined.ravel()

    def _net_flux_free(self, field):
        """Zero net boundary flux of a nodal field, at any scale.

        Relative to the boundary flux actually supplied, not to max(1, |d|): a
        closed incompressible box admits no net inflow at any magnitude. The
        second term bounds the rounding of the computed sum itself.
        """
        B_const = self._B[::4] if self._pressure_space == 'p1-disc' else self._B[:self._mesh.np]
        flux = float(np.sum(B_const@field))
        rounding = float(np.sum(abs(B_const)@np.abs(field)))
        return abs(flux) <= 2e-11*self._absolute_boundary_flux(field)+512*_EPS*rounding

    def net_flux_neutral(self, field_m):
        """Whether a nodal velocity/displacement field has zero net boundary flux.

        With a pressure gauge, a constant pressure c adds -c*(net flux of m) to
        the reaction projected on a mode m, so only projections on neutral modes
        (1^T B m = 0) are independent of the undetermined constant. Same test and
        tolerance as the closed-box compatibility gate.
        """
        self._verify()
        field = _array(field_m, (self._mesh.nv, 3))
        return self._net_flux_free(field.ravel())

    @contextmanager
    def _publication_products(self):
        # Cover a complete CSR copy and two binary64 divergence rows while an
        # accepted iterate and a refinement trial coexist.
        count = 4096+_sparse_bytes(self._B)+16*self._pressure_dofs
        with self._resource.try_reserve(count, category='regional3d-publication-products') as retain:
            state = {'retain_b': retain}
            try:
                yield state
            finally:
                state.clear()

    def _velocity_products(self, u, cancel, magnitude_a):
        """A u and |A||u| with the assembled entries of A."""
        if self._method == 'multigrid':
            return self._mg.products(u, cancel=cancel)
        if magnitude_a is None:
            magnitude_a = _magnitude(self._A)
        return self._A@u, magnitude_a@np.abs(u)

    def _published_fields(self, u, balance, viscous, mean):
        # Free equations carry numerical residual, not externally applied force.
        constrained_reaction = np.zeros_like(balance)
        constrained_reaction[self._fixed] = balance[self._fixed]
        momentum_residual = np.zeros_like(balance)
        momentum_residual[self._free] = balance[self._free]
        datum_reaction = np.zeros_like(balance)
        if mean:
            datum_reaction[self._fixed] = mean*(self._B.T@self._pressure_constant)[self._fixed]
        datum = dict(mean=mean, reaction=datum_reaction.reshape(-1, 3), viscous_magnitude=viscous)
        return u.reshape(-1, 3), constrained_reaction.reshape(-1, 3), momentum_residual, datum

    def _linear(self, load, prescribed, mean, cancel, requested=False, matrix_state=None, *,
                publish=False, start=None):
        """start: the solution for a nearby boundary velocity, corrected cheaply instead of solving afresh."""
        d = prescribed.ravel()[self._fixed]
        lift = np.zeros(3*self._mesh.nv)
        lift[self._fixed] = d
        if requested and not (np.any(load) or np.any(lift)):
            raise TectonicsError('nonzero 3D forcing underflows to zero in assembly; '
                                 'choose RegionalMechanicsScales near the problem magnitudes')
        multigrid = self._method == 'multigrid'
        start_wanted = publish and matrix_state is not None and 'solution' in matrix_state
        lifted = self._mg.apply(lift) if multigrid else self._A@lift
        rv = (load-lifted)[self._free]
        rp = -self._B@lift
        # A declared mean pressure is added after solving: a closed box has
        # B_f^T 1 = 0, so it cannot change velocity, while inside the right-hand
        # side it would dominate every relative target and hide velocity error.
        rhs = np.r_[rv, rp, 0.] if self._gauge else np.r_[rv, rp]
        rhs_norm = float(np.linalg.norm(rhs, np.inf))
        forced = bool(np.any(load[self._free]) or np.any(lifted[self._free]) or np.any(rp))
        if forced and not rhs_norm >= _RHS_FLOOR:
            raise TectonicsError('3D load is zero or below binary64 relative precision after scaling; '
                                 'choose RegionalMechanicsScales near the problem magnitudes')
        _cancel(cancel)
        count = 0
        nf, npr = len(self._free), self._pressure_dofs
        magnitude_a = magnitude_b = stiffness = None
        retain_divergence = publish and forced and matrix_state is not None and matrix_state.get('retain_b', False)
        if matrix_state is not None:
            magnitude_a = matrix_state.get('magnitude_a')
            magnitude_b = matrix_state.get('magnitude_b')
            stiffness = matrix_state.get('stiffness')
        if not multigrid and magnitude_a is None:
            magnitude_a = _magnitude(self._A)
            if matrix_state is not None and matrix_state.get('retain_a', False):
                matrix_state['magnitude_a'] = magnitude_a
        if magnitude_b is None:
            magnitude_b = _magnitude(self._B)
            if matrix_state is not None and matrix_state.get('retain_b', False):
                matrix_state['magnitude_b'] = magnitude_b
        if stiffness is None:
            if multigrid:
                # Multigrid forms row sums from assembled element contributions.
                stiffness = float(np.max(self._mg.row_magnitudes()[self._free], initial=0.))
            else:
                stiffness = float(np.max((magnitude_a@np.ones(3*self._mesh.nv))[self._free], initial=0.))
            if matrix_state is not None:
                matrix_state['stiffness'] = stiffness
        latest = {}

        def implied_velocity(x):
            """Momentum operand scale and the velocity magnitude it implies."""
            if 'x' in latest and np.array_equal(latest['x'], x):
                return latest['value']
            latest.clear()
            u = lift.copy(); u[self._free] = x[:nf]
            au, viscous = self._velocity_products(u, cancel, magnitude_a)
            pressure_product = magnitude_b.T@np.abs(x[nf:nf+npr])
            scale = float(np.max((viscous+pressure_product
                                  +np.abs(load))[self._free], initial=0.))
            latest['x'] = x.copy()
            latest['value'] = (u, scale, (scale/stiffness if stiffness > 0. else 0.), au, viscous)
            if forced:
                latest['pressure_product'] = pressure_product
            return latest['value']

        def solve(vector, candidate=False, quick=False, known_norm=None):
            """Solve K y = vector. A refinement correction (candidate=True) that
            GMRES does not converge is still returned, flagged, for the gates to
            judge; a first solve that does not converge is refused."""
            nonlocal count
            size = float(np.linalg.norm(vector, np.inf)) if known_norm is None else known_norm
            if size == 0.:
                return (np.zeros_like(vector), True) if candidate else np.zeros_like(vector)
            # Unit right-hand side: SciPy's internal 2-norms can neither underflow
            # nor overflow, so the representable range is the whole gate range.
            if self._method == 'direct':
                y = self._factor.solve(vector/size)*size
                return (y, True) if candidate else y
            def callback(_):
                nonlocal count
                count += 1
                self._stats['krylov_iterations'] += 1
                _cancel(cancel)
            if multigrid:
                # Aims for a stricter target but counts as converged only when the
                # recomputed true residual meets the reference's own relative target
                # (never looser), with the same 1200-iteration ceiling. A quick
                # correction has a looser target and lower ceiling: only the gates
                # judge it. The method is flexible, so no variation of the
                # preconditioner could invalidate its Krylov relation.
                settings = multigrid3d.SETTINGS
                target, ceiling = ((settings['refinement_rtol'], settings['refinement_iterations']) if quick else
                                   (min(_LINEAR_RTOL, settings['krylov_rtol']), 1200))
                try:
                    y, converged, _ = self._mg.solve(vector/size, self._gauge, target, ceiling, callback,
                        accept=_LINEAR_RTOL)
                except (FloatingPointError, ValueError, np.linalg.LinAlgError) as exc:
                    raise TectonicsError('3D multigrid Krylov solve failed: '+str(exc)) from exc
                if candidate:
                    return y*size, converged
                return y*size
            # atol=0: SciPy then stops at rtol*||rhs||_2, a purely relative target.
            y, info = gmres(self._K, vector/size, M=self._P,
                            rtol=multigrid3d.SETTINGS['refinement_rtol'] if quick else _LINEAR_RTOL, atol=0.,
                            restart=60, maxiter=1200, callback=callback, callback_type='legacy')
            if candidate:
                return y*size, info == 0
            return y*size

        def gauged(x):
            # Enforce the zero-mean gauge exactly after every solve (w^T 1 = 1 and
            # B_f^T 1 = 0, so velocity is unaffected): no gate checks the constant
            # in pressure units, and it must not inflate the operand scales.
            if self._gauge:
                x[nf:nf+npr] -= float(self._w@x[nf:nf+npr])*self._pressure_constant
            return x

        def block(r, scale):
            # Componentwise (Oettli-Prager) backward error, row by row, so a weak
            # region's rows are not judged against a strong region's magnitudes;
            # rows below 1e-8 of the largest magnitude are judged at that floor.
            top = float(np.max(scale, initial=0.))
            if top == 0.:
                return 0. if not np.any(r) else math.inf
            return float(np.max(np.abs(r)/np.maximum(scale, 1e-8*top)))

        def assess(x, finite_checked=False):
            """Combined and blockwise residuals of a zero-mean solution."""
            correction_residual = None
            if not multigrid:
                correction_residual = rhs-self._K@x if forced else None
                error = float(np.linalg.norm(correction_residual, np.inf)/rhs_norm) if forced else 0.
            u, _, implied, au, viscous = implied_velocity(x)
            p = x[nf:nf+npr]
            balance = au+self._B.T@p-load
            momentum_error = continuity_error = 0.
            residual = raw_divergence = None
            if forced:
                # Blockwise backward errors against the magnitudes each block sums,
                # so a dominant continuity (or momentum) right-hand side cannot hide
                # an unbalanced other block inside the combined relative residual.
                ua = np.abs(u)
                # Momentum against the viscous operand |A||u| plus only the
                # round-off (256 eps) of the pressure and load terms: in a
                # load-dominated state those terms cancel, and at full weight they
                # would admit velocity errors far above 2e-9 of the velocity scale.
                pressure_product = latest.pop('pressure_product', None)
                if pressure_product is None:
                    pressure_product = magnitude_b.T@np.abs(p)
                balanced = pressure_product+np.abs(load)
                del pressure_product
                momentum_error = block(balance[self._free], (viscous+(256*_EPS/2e-9)*balanced)[self._free])
                # Continuity against |B||u| plus the round-off (64 eps) of the
                # velocity magnitude the momentum block implies (momentum scale /
                # largest free-row sum of |A|): when pressure balances the load, u is round-off and
                # |B||u| alone is no scale, but a larger share would let an inflated
                # pressure-balanced scale hide continuity error.
                continuity = self._B@u
                if retain_divergence:
                    raw_divergence = continuity
                continuity_terms = magnitude_b@(ua+(64*_EPS/2e-9)*implied)
                if self._gauge:
                    continuity = continuity+self._w*x[-1]
                    continuity_terms = continuity_terms+self._w*abs(x[-1])
                continuity_error = block(continuity, continuity_terms)
                if multigrid:
                    # K x - rhs from the same assembled-entry rows the blocks judge.
                    residual = np.concatenate((balance[self._free], continuity)
                                              + (([float(self._w@p)],) if self._gauge else ()))
            if multigrid:
                error = float(np.linalg.norm(residual, np.inf)/rhs_norm) if forced else 0.
            assessment = dict(error=error, momentum=momentum_error, continuity=continuity_error,
                              u=u, p=p, balance=balance, magnitude=viscous, residual=residual,
                              correction_residual=correction_residual)
            if retain_divergence:
                assessment['raw_divergence'] = raw_divergence
            return assessment

        passes = lambda a: a['error'] <= 2e-9 and a['momentum'] <= 2e-9 and a['continuity'] <= 2e-9
        badness = lambda a: max(a['error'], a['momentum'], a['continuity'])

        def refine(x, state, quick=False):
            """One refinement step, or None. A converged correction is kept; a quick or
            unconverged GMRES correction is kept only if it lowers the worst gate
            ratio. Either way the published solution faces every gate."""
            try:
                correction, converged = solve(-state['residual'] if multigrid else state['correction_residual'],
                                              candidate=True, quick=quick)
            except TectonicsError:
                return None
            trial = gauged(x+correction)
            if not np.all(np.isfinite(trial)):
                return None
            trial_state = assess(trial, finite_checked=True)
            if (quick or not converged) and not badness(trial_state) < badness(state):
                return None
            return trial, trial_state

        refinements = 0
        state = None
        quick_failed = False
        if not forced:
            # Exactly unforced: the exact solution is zero, whatever the method.
            x = np.zeros_like(rhs)
        elif start is not None:
            state = assess(start)
            step = refine(start, state, quick=True)
            quick_failed = step is None
            x, state = step or (start, state)
        else:
            x = gauged(solve(rhs, known_norm=rhs_norm))
        if forced:
            # Load-dominated states (e.g. full rho*g balanced by pressure): the
            # velocity is a small part of a large solution, so a relative stop on
            # the whole right-hand side leaves it inaccurate while every backward
            # error is tiny. Refine (at most twice) only when the velocity is
            # below 1% of the magnitude the load implies.
            for _ in range(2):
                u_now, _, implied_now, _, _ = implied_velocity(x)
                if not (np.all(np.isfinite(x)) and float(np.max(np.abs(u_now))) < 1e-2*implied_now):
                    break
                if state is None:
                    state = assess(x)
                step = refine(x, state)
                _cancel(cancel)
                if step is None:
                    break
                x, state = step
                refinements += 1
        _cancel(cancel)
        # Every gate and the work identity use the zero-mean solution; a declared
        # datum (which cannot change velocity) is added only for publication, so a
        # large datum cannot loosen any operand scale.
        if state is None:
            state = assess(x)
        for quick in (True, False, False) if multigrid and not quick_failed else (False, False):
            # Multigrid first tries a cheap correction, kept only if the worst gate improves.
            # Up to two working-precision refinement steps before refusing: they
            # restore componentwise backward stability to an otherwise accurate
            # solution of a badly scaled system (fixed-precision refinement). The
            # gates are unchanged.
            if not forced or passes(state):
                break
            step = refine(x, state, quick)
            _cancel(cancel)
            if step is None:
                if quick:
                    continue
                break
            x, state = step
            refinements += 1
        error, momentum_error, continuity_error = state['error'], state['momentum'], state['continuity']
        u, p, balance = state['u'], state['p'], state['balance']
        if not error <= 2e-9:
            raise TectonicsError('3D linear residual exceeds fixed acceptance tolerance')
        if not (momentum_error <= 2e-9 and continuity_error <= 2e-9):
            raise TectonicsError('3D momentum or continuity block residual exceeds fixed acceptance tolerance')
        if retain_divergence:
            matrix_state['raw_divergence'] = state.pop('raw_divergence')
        if start_wanted:
            matrix_state['solution'] = x
        u, constrained_reaction, momentum_residual, datum = self._published_fields(
            u, balance, state['magnitude'], mean)
        errors = dict(linear=error, momentum=momentum_error, continuity=continuity_error, forced=forced,
                      refinements=refinements)
        return u, p, constrained_reaction, errors, count, momentum_residual, datum

    def solve(self, body_force_n_m3, velocity_m_s, traction_pa, *, parent_state_id,
              epoch_id, time_s, force_source, boundary_source, extra_stress_pa=None,
              stress_source='explicit-zero-extra-stress', cancel=None,
              hydrostatic_lift=None, residual_body_force_n_m3=None):
        """Solve the supplied same-time state. Histories are not advanced or reset.

        An extra-stress tensor can carry a constitutive producer's retained
        stress contribution. This interface does not itself integrate elasticity.
        Tractions are prescribed only on components marked traction; other
        supplied components must be zero. All side keys are required.
        Velocity is one full nodal field, validated whole: every entry must be
        finite and must neither overflow nor round a nonzero value to zero
        when divided by the plan's ``scales.velocity_m_s``, or the request is
        refused. Of an admitted field only the entries where
        ``velocity_mask()`` is true are read. The values of the other entries
        are then ignored: they change no output and do not enter
        ``result_id``.
        """
        with self._operation(cancel), (nullcontext() if hydrostatic_lift is None else
                self._resource.reserve(65536+8192*self._mesh.nc+1024*self._mesh.nv,
                                       category='regional3d-hydrostatic-request')):
            metadata, force, velocity, tractions, stress = self._request(
                body_force_n_m3, velocity_m_s, traction_pa, parent_state_id,
                epoch_id, time_s, force_source, boundary_source, extra_stress_pa, stress_source)
            hydro = self._hydrostatic_request(hydrostatic_lift, residual_body_force_n_m3,
                                             force, parent_state_id, time_s, metadata)
            key = _hash(dict(plan=self.plan_id, metadata=metadata,
                force=_digest_array(force), velocity=_digest_array(velocity), stress=_digest_array(stress),
                tractions={s:_digest_array(a) for s,a in tractions.items()}))
            if key == self._latest_key:
                self._stats['result_hits'] += 1
                return self._latest
            start = perf_counter()
            f, d, t, s, body, natural, load = self._scaled_request(force, velocity, tractions, stress, hydro)
            mean = 0. if self._mean is None else float(_factored_scale(np.asarray(self._mean),
                (self._scales.length_m,), (self._eta0, self._scales.velocity_m_s), 'pressure datum'))
            if hydro is not None and self._gauge:
                mean -= hydro['mean']
            requested = self._requested(f,d,t,s) if self._pressure_reference is None and hydro is None else bool(
                np.any(load) or np.any(d.ravel()[self._fixed]))
            with self._publication_products() as products:
                u,p,r,error,count,momentum,datum = self._linear(load,d,mean,cancel,requested,
                                                                 products,publish=True)
                result = self._result(u,p,r,s,body,natural,load,momentum,metadata,error,count,datum,hydro,
                                      products=products)
            _cancel(cancel)
            self._verify()
            self._latest, self._latest_key = result, key
            self._stats['solves'] += 1
            self._stats['last_solve_seconds'] = perf_counter()-start
            return result

    def _request(self, force, velocity, tractions, parent, epoch, time, force_source,
                 boundary_source, stress, stress_source):
        for value,label in ((parent,'parent state'),(epoch,'epoch'),(force_source,'force source'),
                            (boundary_source,'boundary source'),(stress_source,'stress source')):
            _name(value,label)
        time = scalar(time, 'time')
        mesh = self._mesh
        force = _array(force,(mesh.nc,27,3),scalar_ok=True)
        velocity = _array(velocity,(mesh.nv,3),scalar_ok=True)
        stress = _array(0. if stress is None else stress,(mesh.nc,27,3,3),scalar_ok=True)
        fields = {}
        for side in SIDES:
            a = _array(tractions[side],(len(self._faces[side][0]), 9, 3),scalar_ok=True)
            fields[side] = a
        return dict(parent_state_id=parent,epoch_id=epoch,time_s=time,force_source=force_source,
                    boundary_source=boundary_source,stress_source=stress_source),force,velocity,fields,stress

    def solve_force_coupled(self, body_force_n_m3, base_velocity_m_s, traction_pa,
                           boundary_modes_m, external_generalized_force_j,
                           external_resistance_j_s, *, coupling_source,
                           parent_state_id, epoch_id, time_s, force_source,
                           boundary_source, extra_stress_pa=None,
                           stress_source='explicit-zero-extra-stress', cancel=None,
                           pressure_reference_id=None, hydrostatic_lift=None,
                           residual_body_force_n_m3=None, natural_traction_binding=None):
        """Solve regional resistance and supplied exterior driving together.

        Each mode is a nodal displacement field in metres; its unknown rate is
        s^-1. Thus velocity=base+sum(mode*rate), conjugate force has units J,
        and force*rate is W (rotation modes give the usual torque/power pair).
        External resistance is a supplied symmetric positive-semidefinite J s
        matrix for physics OUTSIDE this region, never a second regional drag.
        This finite-mode coupling is not the unimplemented spherical mapper.
        The base velocity and every mode are full nodal fields, validated
        whole as in ``solve``: every entry must be finite and must neither
        overflow nor round a nonzero value to zero when divided by the plan's
        ``scales.velocity_m_s`` (base velocity) or ``scales.length_m`` (modes).
        Of the admitted fields only the entries where ``velocity_mask()`` is
        true are read; the values of the others are then ignored and change
        no output. Ignored base-velocity entries do not enter ``result_id``.
        The recorded ``modes_sha256`` hashes each mode as supplied, so an
        ignored mode entry changes that digest and the id.
        """
        with self._operation(cancel), (nullcontext() if hydrostatic_lift is None else
                self._resource.reserve(65536+8192*self._mesh.nc+1024*self._mesh.nv,
                                       category='regional3d-hydrostatic-request')), ExitStack() as product_scope:
            _name(coupling_source,'coupling source')
            meta,force,velocity,tractions,stress = self._request(
                body_force_n_m3,base_velocity_m_s,traction_pa,parent_state_id,
                epoch_id,time_s,force_source,boundary_source,extra_stress_pa,stress_source)
            if natural_traction_binding is not None:
                natural_traction_binding = _checked_traction_binding(natural_traction_binding, tractions, self._pattern)
            hydro = self._hydrostatic_request(hydrostatic_lift, residual_body_force_n_m3,
                                             force, parent_state_id, time_s, meta)
            raw = np.asarray(boundary_modes_m)
            n = raw.shape[0]
            modes = _array(raw,(n,self._mesh.nv,3))
            drive = _array(external_generalized_force_j,(n,))
            drag = _array(external_resistance_j_s,(n,n))
            L,V = self._scales.length_m,self._scales.velocity_m_s
            modes_d = _factored_scale(modes,(),(L,),'scaled displacement modes')
            f,d,t,s,body,natural,load = self._scaled_request(force,velocity,tractions,stress,hydro)
            mean = 0. if self._mean is None else float(_factored_scale(np.asarray(self._mean),
                (L,),(self._eta0,V),'pressure datum'))
            if hydro is not None and self._gauge:
                mean -= hydro['mean']
            requested = self._requested(f,d,t,s) if self._pressure_reference is None and hydro is None else bool(
                np.any(load) or np.any(d.ravel()[self._fixed]))
            # A pressure datum projects to exactly zero on the (necessarily
            # net-flux-free) coupling modes; keep it out of the coupling solve so
            # a large datum adds no round-off to the rates. It is published below.
            direct = self._method == 'direct'
            nf, npr = len(self._free), self._pressure_dofs
            # Reserve the extra iterate before either optional cache. Only B survives into _result.
            with ExitStack() as solve_scope:
                if not direct:
                    solve_scope.enter_context(self._resource.reserve(
                        8*(nf+npr+int(self._gauge)), category='regional3d-coupled-best-solution'))
                products = product_scope.enter_context(self._publication_products())
                if self._method != 'multigrid':
                    products['retain_a'] = solve_scope.enter_context(self._resource.try_reserve(
                        4096+_sparse_bytes(self._A), category='regional3d-coupled-magnitude-a'))
                try:
                    _,_,base_r,_,_,_,_ = self._linear(load,d,0.,cancel,requested,products)
                    force_conversion = lambda r: _factored_scale(r,(self._eta0,V,L),(),'reaction force')
                    if hydro is not None:
                        base_r = base_r+hydro['reaction'].reshape(-1, 3)
                    q0 = np.einsum('mij,ij->m',modes,force_conversion(base_r))
                    mode_key = _digest_array(modes)
                    if self._mode_cache is not None and self._mode_cache[0] == mode_key:
                        response = self._mode_cache[1]
                        self._stats['coupling_response_hits'] += 1
                    else:
                        response = np.empty((n,n))
                        zero_load = np.zeros(3*self._mesh.nv)
                        for j in range(n):
                            _cancel(cancel)
                            _,_,r,_,_,_,_ = self._linear(zero_load,modes_d[j],0.,cancel,matrix_state=products)
                            response[:,j] = np.einsum('mij,ij->m',modes,force_conversion(r))
                        response = frozen(response)
                        scale = max(np.max(np.abs(response)),np.finfo(float).tiny)
                        if np.max(np.abs(response-response.T)) > 2e-8*scale:
                            raise TectonicsError('regional coupling violates reciprocal mechanical work')
                    drag_matrix = _factored_scale(drag,(V,),(L,),'scaled exterior resistance')
                    matrix = response+drag_matrix
                    eig = np.linalg.eigvalsh((matrix+matrix.T)/2)
                    if eig[0] <= 1e-12*max(np.max(np.abs(eig)),np.finfo(float).tiny):
                        raise TectonicsError('coupled motion lacks independent resisting constraints')
                    amplitudes = np.linalg.solve(matrix,drive-q0)
                    drive_norm = np.linalg.norm(drive,np.inf)
                    krylov_before = self._stats['krylov_iterations']
                    start = best = None
                    need_rebuild = False
                    if not direct:
                        products['solution'] = None
                    for attempt in range(3):
                        prescribed = d+np.einsum('m,mij->ij',amplitudes,modes_d)
                        try:
                            u,p,r,error,_,momentum,datum = self._linear(load,prescribed,mean,cancel,requested,
                                products,publish=True,start=start)
                            start = None
                            rates = _factored_scale(amplitudes,(V,),(L,),'generalized rates')
                            force_r = r if hydro is None else r+hydro['reaction'].reshape(-1, 3)
                            # Contract before restoring the datum so a large normal load
                            # cannot destroy the small force-bearing remainder.
                            if datum['mean']:
                                converted_reaction = force_conversion(force_r)
                                regional_force = np.asarray([math.fsum(float(v) for v in (mode*converted_reaction).flat)
                                                             for mode in modes])
                                del converted_reaction
                            else:
                                regional_force = np.einsum('mij,ij->m',modes,force_conversion(force_r))
                        except TectonicsError:
                            if best is None:
                                raise
                            need_rebuild = True
                            break
                        force_r = None
                        exterior_force = drag@rates
                        residual = regional_force+exterior_force-drive
                        relative = np.linalg.norm(residual,np.inf)/max(drive_norm,
                            np.linalg.norm(regional_force,np.inf),np.linalg.norm(exterior_force,np.inf),_TINY)
                        finite = np.all(np.isfinite(residual)) and math.isfinite(relative)
                        accepted = finite and relative <= 5e-8
                        if direct:
                            break
                        need_rebuild = not (accepted and (best is None or relative <= best['relative']))
                        if not need_rebuild:
                            best = dict(solution=products['solution'], amplitudes=amplitudes, error=error,
                                        rates=rates, regional_force=regional_force, exterior_force=exterior_force,
                                        residual=residual, relative=relative)
                        if not finite or relative <= _COUPLED_RTOL or attempt == 2:
                            break
                        # An iterative solve leaves small force errors. Correct the rates and the flow together.
                        amplitudes = amplitudes-np.linalg.solve(matrix,residual)
                        # Keep only the solution to start from while the next one is solved.
                        start, products['solution'] = products['solution'], None
                        products.pop('raw_divergence', None)
                        u = p = r = momentum = datum = None
                    if not (accepted if direct else best is not None):
                        raise TectonicsError('global/regional force balance did not converge')
                    if need_rebuild:
                        # Recreate only the winning fields, without a new linear solve.
                        start = u = p = r = force_r = converted_reaction = momentum = datum = None
                        products['solution'] = None
                        products.pop('raw_divergence', None)
                        best_x = best['solution']
                        prescribed = d+np.einsum('m,mij->ij',best['amplitudes'],modes_d)
                        u_vec = np.zeros(3*self._mesh.nv)
                        u_vec[self._fixed] = prescribed.ravel()[self._fixed]
                        u_vec[self._free] = best_x[:nf]
                        p = best_x[nf:nf+npr]
                        au, viscous = self._velocity_products(u_vec, cancel, products.get('magnitude_a'))
                        balance = au+self._B.T@p-load
                        u, r, momentum, datum = self._published_fields(u_vec, balance, viscous, mean)
                        del best_x, u_vec, au, viscous, balance
                        error = best['error']
                        rates = best['rates']
                        regional_force = best['regional_force']
                        exterior_force = best['exterior_force']
                        residual = best['residual']
                        relative = best['relative']
                    count = self._stats['krylov_iterations']-krylov_before
                finally:
                    best = start = None
                    products.pop('magnitude_a', None)
                    products.pop('solution', None)
            meta['coupling'] = dict(source=coupling_source, modes_sha256=mode_key,
                external_force_sha256=_digest_array(drive),external_resistance_sha256=_digest_array(drag),
                force_relative_residual=float(relative), mode_count=n,
                convention='mode[m]*rate[1/s]=velocity[m/s]; generalized_force[J]*rate[1/s]=power[W]')
            if pressure_reference_id is not None:
                meta['coupling']['pressure_reference_id'] = pressure_reference_id
            if natural_traction_binding is not None:
                meta['coupling']['natural_traction_binding'] = natural_traction_binding
            coupling_arrays = dict(generalized_rates_s_inv=rates,generalized_regional_force_j=regional_force,
                          generalized_external_force_j=drive,generalized_drag_force_j=exterior_force,
                          generalized_force_residual_j=residual)
            result = self._result(u,p,r,s,body,natural,load,momentum,meta,error,count,datum,hydro,
                                  coupling_arrays=coupling_arrays,products=products)
            product_scope.close()
            _cancel(cancel)
            self._verify()
            self._mode_cache = (mode_key,response)
            self._stats['solves'] += 1
            return result

    def _requested(self, f, d, t, s):
        """Whether any scaled input is nonzero (an all-zero assembly then underflowed)."""
        return bool(np.any(f) or np.any(s) or np.any(d.ravel()[self._fixed])
                    or any(np.any(a) for a in t.values()))

    def _hydrostatic_request(self, lift, remainder, force, parent, time, metadata):
        if lift is None:
            return None
        lift.bind(self, parent, time)
        residual = _array(remainder, force.shape, scalar_ok=True)
        L, V = self._scales.length_m, self._scales.velocity_m_s
        scale = lambda a: _factored_scale(a, (L,), (self._eta0, V), 'analytic hydrostatic pressure')
        pressure = scale(lift.array('pressure_q_pa'))
        all_faces = np.zeros(3*self._mesh.nv)
        natural = np.zeros_like(all_faces)
        traces = {}
        for side in SIDES:
            trace = scale(lift.array('traction:'+side))
            full = self._integrate_traction(side, trace)
            all_faces += full
            trace = trace.copy()
            for c, kind in enumerate(self._pattern[side]):
                if kind == 'velocity':
                    trace[..., c] = 0.
            traces[side] = trace
            if all(kind == 'traction' for kind in self._pattern[side]):
                natural += full
            elif all(kind == 'velocity' for kind in self._pattern[side]):
                natural += np.zeros_like(full)
            else:
                natural += self._integrate_traction(side, trace)
        weak_pressure = -self._mesh.load(np.zeros_like(force),
            extra_stress=-pressure[..., None, None]*np.eye(3))
        weak_body = weak_pressure-all_faces
        strong_body = self._mesh.load(_factored_scale(lift.array('reference_body_force_n_m3'),
            (L, L), (self._eta0, V), 'analytic reference body'))
        weights = self._mesh.quadrature_weights
        # The mesh shares one 27-point weight row across every cell. Its
        # domain measure includes every broadcast row, not one cell alone.
        domain_weights = np.broadcast_to(weights, pressure.shape)
        mean = float(pressure.flat[0]+np.sum((pressure-pressure.flat[0])*domain_weights)/np.sum(domain_weights))
        metadata['hydrostatic_lift'] = lift.descriptor()
        metadata['hydrostatic_residual_body_sha256'] = _digest_array(residual)
        return dict(lift=lift, residual=residual, pressure=pressure, traces=traces,
            reaction=all_faces-natural, natural=natural, body=weak_body,
            sampled_body=strong_body, mean=mean)

    def _scaled_request(self, force, velocity, tractions, stress, hydro=None):
        L,V = self._scales.length_m,self._scales.velocity_m_s
        if hydro is not None:
            force = hydro['residual']
        f = _factored_scale(force,(L,L),(self._eta0,V),'body force')
        d = _factored_scale(velocity,(),(V,),'velocity')
        s = _factored_scale(stress,(L,),(self._eta0,V),'extra stress')
        t = {side:_factored_scale(a,(L,),(self._eta0,V),'traction') for side,a in tractions.items()}
        if hydro is not None:
            t = {side: a-hydro['traces'][side] for side, a in t.items()}
        body, combined = self._body_and_stress_load(f, s)
        natural = sum((self._integrate_traction(side,a) for side,a in t.items()),
                      start=np.zeros(3*self._mesh.nv))
        load = combined+natural
        if self._pressure_reference is not None and self._pressure_reference['partition'] == 'full':
            reference = self._pressure_reference
            body = body-reference['body']
            natural = natural-reference['natural']
            load = load-reference['body']-reference['natural']
        return f,d,t,s,body,natural,load

    def _work_roundoff(self, u, p, r, extra, load, body, natural, pressure_q, viscous, magnitude_b=None):
        """Binary64 round-off bound of the work identity.

        Bounded by the magnitudes of the terms actually multiplied and summed
        (|A||u|, |B^T||p|, loads and reactions; quadrature powers use a 4/h
        per-node shape-derivative bound), times 64 units of round-off. Nothing
        here is an absolute floor, so rescaling the problem cannot bypass it.
        ``viscous`` is |A||u| (assembled entries) of this same solution.
        """
        ua = np.abs(u.ravel())
        viscous_operand = ua@viscous
        pressure_operand = np.abs(p)@((_magnitude(self._B) if magnitude_b is None else magnitude_b)@ua)
        operands = float(viscous_operand+pressure_operand
                         +ua@(np.abs(load)+np.abs(body)+np.abs(natural)+np.abs(r.ravel())))
        gradient_bound = 108/float(np.min(self._mesh._spacing))*np.max(
            np.abs(u)[self._mesh.velocity_cells], axis=(1, 2))
        quadrature = float(np.sum(gradient_bound[:, None]*(np.sum(np.abs(extra), axis=(-2, -1))
                                                           +3*np.abs(pressure_q))*self._mesh.quadrature_weights))
        return 64*_EPS*(operands+quadrature)

    def _result(self,u,p,r,extra,body,natural,load,momentum,metadata,error,count,datum,hydro=None,
                coupling_arrays=None, products=None):
        mesh = self._mesh
        if self._pressure_space == 'q1-p0':
            values = conservative3d.evaluate(mesh, u, p)
        elif self._pressure_space == 'p1-disc':
            values = conservative3d.evaluate_p1_disc(mesh, u, p)
        else:
            values = mesh.evaluate(u,p)
        gradient = values['gradient_q']
        D = (gradient+gradient.swapaxes(-1,-2))/2
        eta = _factored_scale(self._eta,(),(self._eta0,),'viscosity')
        viscous = 2*eta[...,None,None]*D
        stress = viscous+extra
        div = np.trace(gradient,axis1=-2,axis2=-1)
        weights = mesh.quadrature_weights
        viscous_power = float(np.sum(np.einsum('eqij,eqij->eq',viscous,D)*weights))
        extra_power = float(np.sum(np.einsum('eqij,eqij->eq',extra,D)*weights))
        pressure_power = -float(np.sum(values['pressure_q']*div*weights))
        body_power,natural_power,reaction_power = float(u.ravel()@body),float(u.ravel()@natural),float(np.sum(u*r))
        work_error = (viscous_power+extra_power+pressure_power-body_power-natural_power-reaction_power)
        # In exact arithmetic work_error is u_free.(momentum residual), which the
        # blockwise linear gate already bounds; subtracting it leaves what this
        # identity uniquely checks: consistency of the evaluated stresses,
        # divergence and powers with the assembled operators, up to round-off.
        # Scale by the larger side of the identity, never by max(1, ...); a rigid
        # or exactly balanced state (near-zero powers) keeps the round-off floor.
        work_error -= math.fsum(u.ravel()*momentum)
        work_scale = max(abs(viscous_power)+abs(extra_power)+abs(pressure_power),
                         abs(body_power)+abs(natural_power)+abs(reaction_power))
        work_scale += self._work_roundoff(u,p,r,extra,load,body,natural,values['pressure_q'],
            datum['viscous_magnitude'], None if products is None else products.pop('magnitude_b', None))/5e-9
        if work_scale == 0.:
            if error['forced']:
                raise TectonicsError('3D mechanical work underflows to zero; '
                                     'choose RegionalMechanicsScales near the problem magnitudes')
            work_relative = 0. if work_error == 0. else math.inf
        elif work_scale < _TINY/_EPS:
            raise TectonicsError('3D mechanical work is below binary64 relative precision; '
                                 'choose RegionalMechanicsScales near the problem magnitudes')
        else:
            work_relative = abs(work_error)/work_scale
        if not work_relative <= 5e-9:
            raise TectonicsError('3D mechanical work identity failed')
        L,V = self._scales.length_m,self._scales.velocity_m_s
        stress_scale = ((self._eta0,V),(L,))
        force_scale = ((self._eta0,V,L),())
        power_scale = ((self._eta0,V,V,L),())
        convert = lambda a, scale, label: _factored_scale(np.asarray(a),*scale,label)
        arrays = dict(velocity_m_s=convert(u,((V,),()),'velocity'),
            velocity_q_m_s=convert(values['velocity_q'],((V,),()),'quadrature velocity'),
            velocity_gradient_s_inv=convert(gradient,((V,),(L,)),'velocity gradient'),
            extra_plus_viscous_stress_pa=convert(stress,stress_scale,'stress'),
            velocity_constraint_reaction_n=convert(r+datum['reaction'],force_scale,'reaction'),
            natural_boundary_force_n=convert(natural.reshape(-1,3),force_scale,'natural force'))
        if self._pressure_space != 'p1-disc':
            arrays['relative_pressure_pa'] = convert(p[:mesh.np]+datum['mean'],stress_scale,'pressure')
        if datum['mean']:
            arrays['datum_free_velocity_constraint_reaction_n'] = convert(
                r if hydro is None else r+hydro['reaction'].reshape(-1, 3), force_scale, 'datum-free reaction')
            arrays['pressure_datum_velocity_constraint_reaction_n'] = convert(
                datum['reaction'], force_scale, 'pressure datum reaction')
        if self._physical and self._pressure_space != 'p1-disc':
            arrays['physical_pressure_pa'] = arrays['relative_pressure_pa']
            if self._pressure_reference is not None:
                arrays['physical_pressure_pa'] = (arrays['relative_pressure_pa']+
                                                  self._pressure_reference['pressure'])
        if self._pressure_space == 'q1-p0':
            arrays['relative_pressure_q1_coefficients_pa'] = arrays.pop('relative_pressure_pa')
            arrays['relative_pressure_cell_coefficients_pa'] = convert(
                conservative3d.cell_coefficients(mesh, p), stress_scale, 'cell pressure coefficients')
            arrays['relative_pressure_q_pa'] = convert(values['pressure_q']+datum['mean'], stress_scale, 'pressure quadrature')
            if self._physical:
                arrays['physical_pressure_q1_coefficients_pa'] = arrays.pop('physical_pressure_pa')
                qp = arrays['relative_pressure_q_pa'].copy()
                if self._pressure_reference is not None:
                    qp += np.einsum('qa,ea->eq', mesh._shape_p,
                        self._pressure_reference['pressure'][mesh.pressure_cells])
                arrays['physical_pressure_q_pa'] = qp
                if hydro is None:
                    arrays['full_cauchy_stress_q_pa'] = arrays['extra_plus_viscous_stress_pa']-qp[..., None, None]*np.eye(3)
        elif self._pressure_space == 'p1-disc':
            coeffs = p.reshape(mesh.nc, 4).copy()
            coeffs[:, 0] += datum['mean']
            arrays['relative_pressure_p1_coefficients_pa'] = convert(
                coeffs, stress_scale, 'p1-disc pressure coefficients')
            arrays['relative_pressure_q_pa'] = convert(
                values['pressure_q']+datum['mean'], stress_scale, 'pressure quadrature')
            if self._physical:
                if self._pressure_reference is None and hydro is None:
                    arrays['physical_pressure_p1_coefficients_pa'] = arrays['relative_pressure_p1_coefficients_pa']
                qp = arrays['relative_pressure_q_pa'].copy()
                if self._pressure_reference is not None:
                    qp += np.einsum('qa,ea->eq', mesh._shape_p,
                        self._pressure_reference['pressure'][mesh.pressure_cells])
                arrays['physical_pressure_q_pa'] = qp
                if hydro is None:
                    arrays['full_cauchy_stress_q_pa'] = (
                        arrays['extra_plus_viscous_stress_pa']-qp[..., None, None]*np.eye(3))
        if hydro is not None:
            arrays['analytic_hydrostatic_pressure_pa'] = hydro['lift'].array('pressure_pa')
            arrays['analytic_hydrostatic_pressure_q_pa'] = hydro['lift'].array('pressure_q_pa')
            if self._physical:
                if self._pressure_space in ('q1-p0', 'p1-disc'):
                    qpressure = arrays['physical_pressure_q_pa']
                else:
                    qpressure = convert(values['pressure_q']+datum['mean'], stress_scale, 'pressure quadrature')
                    if self._pressure_reference is not None:
                        qpressure += np.einsum('qa,ea->eq', mesh._shape_p,
                            self._pressure_reference['pressure'][mesh.pressure_cells])
                arrays['physical_pressure_q_pa'] = qpressure+arrays['analytic_hydrostatic_pressure_q_pa']
                if self._pressure_space == 'q1':
                    arrays['physical_pressure_pa'] = arrays['physical_pressure_pa']+arrays['analytic_hydrostatic_pressure_pa']
                arrays['full_cauchy_stress_q_pa'] = (arrays['extra_plus_viscous_stress_pa']-
                    arrays['physical_pressure_q_pa'][..., None, None]*np.eye(3))
            reaction_h = convert(hydro['reaction'].reshape(-1, 3), force_scale, 'analytic reference reaction')
            arrays['analytic_hydrostatic_velocity_constraint_reaction_n'] = reaction_h
            arrays['velocity_constraint_reaction_n'] = arrays['velocity_constraint_reaction_n']+reaction_h
            arrays['natural_boundary_force_n'] = arrays['natural_boundary_force_n']+convert(
                hydro['natural'].reshape(-1, 3), force_scale, 'analytic natural force')
            arrays['analytic_hydrostatic_weak_body_force_n'] = convert(hydro['body'].reshape(-1, 3), force_scale, 'analytic weak body')
            arrays['analytic_hydrostatic_sampled_body_force_n'] = convert(hydro['sampled_body'].reshape(-1, 3), force_scale, 'analytic sampled body')
            arrays['analytic_hydrostatic_body_quadrature_difference_n'] = convert(
                (hydro['body']-hydro['sampled_body']).reshape(-1, 3), force_scale, 'analytic body quadrature difference')
        if self._pressure_reference is not None:
            reference = self._pressure_reference
            arrays['pressure_reference_pa'] = reference['pressure']
            reference_reaction = convert(reference['reaction'].reshape(-1, 3), force_scale,
                                         'reference pressure reaction')
            arrays['reference_velocity_constraint_reaction_n'] = reference_reaction
            arrays['full_velocity_constraint_reaction_n'] = (
                arrays['velocity_constraint_reaction_n']+reference_reaction)
            arrays['reference_weak_body_force_n'] = convert(reference['body'].reshape(-1, 3), force_scale,
                                                           'reference weak body')
            arrays['reference_natural_boundary_force_n'] = convert(reference['natural'].reshape(-1, 3),
                                                                   force_scale, 'reference natural force')
            if hydro is not None:
                arrays['full_natural_boundary_force_n'] = (arrays['natural_boundary_force_n']+
                    arrays['reference_natural_boundary_force_n'])
        powers = {name:float(convert(a,power_scale,name)) for name,a in dict(
            viscous_dissipation=viscous_power,extra_stress_work=extra_power,
            pressure_work=pressure_power,body_work=body_power,
            prescribed_traction_work=natural_power,velocity_constraint_work=reaction_power).items()}
        hydro_work = None
        if hydro is not None:
            hydro_work = {key: float(convert(value, power_scale, key)) for key, value in dict(
                pressure_work=-float(np.sum(hydro['pressure']*div*weights)),
                body_work=float(u.ravel()@hydro['body']),
                prescribed_traction_work=float(u.ravel()@hydro['natural']),
                velocity_constraint_work=float(u.ravel()@hydro['reaction']),
                sampled_body_quadrature_difference=float(u.ravel()@(hydro['body']-hydro['sampled_body']))).items()}
        raw_divergence = None if products is None else products.pop('raw_divergence', None)
        if raw_divergence is None:
            raw_divergence = self._B@u.ravel()
        div_weights = (conservative3d.p1_disc_l1_weights(mesh)
                       if self._pressure_space == 'p1-disc' else self._pw)
        weak_divergence_max = float(np.max(np.abs(raw_divergence)/div_weights))
        del raw_divergence
        data = dict(schema='atlas.regional3d-snapshot.v1', plan_id=self.plan_id,
            plan=self._definition, request=metadata, physical_pressure_defined=self._physical,
            numerical_pressure_gauge='volume-weighted mean' if self._gauge else 'natural traction',
            velocity_dofs=3*mesh.nv, pressure_dofs=self._pressure_dofs,
            weak_divergence_max=weak_divergence_max,
            quadrature_divergence_l2=float(np.sqrt(np.sum(div*div*weights))),
            linear_relative_residual=error['linear'],momentum_backward_error=error['momentum'],
            continuity_backward_error=error['continuity'],linear_refinements=error['refinements'],
            work_relative_residual=work_relative,
            krylov_iterations=count,power_w=powers, scientific_acceptance=False,
            scope='same-time regional mechanical solve; no material/history advancement or boundary birth')
        if self._pressure_space == 'q1-p0':
            data['pressure_field_support'] = dict(
                relative_pressure_q1_coefficients_pa='continuous Q1 coefficient, not complete pressure',
                relative_pressure_cell_coefficients_pa='cellwise discontinuous coefficient; final cell zero',
                relative_pressure_q_pa='complete Q1+P0 at cell 27-point Gauss rule',
                physical_pressure_q_pa='complete physical pressure at cell 27-point Gauss rule')
            data['field_support'] = 'explicit Q2 nodal velocity; cell 27-point Gauss full pressure/stress; pressure_field_support distinguishes coefficients'
        elif self._pressure_space == 'p1-disc':
            support = dict(
                relative_pressure_p1_coefficients_pa='cellwise discontinuous {1, xi, eta, zeta} coefficients',
                relative_pressure_q_pa='complete P1^disc at cell 27-point Gauss rule')
            if self._physical:
                if self._pressure_reference is None and hydro is None:
                    support['physical_pressure_p1_coefficients_pa'] = 'cellwise discontinuous physical {1, xi, eta, zeta} coefficients'
                support['physical_pressure_q_pa'] = 'complete physical pressure at cell 27-point Gauss rule'
            data['pressure_field_support'] = support
            data['field_support'] = 'explicit Q2 nodal velocity; cell 27-point Gauss full pressure/stress; pressure_field_support distinguishes coefficients'
        if hydro_work is not None:
            data['analytic_hydrostatic_work_w'] = hydro_work
            data['analytic_augmented_power_w'] = {k: v+hydro_work.get(k, 0.) for k, v in powers.items()}
            data['analytic_hydrostatic_rule'] = ('known continuum gradient removed before discretisation; '
                'full pressure, trace and weak body restored; sampled/weak body quadrature difference explicit')
        if coupling_arrays is not None:
            arrays.update(coupling_arrays)
            data = json.loads(_json(data))
        return RegionalMechanicalSnapshot(data,arrays)

    def close(self):
        if getattr(self,'_closed',True):
            return
        self._closed = True
        if self._mg is not None:
            self._stats['preconditioner_applications'] = self._mg.applications
        self._factor = self._P = self._K = self._A = self._B = self._Bf = None
        self._pressure_mass = self._Hw = None
        self._mesh = self._latest = self._mode_cache = self._mg = self._shared = None
        self._context = None
        for guard in reversed(self._reservations):
            guard.__exit__(None,None,None)
        self._reservations.clear()

    def __enter__(self):
        self._verify()
        return self

    def __exit__(self,*_):
        self.close()
