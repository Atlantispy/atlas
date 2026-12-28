"""Isolated trench traces for collar entrants (#138)."""
import math

import numpy as np

from atlas_tectonics.regional.execution3d import _cancel
from . import contact_outer
from .contact_layer import DIFFUSED, Refused


_POINTS, _WEIGHTS = np.polynomial.legendre.leggauss(24)
# Limit the number of simultaneous 28-place complex contour rows.
_ROWS = 1536


class TrenchEntry:
    """What rock carries in at X+ and Z± during one issued trench stage.

    Supply the same layer, relative travel in m and linear turn in radians
    as contact_field.solve. The caller resolves physical donor support and
    the common stream. No wall correction or inside heating is included.
    """

    def __init__(self, record, top_m, turned, cancel=None, *, course=...):
        if record['age'] and course is ...:
            raise Refused('later trench entry needs the issued speed history')
        self.course = None if course is ... else course
        self.record, self.top, self.cancel = record, float(top_m), cancel
        self.turned = turned

    def _outside(self, x, y, f):
        return contact_outer.temperature(self.record, x, y, self.top, self.record['age']+f,
                                         self.turned(f), self.course)

    def _spread(self, x, y, f, clock):
        """Apply the Y heat kernel only."""
        width = 2*np.sqrt(clock)
        front = (x*np.tan(self.turned(f))-y)/width
        # Resolve the Gaussian and the birth transition even at dissimilar ages.
        reach = 8*np.sqrt(float(DIFFUSED)*(self.record['age']+f)/clock)
        cuts = np.clip(np.stack((front-reach, front, front+reach, np.zeros_like(front))), -8., 8.)
        cuts.sort(axis=0)
        result = np.zeros(len(x))
        lo = np.full_like(front, -8.)
        for hi in (*cuts, np.full_like(front, 8.)):
            use = hi > lo
            if use.any():
                _cancel(self.cancel)
                half = .5*(hi[use]-lo[use])[:, None]
                t = lo[use, None]+half*(_POINTS+1)
                weight = half*_WEIGHTS*np.exp(-t*t)/math.sqrt(math.pi)
                kelvin = self._outside(x[use, None], y[use, None]+width[use, None]*t, f[use, None])
                result[use] += np.einsum('ij,ij->i', kelvin, weight)
            lo = hi
        return result

    def __call__(self, wall, point, fraction, clock):
        """Return K for a batch."""
        if np.any((wall != 1) & (abs(wall) != 3)):
            raise Refused('trench entry covers X+ and Z walls only')
        result = np.empty(len(point))
        for spread, count in ((False, _ROWS), (True, _ROWS//len(_POINTS))):
            rows = np.flatnonzero((clock > 0) == spread)
            for first in range(0, len(rows), count):
                _cancel(self.cancel)
                i = rows[first:first+count]
                x, y = point[i, 0], point[i, 1]
                result[i] = self._spread(x, y, fraction[i], clock[i]) if spread else self._outside(x, y, fraction[i])
        return result
