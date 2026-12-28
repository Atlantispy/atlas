"""Isolated donor trial on the carved collar base (#138)."""
from fractions import Fraction as Q

import numpy as np

from atlas_tectonics.integration.geometry.native_faces import _evaluate
from atlas_tectonics.integration.geometry.wall_measures import _decode
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from .contact_layer import HEAT_CAPACITY, Refused


class BasalEntry:
    """What rock carries in, with a uniform interval mean on each supplying tile.

    Use OriginStep.stock_outlet_k and BasalAggregate.outlet_j from the same
    directed transfers. It does not smooth between stocks or establish their
    continuous mixing histories, label support away from a hit or error bounds.
    Other supported entrants use the caller's TrenchEntry.
    """

    def __init__(self, interior, streams, stock_outlet_k, outlet_j, trench, *, birth=None):
        self.birth = birth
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
        if self.birth is None:
            return self._stage(wall, point, fraction, clock)
        # backtrace_stages gives a shared endpoint to the earlier stage.
        early = fraction <= 1.
        value = np.empty(len(wall))
        for use, entry, start in ((early, self.birth, 0.), (~early, self, 1.)):
            if use.any():
                value[use] = entry._stage(wall[use], point[use], fraction[use]-start, clock[use])
        return value

    def _stage(self, wall, point, fraction, clock):
        base = wall == -1
        if not base.any():
            return self.trench(wall, point, fraction, clock)
        value = np.empty(len(wall))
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
            # The backward path establishes mechanical inflow. The graph projection
            # can shift the sign boundary of that same Q2 face.
            if _evaluate(trace, s, t) <= 0:
                raise Refused('basal hit outside projected supply')
            value[row] = mean
        other = ~base
        if other.any():
            value[other] = self.trench(wall[other], point[other], fraction[other], clock[other])
        return value


def encode_birth_entry(entry):
    """Encode an age-zero BasalEntry for JSON restart storage, or None if absent."""
    if entry is None:
        return None
    return dict(
        tiles={
            str(tile): [float(mean).hex(), [[i, j, _enc(q)] for (i, j), q in trace.items()]]
            for tile, (mean, trace) in entry.tiles.items()
        },
        record={key: entry.trench.record[key] for key in ('T_L', 'T_R', 'age', 'kind', 'ring')},
        top=float(entry.trench.top).hex(),
    )


def restore_birth_entry(payload, interior, turns, cancel):
    """Restore an age-zero BasalEntry from JSON payload, interior, turns and cancel."""
    if payload is None:
        return None
    from .contact_entrant import TrenchEntry

    t0, dt = float(turns[0]), float(turns[1])-float(turns[0])
    obj = object.__new__(BasalEntry)
    obj.birth = None
    obj.dy, obj.dz = (Q(float(v)) for v in interior.step[1:])
    obj.tiles = {
        int(tile): (float.fromhex(mean), {(int(i), int(j)): _q(q) for i, j, q in trace})
        for tile, (mean, trace) in payload['tiles'].items()
    }
    obj.trench = TrenchEntry(
        payload['record'],
        float.fromhex(payload['top']),
        lambda f, t0=t0, dt=dt: t0+f*dt,
        cancel,
    )
    return obj
