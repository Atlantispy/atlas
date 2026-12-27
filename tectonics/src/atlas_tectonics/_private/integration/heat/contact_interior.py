"""Issued mechanical field and fixed heat faces of the unpadded three-plate collar (#138)."""
from fractions import Fraction as Q
import math

import numpy as np

from atlas_tectonics.regional.surface_stokes import _q2
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from .contact_layer import CONDUCTIVITY, DURATION, Refused


_ROCK_BATCH = 8192  # 81 gathered doubles per point, just over 5 MiB per full batch


class Interior:
    """Borrow one source stage for the velocity comparison and the inner side of the strip.

    A chart is one native cell. The stage uses local Y,Z,X order for both nodes and vectors.
    The tile and strip calculations use physical X,Y,Z throughout.
    """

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
        # A view of eight 3x3x3 blocks, sharing all face, edge and corner nodes.
        self.nodes = np.lib.stride_tricks.sliding_window_view(world, (3, 3, 3), axis=(0, 1, 2))[::2, ::2, ::2]
        self.power = stage.source_audit.array('total_heat_source_w_m3').transpose(2, 0, 1)

    def sample(self, x, y, z, *, lower=(False, False, False)):
        """Return u (m/s), du_i/dx_j (1/s) and the funded cell mean (W/m³), with trailing physical axes.

        Select the lower trace on midplanes by axis and optionally by point. This is the mechanical
        field before any face projection. Power is the split source, not resolved pointwise heating.
        The caller owns scratch for the batch, including 81 doubles per gathered node block.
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
        cells, basis, slopes = [], [], []
        sides = (False, False, False) if lower is None else lower
        for coord, mid, step, below in zip((x, y, z), self.middle, self.step, sides, strict=True):
            d = np.asarray(coord, dtype=float)-mid
            if np.any(np.abs(d) > step):
                raise Refused('outside the collar, use the exterior field')
            high = d >= 0 if below is False else (d > 0) | ((d == 0) & np.logical_not(below))
            cells.append(high.astype(np.intp))
            values, derivative = _q2(2*(d/step)+np.where(high, -1., 1.))
            basis.append(values)
            if lower is not None:
                slopes.append(derivative*(2/step))
        nodes = self.nodes[tuple(cells)]

        def at(i, j, k):
            return np.einsum('...pijk,...i,...j,...k->...p', nodes, i, j, k)

        velocity = at(*basis)
        if lower is None:
            return velocity
        a, b, c = basis
        da, db, dc = slopes
        return velocity, np.stack((at(da, b, c), at(a, db, c), at(a, b, dc)), axis=-1), self.power[tuple(cells)]


class BirthSheet:
    """Isolated first-interval leading term, for the wall solver and fixed tiles.

    Exact in an unbounded affine flow with uniform power up to path integration
    error. In a Q2 field this is a trial. It omits the normal residual and the
    smoothing of jumps in the cell source. Never use it as a committed profile.

    incoming(wall, XYZ, fraction, clock) supplies an isolated entrant profile
    evaluated with the inside Y clock (m²), before inside heating. Return K,
    its XYZ partials, and partials per interval fraction and per m². All
    arguments are batches. The caller must supply the actual donor history.
    """

    def __init__(self, interior, layer, cancel, *, incoming=None):
        if layer['age']:
            raise Refused('the inner layer needs its carried profile after birth')
        self.interior, self.cancel = interior, cancel
        self.incoming = incoming
        left = _q(layer['T_L'])
        self.left, self.jump = float(left), float(_q(layer['T_R'])-left)

    def __call__(self, x, y, z, f):
        """K and physical XYZ derivatives in K/m at positive fractional age."""
        from scipy.special import erfc
        from .contact_paths import backtrace

        if f <= 0:
            raise Refused('the birth step has no pointwise slope')
        coords = np.broadcast_arrays(x, y, z)
        trace = self.incoming is not None
        path = backtrace(self.interior, *coords, f, cancel=self.cancel, stop_at_wall=trace)
        born = path.wall == 0
        temperature = path.heating.copy()
        grad = np.empty_like(path.point)
        dclock = np.empty_like(path.clock)
        label = path.point[..., 1][born]
        width = 2*np.sqrt(path.clock[born])
        normal = label/width
        temperature[born] += self.left+.5*self.jump*erfc(-normal)
        slope = self.jump*np.exp(-normal**2)/(math.sqrt(math.pi)*width)
        grad[born] = slope[:, None]*path.gradient[born]
        dclock[born] = -.5*slope*label/path.clock[born]
        if not born.all():
            self._entry(path, ~born, temperature, grad, dclock)
        # Immediate hits have analytic clock and source slopes. A displaced
        # sample there could reach birth instead, especially at early times.
        leg = path.clock > 0
        if not leg.any():
            return temperature, grad
        xyz = [c[leg] for c in coords]
        heat, clock, weight = path.heating[leg], path.clock[leg], dclock[leg]
        wall = path.wall[leg] if trace else None
        for axis, (coord, mid, step) in enumerate(zip(xyz, self.interior.middle, self.interior.step, strict=True)):
            shifted = xyz.copy()
            # Stay in the same chart. On its seam follow the birth side.
            side = np.where(coord == mid, path.point[..., axis][leg], coord)
            sign = np.where(side < mid, -1., 1.)
            shifted[axis] = coord+np.where(abs(coord-mid) > .5*step, -sign, sign)*(step*2**-24)
            delta = shifted[axis]-coord
            other = backtrace(self.interior, *shifted, f, cancel=self.cancel, stop_at_wall=trace)
            if trace and np.any(other.wall != wall):
                raise Refused('unresolved change of entry on the slope stencil')
            grad[..., axis][leg] += ((other.heating-heat)+weight*(other.clock-clock))/delta
            del other
        return temperature, grad

    def _entry(self, path, hit, temperature, grad, dclock):
        from .contact_layer import DIFFUSED, HEAT_CAPACITY

        wall, point, clock = path.wall[hit], path.point[hit], path.clock[hit]
        inverse = path.inverse[hit]
        travel = float(DURATION)*self.interior.rock(*point.T, 0.)
        normal = np.arange(len(wall)), abs(wall)-1
        speed = travel[normal]
        if np.any(wall*speed >= 0):
            raise Refused('entry needs inward transverse motion')
        # Differentiate the fixed wall equation at the hit. The entry
        # point varies as inverse + travel (outer product) dt/dXYZ.
        dt = -inverse[normal]/speed[:, None]
        value, space, rate, spread = self.incoming(wall, point, path.fraction[hit], clock)
        temperature[hit] += value
        dclock[hit] = spread
        along = rate+np.einsum('ni,ni->n', space, travel)
        zero = clock == 0
        if zero.any():
            # At zero inside duration only the local integrands contribute.
            # No unique source derivative is assumed on a cell seam.
            offset = point[zero]-self.interior.middle
            if np.any(offset == 0):
                raise Refused('entry slope on a power seam')
            power = self.interior.power[tuple((offset > 0).T.astype(np.intp))]
            along[zero] -= float(DURATION/HEAT_CAPACITY)*power+float(DIFFUSED)*dclock[hit][zero]
        grad[hit] = np.einsum('ni,nij->nj', space, inverse)+along[:, None]*dt

    def field_record(self, layer):
        """The exterior opening includes the buried block. The field starts above it."""
        x, _, _ = self.interior.middle
        dx, _, dz = self.interior.step
        return dict(layer, opening=[_enc(Q(value)) for value in (x-dx, x+dx, 2*dz)])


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
