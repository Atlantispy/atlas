"""How wrong a moving contact's heat can be, for any speeds (#138).

While the plates keep one speed, ``contact_layer`` compares its heat with the exact solution. After a change there is
none. Here the same layer is solved again as v, polynomials in the distance x, the time t and the share s of the
greatest speed. What v gets wrong in the heat equation, r = v_t + a v_x - D v_xx, is then a polynomial too, and its
coefficients are calculated.

The error e of v can only grow by r: the area under |e| rises by at most the integral of |r|, whatever the speeds. At
a trench rock comes in on the left and leaves at the contact, which takes u |e(0)| away. At a ridge rock leaves on both
sides, and what new rock brings is known. So the heat right of the contact is wrong by at most that area, and so is
all the heat that has sunk since birth.

Every bound below holds for the numbers as stored. |r| is bounded by its root mean square over each piece, which is
exact in Legendre polynomials. Rounding is at most ROUND of the same sums with all terms made positive.
"""
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from functools import lru_cache
import math
from typing import NamedTuple

import numpy as np
from numpy.polynomial import legendre
from threadpoolctl import threadpool_limits

from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from atlas_tectonics.mechanics.pressure_midpoint_values import _add, _scale
from .contact_layer import DIFFUSED, HEAT_CAPACITY, Refused, moments
from .contact_profile import _pack, _unpack

SPACE, TIME, SHARE = 16, 8, 15                      # degrees
ROUND = 2.**-45                                     # more than 250 roundings, no sum here has half as many
_NEAR = [.25, .625, 1.5, 4., 10., 24., 80.]         # m from the contact, just after birth
_FAR = [270., 700., 1500., 3000., 6000., 10000., 20000., 40000., 70000.]
_BIRTH = [(2.**-13, _NEAR+_FAR[:3]), (2.**-7, [10., 24., 80.]+_FAR[:4])]        # until this part of the first interval
_LATE = [(1, [24., 80.]+_FAR[:5]), (6, [80.]+_FAR[:5]), (16, [80.]+_FAR[:6]), (50, [80.]+_FAR[:7]),
         (160, [80.]+_FAR[:8]), (333, [80.]+_FAR)]  # until this age. No mesh splits an earlier one's element, and
#                                                     each reaches past 68 m an interval and 4 sqrt(4 D t)
_TAU = 2.**-24                                       # of an interval: where v starts

_nodes = lambda n: -np.cos(np.pi*np.arange(n+1)/n)
_Z = _nodes(SPACE)
_Y = np.append(-1., np.sort(legendre.legroots([0.]*(TIME-1)+[-1., 1.]).real))             # start, and Radau's nodes
_SHARES = (1+_nodes(SHARE))/2
_FIT, _FIT_T, _FIT_S = (np.linalg.inv(legendre.legvander(v, len(v)-1)) for v in (_Z, _Y, 2*_SHARES-1))


def _slope(n):
    """Legendre coefficients of the derivative, exact."""
    return np.array([[2.*k+1 if k < j and (j-k) % 2 else 0. for j in range(n+1)] for k in range(n+1)])


# An element is stored as its two end values and its coefficients from the second degree on. Neighbours share the end
# value, so v has no jump. _VALUE turns that into all coefficients.
_VALUE = np.eye(SPACE+1)
_VALUE[0] = [.5, .5]+[-1.*(j % 2 == 0) for j in range(2, SPACE+1)]
_VALUE[1] = [-.5, .5]+[-1.*(j % 2) for j in range(2, SPACE+1)]
_DX = _slope(SPACE)@_VALUE
_DXX = _slope(SPACE)@_DX
_ALT = (-1.)**np.arange(SPACE+1)
_DT = _slope(TIME)
_START = (-1.)**np.arange(TIME+1)
_FASTER = np.zeros((SHARE+2, SHARE+1))              # coefficients in s times s
for _k in range(SHARE+1):
    _FASTER[_k, _k] = .5
    _FASTER[_k+1, _k] = (_k+1)/(2*_k+1)/2
    if _k:
        _FASTER[_k-1, _k] = _k/(2*_k+1)/2
_FIRST = legendre.legvander(_Z, SPACE)@_slope(SPACE)@_FIT                  # derivative at the nodes
_LAG, _MIX = np.linalg.eig((legendre.legvander(_Y, TIME)@_slope(TIME)@_FIT_T)[1:, 1:])
_LAG, _MIX, _UNMIX = _LAG[_LAG.imag > 0], _MIX[:, _LAG.imag > 0], np.linalg.inv(_MIX)[_LAG.imag > 0]
_BY_X, _BY_T = 1/(2*np.arange(SPACE+1)+1.), 1/(2*np.arange(TIME+1)+1.)


def _growing(start, end):
    """Cuts of the time since something began, each piece at most 1.6 times as far from it at its end as at its start."""
    return np.geomspace(start, end, math.ceil(math.log(end/start)/math.log(1.6))+1)


_CHANGED = np.append(0., _growing(1e-6, 1.))        # the contact's temperature goes like the root of the time at first
_KEPT = np.array([0., .5, 1.])


@lru_cache(None)
class _Mesh:
    def __init__(self, *half):
        self.edges = np.array([*(-v for v in half[::-1]), 0., *half])
        self.mid, self.half = len(half), np.diff(self.edges)/2
        self.x = (self.edges[:-1]+self.half)[:, None]+self.half[:, None]*_Z


@lru_cache(None)
def _part(start, width):
    """Legendre polynomials over a part of their element, in those of the part. Exact until each number is rounded."""
    n = SPACE+1
    rows = [[Q(1)]+[Q(0)]*SPACE]

    def times(row):                                 # the element's own coordinate times this polynomial
        out = [start*v for v in row]+[Q(0)]
        for k, v in enumerate(row):
            out[k+1] += width*v*Q(k+1, 2*k+1)
            if k:
                out[k-1] += width*v*Q(k, 2*k+1)
        return out[:n]
    rows.append(times(rows[0]))
    for k in range(1, SPACE):
        rows.append([(Q(2*k+1)*a-k*b)/(k+1) for a, b in zip(times(rows[k]), rows[k-1], strict=True)])
    return np.array([[float(v) for v in row] for row in rows]).T


def _rms(value, size, weights):
    """Bounds of the root mean square of polynomials in the last axes, from coefficients and what they are made of."""
    square = (np.abs(value)+ROUND*size)**2
    for by in weights[::-1]:
        square = square@by
    return np.sqrt(square)


def _joined(before, old, after, new, right):
    """Bounds of the area between two solutions at one time, summed over the coefficients in s. The new mesh has no
    edge of its own except past the old one's ends, where v was the plate's temperature. Each solution comes with the
    size of the terms it was added up from."""
    total = 0.
    for i, (low, high) in enumerate(zip(new.edges, new.edges[1:], strict=False)):
        mine = _VALUE@after[0][:, i].T, np.abs(_VALUE)@after[1][:, i].T
        if high <= old.edges[0] or low >= old.edges[-1]:
            value, size = mine
            if i >= new.mid:
                value[0, 0] -= right
                size[0, 0] += abs(right)
            total += 2*new.half[i]*_rms(value.T, size.T, [_BY_X]).sum()
            continue
        first, last = np.searchsorted(old.edges, [low, high])
        for j in range(first, last):
            part = _piece(old, j, low, high)
            value = part@mine[0]-_VALUE@before[0][:, j].T
            size = np.abs(part)@mine[1]+np.abs(_VALUE)@before[1][:, j].T
            total += 2*old.half[j]*_rms(value.T, size.T, [_BY_X]).sum()
    return total


def _piece(old, j, low, high):
    a, b, low, high = (Q(float(v)) for v in (old.edges[j], old.edges[j+1], low, high))
    return _part((a+b-low-high)/(high-low), (b-a)/(high-low))


class _Step:
    """One piece of time at every share of the speed: v meets the heat equation at the nodes, and has no kinks there."""

    def __init__(self, mesh, step, speeds, supply):
        half, inner = mesh.half[:, None, None], slice(1, -1)
        by = _D/half**2*(_FIRST@_FIRST)-speeds[..., None, None]/half*_FIRST                 # share, element, node, node
        rate = 2/step*_LAG[:, None, None, None, None]
        self.by, self.ends = by[..., inner, :], _FIRST[[0, -1]]/half                        # slopes at both ends
        self.solve = np.linalg.inv(rate*np.eye(SPACE-1)-by[..., inner, inner])              # mode in time first
        self.reach = self.solve@by[..., inner, [0, -1]]
        self.own = self.ends[..., [0, -1]]+self.ends[..., inner]@self.reach
        self.given = self.ends[..., inner]@self.solve
        count = len(mesh.half)
        edges = np.zeros((*self.own.shape[:2], count+1, count+1), complex)
        i = np.arange(count)
        for row, sign in ((0, 1), (1, -1)):         # the slope after an edge less the one before it
            for column in (0, 1):
                edges[..., i+row, i+column] += -sign*self.own[..., row, column]
        edges[..., mesh.mid, mesh.mid] += supply/_D
        edges[..., [0, -1], :] = 0.
        edges[..., 0, 0] = edges[..., -1, -1] = 1.
        self.edges, self.supply, self.mid = np.linalg.inv(edges), supply/_D, mesh.mid

    def at(self, start, new):
        """Values at the nodes: share, element, node, time, with the start as the first time."""
        ones, whole = _UNMIX.sum(1)[:, None, None, None], start[..., None]
        load = ones*(self.by@whole)[..., 0]         # solve for what changes, which keeps its rounding small
        slopes = (self.given@load[..., None]+ones[..., None]*(self.ends@whole))[..., 0]
        jump = np.zeros((*slopes.shape[:2], slopes.shape[2]+1), complex)
        jump[..., 1:-1] = slopes[..., 1:, 0]-slopes[..., :-1, 1]
        jump[..., self.mid] += self.supply*(new-start[:, self.mid, 0])*ones[..., 0, 0]
        ends = (self.edges@jump[..., None])[..., 0]
        ends = np.stack((ends[..., :-1], ends[..., 1:]), -1)
        inner = (self.solve@load[..., None]+self.reach@ends[..., None])[..., 0]
        found = np.concatenate((ends[..., :1], inner, ends[..., 1:]), -1)
        later = whole+2*np.einsum('tk,ksej->sejt', _MIX, found).real
        return np.concatenate((whole, later), -1)


_D = float(DIFFUSED)


class _Layer:
    """v for one contact, in units of its contrast above the left plate, with bounds of everything it gets wrong."""

    def __init__(self, ridge, right, new):
        self.ridge, self.right, self.new = ridge, right, new
        self.mesh, self.area, self.solved = _Mesh(*_BIRTH[0][1]), 0., (None, None)
        self.sunk = np.array([[Q(0)]*(SHARE+2), [0.]*(SHARE+2)])            # K m since birth: exact sum, and its terms' sizes

    def birth(self, top):
        """The jump spreads without motion until _TAU. All that motion can change by then is charged."""
        mesh, width = self.mesh, math.sqrt(4*_D*_TAU)
        w = np.zeros((SHARE+1, len(mesh.half), SPACE+1))
        w[0, mesh.mid:, :2] = self.right
        off, reach = 0., 0.
        for i in np.flatnonzero(np.abs(mesh.edges[:-1]+mesh.half) < 6*width):
            true = np.array([_spread(x/width) for x in mesh.x[i]])
            fit = np.array([true[0], true[-1], *(_FIT@true)[2:]])
            w[0, i] = self.right*fit
            near, far = sorted(np.abs(mesh.edges[i:i+2])/width)
            reach = max(reach, far)
            # 3 is the most that 17 such nodes can enlarge an error at them. Between them Cramer's bound of the
            # derivative counts, |H16(y) exp(-y^2/2)| <= 1.0865 2^8 sqrt(16!).
            most = 3*(np.abs(legendre.legvander(_Z, SPACE)@_VALUE@fit-true).max()+1e-13)
            most += (1.01*1.0865*2**8*math.sqrt(math.factorial(SPACE)/math.pi)*math.exp(-near**2/2)
                     * (mesh.half[i]/width)**(SPACE+1)/2**(SPACE-1)/math.factorial(SPACE+1))
            off += 2*mesh.half[i]*most
        off += width*math.exp(-reach**2)/(2*reach)  # the jump's tails past these elements
        self.w = w, np.abs(w)
        middle = self.right/2
        moved = top*_TAU*(abs(middle)+(abs(middle-self.new) if self.ridge else 0.))
        self.area += off*abs(self.right)+moved
        self._sink(top, np.append(middle*_TAU, np.zeros(SHARE)))

    def _sink(self, top, contact):
        """``contact``: the integral of the contact's temperature over the time, by coefficient in s."""
        self.sunk += np.array([[Q(float(v)) for v in top*(_FASTER@contact)], top*(_FASTER@np.abs(contact))])

    def conduct(self, top, mesh, cuts):
        speeds = top*_SHARES[:, None]*(np.where(np.arange(len(mesh.half)) < mesh.mid, -.5, .5) if self.ridge
                                       else np.arange(len(mesh.half)) < mesh.mid)
        old = np.einsum('sm,mej->sej', legendre.legvander(2*_SHARES-1, SHARE), self.w[0])
        begin = np.array([self._nodes(mesh, w) for w in old])
        for step in np.diff(np.round(np.asarray(cuts)*2**52)/2**52):                        # so that they add up exactly
            key = top, step, len(mesh.half)
            if key != self.solved[0]:
                self.solved = key, _Step(mesh, step, speeds, top*_SHARES if self.ridge else 0.)
            found = self.solved[1].at(begin, self.new)
            begin = found[..., -1]
            w = np.einsum('ij,sejt->seit', _FIT, found)
            w[:, :, 0], w[:, :, 1] = found[:, :, 0], found[:, :, -1]
            self._take(np.einsum('ms,kt,seit->meik', _FIT_S, _FIT_T, w, optimize=True), mesh, top, step)

    def _take(self, w, mesh, top, step):
        """This piece of v, as stored: fix its ends, charge what is wrong with it and add what sinks."""
        for edge, side, value in ((0, 0, 0.), (-1, 1, self.right)):         # the far ends, exactly
            w[:, edge, side], w[0, edge, side, 0] = 0., value
        w[:, 1:, 0] = w[:, :-1, 1]
        size = np.abs(w).sum(-1)
        self.area += _joined(self.w, self.mesh, (w@_START, size), mesh, self.right)+self._wrong(w, mesh, top, step)
        self._sink(top, step*w[:, mesh.mid, 0, 0])
        self.w, self.mesh = (w.sum(-1), size), mesh

    def _nodes(self, mesh, w):
        """One speed's solution at another mesh's nodes."""
        x, old = mesh.x, self.mesh
        i = np.clip(np.searchsorted(old.edges, x, side='right')-1, 0, len(old.half)-1)
        z = (x-old.edges[i])/old.half[i]-1
        value = (legendre.legvander(np.clip(z, -1, 1), SPACE)*(w@_VALUE.T)[i]).sum(-1)
        value = np.where(x < old.edges[0], 0., np.where(x > old.edges[-1], self.right, value))
        value[mesh.mid-1, -1] = value[mesh.mid, 0]
        return value

    def _wrong(self, w, mesh, top, step):
        """Bounds of the integral of |r| over one piece of time, with each kink as D times its jump in slope."""
        half, left = mesh.half[:, None, None], np.arange(len(mesh.half)) < mesh.mid
        speed = (np.where(left, -.5, .5) if self.ridge else np.where(left, 1., 0.))*top
        found = []
        for own, less in ((lambda v: v, -1.), (np.abs, 1.)):                # the sum, then all its terms made positive
            v = own(w)
            slope = own(_DX)@v/half
            r = np.zeros((SHARE+2, *w.shape[1:]))
            r[:-1] = 2/step*(own(_VALUE)@v@_DT.T)+less*_D/half**2*(own(_DXX)@v)
            r += np.einsum('nm,mejk->nejk', _FASTER, own(speed)[:, None, None]*slope)
            ends = np.zeros((SHARE+2, len(half)+1, TIME+1))
            ends[:-1, :-1] = own(_ALT)@slope
            ends[:-1, 1:] += less*slope.sum(2)
            if self.ridge:
                middle = v[:, mesh.mid, 0].copy()
                middle[0, 0] += less*own(np.float64(self.new))
                ends[:, mesh.mid] += less*top/_D*(_FASTER@middle)
            found.append((r, ends))
        (r, ends), (size, most) = found
        return step*float((_rms(r, size, [_BY_X, _BY_T])@(2*mesh.half)).sum()+_D*_rms(ends, most, [_BY_T]).sum())

    def crossed(self):
        """Heat right of the contact above the right plate, K m, by coefficient in s: value and size for rounding."""
        width, (w, terms) = 2*self.mesh.half[self.mesh.mid:], (v[:, self.mesh.mid:] for v in self.w)
        value, size = w@_VALUE[0], terms@np.abs(_VALUE[0])
        value[0] -= self.right
        size[0] += abs(self.right)
        return np.array([value@width, size@width])


def _spread(y):
    """erfc(-y)/2 to far more than double precision, for |y| up to ten."""
    with localcontext() as context:
        context.prec = 90
        y = Decimal(float(y))
        term, total, n = y, y, 0
        while abs(term) > Decimal('1e-30') or n < y*y:
            n += 1
            term *= -y*y/n
            total += term/(2*n+1)
        return float(Decimal('.5')+total/Decimal('3.14159265358979323846264338327950288').sqrt())


def saved(layer, top):
    """JSON from which `reference` goes on, bit for bit. ``top`` is the last interval's travel, as encoded already."""
    axes = np.argsort(layer.w[0].strides)[::-1]     # later sums follow the order in memory, to the last bit
    return dict(top=top, half=layer.mesh.edges[layer.mesh.mid+1:].tolist(), axes=axes.tolist(),
                w=[_pack(v.transpose(axes)) for v in layer.w], area=float(layer.area).hex(),
                sunk=[list(map(_enc, layer.sunk[0])), [float(v).hex() for v in layer.sunk[1]]])


def reference(record, tops, watch=None, prior=None):
    """Bounds of a whole contact's true heat, J, in each interval and since birth, for a record as it was at birth and
    the plates' relative motion in each interval, m at the outer radius.

    ``watch`` gets the solved layer as it is at the end, for `contact_shares.shares`. With ``prior``, from `saved`,
    ``tops`` are only the intervals since, and ``record`` is as it is after them."""
    ridge, moment = record['kind'] == 'ridge', moments(record)
    left, right = _q(record['T_L']), _q(record['T_R'])
    new = _q(record['T_new']) if ridge else left
    unit = (right-left) or (new-left) or Q(1)
    layer = _Layer(ridge, float((right-left)/unit), float((new-left)/unit))
    layer.unit = float(unit)
    parts = []                                      # the integral over the contact of each polynomial in s
    for n in range(SHARE+2):
        powers = [Q((-1)**(n+k)*math.comb(n, k)*math.comb(n+k, k)) for k in range(n+1)]
        total = Q(0), Q(0)
        for k, value in enumerate(powers):
            total = _add(total, _scale(moment(k), value))
        parts.append(total)

    def joules(modes, off, more=Q(0)):
        total = _scale(moment(1), more)
        for value, part in zip(modes[0], parts, strict=False):
            total = _add(total, _scale(part, Q(float(value))))
        spare = moment(0)[1]*Q((off+ROUND*float(modes[1].sum()))*(1+1e-11))     # and for adding up the area
        return _scale(_add(total, (-spare, spare)), HEAT_CAPACITY*unit)

    rows, travel, done, last, previous = [], Q(0), 0, {}, None
    if prior:
        done, travel, previous = record['age']-len(tops), _q(record['travel_m'])-sum(tops), _q(prior['top'])
        back = np.argsort(prior['axes'])
        layer.mesh, layer.area = _Mesh(*prior['half']), float.fromhex(prior['area'])
        layer.w = tuple(_unpack(v).transpose(back) for v in prior['w'])
        layer.sunk = np.array([list(map(_q, prior['sunk'][0])), list(map(float.fromhex, prior['sunk'][1]))])

    def since_birth():
        now = dict(transfer=(layer.crossed(), -travel*(new-right)/unit/2 if ridge else Q(0)))
        if not ridge:
            now['sink'] = layer.sunk.copy(), Q(0)
        return now

    with threadpool_limits(1):                      # more threads change the last bits
        if prior:
            last = since_birth()
        for age, top in enumerate(tops, done+1):
            speed, before = float(top), layer.area
            late = _Mesh(*next(half for most, half in _LATE if age <= most))
            if age == 1:
                layer.birth(speed)
                start = _TAU
                for end, half in _BIRTH:
                    layer.conduct(speed, _Mesh(*half), _growing(start, end))
                    start = end
                layer.conduct(speed, late, _growing(start, 1.))
            elif top == previous:
                layer.conduct(speed, late, _KEPT)
            else:
                layer.conduct(speed, late, _CHANGED)
            travel += Q(top)
            now, row = since_birth(), {}
            for name, (modes, more) in now.items():
                row[name+'_since_birth_j'] = joules(modes, layer.area, more)
                old, less = last.get(name) or (np.zeros_like(modes), Q(0))
                off = layer.area+(before if name == 'transfer' and age > 1 else 0.)
                row[name+'_reference_j'] = joules(np.array([modes[0]-old[0], modes[1]+old[1]]), off, more-less)
            rows.append(row)
            last, previous = now, top
    if watch:
        watch(layer)
    return rows


def score(record, tops, heats, watch=None):
    """The reference with the most that a run's (transfer_j, sink_j) of each interval can be off, and all since birth.
    ``watch`` is as for `reference`."""
    rows, sums = reference(record, tops, watch), [Q(0), Q(0)]
    for row, heat in zip(rows, heats, strict=True):
        sums = [a+b for a, b in zip(sums, heat, strict=True)]
        for i, name in enumerate(('transfer', 'sink')[:1 if record['kind'] == 'ridge' else 2]):
            row[name+'_error_j'] = max(abs(heat[i]-v) for v in row[name+'_reference_j'])
            row[name+'_since_birth_error_j'] = max(abs(sums[i]-v) for v in row[name+'_since_birth_j'])
    return rows


def drift(record, tops, offsets):
    """The most, J, that plates off by up to ``offsets`` can change what crosses and what sinks in each interval.

    ``offsets`` are how far, K, the left and the right plate are from their birth temperatures in each interval, either
    way. Each plate is off by the same everywhere, and may jump when an interval starts. An offset in one interval only
    is a contact born then less one born an interval later. The effects of all of them are added up without signs.
    """
    ridge, count = record['kind'] == 'ridge', len(tops)
    one = dict(record, T_L=_enc(Q(1)), T_R=_enc(Q(0)), T_new=_enc(Q(0)) if ridge else None)
    born = []
    for j in range(count):
        same = (rows for i, rows in enumerate(born) if tops[i:i+count-j] == tops[j:])
        born.append(next(same, None) or reference(one, tops[j:]))
    most = lambda bounds: max(map(abs, bounds))
    rows = []
    for n, top in enumerate(tops):
        row = {}
        for name in ('transfer', 'sink')[:1 if ridge else 2]:
            at = [born[j][n-j][name+'_reference_j'] for j in range(n+1)]
            left = [most((low-high, up-down)) for (low, up), (down, high) in zip(at, at[1:], strict=False)]
            right = [*left, most(at[n])]            # both plates off by the same change nothing that crosses
            rock = _scale(moments(record)(1), HEAT_CAPACITY*Q(top)) if name == 'sink' else (Q(0), Q(0))
            left.append(most(_add(at[n], rock)))    # and the rock that sinks is the left plate's
            row[name+'_j'] = sum(a*Q(x)+b*Q(y) for a, b, (x, y) in zip(left, right, offsets, strict=False))
        rows.append(row)
    return rows


class Term(NamedTuple):
    """The most, J, that one cause can put a result off. None where nobody knows."""
    interval_j: Q | None
    since_birth_j: Q | None = None                  # if it is known to be less than all intervals added up
    bound: bool = True                              # else only an estimate


# What can put each kind of result off. The solved field at the collar, the heat through its walls away from the
# trench, heat given to rock at once instead of evenly, and layer heat that rock carries through the collar unbooked:
_COLLAR = 'field', 'outside', 'timing', 'streams'
CAUSES = {'crossing': ('solution', 'background', 'left out', 'past range', *_COLLAR),
          'sink': ('solution', 'background', 'left out', 'past range', 'volume', 'unpaid', 'mixing', *_COLLAR),
          'supply': ('volume',), 'tile': ('background', *_COLLAR), 'wall': ('background', *_COLLAR),
          'walls': ('background', *_COLLAR), 'stream': ('contents', 'path', 'field'), 'outlet': ('sink payment',),
          'cell': ('shares', 'scaling', 'sink payment', 'left out', 'past range', 'mixing', 'capacity', 'origins',
                   'background', 'mesh', *_COLLAR)}
LIMIT = Q(1, 1000)                                  # of its scale, for every result
MOST_K = 1000                                       # above this contrast a temperature may be 1 K off, not 0.1%


def _collar(fields, opening, trial):
    """What the collar's solve can do to a contact's results and to a cell. Of each J wrong in there, no more than that J
    can cross the contact, sink or end in one cell. Through a wall it can pass more often, with rock and back."""
    if not opening:
        return dict.fromkeys(_COLLAR, Term(Q(0)))   # the rest of the group is background to this contact
    known = {}
    if trial is not None:
        off = trial.outside.error_j.values()
        known['outside'] = Term(None if None in off else sum(map(Q, off), Q(0)), bound=not trial.outside.guessed)
    gaps = [_q(row['stream_gap_j']) for row in fields['contacts'].values() if 'stream_gap_j' in row]
    certain = trial is not None and all(trial.carried.bound.values())
    return dict(known, streams=Term(sum(gaps), bound=certain)) if gaps else known


def _with(rows, terms):
    """The caller's own terms take the place of the ones found here, so that nothing counts twice."""
    for key, known in (terms or {}).items():
        if key not in rows or known.keys()-set(CAUSES[key[1]]):
            raise Refused(f'errors {sorted(known)} given for {key}, but there is no such result or cause')
        rows[key]['terms'].update(known)
    return rows


def _sure(row):
    """J that certainly flowed in the interval, or None if nobody bounded some error. `judge` adds it up since birth."""
    if row['scale_j'] is not None:
        return row['scale_j']
    known = [row['terms'].get(cause, Term(None)) for cause in CAUSES['wall']]
    if any(term.interval_j is None or not term.bound for term in known):
        return None
    return max(Q(0), row['heat_j']-sum((term.interval_j for term in known), Q(0)))


def booked_rows(name, built, *, trial, rocks):
    """Every heat that one contact booked in an interval, with what is known of its error, for `finish_outputs`.

    ``built`` is what `contact_build.build` returned. ``trial`` is the collar's solve, for its ``booked`` W, dX, dS, I
    and dI, its ``streams``, ``carried`` and ``outside``. ``rocks`` are the graph's volumes by (face, giver, taker).
    An 'outlet' is only a piece of rock into the sink that was made to pay; the others have no row here.
    """
    fields, record = built['group_fields'], built['post_record']
    found, layer = fields['contacts'][name], record['layers'][name]['layer']
    opening, trench = bool(layer['opening']), layer['kind'] == 'trench'
    contrast = abs(_q(layer['T_R'])-_q(layer['T_L']))
    trial = trial if opening else None              # a ridge in the same group has nothing to do with it
    booked = trial.booked if trial is not None else {}
    collar, rows = _collar(fields, opening, trial), {}

    def add(kind, place, heat, scale=None, **known):
        known = {cause.replace('_', ' '): value for cause, value in known.items()}
        rows[name, kind, place] = dict(age=layer['age'], heat_j=None if heat is None else abs(heat), scale_j=scale, terms={
            cause: value if isinstance(value, Term) else Term(value) for cause, value in known.items()
            if value is not None})

    has = lambda key: _q(found[key]) if found.get(key) is not None else None
    missed = lambda key: Term(*[has(key)]*2, bound=False)           # an estimate, of all since birth
    pair = opening and found.get('crossing_left_out_j')             # now, and since birth
    around = Term(*map(_q, pair), bound=False) if pair else missed('crossing_left_out_j')
    # Settle cancels intermediate excursions. Keep the cause for older score prefixes.
    shared = dict(past_range=Term(Q(0), Q(0)))
    if opening and trial is None:
        crossed = sunk = None
    else:
        sides = dict(record['contacts'])
        crossed = has('transfer_j')+sum(sides[face]*heat for face, heat in booked.get('dX', {}).items())
        sunk = has('sink_j')+sum(booked.get('dS', {}).values())
    add('crossing', None, crossed, solution=has('transfer_error_j'), left_out=around, **shared, **collar)
    if trench:
        add('sink', None, sunk, solution=has('sink_error_j'), volume=has('sink_gap_j'), mixing=_mixing(fields),
            unpaid=sum(abs(_q(v)) for v in fields['unpaid'].values()), left_out=missed('left_out_j'), **shared, **collar)
        payments, mixing = fields['K'], fields.get('outlet_mixing_j')
        for key in (payments | mixing if mixing else payments):
            rock = None if rocks is None else HEAT_CAPACITY*rocks[key]*min(contrast, MOST_K)
            paid = abs(_q(payments[key])) if key in payments else Q(0)
            if mixing and key in mixing:
                paid += _q(mixing[key])
            add('outlet', key, None, rock, sink_payment=paid)
    else:
        for right, side in enumerate(('left', 'right')):
            add('supply', side, _q(found['supply_j'][right]) if 'supply_j' in found else None, volume=has('supply_gap_j'))
    if not opening or trial is None:
        return rows
    for face, heat in booked['I'].items():
        add('tile', face, heat+booked['dI'][face])
    for face, heat in booked['W'].items():
        off = trial.outside.error_j.get(face, 0)
        add('wall', face, heat, outside=Term(None if off is None else Q(off), bound=face not in trial.outside.guessed))
    for key, port in trial.streams.ports.items():
        add('stream', key, trial.streams.m[key], HEAT_CAPACITY*port.volume_m3*contrast,
            contents=Term(trial.streams.charge_j[key], bound=trial.carried.bound.get(key, True)))
    add('walls', None, sum(map(abs, booked['W'].values()), Q(0)))
    return rows


def finish_outputs(name, rows, terms, scales):
    """The rows of `booked_rows`, changed in place, with all that is known of their errors, for `judge`.

    ``terms`` adds errors by (contact, kind, place) and cause: `score` and `drift` give some. ``scales`` has the J that
    certainly went through a wall, by face: what the contrast sends without the heating and the heating without the
    contrast, each less its error. They may cancel, so that the net heat says little.
    """
    _with(rows, terms)
    if (name, 'walls', None) not in rows:
        return rows
    for face, heat in (scales or {}).items():
        rows[name, 'wall', face]['scale_j'] = heat
    faces = [row for (_, kind, _), row in rows.items() if kind == 'wall']
    sizes, each = [_sure(row) for row in faces], [row['terms'] for row in faces]
    if None not in sizes:
        rows[name, 'walls', None]['scale_j'] = sum(sizes, Q(0))
    for cause in CAUSES['walls']:
        if all(cause in known and known[cause].interval_j is not None for known in each):
            total = sum((known[cause].interval_j for known in each), Q(0))
            rows[name, 'walls', None]['terms'].setdefault(cause, Term(total, bound=all(known[cause].bound for known in each)))
    return rows


def _mixing(fields):
    return _q(fields['short_j'])+_q(fields['rounding_j'])


def capacity_gap(exact_j_k, stored_j_k, hottest_k):
    """Uniform exact-Q kelvin bound for exact vs stored mesh heat capacities (#138).

    For positive capacities, hottest_k bounds absolute heat divided by capacity
    from the enthalpy zero, including divided shares and offsets. A contrast
    alone is insufficient. This covers conversion of the same heat only.
    The caller must account for mesh conduction separately.
    ``|C_ex - C_st| / min(C_ex, C_st) == max(|C_ex/C_st - 1|, |C_st/C_ex - 1|)`` covers both
    ``C_st < C_ex`` and ``C_st > C_ex`` whether ``hottest_k`` is measured via stored or exact
    capacity.
    """
    rel = max((abs(c_ex - c_st) / min(c_ex, c_st)
               for cell, c_ex in exact_j_k.items()
               for c_st in (Q(stored_j_k[cell]),)), default=Q(0))
    return rel * Q(hottest_k)


def cells(built, contrast_k, *, trial=None, origin_rounding_k=None, terms=None):
    """The temperature of each scored cell, including unshared wall and sink cells, for `judge`, as heat.

    ``origin_rounding_k`` is the origin error in K, one value for implicit transport or one per cell for GL3. It covers
    rounding and mixing by volume, not the layer's fixed heat capacity against transport's mass.
    """
    fields, record = built['group_fields'], built['post_record']
    collar = _collar(fields, any(row['layer']['opening'] for row in record['layers'].values()), trial)
    shared = {'past range': Term(Q(0), Q(0)), 'mixing': Term(_mixing(fields)), **collar}
    mixing = fields.get('cell_mixing_j')        # explicit transport bounds each cell, not only the whole graph
    rows = {}
    for cell, held in fields['capacity_j_k'].items():
        size = _q(held)
        known = {cause: Term(abs(_q(fields[key][cell])) if cell in fields[key] else Q(0))
                 for cause, key in (('scaling', 'changed'), ('sink payment', 'k'))}
        left = fields.get('left_out_cells_j')       # an estimate, of all since birth. Nought isn't listed
        left = None if left is None else _q(left[cell]) if cell in left else Q(0)
        known['left out'] = Term(left, left, bound=False)
        if mixing is not None:
            known['mixing'] = Term(_q(mixing[cell]) if cell in mixing else Q(0))
        if origin_rounding_k is not None:
            err = origin_rounding_k.get(cell, 0) if isinstance(origin_rounding_k, dict) else origin_rounding_k
            known['origins'] = Term(*[size*Q(err)]*2)
        rows[None, 'cell', cell] = dict(age=record['age'], heat_j=None, scale_j=size*min(Q(contrast_k), MOST_K),
                                        capacity_j_k=size, terms=shared | known)
    return _with(rows, terms)


def _worst(before, prior_unscored_mesh_k):
    """Cells change their names and mix. No cell starts further out than the worst one ended, whatever it is made of."""
    rows = [row for key, row in before.items() if key[1] == 'cell']
    if not rows:
        return None
    worst = {}
    for cause in {cause for row in rows for cause in row['terms']}:
        each = [(row['terms'].get(cause, Term(None)), row['capacity_j_k']) for row in rows]
        known = all(term.since_birth_j is not None for term, _ in each)
        most = max(term.since_birth_j/size for term, size in each) if known else None
        worst[cause] = most, all(term.bound for term, _ in each)
    if 'mesh' in worst:
        most, bound = worst['mesh']
        if prior_unscored_mesh_k is None:
            worst['mesh'] = most, False
        elif most is not None:
            worst['mesh'] = max(most, prior_unscored_mesh_k), bound
    return worst


def _worst_outlets(name, before):
    """Return (has_prior, ratio, bound) from the trench's sink. A save without it stays unresolved."""
    worst = before.get((name, 'sink', None), {}).get('outlet_worst')
    return (False, None, False) if worst is None else (True, *worst)


def judge(rows, before=None, *, prior_unscored_mesh_k=None):
    """Hold each result of `finish_outputs` and `cells` to its limit, for the interval and since birth.

    All causes are added up without signs. Heat is held to 0.1% of what certainly flowed: the row's own scale or the booked heat less its error,
    added up over the intervals whichever way it went, as long as each one's error had a bound. A cell is held to 0.1% of the contrast, or 1 K. A result has
    ``passed`` only if every cause has a bound; ``why`` tells what is in the way. Not passed means unresolved, since a
    bound that is too large proves nothing wrong.

    ``before`` is what this returned for the interval before, with faces and rock by the names they have now. Cells need
    no such names. What has no row there stays unresolved since birth. Outlets (like cells) need no names across
    intervals: ``outlet_worst`` stores the dimensionless cumulative worst E/V ratio on ``(name, 'sink', None)``, and an
    outlet's ``since_birth_j`` and ``error_j[1]`` are current-scale equivalents (``worst_ratio * scale``), not
    accumulated Joules.
    """
    before, done = before or {}, {}
    worst = _worst(before, prior_unscored_mesh_k)
    names = {key[0] for key in rows if key[1] in ('sink', 'outlet')}
    outlet_info = {name: _worst_outlets(name, before) for name in names}
    outlet_state = {}
    for key, row in rows.items():
        kind, first, prior = key[1], row['age'] == 1, before.get(key)
        name = key[0]
        if kind == 'cell' and worst is not None:
            size = row['capacity_j_k']
            prior = dict(terms={
                cause: Term(None, None if most is None else most*size, bound) for cause, (most, bound) in worst.items()})
        elif kind == 'outlet' and not first:
            has_prior, prev_ratio, prev_bound = outlet_info[name]
            if has_prior:
                scale_now = row['scale_j']
                last_total = (None if prev_ratio is None or scale_now is None else
                              prev_ratio if scale_now == 0 else prev_ratio*scale_now)
                prior = dict(terms={'sink payment': Term(None, last_total, prev_bound)})
            else:
                prior = None
        old, terms, why = prior['terms'] if prior else {}, {}, []
        for cause in CAUSES[kind]:
            now, last = row['terms'].get(cause, Term(None)), old.get(cause, Term(None))
            total, sure = now.since_birth_j, now.bound
            if total is None and now.interval_j is not None:
                if first:
                    total = now.interval_j
                elif last.since_birth_j is not None:
                    total, sure = ((max(last.since_birth_j, now.interval_j) if kind == 'outlet'
                                    else last.since_birth_j+now.interval_j),
                                   now.bound and last.bound)
            for most, bound, when in ((now.interval_j, now.bound, ''), (total, sure, ' since birth')):
                if most is None or not bound:
                    if not when or prior:
                        why.append((f'nobody bounded {cause}' if most is None else f'{cause} is only an estimate')+when)
                    break
            terms[cause] = Term(now.interval_j, total, sure)
        error = tuple(sum((term[i] or 0 for term in terms.values()), Q(0)) for i in (0, 1))
        scale = row['scale_j']
        if scale is None and row['heat_j'] is not None:
            scale = max(Q(0), row['heat_j']-error[0])
        both = scale
        if row['scale_j'] is None and any(term.interval_j is None or not term.bound for term in terms.values()):
            both = None
        if not first and kind not in ('cell', 'outlet'):
            both = prior['scale_j'][1]+both if prior and None not in (both, prior['scale_j'][1]) else None
        if not first and (not prior or both is None):
            why.append('nobody knows what certainly flowed since birth' if prior else 'the intervals before are missing')
        if scale is None:
            why.append('its heat is missing')
        for off, size, when in ((error[0], scale, 'in the interval'), (error[1], both, 'since birth'))[:1 if first else 2]:
            if size is not None and off > LIMIT*size:
                why.append(f'{float(100*off/size):.3g}% off {when}, over the limit' if size else
                           f'nothing certain flows {when}')
        done[key] = dict(row, terms=terms, error_j=error, scale_j=(scale, both), why=why, passed=not why)
        if kind == 'outlet':
            outlet_state.setdefault(name, []).append(done[key])
    for name in names:
        sink_key = name, 'sink', None
        if sink_key not in done:
            continue
        live = outlet_state.get(name, ())
        first = done[sink_key]['age'] == 1
        has_prior, prev_ratio, prev_bound = outlet_info[name]
        if not live:
            summary = (Q(0), True) if first else (prev_ratio, prev_bound) if has_prior else (None, False)
        else:
            ratios = [] if first else ([prev_ratio] if has_prior and prev_ratio is not None else None)
            bound = True if first else (has_prior and prev_bound)
            for out in live:
                now = out['terms']['sink payment']
                scale = out['scale_j'][0]
                bound = bound and now.bound
                if now.interval_j is None or scale is None or (scale == 0 and now.interval_j > 0):
                    ratios = None
                elif ratios is not None:
                    ratios.append(Q(0) if now.interval_j == 0 else now.interval_j/scale)
            summary = (None if ratios is None else max(ratios)), bound
        done[sink_key]['outlet_worst'] = summary
        ratio, sure = summary
        if not live and (ratio is None or not sure or ratio > LIMIT):
            why = ('nobody bounded sink payment since birth' if ratio is None else
                   'sink payment is only an estimate since birth' if not sure else
                   f'{float(100*ratio):.3g}% off since birth, over the limit')
            done[sink_key]['why'].append(why)
            done[sink_key]['passed'] = False
    return done
