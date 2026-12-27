"""Isolated first-interval trench traces for collar entrants (#138)."""
import math

import numpy as np

from atlas_tectonics.integration.heat.mimetic_heat import _q
from atlas_tectonics.regional.execution3d import _cancel
from . import contact_outer
from .contact_layer import DIFFUSED, Refused


_POINTS, _WEIGHTS = np.polynomial.legendre.leggauss(24)
# Limit the number of simultaneous 28-place complex contour rows.
_ROWS = 1536


class TrenchEntry:
    """BirthSheet.incoming on X+ and Z± for an issued, constant-speed birth trench.

    Supply the same layer, relative travel in m and linear turn in radians
    as contact_field.solve. The caller resolves physical donor support and
    the common stream. No wall correction or inside heating is included.
    """

    def __init__(self, record, top_m, turned, cancel=None):
        if record['age']:
            raise Refused('trench entry needs the birth interval')
        self.record, self.top, self.cancel = record, float(top_m), cancel
        self.turn = float(turned(1.)-turned(0.))
        self.left = float(_q(record['T_L']))
        self.right = float(_q(record['T_R']))

    def _trace(self, x, y, f):
        """Return T, T_x, T_y, T_f and T_yy before inside diffusion.

        Differentiate the contour on each open side. The step cancels
        the disturbance jump and T_y is continuous, so T_yy has no atom.
        """
        turn = self.turn*f
        radius, depth = contact_outer._place(x, y, turn)
        # Preserve the field mesh's exact s=0 even if atan2 rounds off it.
        depth = np.where(y == x*np.tan(turn), 0., depth)
        speed = contact_outer._speed(self.record, radius, self.top)
        cx, cy = x/radius, y/radius
        angle, scale = depth/radius, speed/radius
        dx, dy = angle*cx-cy, angle*cy+cx
        vy = scale*cy
        d, v = depth[..., None], speed[..., None]

        def derivatives(s, p, q):
            a = contact_outer._disturbance(s, p, q, d)
            # p_v and p_vv follow from D p² - v p = s.
            root = 2*float(DIFFUSED)*p-v
            pv = p/root
            pvv = pv*(1-v/root)/root
            k = np.where(d < 0, p, -q)
            # Logarithmic derivative in p, holding depth fixed.
            lp = np.where(d < 0, d, 1/p)-1/(p+q)
            lpp = 1/(p+q)**2-np.where(d < 0, 0., 1/p**2)
            py = pv*vy[..., None]
            yd = dy[..., None]
            yy = ((k*yd+lp*py)**2 + 2*np.where(d < 0, py, 0.)*yd +
                  lpp*py**2 + lp*pvv*vy[..., None]**2 +
                  (k*d+lp*pv*v)*(cx/radius)[..., None]**2)
            # At the front the right derivative in clock averages both
            # curvatures. The left minus right depth curvature is (p+q) A_d.
            yy += np.where(d == 0, .5*(p+q)*k*yd**2, 0.)
            return np.stack((a, a*k, a*lp*pv, a*yy))

        warmed, td, tv, tyy = contact_outer._back(derivatives, f, speed)*(self.right-self.left)
        value = np.where(depth < 0, self.left, self.right)+warmed
        # At fixed depth the only time variables are d/sqrt(f) and v*sqrt(f).
        rate = (speed*tv-depth*td)/(2*f)-radius*self.turn*td
        return np.stack((value, dx*td+scale*cx*tv, dy*td+vy*tv, rate, tyy))

    def _spread(self, x, y, f, clock):
        """Apply the Y heat kernel only. Its clock derivative averages T_yy."""
        width = 2*np.sqrt(clock)
        front = (x*np.tan(self.turn*f)-y)/width
        # Resolve the Gaussian and the birth transition even at dissimilar ages.
        reach = 8*np.sqrt(float(DIFFUSED)*f/clock)
        cuts = np.clip(np.stack((front-reach, front, front+reach, np.zeros_like(front))), -8., 8.)
        cuts.sort(axis=0)
        result = np.zeros((5, len(x)))
        lo = np.full_like(front, -8.)
        for hi in (*cuts, np.full_like(front, 8.)):
            use = hi > lo
            if use.any():
                _cancel(self.cancel)
                half = .5*(hi[use]-lo[use])[:, None]
                t = lo[use, None]+half*(_POINTS+1)
                weight = half*_WEIGHTS*np.exp(-t*t)/math.sqrt(math.pi)
                values = self._trace(x[use, None], y[use, None]+width[use, None]*t, f[use, None])
                result[:, use] += np.einsum('kij,ij->ki', values, weight)
            lo = hi
        return result

    def __call__(self, wall, point, fraction, clock):
        """Return K, XYZ partials (K/m), K per interval and K/m² for a batch."""
        if np.any((wall != 1) & (abs(wall) != 3)):
            raise Refused('trench entry covers X+ and Z walls only')
        if np.any(fraction <= 0):
            raise Refused('trench birth has no pointwise slope')
        result = np.empty((5, len(point)))
        for spread, count in ((False, _ROWS), (True, _ROWS//len(_POINTS))):
            rows = np.flatnonzero((clock > 0) == spread)
            for first in range(0, len(rows), count):
                _cancel(self.cancel)
                i = rows[first:first+count]
                x, y = point[i, 0], point[i, 1]
                if spread:
                    result[:, i] = self._spread(x, y, fraction[i], clock[i])
                else:
                    result[:, i] = self._trace(x, y, fraction[i])
        value, tx, ty, rate, curvature = result
        return value, np.stack((tx, ty, np.zeros_like(tx)), axis=-1), rate, curvature
