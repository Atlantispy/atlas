"""Heat that the rock of a new trench collar takes along through its faces (#138).

Ordinary transport moves each issued volume at the birth temperature of whoever gives it. Near the contact the rock has
taken heat from the other plate, or lost some to it. This adds that up over the face and the interval, from the same
temperature and the same flow that the collar's heat is solved with. Heat made in the rock is ordinary and isn't in here.
"""
from fractions import Fraction as Q
import math
from typing import NamedTuple

import numpy as np
from scipy.special import erfc

from atlas_tectonics.integration.heat.mimetic_heat import _q
from atlas_tectonics.regional.execution3d import _cancel
from . import contact_outer
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused
from .contact_paths import backtrace

_AXIS = {'z': 0, 'x': 1, 'y': 2}                    # native sides are named east, north, up
_PART = (1, 4, 2)                                   # of a native cell's number, by axis
_LAYER = np.array([0., .5, 1., 2., 3.5, 5.5, 8.])   # widths from its middle. Beyond, nothing is left of it
_LAYER = np.r_[-_LAYER[:0:-1], _LAYER]


class Booked(NamedTuple):
    m: dict                                         # J above the giver's birth temperature, by route
    error_j: dict                                   # the most it is out by
    bound: dict                                     # whether that is certain, or only an estimate


class _Face(NamedTuple):
    axis: int
    span: list                                      # from and to in x, y, z, m
    speed: object                                   # m/s along the axis, at x, y, z
    owners: tuple                                   # the native cell on the lower and the upper side, None outside
    sides: tuple                                    # 0 for the left plate's rock, 1 for the right one's, by direction
    heat: np.ndarray                                # K m3 along the axis and against it
    error: np.ndarray


def _nodes(breaks, points):
    """Gauss-Legendre in every piece between breaks, which are last."""
    at, weight = np.polynomial.legendre.leggauss(points)
    low, size = breaks[..., :-1, None], np.diff(breaks)[..., None]
    return tuple(v.reshape(breaks.shape[:-1]+(-1,)) for v in np.broadcast_arrays(low+size*(at+1)/2, size*weight/2))


class CarriedRock:
    """Pass as watch to contact_field.solve for the first interval, then ask `book`.

    ``streams`` is from `contact_streams.extract`, and what a reservoir gives is left to its owner. ``outside`` is the
    trial's `contact_outer.Beyond`, ``sides`` the plates as 0 for the left and 1 for the right one. Rock that enters from
    outside has the temperature of the trench there, and all other that of the ``sheet``. The solve adds what the walls
    change.
    """

    def __init__(self, sheet, outside, streams, faces, sides, top_m, turned, cancel):
        self.sheet, self.outside, self.streams, self.faces, self.sides = sheet, outside, streams, faces, sides
        self.top, self.turned, self.cancel = float(top_m), turned, cancel
        self.through = {}
        for key, port in streams.ports.items():
            if port.native and port.donor[0] != 'reservoir' and port.native['side'] not in ('x0', 'x1'):
                name = port.native['face_id']
                if name not in self.through:
                    self.through[name] = self._native(port.native), set()
                self.through[name][1].add(port.sign)
        for face, signs in self.through.values():
            fine, rough = (self._add(face, signs, (0., 1.), None, self._alone, n) for n in (8, 6))
            face.heat[:] = fine
            face.error[:] = abs(fine-rough)

    def _native(self, row):
        interior, lower, upper = self.sheet.interior, row['lower'], row['upper']
        cell = upper if lower is None else lower
        axis = _PART.index(upper-lower) if row['side'] is None else _AXIS[row['side'][0]]
        half = [cell//part % 2 for part in _PART]
        middle, step = interior.middle, interior.step
        span = [(m+(h-1)*d, m+h*d) for m, h, d in zip(middle, half, step, strict=True)]
        span[axis] = (middle[axis] if row['side'] is None else span[axis][lower is not None],)*2
        # The projection added the same speed everywhere on a face. Three points a direction are exact for the rest.
        at = [_nodes(np.array(pair), 3) if a != axis else (np.array(pair[:1]), np.ones(1)) for a, pair in enumerate(span)]
        (x, y, z), weights = (np.meshgrid(*(v[i] for v in at), indexing='ij') for i in (0, 1))
        area = np.prod(weights, axis=0)
        short = float(_q(row['signed_volume_m3']))/float(DURATION)-(area*interior.rock(x, y, z, 0.)[..., axis]).sum()
        speed = short/area.sum()
        return _Face(axis, span, lambda x, y, z: interior.rock(x, y, z, 0.)[..., axis]+speed, (lower, upper),
                     (0, 1) if axis == 1 else (half[1],)*2, np.zeros(2), np.zeros(2))

    def _add(self, face, signs, window, step, kelvin, points):
        """K m3 along the axis and against it, in this part of the interval."""
        found = np.zeros(2)
        low, high = map(math.sqrt, window)          # in the root of the time, as the layer grows
        breaks = [np.array(pair[:1]) if a == face.axis else np.array(pair) for a, pair in enumerate(face.span)]
        for a in (0, 2):
            if a == face.axis:
                continue
            if step:
                breaks[a] = np.r_[breaks[a], step.cuts[a]]
            if face.axis != 1:                      # the flow may turn round on the way along the contact
                at = [np.full(3, float(pair[0])) for pair in face.span]
                at[1][:], at[a] = 0., np.linspace(*face.span[a], 3)
                turns = np.roots(np.polyfit([0, .5, 1], face.speed(*at), 2))
                turns = turns[np.isreal(turns)].real
                breaks[a] = np.r_[breaks[a], face.span[a][0]+turns*np.diff(face.span[a])]
            breaks[a] = np.unique(np.clip(breaks[a], *face.span[a]))
        (x, by_x), (z, by_z) = (_nodes(breaks[a], points) if a != face.axis else (breaks[a], np.ones(1)) for a in (0, 2))
        for root, weight in zip(*_nodes(np.array([low, high]), points), strict=True):
            _cancel(self.cancel)
            f = root*root
            if face.axis == 1:
                y, by_y = np.full((len(x), 1), float(face.span[1][0])), np.ones((len(x), 1))
            else:
                front = x*math.tan(self.turned(f))
                if step:
                    cuts = np.add.outer(front, step.cuts[1])
                else:                               # the rock inside carries the layer along, and outside it turns
                    layer = (2*math.sqrt(float(DIFFUSED)*f)+self.outside.moves*f)*_LAYER
                    cuts = np.hstack([np.add.outer(middle, layer) for middle in (0*x, front)[:1+(None in face.owners)]])
                y, by_y = _nodes(np.sort(np.clip(cuts, *face.span[1])), points)
            place = np.broadcast_arrays(x[:, None, None], y[:, :, None], z)
            area = by_x[:, None, None]*by_y[:, :, None]*by_z*2*root*weight*float(DURATION)
            flow = area*face.speed(*place)
            for i, sign in enumerate((1, -1)):
                on = flow*sign > 0
                if sign in signs and on.any():
                    at = [v[on] for v in place]
                    if face.owners[i] is not None:  # just inside, where it comes from
                        at[face.axis] = at[face.axis]-sign*self.sheet.interior.step[face.axis]*2**-40
                    found[i] += sign*flow[on]@kelvin(face, i, *at, f)
        return found

    def _alone(self, face, way, x, y, z, f):
        """K above the birth temperature of the giver's plate, as if there were no walls."""
        sheet = self.sheet
        if face.owners[way] is None:
            above = contact_outer.temperature(self.outside.record, x, y, self.top, f, self.turned(f))-sheet.left
        else:
            path = backtrace(sheet.interior, x, y, z, f, cancel=self.cancel, stop_at_wall=sheet.incoming is not None)
            above, born = np.empty(len(x)), path.wall == 0
            above[born] = sheet.jump/2*erfc(-path.point[born, 1]/(2*np.sqrt(path.clock[born])))
            if not born.all():
                hit = ~born
                came = sheet.incoming(path.wall[hit], path.point[hit], path.fraction[hit], path.clock[hit])
                above[hit] = came[0]-sheet.left
        return above-sheet.jump*face.sides[way]

    def __call__(self, step):
        def changed(face, way, *place):
            return step.at(*place)[0]
        for face, signs in self.through.values():
            fine, rough = (self._add(face, signs, (step.start, step.end), step, changed, n) for n in (4, 3))
            face.heat[:] += fine
            face.error[:] += abs(fine-rough)

    def book(self):
        """The heat of every route. A face knows the heat of all that goes one way. The largest route from the right plate
        gets it, and whatever little goes elsewhere keeps its full charge. Nothing is certain about another plate's rock."""
        m, error, bound, largest, ports = {}, {}, {}, {}, self.streams.ports
        for key, port in ports.items():
            if port.donor[0] == 'reservoir':
                continue
            m[key], error[key], side = Q(0), self.streams.charge_j[key], self._side(port)
            name = port.native and port.native['face_id']
            if name in self.through:
                face, way = self.through[name][0], (1-port.sign)//2
                bound[key] = side == face.sides[way]
                if bound[key]:
                    largest[name, way] = max(largest.get((name, way), key), key, key=lambda k: ports[k].volume_m3)
            else:
                error[key], bound[key] = self._apart(port, side, error[key])
        for (name, way), key in largest.items():
            face = self.through[name][0]
            others = sum((error[k] for k, p in ports.items() if k in m and k != key and p.native
                          and (p.native['face_id'], (1-p.sign)//2) == (name, way)), Q(0))
            m[key], bound[key] = HEAT_CAPACITY*Q(face.heat[way]), False
            error[key] = HEAT_CAPACITY*Q(face.error[way])+others
        return Booked(m, error, bound)

    def _side(self, port):
        return port.donor[1]//4 if port.donor[0] == 'collar' else self.sides.get(port.donor[1])

    def _apart(self, port, side, charge):
        """The most of a route whose flow isn't known in detail, or that is far from the contact, and if that is certain."""
        if port.native:
            x, y, _ = self._native(port.native).span
        elif len(port.patches) != 1:
            raise Refused('rock beside the block needs its one cut')
        else:
            ring = np.asarray(self.faces[port.patches[0][0]][0], float)
            low, high = ring.min(0), ring.max(0)
            x, y = zip(low[:2], high[:2], strict=True)
        depth = contact_outer.depths(*np.meshgrid(x, y), (0., self.turned(1.)))
        here = 0 if depth.max() <= 0 else 1 if depth.min() >= 0 else None
        # Rock that never was nearer than this has met no more than the outermost part of the layer. That is certain only
        # at the ends of the collar. A cut under the block is where it was at the end, not where all of it went through.
        left = 0. if here is None else np.abs(depth).min()-max(self.outside.moves, abs(self.top))
        if left > 0 and side == here:
            most = contact_outer._off(self.outside.record, left, 1.)
            return HEAT_CAPACITY*port.volume_m3*Q(float(most)), bool(port.native)
        if left > 0 or side is None or port.native:
            return charge, False
        flat = np.flatnonzero(low == high)
        if len(flat) != 1 or flat[0] == 1:
            raise Refused('rock beside the block needs a flat cut')
        axis, speed = int(flat[0]), float(port.volume_m3)/float(np.prod((high-low)[low != high]))/float(DURATION)
        face = _Face(axis, list(zip(low, high, strict=True)), lambda x, y, z: np.full(x.shape, speed), (None, None),
                     (side,)*2, None, None)
        return HEAT_CAPACITY*Q(abs(self._add(face, {1}, (0., 1.), None, self._alone, 8)[0])), False
