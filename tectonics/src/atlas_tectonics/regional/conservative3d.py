"""Locally conservative Q2/(Q1+P0) and Q2/P1^disc hexahedral pressure spaces.

The velocity space and full symmetric-gradient stress are unchanged. For
``q1-p0``, the last cell indicator is omitted: the Q1 partition of unity already
supplies its constant together with the other indicators. For ``p1-disc``, each
cell carries its own discontinuous linear basis ``{1, xi, eta, zeta}`` with an
exact block-diagonal 1/eta-weighted mass inverse.

Pestana and Silvester (2024), Numerische Mathematik, section 2.1,
doi:10.1007/s00211-024-01420-z (tensor-product extended Taylor--Hood space).
SPDX-License-Identifier: AGPL-3.0-only
"""

import numpy as np
from scipy import sparse


# Reference P1 basis {1, xi, eta, zeta} at the 3x3x3 Gauss points in
# elements3d's lexicographic (x, y, z) quadrature order (z fastest).
# shortcut: reference {1, xi, eta, zeta} spans physical P1(K) on
# axis-aligned TaylorHoodBox bricks; upgrade if curved/non-affine elements
# are added.
_GAUSS3 = np.polynomial.legendre.leggauss(3)[0]
_QUAD3 = np.indices((3, 3, 3)).reshape(3, -1).T
_P1_SHAPE = np.column_stack((np.ones(27), _GAUSS3[_QUAD3]))
_P1_SHAPE.flags.writeable = False


def assembly_bytes(ncells):
    # COO/CSR intermediates, stacked B, pressure coefficients and result fields;
    # four copies of 81-entry rows plus 27 quadrature pressure/stress values.
    # Multigrid needs about 10300 of these bytes: a second B (6003 at two cells an
    # axis, less above), cell rows in B and twice in its transpose (2916), 151 longer
    # Krylov and work vectors (1208) and the cell elimination and gauge vectors (112).
    return 65536+16384*ncells


def p1_disc_assembly_bytes(ncells):
    # COO/CSR intermediates for 4*81 entries per cell, B, Cholesky factors (128 B/cell),
    # gauge vectors and result fields.
    return 65536+32768*ncells


def pressure_basis(mesh, weights):
    """Integral of each enriched basis function, and the coefficients of unit pressure."""
    volume = float(np.sum(mesh.quadrature_weights))
    return (np.r_[weights, np.full(mesh.nc-1, volume)],
            np.r_[np.ones(mesh.np), np.zeros(mesh.nc-1)])


def p1_disc_basis(mesh):
    """Integral of each discontinuous P1 basis function, and unit-pressure coefficients."""
    volume = float(np.sum(mesh.quadrature_weights))
    weights = np.zeros((mesh.nc, 4))
    weights[:, 0] = volume
    constant = np.zeros((mesh.nc, 4))
    constant[:, 0] = 1.
    return weights.ravel(), constant.ravel()


def p1_disc_l1_weights(mesh):
    """Exact L1 norms integral_e |psi_k| dV = (V_e, V_e/2, V_e/2, V_e/2) per cell."""
    volume = float(np.sum(mesh.quadrature_weights))
    return np.tile(np.array([volume, .5*volume, .5*volume, .5*volume]), mesh.nc)


def enrich(mesh, B, weights):
    """Append all but one exact-Gauss cell continuity equation."""
    local = -np.einsum('q,qai->ai', mesh.quadrature_weights, mesh._grad_v).reshape(81)
    dofs = (mesh.velocity_cells[:, :, None]*3+np.arange(3)).reshape(mesh.nc, 81)
    C = sparse.coo_matrix((np.tile(local, mesh.nc),
        (np.repeat(np.arange(mesh.nc), 81), dofs.ravel())),
        shape=(mesh.nc, 3*mesh.nv)).tocsr()
    extended_weights, constant = pressure_basis(mesh, weights)
    return sparse.vstack((B, C[:-1]), format='csr'), extended_weights, constant


def p1_disc_divergence(mesh):
    """Exact-Gauss discontinuous P1 divergence matrix B = -integral psi div(u)."""
    local = -np.einsum('q,qk,qai->kai', mesh.quadrature_weights, _P1_SHAPE, mesh._grad_v).reshape(4, 81)
    dofs = (mesh.velocity_cells[:, :, None]*3+np.arange(3)).reshape(mesh.nc, 81)
    rows = np.repeat(np.arange(4*mesh.nc, dtype=np.int32), 81)
    cols = np.repeat(dofs, 4, axis=0).ravel().astype(np.int32, copy=False)
    B = sparse.coo_matrix((np.tile(local.ravel(), mesh.nc), (rows, cols)),
                          shape=(4*mesh.nc, 3*mesh.nv)).tocsr()
    weights, constant = p1_disc_basis(mesh)
    return B, weights, constant


class P1DiscMass:
    """Exact block-diagonal inverse of the 1/eta-weighted discontinuous P1 pressure mass."""

    def __init__(self, weights, eta):
        with np.errstate(over='ignore', divide='ignore', invalid='ignore'):
            m = np.einsum('eq,qk,ql->ekl', weights[None, :]/eta, _P1_SHAPE, _P1_SHAPE)
        if not np.all(np.isfinite(m)):
            raise ValueError('inverse-viscosity P1 pressure mass is not finite')
        self._L = np.linalg.cholesky(m)
        self.factor_bytes = self._L.nbytes

    def nbytes(self):
        return 0

    def solve(self, r):
        b = np.asarray(r, dtype=float).reshape(self._L.shape[0], 4)
        L = self._L
        y0 = b[:, 0]/L[:, 0, 0]
        y1 = (b[:, 1]-L[:, 1, 0]*y0)/L[:, 1, 1]
        y2 = (b[:, 2]-L[:, 2, 0]*y0-L[:, 2, 1]*y1)/L[:, 2, 2]
        y3 = (b[:, 3]-L[:, 3, 0]*y0-L[:, 3, 1]*y1-L[:, 3, 2]*y2)/L[:, 3, 3]
        x3 = y3/L[:, 3, 3]
        x2 = (y2-L[:, 3, 2]*x3)/L[:, 2, 2]
        x1 = (y1-L[:, 2, 1]*x2-L[:, 3, 1]*x3)/L[:, 1, 1]
        x0 = (y0-L[:, 1, 0]*x1-L[:, 2, 0]*x2-L[:, 3, 0]*x3)/L[:, 0, 0]
        out = np.empty_like(b)
        out[:, 0], out[:, 1], out[:, 2], out[:, 3] = x0, x1, x2, x3
        return out.ravel()


def cell_coefficients(mesh, pressure):
    return np.r_[pressure[mesh.np:], 0.]


def evaluate(mesh, velocity, pressure):
    values = mesh.evaluate(velocity, pressure[:mesh.np])
    values['pressure_q'] += cell_coefficients(mesh, pressure)[:, None]
    return values


def evaluate_p1_disc(mesh, velocity, pressure):
    values = mesh.evaluate(velocity)
    pressure_q = np.asarray(pressure, dtype=float).reshape(mesh.nc, 4) @ _P1_SHAPE.T
    if not np.all(np.isfinite(pressure_q)):
        raise ValueError('p1-disc pressure produces non-finite quadrature values')
    values['pressure_q'] = pressure_q
    return values
