"""Direct solve of the seven-point flow system on a closed uniform box.

SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

import math

import numpy as np
from scipy.linalg import eigh_tridiagonal


def separable_bytes(cells):
    """Array bytes for setup and one solve.

    Axis vectors, a second copy of the longest axis's while SciPy returns them,
    eight box arrays (one kept) and per-axis work. No second solver is priced:
    drop the old one before building its replacement.
    """
    return 8*(sum(n*n for n in cells)+max(cells)**2+8*math.prod(cells)+64*sum(cells))


class SeparableBoxSolver:
    """Solve for the outward flow from each cell of a closed box, one eigenproblem per axis.

    ``axes`` holds ``(cells, weight)`` for x, y and z, with at least two cells each.
    ``weight`` joins neighbouring cells and no flow crosses the box's sides. The matrix
    is then a sum of three one-axis matrices, so their eigenvectors diagonalise it
    (Lynch, Rice and Thomas, 1964). It fails if a face weight varies from cell to cell.

    A constant can be added to any solution. The solver drops the mean of the right
    side and returns a mean of zero. Call it inside the native-thread lease. The
    caller checks the answer.
    """
    def __init__(self, axes):
        self._weights = [weight for _, weight in axes]
        values, self._vectors = zip(*(self._modes(*axis) for axis in axes), strict=True)
        self._values = values[0][:, None, None]+values[1][:, None]+values[2]
        self._values[0, 0, 0] = np.inf

    @staticmethod
    def _modes(n, weight):
        diagonal = np.full(n, 2.*weight)
        diagonal[[0, -1]] -= weight
        return eigh_tridiagonal(diagonal, np.full(n-1, -weight))

    def apply(self, x):
        """Multiply by the matrix without storing it."""
        result = np.zeros_like(x)
        for axis, weight in enumerate(self._weights):
            line, out = np.moveaxis(x, axis, 0), np.moveaxis(result, axis, 0)
            flow = weight*np.diff(line, axis=0)
            out[:-1] -= flow
            out[1:] += flow
        return result

    @staticmethod
    def _turn(vectors, x):
        a, b, c = vectors
        return b.T@(a.T@x.reshape(len(a), -1)).reshape(x.shape)@c

    def _pass(self, rhs):
        return self._turn([v.T for v in self._vectors], self._turn(self._vectors, rhs)/self._values)

    def solve(self, rhs):
        x = self._pass(rhs)
        # A second pass removes most of the first one's rounding error.
        return x+self._pass(rhs-self.apply(x))
