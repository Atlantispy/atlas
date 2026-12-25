"""Locally conservative Q2/(Q1+P0) hexahedral pressure enrichment.

The velocity space and full symmetric-gradient stress are unchanged. The last
cell indicator is omitted: the Q1 partition of unity already supplies its
constant together with the other indicators. This is a basis of the enriched
space, not a pressure pin or a relaxed continuity equation.

Pestana and Silvester (2024), Numerische Mathematik, section 2.1,
doi:10.1007/s00211-024-01420-z (tensor-product extended Taylor--Hood space).
SPDX-License-Identifier: AGPL-3.0-only
"""

import numpy as np
from scipy import sparse



def assembly_bytes(ncells):
    # COO/CSR intermediates, stacked B, pressure coefficients and result fields;
    # four copies of 81-entry rows plus 27 quadrature pressure/stress values.
    # Multigrid needs about 10300 of these bytes: a second B (6003 at two cells an
    # axis, less above), cell rows in B and twice in its transpose (2916), 151 longer
    # Krylov and work vectors (1208) and the cell elimination and gauge vectors (112).
    return 65536+16384*ncells


def pressure_basis(mesh, weights):
    """Integral of each enriched basis function, and the coefficients of unit pressure."""
    volume = float(np.sum(mesh.quadrature_weights))
    return (np.r_[weights, np.full(mesh.nc-1, volume)],
            np.r_[np.ones(mesh.np), np.zeros(mesh.nc-1)])


def enrich(mesh, B, weights, diagonal, viscosity):
    """Append all but one exact-Gauss cell continuity equation; ``diagonal`` may be None."""
    local = -np.einsum('q,qai->ai', mesh.quadrature_weights, mesh._grad_v).reshape(81)
    dofs = (mesh.velocity_cells[:, :, None]*3+np.arange(3)).reshape(mesh.nc, 81)
    C = sparse.coo_matrix((np.tile(local, mesh.nc),
        (np.repeat(np.arange(mesh.nc), 81), dofs.ravel())),
        shape=(mesh.nc, 3*mesh.nv)).tocsr()
    extended_weights, constant = pressure_basis(mesh, weights)
    # Keep all nc cell inverse-viscosity weights for the all-cells diagonal preconditioner map.
    extended_diagonal = None if diagonal is None else np.r_[diagonal,
        np.sum(mesh.quadrature_weights/viscosity, axis=1)]
    return sparse.vstack((B, C[:-1]), format='csr'), extended_weights, extended_diagonal, constant


def inverse_diagonal_map(np_q1, full_diagonal, rhs):
    """Apply the symmetric all-cells diagonal inverse mass map in the omitted-last-cell basis."""
    r_last = np.sum(rhs[:np_q1])-np.sum(rhs[np_q1:])
    z = np.r_[rhs, r_last]/full_diagonal
    return np.r_[z[:np_q1]+z[-1], z[np_q1:-1]-z[-1]]


def cell_coefficients(mesh, pressure):
    return np.r_[pressure[mesh.np:], 0.]


def evaluate(mesh, velocity, pressure):
    values = mesh.evaluate(velocity, pressure[:mesh.np])
    values['pressure_q'] += cell_coefficients(mesh, pressure)[:, None]
    return values
