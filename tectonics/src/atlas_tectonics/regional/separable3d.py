"""Direct solve of the seven-point systems on a uniform box with constant properties.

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
    """Solve ``shift*x`` plus the outward flow from each cell, one eigenproblem per axis.

    ``axes`` holds ``(cells, weight, low, high)`` for x, y and z. ``weight`` joins
    neighbouring cells. A true ``low`` or ``high`` adds ``2*weight`` in that side's
    layer, for a fixed value half a cell beyond the last centre. The matrix is then
    a sum of three one-axis matrices, so their eigenvectors diagonalise it (Lynch,
    Rice and Thomas, 1964). This needs one weight per axis and one kind of boundary
    per side: it fails if a property or face weight varies from cell to cell.

    With no shift and no fixed side a constant can be added to any solution. The
    solver then drops the mean of the right side and returns a mean of zero.
    Call it inside the native-thread lease. The caller checks the answer.
    """
    def __init__(self, axes, shift=0.):
        self._axes, self._shift = axes, shift
        values, self._vectors = zip(*(self._modes(*axis) for axis in axes), strict=True)
        self._values = shift+values[0][:, None, None]+values[1][:, None]+values[2]
        if not shift and not any(low or high for _, _, low, high in axes):
            self._values[0, 0, 0] = np.inf

    @staticmethod
    def _modes(n, weight, low, high):
        diagonal = np.full(n, 2.*weight)
        diagonal[0] += weight if low else -weight
        diagonal[-1] += weight if high else -weight
        return eigh_tridiagonal(diagonal, np.full(n-1, -weight)) if n > 1 else (diagonal, np.ones((1, 1)))

    def apply(self, x):
        """Multiply by the matrix without storing it."""
        result = self._shift*x
        for axis, (_, weight, low, high) in enumerate(self._axes):
            line, out = np.moveaxis(x, axis, 0), np.moveaxis(result, axis, 0)
            flow = weight*np.diff(line, axis=0)
            out[:-1] -= flow
            out[1:] += flow
            if low:
                out[0] += 2.*weight*line[0]
            if high:
                out[-1] += 2.*weight*line[-1]
        return result

    @staticmethod
    def _turn(vectors, x):
        a, b, c = vectors
        return b.T@(a.T@x.reshape(len(a), -1)).reshape(x.shape)@c

    def _pass(self, rhs):
        return self._turn([v.T for v in self._vectors], self._turn(self._vectors, rhs)/self._values)

    def solve(self, rhs):
        x = self._pass(rhs)
        # The correction is needed: without it heat can miss its 1e-11 energy balance at large diffusion numbers.
        return x+self._pass(rhs-self.apply(x))
