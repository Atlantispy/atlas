"""Issued mechanical field and fixed heat faces of the unpadded three-plate collar (#138)."""
from copy import copy
from fractions import Fraction as Q
import math

import numpy as np

from atlas_tectonics.regional.surface_stokes import _q2
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from .contact_layer import CONDUCTIVITY, DIFFUSED, DURATION, HEAT_CAPACITY, MOST_AGE, Refused


_ROCK_BATCH = 8192  # 27 weights per point, under 2 MiB per full batch


class Interior:
    """Borrow one source stage for the velocity comparison and the inner side of the strip.

    A chart is one native cell. The stage uses local Y,Z,X order for both nodes and vectors.
    The tile and strip calculations use physical X,Y,Z throughout.
    """

    past = 0.                                       # cells beyond the walls to which the same polynomials go on

    def __init__(self, source_flow_stage):
        owner = source_flow_stage._owner
        origin, basis, spacing = owner._exact
        if (owner.cells != (2, 2, 2) or owner._native.cells != owner.cells or
                basis != ((0, 0, 1), (1, 0, 0), (0, 1, 0)) or
                origin[1:] != (-spacing[0], -spacing[1])):
            raise Refused('interior needs the centred, unpadded 2x2x2 three-plate box')
        self.step = np.array([spacing[2], spacing[0], spacing[1]], dtype=float)
        self.middle = (float(origin[0]+spacing[2]), 0., 0.)
        stage = source_flow_stage.source_stage
        local = stage.initial_mechanics.array('velocity_m_s').reshape(5, 5, 5, 3)
        world = local.transpose(2, 0, 1, 3)[..., [2, 0, 1]]
        self._world = world
        # A view of eight 3x3x3 blocks, sharing all face, edge and corner nodes.
        self.nodes = _node_views(world)
        self.power = stage.source_audit.array('total_heat_source_w_m3').transpose(2, 0, 1)

    def sample(self, x, y, z, *, lower=(False, False, False)):
        """Return u (m/s), du_i/dx_j (1/s) and the funded cell mean (W/m³), with trailing physical axes.

        Select the lower trace on midplanes by axis and optionally by point. This is the mechanical
        field before any face projection. Power is the split source, not resolved pointwise heating.
        The caller owns scratch for the batch, including 27 weights per point.
        """
        return self._evaluate(x, y, z, lower)

    def rock(self, x, y, z, f):
        """Physical XYZ velocity in m/s, frozen throughout this stage's interval.

        The field solver owns the three output doubles per point and scratch for one
        batch. The shared Q2 trace needs no side selection for velocity alone.
        """
        coords = np.broadcast_arrays(x, y, z)
        size = coords[0].size
        if size <= _ROCK_BATCH:
            return self._evaluate(*coords, None)
        out = np.empty((size, 3))
        for start in range(0, size, _ROCK_BATCH):
            part = slice(start, start+_ROCK_BATCH)
            out[part] = self._evaluate(*(v.flat[part] for v in coords), None)
        return out.reshape(coords[0].shape+(3,))

    def _evaluate(self, x, y, z, lower):
        *coords, a, b, c = np.broadcast_arrays(x, y, z, *((False,)*3 if lower is None else lower))
        cell, basis, slopes, shape = 0, [], [], coords[0].shape
        for coord, mid, step, below in zip(coords, self.middle, self.step, (a, b, c), strict=True):
            d = np.asarray(coord, dtype=float).ravel()-mid
            if np.any(np.abs(d) > step*(1+self.past)):
                raise Refused('outside the collar, use the exterior field')
            high = (d > 0) | ((d == 0) & ~below.ravel())
            cell = 2*cell+high
            values, derivative = _q2(2*(d/step)+np.where(high, -1., 1.))
            basis.append(values)
            if lower is not None:
                slopes.append(derivative*(2/step))
        nodes = self.nodes.reshape(8, 3, 27)
        found = [rows for c in range(8) if len(rows := np.flatnonzero(cell == c))]

        def at(i, j, k):
            # One product for all the points in a cell. BLAS adds up in another order than a sum point by point.
            weights = ((i[:, :, None]*j[:, None]).reshape(-1, 9, 1)*k[:, None]).reshape(-1, 27)
            out = np.empty((len(cell), 3))
            for rows in found:
                out[rows] = weights[rows]@nodes[cell[rows[0]]].T
            return out.reshape(*shape, 3)

        velocity = at(*basis)
        if lower is None:
            return velocity
        a, b, c = basis
        da, db, dc = slopes
        return (velocity, np.stack((at(da, b, c), at(a, db, c), at(a, b, dc)), axis=-1),
                self.power.reshape(8)[cell].reshape(shape))

    def to_saved(self):
        """Return IEEE-754 hex representation of this interior's arrays."""
        return dict(
            middle=[float(v).hex() for v in self.middle],
            step=[float(v).hex() for v in self.step],
            world=[float(v).hex() for v in self._world.ravel()],
            power=[float(v).hex() for v in self.power.ravel()],
        )

    @classmethod
    def from_saved(cls, data):
        """Restore an Interior bit-for-bit from ``to_saved`` output."""
        world = np.array([float.fromhex(v) for v in data['world']], dtype=float).reshape(5, 5, 5, 3)
        obj = object.__new__(cls)
        obj.middle = tuple(float.fromhex(v) for v in data['middle'])
        obj.step = np.array([float.fromhex(v) for v in data['step']], dtype=float)
        obj._world = world
        obj.nodes = _node_views(world)
        obj.power = np.array([float.fromhex(v) for v in data['power']], dtype=float).reshape(2, 2, 2)
        return obj


def _node_views(world):
    return np.lib.stride_tricks.sliding_window_view(world, (3, 3, 3), axis=(0, 1, 2))[::2, ::2, ::2]


_EASE_G, _EASE_W = np.polynomial.legendre.leggauss(24)
_EASE_G, _EASE_W = (_EASE_G+1.)/2., _EASE_W/2.
_EASE_REACH = 5000.  # m in one interval, about 8.9 diffusion lengths


def _eased_window(v_shifted, speed, s0, s1):
    """Diffused minus sharp step integrated over elapsed diffusion time [s0, s1]."""
    from scipy.special import erfc

    ds = s1-s0
    v, u = np.broadcast_arrays(np.asarray(v_shifted, dtype=float), np.asarray(speed, dtype=float))
    if ds <= 0.:
        return np.zeros(v.shape, dtype=float)
    lo, hi = math.sqrt(s0), math.sqrt(s1)
    xi = lo+(hi-lo)*_EASE_G
    s = xi*xi
    weights = 2.*(hi-lo)*xi*_EASE_W
    disp = u[..., None]*(s-s0)
    soft = (.5*erfc(-(v[..., None]-disp)/np.sqrt(4.*float(DIFFUSED)*s))) @ weights
    # Preserve even sub-ULP departures. A crossing beyond this window clips to its end.
    moving = u != 0.
    with np.errstate(over='ignore'):
        past = np.clip(v/np.where(moving, u, 1.), 0., ds)
    sharp = np.where(~moving, np.where(v > 0., ds, 0.),
                     np.where(u > 0., np.where(v > 0., past, 0.), np.where(v > 0., ds, ds-past)))
    return soft-sharp


class BirthSheet:
    """Isolated first-interval leading term, for the wall solver and fixed tiles.

    This trial smooths cell heating jumps across Y = 0 and the middle X plane
    with separate 1D advection-diffusion corrections to temperature and slope.
    It omits the mixed corner correction, smoothing across Z = 0 and the normal
    residual. Never use it as a committed profile.

    Rock that came in through a wall counts as here since birth, on a path that
    goes on beyond the wall in the same polynomials. So the slope at a wall is
    not that of a skin as thin as the rock that came in, whose far side the wall
    solver never sees. That solver puts right what the rock outside is instead.
    Nothing true lies beyond a wall, only a smooth way on: a tenth of a cell is
    far more than rock moves, and changes the polynomials little.

    incoming(wall, XYZ, fraction, clock) is only kept for `CarriedRock`. It gives
    the K of entering rock, with the inside Y clock (m²), before inside heating.
    """

    def __init__(self, interior, layer, cancel, *, incoming=None):
        if layer['age']:
            raise Refused('the inner layer needs its carried profile after birth')
        self.interior, self.since, self.cancel = interior, 0, cancel
        self.stages = (interior,)
        self.endless = (_endless(interior),)
        self.incoming = incoming
        left = _q(layer['T_L'])
        self.left, self.jump = float(left), float(_q(layer['T_R'])-left)

    def __call__(self, x, y, z, f, only=None):
        """K and physical XYZ derivatives in K/m at fractional interval age.

        With ``only``, the number of one derivative, the others are NaN."""
        if self.since == 0 and f <= 0:
            raise Refused('the birth step has no pointwise slope')
        xyz = np.broadcast_arrays(x, y, z)
        seam = xyz[0] == self.interior.middle[0]
        if not seam.any():
            return self._evaluate(xyz, f, only)
        # Average the two traces only on the middle X plane.
        eps = min(1., 1e-4*float(self.interior.step[0]))
        whole = seam.all()
        sx, sy, sz = xyz if whole else (v[seam] for v in xyz)
        t0, g0 = self._evaluate((sx-eps, sy, sz), f, only)
        t1, g1 = self._evaluate((sx+eps, sy, sz), f, only)
        if whole:
            return .5*(t0+t1), .5*(g0+g1)
        temp = np.empty(seam.shape)
        grad = np.empty(seam.shape+(3,))
        temp[seam], grad[seam] = .5*(t0+t1), .5*(g0+g1)
        temp[~seam], grad[~seam] = self._evaluate(tuple(v[~seam] for v in xyz), f, only)
        return temp, grad

    def _smooth_heating(self, xyz, f, cells):
        """Follow each seam backwards with its local normal speed frozen per stage."""
        x, y, z = xyz
        total_t = self.since+float(f)
        if total_t <= 0.:
            return np.zeros(x.shape, dtype=float)
        middle = self.interior.middle
        reach = _EASE_REACH*math.sqrt(max(1., total_t))
        rate_scale, vel_scale = float(DURATION/HEAT_CAPACITY), float(DURATION)
        delta = np.zeros(x.shape, dtype=float)
        for axis, v in ((1, y), (0, x)):
            dist = v-middle[axis]
            close = np.abs(dist) < reach
            if not close.any():
                continue
            i, j, k = (cell[close] for cell in cells)
            at = [x[close], y[close], z[close]]
            at[axis] = np.full_like(at[axis], middle[axis], dtype=float)
            offset = dist[close]
            shift = np.zeros_like(offset)
            acc = np.zeros_like(offset)
            s0 = 0.
            for m in range(self.since, -1, -1):
                ds = float(f) if m == self.since else 1.
                if ds <= 0.:
                    continue
                s1 = s0+ds
                stage = self.endless[m]
                rates = np.asarray(stage.power, dtype=float)*rate_scale
                step = rates[i, 1, k]-rates[i, 0, k] if axis == 1 else rates[1, j, k]-rates[0, j, k]
                speed = stage.rock(*at, 0.)[..., axis]*vel_scale
                if np.any(step != 0.):
                    acc += step*_eased_window(offset-shift, speed, s0, s1)
                shift = shift+speed*ds
                s0 = s1
            delta[close] += acc
        return delta

    def _evaluate(self, xyz, f, only=None):
        from scipy.special import erfc
        from .contact_paths import backtrace_stages

        path = backtrace_stages(self.endless, *xyz, f, cancel=self.cancel)
        # Keep one chart throughout the finite difference. At a seam follow the birth side.
        sides = [np.where(v == mid, path.point[..., a], v)
                 for a, (v, mid) in enumerate(zip(xyz, self.interior.middle, strict=True))]
        cells = [(v >= mid).astype(np.intp) for v, mid in zip(sides, self.interior.middle, strict=True)]
        smooth = self._smooth_heating(xyz, f, cells)
        label, width = path.point[..., 1], 2*np.sqrt(path.clock)
        normal = label/width
        temperature = path.heating+smooth+(self.left+.5*self.jump*erfc(-normal))
        slope = self.jump*np.exp(-normal**2)/(math.sqrt(math.pi)*width)
        grad = slope[..., None]*path.gradient
        dclock = -.5*slope*label/path.clock
        for axis, (coord, mid, step) in enumerate(zip(xyz, self.interior.middle, self.interior.step, strict=True)):
            if only not in (None, axis):                # no trace for a slope that nobody asked for
                grad[..., axis] = np.nan
                continue
            shifted = list(xyz)
            sign = np.where(sides[axis] < mid, -1., 1.)
            shifted[axis] = coord+np.where(abs(coord-mid) > .5*step, -sign, sign)*(step*2**-24)
            delta = shifted[axis]-coord
            other = backtrace_stages(self.endless, *shifted, f, cancel=self.cancel)
            other_smooth = self._smooth_heating(shifted, f, cells)
            grad[..., axis] += ((other.heating-path.heating)+(other_smooth-smooth)
                                +dclock*(other.clock-path.clock))/delta
            del other
        return temperature, grad

    def isolated_above(self, x, y, z, f, *, steps=16):
        """Return isolated temperature above T_L (K) without finite-difference gradients."""
        from scipy.special import erfc
        from .contact_paths import backtrace_stages

        path = backtrace_stages(self.stages, x, y, z, f, steps=steps, cancel=self.cancel,
                                stop_at_wall=self.incoming is not None)
        born = path.wall == 0
        above = np.empty(born.shape, dtype=float)
        if born.any():
            label, width = path.point[..., 1][born], 2*np.sqrt(path.clock[born])
            above[born] = .5*self.jump*erfc(-label/width)
        if not born.all():
            hit = ~born
            above[hit] = self.incoming(path.wall[hit], path.point[hit],
                                       path.fraction[hit], path.clock[hit])-self.left
        return above

    def field_record(self, layer):
        """The exterior opening includes the buried block. The field starts above it."""
        x, _, _ = self.interior.middle
        dx, _, dz = self.interior.step
        return dict(layer, opening=[_enc(Q(value)) for value in (x-dx, x+dx, 2*dz)])


class CarriedSheet(BirthSheet):
    """Isolated age >= 1 inner collar sheet with the same interface as BirthSheet.

    Chains reverse characteristics back to birth with the full 3x3 Gram matrix so
    T_inner_{since+1}(0) == T_inner_{since}(1) identically (0 ULP), continuing paths
    past walls with ``past = 0.1`` (no entry skin slopes). ``incoming`` is kept for
    ``CarriedRock`` (K-only).

    Backtrace cost grows linearly with age. Beyond the 1D heating corrections,
    the sheet omits cross-stream X/Z diffusion. Entering
    rock is refused once it travels > 0.1 cell (15 km) past a wall (~220 intervals at
    68 m/iv, ~110 at 136 m/iv). Upgrade to a 3D Axis PDE inner sheet before then.
    """

    def __init__(self, interior, prior_stages, layer, cancel, *, incoming=None):
        since = int(layer['age'])
        if since < 1:
            raise Refused('birth interval uses BirthSheet')
        prior_stages = tuple(prior_stages)
        if len(prior_stages) != since:
            raise Refused('stage history length must equal layer age')
        if since > MOST_AGE-1:
            raise Refused(f'age {since} exceeds supported collar horizon {MOST_AGE-1}')
        self.interior, self.since, self.cancel = interior, since, cancel
        self.incoming = incoming
        self.stages = (*prior_stages, interior)
        self.endless = tuple(_endless(st) for st in self.stages)
        left = _q(layer['T_L'])
        self.left, self.jump = float(left), float(_q(layer['T_R'])-left)


def _endless(stage):
    continued = copy(stage)
    continued.past = .1
    return continued


def fixed_tiles(faces, collar_index):
    """Map end face to (X half, Z half, sign from physical +Y to first-owner out).

    Keep each cut of a tile separate. Native flat index is 4*Y_half + 2*Z_half + X_half.
    """
    result = {}
    for face, (_, owners) in faces.items():
        if len(owners) != 2:
            continue
        a, b = (collar_index.get(cell) for cell, _ in owners)
        if a is not None and b is not None and abs(a-b) == 4:
            result[face] = (a % 2, (a//2) % 2, 1 if a < b else -1)
    return result


_POINTS, _WEIGHTS = np.polynomial.legendre.leggauss(6)
_UNIT = (_POINTS+1)/2
_AREA = np.outer(_WEIGHTS, _WEIGHTS)/4


def tile_heat(sign, x_m, z_m, window, slopes):
    """Estimate (I, dI) in J out of the first owner on one fixed rectangular Y=0 patch.

    Supply increasing X,Z limits and interval fractions already split at seams and time
    steps. slopes(x,z,f) returns the isolated and correction Y derivatives in K/m on
    the same grid at one time. Keep each patch and window for scoring before summing.
    The quadrature is a trial, with no enclosure of unresolved structure.
    """
    dx, dz = float(x_m[1]-x_m[0]), float(z_m[1]-z_m[0])
    x, z = np.meshgrid(float(x_m[0])+dx*_UNIT, float(z_m[0])+dz*_UNIT, indexing='ij')
    # Integrate in sqrt(f) to remove the birth step's 1/sqrt(f) singularity.
    start, end = window
    low, high = math.sqrt(start), math.sqrt(end)
    width = float(end-start)/(high+low)
    pairs = []
    for root, weight in zip(low+width*_UNIT, _WEIGHTS, strict=True):
        isolated, change = slopes(x, z, float(root*root))
        pairs.append((weight*root*np.sum(_AREA*isolated), weight*root*np.sum(_AREA*change)))
    scale = -sign*CONDUCTIVITY*DURATION*Q(dx)*Q(dz)
    return tuple(scale*Q(width*math.fsum(values)) for values in zip(*pairs, strict=True))
