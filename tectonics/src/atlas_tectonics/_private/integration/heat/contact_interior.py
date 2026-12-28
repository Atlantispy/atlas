"""Issued mechanical field and fixed heat faces of the unpadded three-plate collar (#138)."""
from copy import copy
from fractions import Fraction as Q
import math

import numpy as np

from atlas_tectonics.regional.surface_stokes import _q2
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from .contact_layer import CONDUCTIVITY, DURATION, MOST_AGE, Refused


_ROCK_BATCH = 8192  # 81 gathered doubles per point, just over 5 MiB per full batch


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
            if np.any(np.abs(d) > step*(1+self.past)):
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


class BirthSheet:
    """Isolated first-interval leading term, for the wall solver and fixed tiles.

    Exact in an unbounded affine flow with uniform power up to path integration
    error. In a Q2 field this is a trial. It omits the normal residual and the
    smoothing of jumps in the cell source. Never use it as a committed profile.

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

    def __call__(self, x, y, z, f):
        """K and physical XYZ derivatives in K/m at fractional interval age."""
        from scipy.special import erfc
        from .contact_paths import backtrace_stages

        if self.since == 0 and f <= 0:
            raise Refused('the birth step has no pointwise slope')
        xyz = np.broadcast_arrays(x, y, z)
        path = backtrace_stages(self.endless, *xyz, f, cancel=self.cancel)
        label, width = path.point[..., 1], 2*np.sqrt(path.clock)
        normal = label/width
        temperature = path.heating+(self.left+.5*self.jump*erfc(-normal))
        slope = self.jump*np.exp(-normal**2)/(math.sqrt(math.pi)*width)
        grad = slope[..., None]*path.gradient
        dclock = -.5*slope*label/path.clock
        for axis, (coord, mid, step) in enumerate(zip(xyz, self.interior.middle, self.interior.step, strict=True)):
            shifted = list(xyz)
            # Stay in the same chart. On its seam follow the birth side.
            side = np.where(coord == mid, path.point[..., axis], coord)
            sign = np.where(side < mid, -1., 1.)
            shifted[axis] = coord+np.where(abs(coord-mid) > .5*step, -sign, sign)*(step*2**-24)
            delta = shifted[axis]-coord
            other = backtrace_stages(self.endless, *shifted, f, cancel=self.cancel)
            grad[..., axis] += ((other.heating-path.heating)+dclock*(other.clock-path.clock))/delta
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

    shortcut: O(since) backtrace cost and omits cross-stream X/Z diffusion; entering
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
