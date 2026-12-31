"""Matrix-free Q2 Stokes operator and hybrid geometric multigrid for 3D regions.

SPDX-License-Identifier: AGPL-3.0-only

Serves only the explicitly selected ``method='multigrid'`` of
``regional_execution3d.PreparedRegionalStokes3D``. The discrete equations are
those of ``regional_elements3d.TaylorHoodBox``: the same Q2/Q1 spaces, 27-point
Gauss rule, quadrature-point viscosity, full symmetric-gradient form and
``B = -integral q div(u)``. A divergence matrix from ``conservative3d.enrich``
adds its cell pressures. Nothing here changes a coefficient or a gate.

* Operator. Every brick of the regular mesh shares one reference gradient
  table, so ``A u + B^T p`` is two dense products per application: gather each
  element's 27 nodes by strided slicing, form ``2 eta D(u) - p I`` at the Gauss
  points and scatter back. The Q2 velocity matrix (about 183 nonzeros per row)
  is never stored.
* Gate products. The acceptance gates use ``|A|`` with ASSEMBLED entries, which
  can be smaller than the sum of element magnitudes. They are regenerated one
  node offset at a time (sum over elements first, then the absolute value), so
  every gate scale is the assembled one without retaining the matrix.
* Preconditioner. Upper block-triangular: an exact sparse factorisation of the
  1/eta-weighted pressure mass approximates the Schur complement (cell
  pressures are eliminated exactly, which keeps the Q1 pattern), then one
  V-cycle approximates the velocity block. The cycle p-coarsens Q2 to Q1 on the
  same bricks (the Galerkin product is exactly Q1 assembly with the fine Gauss
  points and viscosities), h-coarsens Q1 on nested tensor grids with Galerkin
  operators and factors the coarsest level. Chebyshev-Jacobi smoothing uses a
  Lanczos estimate frozen at preparation, so the preconditioner is linear.
* Krylov. Flexible GMRES with deflated restarting (harmonic Ritz vectors),
  stopping only on the recomputed true residual ``||b - K x||_2 <= rtol ||b||_2``.

The caller owns resource admission, identity, scaling, gauges and acceptance.
"""
from __future__ import annotations

import numpy as np
from numba import njit
from scipy import sparse
from scipy.linalg import eig, lstsq, norm as scipy_norm
from scipy.sparse.linalg import splu

from . import conservative3d
from atlas_tectonics.integration.resources import check_event_or_callable

# Fixed numerical settings; the caller records them in its plan identity.
SETTINGS = dict(operator='matrix-free Q2 (shared reference gradients), assembled-entry gate products',
                block='upper triangular', schur='sparse LU of the 1/eta-weighted Q1 pressure mass',
                cycle='V(1,1): Q2 -> Q1 (same bricks) -> nested Q1 Galerkin levels -> sparse LU',
                smoother='Chebyshev-Jacobi', chebyshev_degree=4, smoothing_range=15.,
                lanczos_steps=10, eigen_safety=1.2, coarse_dofs=3000,
                krylov='FGMRES with deflated restarting', restart=60, deflation=20,
                # Aimed-for relative residual, stricter than the plan's 1e-11:
                # SciPy's left-preconditioned GMRES reference overshoots its own
                # target by one to two orders of magnitude, and stopping at 1e-11
                # gave larger forward errors and more refinement solves. Where
                # 1e-13 lies below a system's binary64 residual floor, the solve
                # stops at the floor and counts as converged only if the true
                # residual meets the plan's 1e-11, the reference's own target.
                krylov_rtol=1e-13,
                # First try at a correction that only has to bring a gate inside its limit.
                refinement_rtol=1e-4, refinement_iterations=180)
# Recorded instead of SETTINGS['schur'] when the pressure space has cell pressures.
CELL_PRESSURE_SCHUR = ('sparse LU of the 1/eta-weighted Q1 pressure mass after exact elimination '
                       'of the cell pressures')
P1_DISC_SCHUR = 'exact block-diagonal 4x4 Cholesky of the 1/eta-weighted discontinuous P1 pressure mass'


def _check(cancel):
    check_event_or_callable(cancel, '3D multigrid preparation cancelled')


def _nbytes(*arrays):
    total = 0
    for a in arrays:
        if a is None:
            continue
        if sparse.issparse(a):
            total += a.data.nbytes+a.indices.nbytes+a.indptr.nbytes
        else:
            total += a.nbytes
    return total


def _grid(shape):
    return np.indices(shape).reshape(3, -1).T


# Element-local offsets retain the original lexicographic traversal.
_LOCAL8 = tuple((a, int(i), int(j), int(k)) for a, (i, j, k) in enumerate(_grid((2, 2, 2))))
_OFFSETS27 = _grid((3, 3, 3)).astype(np.int64)


def _gather_p(cells, nodal, out):
    nx, ny, nz = cells
    for a, i, j, k in _LOCAL8:
        out[a] = nodal[i:i+nx, j:j+ny, k:k+nz]
    return out.reshape(8, -1)


def _scatter_p(cells, local, nodal):
    nx, ny, nz = cells
    local = local.reshape(8, nx, ny, nz)
    for a, i, j, k in _LOCAL8:
        nodal[i:i+nx, j:j+ny, k:k+nz] += local[a]
    return nodal


@njit(nogil=True, fastmath=False, cache=False)
def _gather27(V, local, offsets):
    """Copy node-major input directly into the component-major element buffer."""
    nx, ny, nz = local.shape[2], local.shape[3], local.shape[4]
    for a in range(27):
        i, j, k = offsets[a, 0], offsets[a, 1], offsets[a, 2]
        for x in range(nx):
            for y in range(ny):
                for z in range(nz):
                    local[a, 0, x, y, z] = V[i+2*x, j+2*y, k+2*z, 0]
                    local[a, 1, x, y, z] = V[i+2*x, j+2*y, k+2*z, 1]
                    local[a, 2, x, y, z] = V[i+2*x, j+2*y, k+2*z, 2]


@njit(nogil=True, fastmath=False, cache=False)
def _symmetric_stress(G, etaw, pq, with_pressure, S):
    """Same separate sum, multiplication and pressure subtraction as NumPy."""
    nq, nc = G.shape[0], G.shape[3]
    for q in range(nq):
        for a in range(3):
            for b in range(3):
                if with_pressure and a == b:
                    for e in range(nc):
                        s = (G[q, a, b, e]+G[q, b, a, e])*etaw[q, e]
                        S[q, a, b, e] = s-pq[q, e]
                else:
                    for e in range(nc):
                        S[q, a, b, e] = (G[q, a, b, e]+G[q, b, a, e])*etaw[q, e]


@njit(nogil=True, fastmath=False, cache=False)
def _scatter27(values, offsets, out):
    """Add to node-major output in exactly the original local-node order."""
    for x in range(out.shape[0]):
        for y in range(out.shape[1]):
            for z in range(out.shape[2]):
                out[x, y, z, 0] = 0.
                out[x, y, z, 1] = 0.
                out[x, y, z, 2] = 0.
    nx, ny, nz = values.shape[2], values.shape[3], values.shape[4]
    for a in range(27):
        i, j, k = offsets[a, 0], offsets[a, 1], offsets[a, 2]
        for x in range(nx):
            for y in range(ny):
                for z in range(nz):
                    for c in range(3):
                        out[i+2*x, j+2*y, k+2*z, c] += values[a, c, x, y, z]


@njit(nogil=True, fastmath=False, cache=False)
def _chebyshev_step(rhs, y, inverse, residual_scale, direction_scale, direction, x):
    """Fuse passes without changing the rounding order of any entry."""
    for t in range(x.shape[0]):
        r = rhs[t]-y[t]
        r = inverse[t]*r
        r = r*residual_scale
        d = direction[t]*direction_scale
        d = d+r
        direction[t] = d
        x[t] = x[t]+d


def _retained_extra_bytes(cells):
    """Bounds for the retained gradient/gather and CSR transpose additions.

    A pressure node reaches at most five Q2 nodes per axis (three at either
    boundary), giving 3*prod(5*n+1) entries of B. Each Q1 interpolation row
    has at most eight entries per component. A coarsening reduces node count
    by at least 1/4, so the sum of fine grids is bounded by four initial grids;
    1200 bytes per initial pressure node covers entries and CSR row pointers.
    Counts assume float64 data and int32 CSR indices, as the admitted mesh does.
    """
    cells = tuple(int(n) for n in cells)
    nc = int(np.prod(cells)); nv = int(np.prod([2*n+1 for n in cells]))
    nq = int(np.prod([n+1 for n in cells]))
    buffers = 8*(81*3+8)*nc
    transposes = 36*int(np.prod([5*n+1 for n in cells]))+12*nv+4+1200*nq
    return buffers, transposes


def projected_bytes(cells):
    """Upper bounds (bytes) admitted before a multigrid plan is built.

    ``structure``: mesh tables, divergence matrix and its free CSR transpose,
    masks, the Q1 pattern, transfers and their CSR transposes, retained element
    buffers, viscosity-weighted tables, the Q1 and Galerkin level matrices
    (at most 27 coupled nodes per row) and the pressure mass. ``work``: the
    Krylov basis (2*restart+1 vectors), element and stencil-plane transients,
    level vectors, the right-hand side and the published result envelope.
    Factors are admitted separately by ``factor_allowance``. These are
    accounting bounds, not an operating-system RSS guarantee. The fixed 56 MiB
    of work covers allocator and temporary slack: without it, measured
    solver-attributable peak private memory exceeded the total admitted bytes
    by up to 30 MB at 8-10 cells per axis (Windows scratch measurement).
    """
    cells = np.asarray(cells)
    nc = int(np.prod(cells)); nv = int(np.prod(2*cells+1)); nq = int(np.prod(cells+1))
    unknowns = 3*nv+nq+1
    structure = 12*1024**2+111*nv+20059*nq+1984*nc
    work = 56*1024**2+8*unknowns*(2*SETTINGS['restart']+31)+37592*nc+730*nv
    buffers, transposes = _retained_extra_bytes(cells)
    structure += buffers+transposes
    # Conversion can hold the unsliced CSR transpose beside its retained free
    # rows. Reserve this before allocation, as well as counting retained bytes.
    work += transposes
    return dict(structure=structure, work=work)


def _spd_factor(matrix):
    """Sparse LU of a symmetric positive-definite matrix with diagonal pivots.

    Symmetric ordering without row interchanges keeps the fill structural (the
    same for any positive viscosity field), so the admitted allowance holds.
    """
    return splu(matrix.tocsc(), permc_spec='MMD_AT_PLUS_A', diag_pivot_thresh=0.,
                options=dict(SymmetricMode=True))


def factor_allowance(geometry):
    """Admitted bytes for the coarse and pressure-mass factors (checked after).

    Structural fill bounds: at most about 30 n^(4/3) and 26 n^(4/3) entries were
    measured for the coarse and pressure-mass factors over 2-24 cells per axis,
    three boundary patterns and flat boxes; 66.6 and 48 n^(4/3) are admitted.
    Each bound is charged for native LU storage, including initial allocation
    at fill 30 of the input pattern, growth storage and per-unknown work.
    Q1/Galerkin velocity rows couple at most 27 nodes with three components;
    pressure-mass rows couple at most 27 nodes. These conservative structural
    counts keep preflight identical without assembling either matrix.
    """
    coarse = len(geometry.levels[-1]['free']) if geometry.levels else len(geometry.free1)
    coarse_entries = min(coarse*(coarse+1), int(288*(coarse/3)**(4/3)))
    pressure = (128*geometry.nc if geometry.pressure_space == 'p1-disc'
                else pressure_mass_allowance(geometry.np))
    return 1024**2+_native_factor_bytes(coarse, min(coarse*coarse, 81*coarse), coarse_entries)+pressure


def pressure_mass_allowance(np_):
    """Admitted bytes for the pressure-mass factor alone (see factor_allowance)."""
    return _native_factor_bytes(np_, min(np_*np_, 27*np_), min(np_*(np_+1), int(48*np_**(4/3))))


def _native_factor_bytes(n, input_nnz, factor_nnz):
    """Native LU allocation model, not the size of exported CSC factors.

    As in the assembled 3D route, initial float64/int32 working arrays cost
    24*30 bytes per input entry. Factor growth reserves 24 bytes per realised
    stored entry; 1024 bytes per unknown covers permutations, supernodes and
    work. Source/runtime binding and the realised check still apply; this is
    an accounting envelope, not an allocator/RSS guarantee.
    """
    return max(720*input_nnz, 24*factor_nnz)+1024*n


def _node_mask(shape, pattern):
    """Constrained (node, component) mask of a tensor node grid, node-major."""
    index = _grid(shape)
    mask = np.zeros((len(index), 3), dtype=bool)
    for side, kinds in pattern.items():
        axis = 'xyz'.index(side[0])
        on = index[:, axis] == (0 if side[1] == '0' else shape[axis]-1)
        for component, kind in enumerate(kinds):
            if kind == 'velocity':
                mask[on, component] = True
    return mask.ravel()


def _coarse_line(coords):
    """Every other node plus the last one, and linear interpolation to the fine line."""
    n = len(coords)-1
    keep = np.arange(0, n+1, 2)
    if keep[-1] != n:
        keep = np.append(keep, n)
    rows, cols, values = [], [], []
    for i in range(n+1):
        j = int(np.searchsorted(keep, i))
        if j < len(keep) and keep[j] == i:
            rows.append(i); cols.append(j); values.append(1.)
        else:
            left, right = keep[j-1], keep[j]
            t = (coords[i]-coords[left])/(coords[right]-coords[left])
            rows += [i, i]; cols += [j-1, j]; values += [1.-t, t]
    return keep, sparse.csr_matrix((values, (rows, cols)), shape=(n+1, len(keep)))


def _stencil_offsets(local, kernel):
    """Group element-local node pairs by their global node offset.

    ``kernel[q, la, i, lb, j]`` is the per-point element form. For each offset
    ``d = lb - la`` the returned table stacks every local pair with that offset,
    so one product with (eta*w) gives all element contributions to that
    stencil plane.
    """
    nodes = _grid((local,)*3)
    difference = nodes[None, :, :]-nodes[:, None, :]                   # [a, b] = lb - la
    table = []
    span = local-1
    for d in _grid((2*span+1,)*3)-span:
        la, lb = np.nonzero(np.all(difference == d, axis=-1))
        blocks = np.moveaxis(kernel[:, la, :, lb, :], 0, 1)              # (q, pair, i, j)
        table.append((tuple(int(x) for x in d), nodes[la], np.ascontiguousarray(blocks.reshape(kernel.shape[0], -1))))
    return table


def _shift(shape, d):
    """Row and column slices of a node grid for the coupling i -> i + d."""
    rows = tuple(slice(max(0, -o), n-max(0, o)) for n, o in zip(shape, d))
    cols = tuple(slice(max(0, -o)+o, n-max(0, o)+o) for n, o in zip(shape, d))
    return rows, cols


class PressureMass:
    """Exact inverse of the 1/eta-weighted pressure mass; cell pressures, if any, are eliminated first.

    Not thread-safe: the cell and gather buffers are reused between solves.
    """
    def __init__(self, weights, shape_p, eta, cells, rows, cols, enriched, gather=None):
        self._cells, self._shape = tuple(cells), tuple(n+1 for n in cells)
        n = int(np.prod(self._shape))
        local = np.einsum('eq,qa,qb->eab', weights[None, :]/eta, shape_p, shape_p)
        self._ratio = self._inverse = self._cell = self._gather = None
        self._owns_gather = False
        if enriched:
            # The Q1 functions sum to one, so row sums couple them to the cell pressures.
            # The last cell has no pressure of its own: its Q1 mass stays whole.
            # Preconditioner only: outer residuals decide convergence at extreme viscosity contrast.
            coupling = local.sum(axis=2)
            inverse = 1/coupling.sum(axis=1)
            ratio = coupling*inverse[:, None]
            ratio[-1] = 0.
            local -= ratio[:, :, None]*coupling[:, None, :]
            self._ratio, self._inverse = np.ascontiguousarray(ratio.T), inverse
            self._cell = np.zeros(len(inverse))
            if gather is None:
                self._gather, self._owns_gather = np.empty((8, *self._cells)), True
            else:
                self._gather = gather
        mass = sparse.coo_matrix((local.ravel(), (rows, cols)), shape=(n, n)).tocsc()
        self.matrix_nnz = mass.nnz
        self.factor = _spd_factor(mass)
        self.factor_bytes = _native_factor_bytes(n, self.matrix_nnz, self.factor.nnz)

    def nbytes(self):
        return _nbytes(self._ratio, self._inverse, self._cell,
                       self._gather if self._owns_gather else None)

    def solve(self, r):
        if self._cell is None:
            return self.factor.solve(r)
        cell, n = self._cell, self.factor.shape[0]
        cell[:-1] = r[n:]
        rq = _scatter_p(self._cells, -self._ratio*cell, r[:n].reshape(self._shape).copy())
        zq = self.factor.solve(rq.ravel())
        gathered = _gather_p(self._cells, zq.reshape(self._shape), self._gather)
        zc = cell*self._inverse-np.sum(self._ratio*gathered, axis=0)
        return np.r_[zq, zc[:-1]]


class StructuredGeometry:
    """Viscosity-independent structure, shareable by plans with equal geometry.

    Holds reference tables, masks, the divergence matrix, the Q1 sparsity
    pattern, nested transfer operators and the pressure-mass pattern. It keeps
    no viscosity or solution data, so a changed-coefficient plan may reuse it.
    """
    def __init__(self, mesh, pattern, fixed, free, B, cancel=None, weights=None, pressure_space='q1'):
        _check(cancel)
        self.cells = tuple(mesh.cells)
        self.nc, self.nv, self.np = mesh.nc, mesh.nv, mesh.np
        self.vshape = tuple(2*n+1 for n in self.cells)
        self.pshape = tuple(n+1 for n in self.cells)
        self.pattern = {k: tuple(v) for k, v in pattern.items()}
        self.fixed, self.free = fixed, free
        self.B = B
        self.pressure_space = pressure_space
        self.pressures = B.shape[0]         # Q1 nodes, then every cell but the last if enriched
        # CSR retains the pressure-index summation order of the former CSC
        # product, while avoiding a full velocity result before free-row gather.
        self.Bt_free = B.T.tocsr()[free]
        self.weights = np.asarray(mesh.quadrature_weights)
        g = np.asarray(mesh._grad_v)                                       # (q, a, d)
        self.gmat = np.ascontiguousarray(g.transpose(0, 2, 1).reshape(81, 27))
        self.gmat_t = np.ascontiguousarray(self.gmat.T)
        self.shape_p = np.asarray(mesh._shape_p)                           # (q, 8)
        self.shape_v = np.asarray(mesh._shape_v)
        kernel = np.asarray(mesh._kernel).reshape(27, 27, 3, 27, 3)
        self.kernel_diagonal = np.ascontiguousarray(np.einsum('qaiai->qai', kernel).reshape(27, 81))
        # Q2 tables are stored transposed: (pairs*9, 27) @ (27, nc) gives
        # component-major element blocks for the gate products.
        self.q2_offsets = [(d, nodes, np.ascontiguousarray(blocks.T)) for d, nodes, blocks in _stencil_offsets(3, kernel)]
        # Element-local Q1 -> Q2 interpolation: Q2 node positions 0, 1/2, 1.
        values = np.array([[1., 0.], [.5, .5], [0., 1.]])
        local27, local8 = _grid((3, 3, 3)), _grid((2, 2, 2))
        interp = (values[local27[:, 0]][:, local8[:, 0]]*values[local27[:, 1]][:, local8[:, 1]]
                  * values[local27[:, 2]][:, local8[:, 2]])                # (27, 8)
        q1_kernel = np.einsum('ap,qaibj,bs->qpisj', interp, kernel, interp)  # exact Galerkin form
        self.q1_offsets = _stencil_offsets(2, q1_kernel)
        # Q1 velocity level on the same bricks and its CSR pattern.
        fixed1 = _node_mask(self.pshape, pattern)
        self.free1 = np.flatnonzero(~fixed1)
        self._q1_pattern()
        _check(cancel)
        # Nested Q1 levels: coarsen the axes with the smallest spacing first.
        spacing = np.asarray(mesh._spacing)
        coords = [np.arange(n+1)*h for n, h in zip(self.cells, spacing)]
        self.levels = []
        shape, free_fine = self.pshape, self.free1
        while len(free_fine) > SETTINGS['coarse_dofs']:
            _check(cancel)
            widths = [float(np.max(np.diff(c))) if len(c) > 1 else np.inf for c in coords]
            smallest = min(widths)
            lines, keeps = [], []
            for axis in range(3):
                n = len(coords[axis])-1
                if n >= 2 and widths[axis] < 2*smallest*(1-1e-12):
                    keep, line = _coarse_line(coords[axis])
                else:
                    keep, line = np.arange(n+1), sparse.identity(n+1, format='csr')
                keeps.append(keep); lines.append(line)
            coarse_shape = tuple(len(k) for k in keeps)
            if coarse_shape == shape:
                break
            free_coarse = np.flatnonzero(~_node_mask(coarse_shape, pattern))
            if len(free_coarse) == 0:
                break
            nodes = sparse.kron(sparse.kron(lines[0], lines[1]), lines[2], format='csr')
            prolong = sparse.kron(nodes, sparse.identity(3), format='csr')[free_fine][:, free_coarse].tocsr()
            self.levels.append(dict(shape=coarse_shape, free=free_coarse, prolong=prolong,
                                    restrict=prolong.T.tocsr()))
            shape, free_fine = coarse_shape, free_coarse
            coords = [c[k] for c, k in zip(coords, keeps)]
        # Pressure-mass pattern (element pressure nodes; unused for block-diagonal p1-disc).
        if pressure_space == 'p1-disc':
            self.mass_rows = self.mass_cols = None
        else:
            cells = np.asarray(mesh.pressure_cells)
            self.mass_rows = np.repeat(cells, 8, axis=1).ravel()
            self.mass_cols = np.tile(cells, (1, 8)).ravel()
        # Weights of the pressure mean; the caller's, which must cover any cell pressures.
        self.w = mesh._pressure_weights/np.sum(mesh._pressure_weights) if weights is None else weights

    def _q1_pattern(self):
        shape = self.pshape
        ids = np.arange(int(np.prod(shape))).reshape(shape)
        offsets = [tuple(int(x) for x in d) for d in _grid((3, 3, 3))-1]
        cols = np.full((*shape, 27), -1, dtype=np.int64)
        for t, d in enumerate(offsets):
            rows, source = _shift(shape, d)
            cols[rows+(t,)] = ids[source]
        valid = cols >= 0                                                   # (S, 27)
        entry = np.broadcast_to(valid[..., None, :, None], (*shape, 3, 27, 3))
        index = 3*cols[..., None, :, None]+np.arange(3)
        index = np.broadcast_to(index, (*shape, 3, 27, 3))[entry]
        counts = np.repeat(3*valid.reshape(-1, 27).sum(axis=1), 3)
        self.q1_indptr = np.concatenate(([0], np.cumsum(counts))).astype(np.int32)
        self.q1_indices = index.astype(np.int32)
        self.q1_entry = np.ascontiguousarray(entry)
        self.q1_offset_order = {d: t for t, d in enumerate(offsets)}

    def nbytes(self):
        """Retained bytes, including the (shared) divergence matrix."""
        levels = sum(_nbytes(level['prolong'], level['restrict'], level['free']) for level in self.levels)
        tables = sum(t[2].nbytes+t[1].nbytes for t in self.q2_offsets+self.q1_offsets)
        return (levels+tables+_nbytes(self.B, self.Bt_free, self.free1, self.q1_indptr, self.q1_indices, self.q1_entry,
                                      self.mass_rows, self.mass_cols, self.gmat, self.gmat_t,
                                      self.kernel_diagonal, self.w))


class MultigridStokes:
    """Viscosity-dependent operator, gate products and linear preconditioner.

    Not thread-safe: element buffers are reused between applications; the owning
    plan is single-owner and non-reentrant.
    """
    def __init__(self, geometry, viscosity, cancel=None):
        g = self.geometry = geometry
        _check(cancel)
        eta = np.asarray(viscosity, dtype=float)
        nx, ny, nz = g.cells
        self._etaw = np.ascontiguousarray(eta*g.weights[None, :])          # (nc, 27)
        self._etaw_q = np.ascontiguousarray(self._etaw.T)                  # (27, nc)
        self._local = np.empty((27, 3, nx, ny, nz))                        # element buffers
        self._stress = np.empty((27, 3, 3, g.nc))
        self._gradient = np.empty((81, 3*g.nc))
        self._pgather = None if g.pressure_space == 'p1-disc' else np.empty((8, nx, ny, nz))
        self._rowsum = None
        self.applications = 0
        # The fine level works on full-length vectors held at zero on constrained
        # components, so no free-index copy is made per application.
        self._mask = np.ones(3*g.nv)
        self._mask[g.fixed] = 0.
        diagonal = self._diagonal()
        free_diagonal = diagonal[g.free]
        inverse = np.zeros(3*g.nv)
        inverse[g.free] = 1/free_diagonal
        # Level 1: Q1 on the same bricks (exact Galerkin product of the fine form).
        _check(cancel)
        A1 = sparse.csr_matrix((self._assemble_q1(cancel), g.q1_indices, g.q1_indptr),
                               shape=(3*int(np.prod(g.pshape)),)*2)
        matrices = [A1[g.free1][:, g.free1].tocsr()]
        del A1
        for level in g.levels:
            _check(cancel)
            P = level['prolong']
            matrices.append((P.T@(matrices[-1]@P)).tocsr())
        self.matrices = matrices
        # Smoothers: frozen Lanczos estimates of lambda_max(D^-1 A).
        self.smoothers = [self._chebyshev(self._apply_fine, inverse, self._mask, cancel)]
        for M in matrices[:-1]:
            _check(cancel)
            d = M.diagonal()
            self.smoothers.append(self._chebyshev(M.__matmul__, 1/d, None, cancel))
        _check(cancel)
        self.coarse = _spd_factor(matrices[-1])
        # Schur approximation: 1/eta-weighted pressure mass, exactly factored.
        _check(cancel)
        if g.pressure_space == 'p1-disc':
            self.pressure_mass = conservative3d.P1DiscMass(g.weights, eta)
        else:
            self.pressure_mass = PressureMass(g.weights, g.shape_p, eta, g.cells, g.mass_rows, g.mass_cols,
                                              g.pressures > g.np, gather=self._pgather)
        self.Sw = self.pressure_mass.solve(g.w)
        self.wSw = float(g.w@self.Sw)

    # ------------------------------------------------------------ structure
    def factor_bytes(self):
        # Count native initial allocation as well as realised fill, without
        # exporting L/U (SciPy would retain those additional CSC copies).
        return (1024**2+_native_factor_bytes(self.coarse.shape[0], self.matrices[-1].nnz, self.coarse.nnz)
                + self.pressure_mass.factor_bytes)

    def structure_bytes(self):
        """Retained non-factor bytes of the geometry and these operators."""
        # The |A| row-sum cache is created on first use; count it now.
        return (self.geometry.nbytes()+_nbytes(self._etaw, self._etaw_q, self._local, self._stress, self._mask,
                                               self._gradient, self._pgather, self.Sw)
                + self.pressure_mass.nbytes()
                + sum(_nbytes(smoother[1]) for smoother in self.smoothers)
                + 8*3*self.geometry.nv+sum(_nbytes(M) for M in self.matrices))

    def levels(self):
        return [len(self.geometry.free)]+[M.shape[0] for M in self.matrices]

    # ------------------------------------------------------------ element kernels
    def _gather_p(self, P):
        return _gather_p(self.geometry.cells, P, self._pgather)

    def _scatter_p(self, local, P):
        return _scatter_p(self.geometry.cells, local, P)

    def apply(self, velocity, pressure=None, divergence=False):
        """Matrix-free ``A u + B^T p`` (and ``B u``) for full node-major vectors."""
        g = self.geometry
        nc = g.nc
        nx, ny, nz = g.cells
        local = self._local
        _gather27(velocity.reshape(*g.vshape, 3), local, _OFFSETS27)
        gradient = np.matmul(g.gmat, local.reshape(27, 3*nc), out=self._gradient).reshape(27, 3, 3, nc)
        stress = self._stress
        if pressure is not None:
            if g.pressure_space == 'p1-disc':
                pq = conservative3d._P1_SHAPE@pressure.reshape(nc, 4).T
            else:
                pq = g.shape_p@self._gather_p(pressure[:g.np].reshape(g.pshape))  # (q, nc)
                if g.pressures > g.np:
                    pq[:, :-1] += pressure[g.np:]
            pq *= g.weights[:, None]
            _symmetric_stress(gradient, self._etaw_q, pq, True, stress)
        else:
            _symmetric_stress(gradient, self._etaw_q, self._etaw_q, False, stress)
        # Gathered velocities are no longer needed; reuse their element buffer.
        values = np.matmul(g.gmat_t, stress.reshape(81, 3*nc), out=local.reshape(27, 3*nc)).reshape(27, 3, nx, ny, nz)
        out = np.empty(3*g.nv)
        _scatter27(values, _OFFSETS27, out.reshape(*g.vshape, 3))
        if not divergence:
            return out
        div = np.einsum('qdde->qe', gradient)*g.weights[:, None]
        if g.pressure_space == 'p1-disc':
            return out, -(conservative3d._P1_SHAPE.T@div).T.ravel()
        p = np.zeros(g.pshape)
        self._scatter_p(-(g.shape_p.T@div), p)
        if g.pressures > g.np:
            return out, np.r_[p.ravel(), -div.sum(axis=0)[:-1]]
        return out, p.ravel()

    def _diagonal(self):
        g = self.geometry
        nx, ny, nz = g.cells
        local = (self._etaw@g.kernel_diagonal).reshape(nx, ny, nz, 27, 3)
        out = np.zeros((*g.vshape, 3))
        for a, (i, j, k) in enumerate(_grid((3, 3, 3))):
            out[i:i+2*nx:2, j:j+2*ny:2, k:k+2*nz:2] += local[:, :, :, a]
        return out.ravel()

    def _planes(self, table, shape, stride, cancel=None):
        """Yield (offset, assembled 3x3 blocks on the node grid) one offset at a time."""
        nx, ny, nz = self.geometry.cells
        plane = np.zeros((*shape, 3, 3))
        for d, nodes, blocks in table:
            _check(cancel)
            values = (self._etaw@blocks).reshape(nx, ny, nz, len(nodes), 3, 3)
            plane.fill(0.)
            for t, (i, j, k) in enumerate(nodes):
                plane[i:i+stride*nx:stride, j:j+stride*ny:stride, k:k+stride*nz:stride] += values[:, :, :, t]
            yield d, plane

    def products(self, u, v=None, signed=True, cancel=None):
        """``A u`` and ``|A| v`` with assembled entries; ``v`` defaults to ``|u|``.

        One node offset at a time, element contributions are summed into the
        assembled coupling (component-major, ``plane[a, b]`` couples component a
        of node i with component b of node i+d); only then is the magnitude taken.
        """
        g = self.geometry
        nx, ny, nz = g.cells
        U = np.ascontiguousarray(u.reshape(*g.vshape, 3).transpose(3, 0, 1, 2))
        V = np.abs(U) if v is None else np.ascontiguousarray(v.reshape(*g.vshape, 3).transpose(3, 0, 1, 2))
        out = np.zeros((3, *g.vshape)) if signed else None
        magnitude = np.zeros((3, *g.vshape))
        plane = np.zeros((3, 3, *g.vshape))
        scratch = np.empty(g.vshape)
        for d, nodes, blocks in g.q2_offsets:
            _check(cancel)
            values = (blocks@self._etaw_q).reshape(len(nodes), 3, 3, nx, ny, nz)
            plane.fill(0.)
            for t, (i, j, k) in enumerate(nodes):
                plane[:, :, i:i+2*nx:2, j:j+2*ny:2, k:k+2*nz:2] += values[t]
            rows, cols = _shift(g.vshape, d)
            part = scratch[rows]
            for a in range(3):
                for b in range(3):
                    coupling = plane[(a, b)+rows]
                    if signed:
                        np.multiply(coupling, U[(b,)+cols], out=part)
                        out[(a,)+rows] += part
                    np.abs(coupling, out=coupling)
                    np.multiply(coupling, V[(b,)+cols], out=part)
                    magnitude[(a,)+rows] += part
        magnitude = magnitude.transpose(1, 2, 3, 0).ravel()
        return (out.transpose(1, 2, 3, 0).ravel() if signed else None), magnitude

    def row_magnitudes(self):
        """Assembled row sums of |A| (all rows), computed once."""
        if self._rowsum is None:
            self._rowsum = self.products(np.ones(3*self.geometry.nv), signed=False)[1]
        return self._rowsum

    def _assemble_q1(self, cancel):
        g = self.geometry
        planes = np.zeros((27, *g.pshape, 3, 3))
        for d, plane in self._planes(g.q1_offsets, g.pshape, 1, cancel):
            planes[g.q1_offset_order[d]] = plane
        # Row (node, a) lists its offsets in lexicographic column order, then b.
        return np.moveaxis(planes, 0, -2)[g.q1_entry]

    # ------------------------------------------------------------ multigrid
    def _apply_fine(self, x):
        """A_ff on a full-length vector that is zero on constrained components."""
        y = self.apply(x)
        y *= self._mask
        return y

    def _chebyshev(self, apply, inverse, mask, cancel):
        n = len(inverse)
        scale = np.sqrt(inverse)
        v = np.cos(1.3*np.arange(n))+1.                     # deterministic start
        if mask is not None:
            v *= mask
        v /= np.linalg.norm(v)
        alpha, beta, previous, b = [], [], np.zeros(n), 0.
        for _ in range(min(SETTINGS['lanczos_steps'], n)):
            _check(cancel)
            w = scale*apply(scale*v)
            a = float(v@w)
            alpha.append(a)
            w = w-a*v-b*previous
            b = float(np.linalg.norm(w))
            if not b > 1e-14*abs(a):
                break
            beta.append(b)
            previous, v = v, w/b
        m = len(alpha)
        T = np.diag(alpha)+np.diag(beta[:m-1], 1)+np.diag(beta[:m-1], -1)
        upper = SETTINGS['eigen_safety']*float(np.max(np.linalg.eigvalsh(T)))
        return (apply, inverse, upper, upper/SETTINGS['smoothing_range'])

    @staticmethod
    def _smooth(smoother, rhs, x):
        apply, inverse, upper, lower = smoother
        theta, delta = (upper+lower)/2, (upper-lower)/2
        sigma = theta/delta
        rho = 1/sigma
        if x is None:
            direction = inverse*rhs
        else:
            direction = rhs-apply(x)
            np.multiply(inverse, direction, out=direction)
        direction /= theta
        x = direction.copy() if x is None else x+direction
        for _ in range(SETTINGS['chebyshev_degree']-1):
            following = 1/(2*sigma-rho)
            _chebyshev_step(rhs, apply(x), inverse, 2*following/delta, following*rho, direction, x)
            rho = following
        return x

    def _prolong(self, level, x):
        g = self.geometry
        if level > 0:
            return g.levels[level-1]['prolong']@x
        X = np.zeros(3*int(np.prod(g.pshape)))
        X[g.free1] = x
        X = X.reshape(*g.pshape, 3)
        for axis in range(3):
            X = np.moveaxis(X, axis, 0)
            Y = np.empty((2*X.shape[0]-1,)+X.shape[1:])
            Y[0::2] = X
            Y[1::2] = .5*(X[:-1]+X[1:])
            X = np.moveaxis(Y, 0, axis)
        # Coarse zeros on constrained faces interpolate to zeros there; the mask
        # only removes rounding-free structural zeros, it changes no value.
        return X.reshape(-1)*self._mask

    def _restrict(self, level, r):
        g = self.geometry
        if level > 0:
            return g.levels[level-1]['restrict']@r
        R = r.reshape(*g.vshape, 3)
        for axis in range(3):
            R = np.moveaxis(R, axis, 0)
            S = R[0::2].copy()
            S[:-1] += .5*R[1::2]
            S[1:] += .5*R[1::2]
            R = np.moveaxis(S, 0, axis)
        return R.reshape(-1)[g.free1]

    def _cycle(self, rhs, level):
        if level == len(self.smoothers):
            return self.coarse.solve(rhs)
        smoother = self.smoothers[level]
        x = self._smooth(smoother, rhs, None)
        coarse = self._cycle(self._restrict(level, rhs-smoother[0](x)), level+1)
        x = x+self._prolong(level, coarse)
        return self._smooth(smoother, rhs, x)

    def vcycle(self, rhs):
        """One V(1,1) cycle for A_ff on a free-component vector."""
        g = self.geometry
        full = np.zeros(3*g.nv)
        full[g.free] = rhs
        return self._cycle(full, 0)[g.free]

    # ------------------------------------------------------------ Stokes system
    def K(self, x, gauge):
        """[A_ff B_f^T 0; B_f 0 w; 0 w^T 0] x for x = (free velocity, pressure[, multiplier])."""
        g = self.geometry
        nf = len(g.free)
        u = np.zeros(3*g.nv)
        u[g.free] = x[:nf]
        p = x[nf:nf+g.pressures]
        y, div = self.apply(u, p, divergence=True)
        if gauge:
            return np.concatenate((y[g.free], div+g.w*x[-1], [g.w@p]))
        return np.concatenate((y[g.free], div))

    def precondition(self, r, gauge):
        g = self.geometry
        nf = len(g.free)
        rv, rp = r[:nf], r[nf:nf+g.pressures]
        zs = self.pressure_mass.solve(rp)
        if gauge:
            lam = (r[-1]+g.w@zs)/self.wSw
            zp = self.Sw*lam-zs
        else:
            zp = -zs
        zv = self.vcycle(rv-g.Bt_free@zp)
        self.applications += 1
        return np.concatenate((zv, zp, [lam])) if gauge else np.concatenate((zv, zp))

    def solve(self, b, gauge, rtol, maxiter, callback=None, accept=None):
        return fgmres_dr(lambda x: self.K(x, gauge), lambda r: self.precondition(r, gauge), b, rtol,
                         SETTINGS['restart'], SETTINGS['deflation'], maxiter, callback, accept)


_Z_CHUNK = 131072  # Keep full replay strips a positive multiple of 64 for BLAS alignment.


def _add_stored(x, store, y, j, n, strip):
    """Replay the active rows of Z in strips for x += Z[:j].T @ y."""
    if not j:
        return
    for a in range(0, n, _Z_CHUNK):
        m = min(_Z_CHUNK, n-a)
        block = strip[:j*m].reshape(j, m)
        for k in range(j):
            store.copy_into(k*n+a, block[k])
        x[a:a+m] += block.T @ y


class _NonFiniteNormError(FloatingPointError):
    """A stored Arnoldi column cannot enter the least-squares solve."""


def _v_chunk(restart, window_bytes):
    width = min(_Z_CHUNK, window_bytes // (8*restart))
    if width < 1:
        raise ValueError('window cannot hold one basis column')
    return width//64*64 if width >= 64 else width


def _orthog_stored(store, w, cols, restart, width, strip):
    """Twice classical Gram-Schmidt, fusing the first update and second projection."""
    n = w.size

    def blocks():
        for a in range(0, n, width):
            m = min(width, n-a)
            part = strip[:cols*m]
            store.copy_into(a*restart, part)
            yield part.reshape(cols, m), w[a:a+m]

    h = np.zeros(cols)
    correction = np.zeros(cols)
    for block, v in blocks():
        h += block @ v
    for block, v in blocks():
        v -= block.T @ h
        correction += block @ v
    if np.any(correction):
        for block, v in blocks():
            v -= block.T @ correction
        h += correction
    norm = float(scipy_norm(w, check_finite=False)) if n else 0.
    if not np.isfinite(norm) or not np.isfinite(h).all():
        raise _NonFiniteNormError('non-finite Arnoldi column')
    return h, norm


def fgmres_dr(apply, precondition, b, rtol, restart, deflation, maxiter,
              callback=None, accept=None, z_store=None, v_store=None):
    """Flexible GMRES with deflated restarting; returns (x, converged, iterations).

    Right preconditioning keeps ``A Z_j = V_{j+1} Hbar_j`` (Saad 1993), so a
    varying preconditioner stays admissible. At a restart the ``deflation``
    harmonic Ritz vectors of smallest magnitude (Morgan 2002) are kept in
    (V, Z) as in the flexible variant of Giraud, Gratton, Pinel and Vasseur
    (2010); an ill-conditioned or non-finite step restarts plainly instead.

    Every cycle ends by recomputing the true residual ``b - A x``. The solve aims
    for ``rtol ||b||_2``. A cycle whose true residual exceeds twice the
    recurrence's own estimate (rounding accumulated in a deflated basis) restarts
    plainly from the true residual. When the recurrence claims convergence that
    the true residual does not show, the next cycle restarts plainly with a
    tighter inner target, as SciPy's GMRES tightens its inner tolerance; if two
    such claims in a row do not halve the true residual, the attainable floor
    has been reached and the solve stops. ``converged`` is then (and at the
    iteration ceiling) true only if the recomputed true residual is at most
    ``accept ||b||_2`` (default ``rtol``). ``b`` is scaled internally, so no
    norm under- or overflows.

    With positive restart and no deflation, independent z_store and v_store
    may supply flat float64 storage of restart*n elements via write_slice
    and copy_into. V uses chunk-major order sized by window_bytes. In that mode
    precondition must return a full (n,) float64 vector. Both operators must
    preserve their inputs and apply must produce independent writable output.
    """
    n = b.size
    if v_store is not None and v_store is z_store:
        raise ValueError('independent basis stores required')
    for store in (v_store, z_store):
        if store is None:
            continue
        if restart < 1 or deflation:
            raise ValueError('a stored basis needs restart >= 1 and deflation == 0')
        if store.shape != (restart*n,) or store.dtype != np.float64:
            raise ValueError('stored basis shape or dtype')
    x = np.zeros(n)
    size = float(np.max(np.abs(b))) if n else 0.
    if size == 0.:
        return x, True, 0
    b = b/size
    bnorm = float(np.linalg.norm(b))
    target = rtol*bnorm
    acceptable = (rtol if accept is None else max(rtol, accept))*bnorm
    width = 0 if v_store is None else min(n, _v_chunk(restart, v_store.window_bytes))
    V = np.empty((restart+1, n)) if v_store is None else None
    v_row = np.empty(n) if v_store is not None else None
    Z = np.empty((restart, n)) if z_store is None else None
    span = max(width, min(_Z_CHUNK, n) if z_store is not None else 0)
    strip = np.empty(restart*span) if span else None
    H = np.zeros((restart+1, restart)); c = np.zeros(restart+1)
    total, start = 0, 0
    beta = bnorm
    inner = target
    floor = 64*np.finfo(float).eps*bnorm
    claimed_before = None

    def put_row(j, vector, scale):
        if V is not None:
            V[j] = vector/scale
        else:
            np.divide(vector, scale, out=v_row)
            for a in range(0, n, width):
                chunk = v_row[a:a+width]
                v_store.write_slice(a*restart+j*chunk.size, chunk)

    def plain(r, beta):
        put_row(0, r, beta)
        H[:] = 0.; c[:] = 0.; c[0] = beta
        return 0

    start = plain(b, beta)
    while total < maxiter:
        j = start
        breakdown = claimed = False
        estimate = np.inf
        while j < restart and total < maxiter:
            row = V[j] if V is not None else v_row
            if Z is None:
                z = np.asarray(precondition(row), dtype=np.float64)
                z_store.write_slice(j*n, z)
                w = apply(z)
                del z
            else:
                Z[j] = precondition(row)
                w = apply(Z[j])
            if V is None:
                h, norm = _orthog_stored(v_store, w, j+1, restart, width, strip)
            else:
                h = V[:j+1]@w
                w -= V[:j+1].T@h
                correction = V[:j+1]@w                                     # classical Gram-Schmidt, twice
                w -= V[:j+1].T@correction
                h += correction
                norm = float(np.linalg.norm(w))
            H[:j+1, j] = h; H[j+1, j] = norm
            total += 1
            j += 1
            y = lstsq(H[:j+1, :j], c[:j+1], check_finite=False)[0]
            estimate = float(np.linalg.norm(c[:j+1]-H[:j+1, :j]@y))
            if callback is not None:
                callback(estimate/bnorm)
            if norm > 0.:
                if V is not None or (j < restart and total < maxiter and estimate > inner):
                    put_row(j, w, norm)
            else:
                breakdown = True
            if estimate <= inner or breakdown:
                claimed = estimate <= inner
                break
        y = lstsq(H[:j+1, :j], c[:j+1], check_finite=False)[0]
        if Z is None:
            _add_stored(x, z_store, y, j, n, strip)
        else:
            x += Z[:j].T@y
        r = b-apply(x)
        beta = float(np.linalg.norm(r))
        if beta <= target:
            return x*size, True, total
        if total >= maxiter:
            break
        if claimed:
            if claimed_before is not None and beta > .5*claimed_before:
                break                                   # attainable residual floor reached
            claimed_before = beta
            inner = max(floor, inner*min(.5, .5*estimate/beta))
            start = plain(r, beta)
            continue
        if breakdown or beta > 2*estimate:
            start = plain(r, beta)                      # resynchronise with the true residual
            continue
        start = _deflate(V, Z, H, c, y, j, deflation)
        if start is None:
            start = plain(r, beta)
    return x*size, bool(beta <= acceptable), total


def _deflate(V, Z, H, c, y, j, deflation):
    """Keep k harmonic Ritz directions; returns the new start index or None."""
    k = min(deflation, j-1)
    if k < 1 or H[j, j-1] == 0.:
        return None
    Hbar, square = H[:j+1, :j], H[:j, :j]
    with np.errstate(all='ignore'):
        try:
            values, vectors = eig(Hbar.T@Hbar, square.T, check_finite=False)
        except (np.linalg.LinAlgError, ValueError):
            return None
    finite = np.isfinite(values)
    if not np.any(finite):
        return None
    order = [i for i in np.argsort(np.where(finite, np.abs(values), np.inf)) if finite[i]]
    columns, used = [], set()
    for i in order:
        if len(columns) >= k:
            break
        if i in used:
            continue
        vector = vectors[:, i]
        if abs(values[i].imag) > 1e-12*abs(values[i]):
            partner = int(np.argmin(np.abs(values-np.conj(values[i]))))
            used.update((i, partner))
            if len(columns)+2 > k:
                continue
            columns += [vector.real, vector.imag]
        else:
            used.add(i)
            columns.append(vector.real)
    if not columns:
        return None
    residual = c[:j+1]-Hbar@y
    block = np.zeros((j+1, len(columns)+1))
    block[:j, :len(columns)] = np.column_stack(columns)
    block[:, -1] = residual
    if not np.all(np.isfinite(block)):
        return None
    Q, R = np.linalg.qr(block)
    if np.any(np.abs(np.diag(R)[:-1]) <= 1e-12*np.max(np.abs(np.diag(R)))):
        return None
    k = len(columns)
    Qk = Q[:j, :k]
    Hnew = Q.T@Hbar@Qk
    V[:k+1] = Q.T@V[:j+1]
    Z[:k] = Qk.T@Z[:j]
    H[:] = 0.; H[:k+1, :k] = Hnew
    cnew = Q.T@residual
    c[:] = 0.; c[:k+1] = cnew
    return k
