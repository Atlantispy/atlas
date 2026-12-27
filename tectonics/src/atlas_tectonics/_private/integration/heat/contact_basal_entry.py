"""Isolated first-interval donor trial on the carved collar base (#138)."""
from fractions import Fraction as Q

import numpy as np

from atlas_tectonics.integration.geometry.native_faces import _evaluate
from atlas_tectonics.integration.geometry.wall_measures import _decode
from .contact_layer import HEAT_CAPACITY, Refused


class BasalEntry:
    """BirthSheet.incoming with a uniform interval mean on each supplying tile.

    Use OriginStep.stock_outlet_k and BasalAggregate.outlet_j from the same
    directed transfers. The spatial, time and clock partials vanish only for
    this local trial. It does not smooth between stocks or establish their
    continuous mixing histories, label support away from a hit or error bounds.
    Other supported entrants use the caller's TrenchEntry.
    """

    def __init__(self, interior, streams, stock_outlet_k, outlet_j, trench):
        self.trench = trench
        self.dy, self.dz = (Q(float(v)) for v in interior.step[1:])
        self.tiles = {}
        for key, port in streams.ports.items():
            if (port.donor[0] != 'reservoir' or port.native is None or
                    port.sign != 1 or not port.volume_m3):
                continue
            # extract binds the full native z0 face to the supplying stock.
            tile = port.native['upper']
            if tile in self.tiles:
                raise Refused('ambiguous basal outlet on a native tile')
            if key[1] not in stock_outlet_k or key not in outlet_j:
                raise Refused('missing mixed basal outlet temperature')
            mean = stock_outlet_k[key[1]] + outlet_j[key]/(HEAT_CAPACITY*port.volume_m3)
            trace = {(i, j): _decode(q) for i, j, q in port.native['corrected_normal_polynomial_m_s']}
            self.tiles[tile] = float(mean), trace

    def __call__(self, wall, point, fraction, clock):
        base = wall == -1
        if not base.any():
            return self.trench(wall, point, fraction, clock)
        value = np.empty(len(wall))
        space = np.zeros_like(point, dtype=float)
        rate, spread = np.zeros(len(wall)), np.zeros(len(wall))
        for row in np.flatnonzero(base):
            y, z = point[row, 1:]
            if y == 0 or z == 0:
                raise Refused('unresolved basal donor at a tile seam')
            # Native Y,Z,X order. The fixed lower X face has X index zero.
            tile = 4*int(y > 0)+2*int(z > 0)
            if tile not in self.tiles:
                raise Refused('no supplying stock on this basal tile')
            mean, trace = self.tiles[tile]
            s = Q(float(y))/self.dy + int(y < 0)
            t = Q(float(z))/self.dz + int(z < 0)
            # BirthSheet establishes mechanical inflow. The graph projection
            # can shift the sign boundary of that same Q2 face.
            if _evaluate(trace, s, t) <= 0:
                raise Refused('basal hit outside projected supply')
            value[row] = mean
        other = ~base
        if other.any():
            value[other], space[other], rate[other], spread[other] = self.trench(
                wall[other], point[other], fraction[other], clock[other])
        return value, space, rate, spread
