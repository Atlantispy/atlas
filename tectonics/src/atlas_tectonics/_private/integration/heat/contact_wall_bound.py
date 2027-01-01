"""What leaves the collar through its walls beside the trench in the first two intervals, and how far a solve can
be off (#138).

T is the truth, R what we know, and heating is `Beyond.warmed`'s. The rest starts as a step between the plates. Lengths are
in sqrt(D), times in intervals, T in the contrast. n is out through the wall, y across the trench from the contact, w the
wall's third direction, up to and past its end. The frame turns with the right plate, so the contact stays at y = 0, that
plate is at rest and the left one comes in at one speed. Every speed is a polynomial on each side of the wall and of y = 0.

R is a sum of powers t^m E_m(n/sqrt t, y/sqrt t), m = 0, 1/2, 1 ... E_0 is the layer of rock at rest. A speed adds 1/2 to
m, a slope 1 and so on, so each E follows from those before it: (m - lap - x.grad/2) E_m = -(speeds.grad E_(m-1/2) +
slopes.grad E_(m-1) + ...). `_Wall` solves that at five places and puts a polynomial through them. Past an end of a wall
is another wall, or only the plates, and `_corner` and `_Round` are what the edge adds to both. Under the collar's base
there is no rock, and heat leaves by no other way than back.

The speeds change after the first interval. With two, the unit of time is both, `_FIRST` has those powers until the change
and `_LATER` goes on from there, R being the same just before and after. As the speeds only bend T then, R is a polynomial in the root
of the time since, by parts: E by places in time solves t dE/dt + (- lap - x.grad/2) E = the same right side. The lengths
still go by sqrt t since birth. y = 0 stays where it is and goes on at the new speed, so the strip's width isn't sqrt t times a
polynomial, but it's exact at every place in time.

No solution has to be trusted. Put R into the heat equation: what is left, r, is the orders not taken, how speeds change
along the wall, and what the polynomials leave inside elements, between them and where they end. T - R sends the sum of p r
through a face, where p is what a unit of heat put there sends out.

What p can be (`_Counts`). Take the path of the heat backwards: a random walk with drift.
- A half: at rest p is at most half the chance to get to the wall, for what crosses at y < 0 and comes back at y > 0 has one sign.
  One constant drift along y, U, moves both alike across the whole wall and both intervals. V holds what every rock and plate
  does otherwise. The right plate is at rest, so for it that is U itself. All that, up to V, adds the chain p <= p0 + sum V |grad K| * p,
  so at most erfcx(-V) times it. To get to a wall at the distance d takes a chance of erfc((d - V)/2) or less. Separate
  directions are separate walks, so chances multiply.
- The strip between the contact and y = 0, S wide: at rest p is the sum over it and over the time of |n|/(8 pi s^2)
  e^(-d^2/4s) = S/(2 pi) |n|/d^2 e^(-d^2/4), so at most S/(2 pi d) e^(-d^2/4). The drift U along y gives e^(U d/2) at most. The
  other speeds act once more on that: |grad K_s| <= 2/sqrt(e s) K_2s, and the mean of 1/d is largest around the strip, so
  after a time u it's at most c/u, c = sqrt(pi/2e) S/(2 pi) e^(U^2/4). It is also at most 1/(2 sqrt(pi u)), as p <= 1/2. The sum over
  the time is q/sqrt(pi) (1 - ln q), q = 2 sqrt(pi) c, or 1/sqrt(pi) once q > 1. Times V erfcx(-V) that is ``again``.
- Beside the hole: a walk that leaves through a part can go round its end and leave through it again, so p is not simply at
  most 1. Away from the part p has no jump, so it's the mean of p where the walk first gets there: at most the chance of that times
  `contact_outer._count`. That chance takes the noise through the wall as far as the wall, that along it as far as its end and that
  along y as far as the part, each less the most that speeds can do for it. The three noises are independent, whatever the
  speeds do within their limits, and those three excursions are what the chance here means, not that the part is really met. Heat in front of the wall
  that never gets to the hole's edge counts as if there were none. For the strip, what bends round the hole's edge adds
  at most a third of the free kernel, so 4/3 of it bounds all three quadrants. Integrating along y gives mass M1.
  The first gradient convolution uses that mass or the uniform limit, whichever is less. The rest of the Volterra series
  costs erfcx as above, with the two transverse speeds weighted by 1.12. Take the tighter limit at each time.
Nothing comes back from more than 2 km away (`_DEEP`): 4 km are 14 sqrt D, or 10 in the unit of two intervals, erfc 5 = 1.5e-12.

How r is summed. In each element the sum of p r is at most the root of the sum of r^2 times that of p^2. The first is exact:
r^2 is a polynomial of a degree that the points add up, but for the bell in the first orders and the ring's sines. What a
sum by 11 points or more leaves of those is at most their 22nd derivative's term, below 1e-9 of them here. For the second,
p falls with the distance and with the time that has gone, so each part of an element and of the time counts as its nearest
corner. Along the wall r is a polynomial of the eighth degree at most, so it's nowhere more than the sum of its sizes by
Chebyshev's polynomials, and those follow from nine places. What leaves by R itself is a polynomial, too, except for the
strip's width. That goes to 0 forty lengths of the wall away at the nearest, so twelve places leave nothing of it.
In `_Later` the time is summed likewise: per element r p is at most the root of the sum of r^2 over that part of the time, too, times that
of p^2. There r^2 is a polynomial but for powers of the root of 1/2 + v^2, v the root of the time since. Eight more points
change its charge by 5e-8 of itself. What the first interval leaves out counts until the end of both, for p goes on.
"""
from collections import deque
from contextlib import contextmanager, nullcontext
from copy import copy
from fractions import Fraction as Q
from functools import lru_cache
from itertools import chain
import math
import multiprocessing
from multiprocessing.connection import wait as _wait_conns
from types import SimpleNamespace
from typing import NamedTuple

import numpy as np
from numpy.polynomial import chebyshev, legendre
from scipy.linalg import eigh
from scipy.special import erf, erfc, erfcx

from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused, _q
from .contact_outer import _DEEP, _count, _strays
from .contact_score import Term

_D = float(DIFFUSED)
_UNIT = math.sqrt(_D)
_EDGES = 0., .001, .012, .08, .35, 1.1, 2.4, 4.2, 6.4, 9. # of elements, on both sides of 0
_FAR = 9., 27., 81., 243., 729.                     # and on: near birth a metre is this far
_ROUGH = _EDGES[:1]+_EDGES[2:]                      # beside a corner
_ALONG = 0., .1, .6, 1.6, 3., 5.4, 9.               # and along the wall
_TOP = 3.                                           # the last power of the time, and how much further it goes with two intervals
_MORE = 1.5
_ROOTS = np.linspace(0., 1., 25)                    # of the time
_CHANGE = math.sqrt(.5)                             # the root of the time when the speeds change, in two intervals
_PARTS = (0., .02, 7), (.02, .1, 10), (.1, .4, 11), (.4, 1., 12) # of the root of the time after that, over this, and their degrees
_ROUNDS = 12                                        # how often the speeds act once more there, at most, or until that
_CLOSE = 1e-10                                      # changes no more than this. What is left is charged
_SPREAD = 2/math.sqrt(math.pi)
_AT, _SHARE = (v/2 for v in legendre.leggauss(12))
_AT = _AT+.5
_WAVES = 9                                          # places along a wall. What is left there has the eighth degree at most
_CHEB_POINTS = chebyshev.chebpts1(_WAVES)
_CHEB = np.linalg.inv(chebyshev.chebvander(_CHEB_POINTS, _WAVES-1))

WALL_PARENT_DELTA_BYTES = 1789 << 20  # one wall process peaked at 1,875,210,240 B on interval 2's z+, the highest of two full runs before dev832's streaming; kept until a matched comparison
WALL_POST_SOLVE_DELTA_BYTES = 256 << 20  # post-solve scratch (<=88 MB shell, ~174 MB shares at I2; ~43 MiB measured RSS growth) + live course
WALL_WORKER_BYTES = 1789 << 20        # same allowance, plus LAUNCHER_BYTES in resource_room
FIELD_HELPER_BYTES = 192 << 20         # one collar helper: 127 MiB peak working set on interval 2, with room to spare
FIELD_ANSWER_BYTES = 192 << 20         # answers asked for and not yet used fill half; the rest is for those on their way
_WALL_POLL_TIMEOUT_S = 0.25


class Known(NamedTuple):
    """Heat out of the collar through one face, J."""
    contrast_j: float
    contrast_error_j: float
    heating_j: float
    heating_error_j: float | None                   # without `Beyond.entry_k` nobody knows it at the base
    since_birth: 'Known | None' = None              # if that isn't the same

    @property
    def error_j(self):
        return None if self.heating_error_j is None else self.contrast_error_j+self.heating_error_j


class _Birth:
    """How R goes by the time while the first speeds hold: by powers, up to the root ``end``. What goes by the order m here goes by
    places in time in `_Later`."""

    def __init__(self, end=1., more=0.):
        self.begin, self.end, self.more = 0., end, more

    def shift(self, m, power):
        """Where t^power times this order goes, and what times."""
        return m+power, 1.

    def sources(self, m, speeds):
        """The orders that ``speeds``, by the power of the time that they add, take here, 0 for the step, and how fast."""
        return [(m-power, v) for power, v in speeds.items()]

    def charges(self, m):
        """If what is left of this order counts."""
        return True

    def fill(self, orders):
        return orders

    def steps(self, m):
        """Parts of the time and the sum of t^m over each."""
        for low, high in zip(self.end*_ROOTS[:-1], self.end*_ROOTS[1:], strict=True):
            yield low, high, (high**(2*m+2)-low**(2*m+2))/(m+1)

    def add(self, total, entries, weigh):
        """``total`` and the sum of p r, for ``entries`` of r: the order, a power of the time that comes to it, what it's called, a factor
        and sizes to be added up. ``weigh`` has p by the first two."""
        for m, extra, name, factor, sizes in entries:
            total = total+(factor*sum(sizes)*weigh(m+extra, name)).sum((-3, -2, -1))
        return total


class _Later:
    """R in a part of the time after the speeds have changed, from the root ``low`` of the time since then to ``high``. It's a polynomial
    in that root, or in the time itself in the first part, where its rate has to stay finite. It begins as R was and solves the equation at
    the other ``nodes`` (Radau's, so it stays bounded). ``points`` are Gauss's, for the sum of r^2."""

    def __init__(self, low, high, degree, spare=8):
        by = 1 if low else 2                        # the power of the root that x goes by
        size, wide = degree+1, high**by-low**by
        ends = np.sort(-(legendre.Legendre.basis(degree)+legendre.Legendre.basis(degree-1)).roots().real)
        points, share = legendre.leggauss(degree+spare)
        x = np.r_[-1., ends, points]
        since = (low**by+wide*(x+1)/2)**(1/by)
        speed = 2*since if low else np.ones(len(x))     # dt over d root^by
        self.nodes, self.points, self.keys = range(1, size+1), range(size+1, len(x)+1), range(1, len(x)+1)
        self.u = np.r_[0., np.sqrt(_CHANGE**2+since**2)]
        self.begin, self.end = (math.sqrt(_CHANGE**2+v*v) for v in (low, high))
        self.share = {k: a*wide/2*speed[k-1] for k, a in zip(self.points, share, strict=True)}
        value, slope = (np.stack([legendre.legval(x, legendre.legder(c, k)) for c in np.eye(size)], 1) for k in (0, 1))
        inverse = np.linalg.inv(value[:size])
        self.values, self.rates = value@inverse, (self.u[1:]**2*2/wide/speed)[:, None]*(slope@inverse)      # of t d/dt
        self.lags, self.mix = np.linalg.eig(self.rates[1:size, 1:])
        self.back = np.linalg.inv(self.mix)

    def shift(self, k, power):
        return k, self.u[k]**(2*power)

    def sources(self, k, speeds):
        now = sum(self.u[k]**(2*power)*v for power, v in speeds.items())
        return [(0., now), (k, now)]

    def charges(self, k):
        return k in self.share

    def fill(self, orders, rate=False):
        """What it is at all places, or its rate t d/dt there, by what it is at the nodes."""
        found = np.tensordot(self.rates if rate else self.values, np.array([orders[k] for k in self.nodes]), 1)
        return dict(enumerate(found, 1))

    def steps(self, m):
        roots = np.linspace(self.begin, self.end, 5)
        for low, high in zip(roots[:-1], roots[1:], strict=True):
            yield low, high, high**2-low**2

    def add(self, total, entries, weigh):
        """Here p r is at most the root of the sum of r^2 over the time, too, times that of p^2."""
        rows = {}
        for k, extra, name, factor, sizes in entries:
            # The factor is the same at every k, so only one is kept.
            rows.setdefault((extra, name, k == 0.), (factor, {}))[1][k] = np.asarray(sizes)
        for (extra, name, still), (factor, each) in rows.items():
            squares = sum(share*self.u[k]**(4*extra)*each[0. if still else k]**2 for k, share in self.share.items() if still or k in each)
            total = total+(factor*np.sqrt(squares).sum(0)*weigh(None, name)).sum((1, 2, 3))
        return total

    def march(self, solve, load):
        """At the nodes but the first, for t dE/dt + A E = ``load`` there and E = 0 at the first. ``solve`` does (m + A) e = load."""
        found = np.zeros(load.shape, dtype=float)
        for m, way, back in zip(self.lags, self.mix.T, self.back, strict=True):
            if m.imag >= 0:                         # the others are these mirrored
                solved = solve(m, np.tensordot(back, load, 1))
                scale = 2. if m.imag else 1.
                for j, w in enumerate(way):
                    found[j] += scale*(w*solved).real
                del solved
        return found


_BIRTH = _Birth()
_FIRST = _Birth(_CHANGE, _MORE)                     # the first of two intervals, and the second
_LATER = [_Later(_CHANGE*low, _CHANGE*high, degree) for low, high, degree in _PARTS]


class _BlockMap(NamedTuple):
    dense: np.ndarray
    blocks: np.ndarray

    def apply(self, a):
        """Keep leading and trailing axes in place. Neighbours share one node."""
        elements, points, width = self.blocks.shape
        lead, _, tail = a.shape
        values = np.lib.stride_tricks.sliding_window_view(a, width, axis=1)[:, ::width-1]
        out = np.empty((lead, elements, points, tail))
        if tail == 1:
            np.matmul(values[:, :, 0].swapaxes(0, 1), self.blocks.swapaxes(1, 2),
                      out=out[..., 0].swapaxes(0, 1))
        else:
            np.matmul(self.blocks, values.swapaxes(2, 3), out=out)
        return out


class _Line:
    """Polynomials in elements: value, slope and second slope at points, and slopes before and past every edge."""

    def __init__(self, edges, degree, more=3):
        self.edges, self.degree, self.count = np.array(edges, float), degree, len(edges)-1
        points, size = degree+more, self.count*degree+1
        self.nodes = np.r_[-1, legendre.Legendre.basis(degree).deriv().roots().real, 1]
        self.inverse = np.linalg.inv(legendre.legvander(self.nodes, degree))
        at, weight = legendre.leggauss(points)
        middle, h = (self.edges[1:]+self.edges[:-1])/2, np.diff(self.edges)/2
        self.x, self.w = (middle[:, None]+h[:, None]*at).ravel(), (h[:, None]*weight).ravel()
        self.dense = tuple(np.zeros((self.count*points, size)) for _ in range(3))
        self.maps = tuple(_BlockMap(m, np.empty((self.count, points, degree+1))) for m in self.dense)
        self.sides = np.zeros((2, self.count+1, size))
        rows = [self._rows(at, k) for k in range(3)]
        ends = self._rows([-1., 1.], 1)
        self.places = np.zeros(size)                # of the unknowns
        for e in range(self.count):
            own = slice(e*degree, (e+1)*degree+1)
            self.places[own] = middle[e]+h[e]*self.nodes
            for k, (dense, blocks) in enumerate(self.maps):
                blocks[e] = rows[k]/h[e]**k
                dense[e*points:(e+1)*points, own] = blocks[e]
            self.sides[1][e, own], self.sides[0][e+1, own] = ends/h[e]

    def _rows(self, at, k):
        return np.stack([legendre.legval(at, legendre.legder(c, k)) for c in np.eye(self.degree+1)], 1)@self.inverse

    def at(self, x, k=0):
        """Rows that give the values, or slopes, at these places."""
        x = np.asarray(x, float)
        e = np.clip(np.searchsorted(self.edges, x, side='right')-1, 0, self.count-1)
        low, high = self.edges[e], self.edges[e+1]
        out = np.zeros((len(x), len(self.places)))
        out[np.arange(len(x))[:, None], e[:, None]*self.degree+np.arange(self.degree+1)] = (
            self._rows(2*(x-low)/(high-low)-1, k)*(2/(high-low)[:, None])**k)
        return out

    def cells(self, parts):
        """Every element in parts: where they begin and end."""
        found = self.edges[:-1, None]+np.diff(self.edges)[:, None]*np.arange(parts+1)/parts
        return found[:, :-1], found[:, 1:]


class _Both(_Line):
    """On both sides of 0, with the modes of -(f''+x f'/2). They are 0 at both ends, where the solution is given."""

    def __init__(self, half, degree, more=3):
        super().__init__(np.r_[-np.array(half[:0:-1]), half], degree, more)
        r, (value, slope, _) = self.w*np.exp(self.x**2/4), self.dense
        self.tested = (r[:, None]*value).T
        self.stiff, self.mass = slope.T@(r[:, None]*slope), value.T@(r[:, None]*value)
        self.lag, modes = eigh(self.stiff[1:-1, 1:-1], self.mass[1:-1, 1:-1])
        self.modes = np.pad(modes, ((1, 1), (0, 0)))
        self.middle = self.count//2*degree          # the unknown at 0


class _Flat:
    """The third direction where nothing depends on it."""
    x, w, lag, places, edges, count = np.zeros(1), np.ones(1), np.zeros(1), np.zeros(1), np.zeros(2), 1
    maps = np.ones((1, 1)), np.zeros((1, 1)), np.zeros((1, 1))
    stiff, mass, modes, tested = np.zeros((1, 1)), np.ones((1, 1)), np.ones((1, 1)), np.ones((1, 1))


def _apply(a, *maps):
    """Contract each axis without moving it past the other axes."""
    copied = False
    for axis, m in enumerate(maps):
        block = isinstance(m, _BlockMap)
        if not block and m.shape == (1, 1) and m[0, 0] == 1:
            continue
        left, right = a.shape[:axis], a.shape[axis+1:]
        lead, tail = math.prod(left), math.prod(right)
        if block:
            a = m.apply(a.reshape(lead, a.shape[axis], tail))
        elif m.shape == (1, 1):
            a = a*m[0, 0]
        elif tail == 1:
            a = a.reshape(lead, a.shape[axis])@m.T
        else:
            a = np.matmul(m, a.reshape(lead, a.shape[axis], tail))
        a = a.reshape(*left, len(m.dense if block else m), *right)
        copied = True
    return a if copied else a.copy()


def _apply_rows(rows, w, y):
    """Apply the same two maps to each independent depth coefficient."""
    return np.moveaxis(_apply(np.moveaxis(rows, 0, -1), w, y), -1, 0)


def _solve(lines, m, load, given):
    """(m - lap - x.grad/2) e = load, which is at the points, for these directions. ``given`` holds e where they end."""
    load, e = _apply(load, *(v.tested for v in lines)), given
    lag = m+sum(line.lag.reshape([-1 if a == b else 1 for b in range(len(lines))]) for a, line in enumerate(lines))
    for _ in range(2):                              # again for what rounding left
        f = load-m*_apply(e, *(v.mass for v in lines))
        for a in range(len(lines)):
            f = f-_apply(e, *(v.stiff if a == b else v.mass for b, v in enumerate(lines)))
        e = e+_apply(_apply(f, *(v.modes.T for v in lines))/lag, *(v.modes for v in lines))
    return e


def _nearer(lines, clock, found, load, less=0., *, consume_load=False):
    """Put right ``found``, R at the nodes of ``clock`` (`_Later`), by what it leaves of t dE/dt - (less + lap + x.grad/2) E = load, which is
    tested, and give the most that this changes. The first node and the ends of the mesh are given."""
    rate = np.tensordot(clock.rates[1:len(found)], found, 1)
    rate -= less*found[1:]
    off = np.empty_like(rate)
    for i, (p, r, e) in enumerate(zip(load, rate, found[1:], strict=True)):
        if consume_load:
            load[i] = None
        off[i] = (p-_apply(r, *(v.mass for v in lines))
                  - sum(_apply(e, *(v.stiff if a == b else v.mass for b, v in enumerate(lines))) for a in range(len(lines))))
    del p, r, e, rate
    lag = sum(line.lag.reshape([-1 if a == b else 1 for b in range(len(lines))]) for a, line in enumerate(lines))-less
    more = clock.march(lambda m, e: _apply(_apply(e, *(v.modes.T for v in lines))/(m+lag), *(v.modes for v in lines)), off)
    del off
    found[1:] += more
    np.abs(more, out=more)
    return more.max()


@lru_cache
def _line(kind):
    if kind == 'along':
        return _Both(_ALONG, 8)
    if kind == 'rough':
        return _Both(_ROUGH, 8)
    if kind == 'far':
        return _Line(_FAR, 12)
    return _Both(_EDGES, 12) if kind == 'across' else _Line(-np.array(_FAR[::-1]), 12)


class _Flow(NamedTuple):
    """Velocities as polynomials, by component n, w, y and then by the powers of n, w and y. In sqrt(D) an interval."""
    rock: np.ndarray                                # left and right of y = 0 in the world
    left: np.ndarray                                # the left plate
    seam: float                                     # how far y = 0 in the world moves in the unit of time, from the contact
    start: float = 0.                               # and where it would have been at birth, had it always moved so
    clock: _Birth | _Later = _BIRTH
    begun: float = 0.                               # what our frame has turned by, over what it turns by in the time at today's rate

    def turned(self, turn, u):
        """By what our frame has turned over the time, which is ``u``^2, if it turns by ``turn`` now."""
        return turn+(self.begun/u**2 if self.begun else 0.)

    def plates(self):
        """The same without the block."""
        return _Flow(np.array([self.left, 0*self.left]), self.left, 0., 0., self.clock)

    def away(self, u):
        """How far y = 0 is over the root of the time, which is ``u``."""
        return self.seam*u+(self.start/u if self.start else 0.)

    @property
    def gap(self):
        """The most of that while this holds, on the side where it is. The speeds don't turn it back."""
        return max((self.away(u) for u in (self.clock.begin, self.clock.end) if u), key=abs)


def _powers(by, seam, start=0.):
    """Every term: component, powers of n, w and y, the power of the time that it adds, and its size."""
    for c, i, j, k in np.argwhere(by):
        # y = 0 in the world moves off by start + seam t, so a power of y there is a sum of powers here.
        for q in range(k+1 if seam else 1):
            for p in range(k-q+1 if start else 1):
                yield c, i, j, k-q-p, (1+i+j+k+q-p)/2, by[c, i, j, k]*math.comb(k, q)*(-seam)**q*(math.comb(k-q, p)*(-start)**p)


def _speeds(flow, y):
    """Of the plates and of the rock less the plates: by the power of the time that they add, by component and power of n, at
    these y. Powers of w are left out: along the wall each place is taken by itself, and beside an edge that is charged."""
    found = {}
    for block, side, by, *seam in ((0, y < 0, flow.left, 0.), (1, y < 0, flow.left, 0.), (1, y < 0, flow.rock[0], flow.seam, flow.start),
                                   (1, y > 0, flow.rock[1], flow.seam, flow.start)):
        for c, i, j, k, power, v in _powers(by, *seam):
            if not j:
                part = found.setdefault(power, np.zeros((2, 3, 3, len(y))))
                part[block, c, i] += side*v*y**k*(-1 if block and by is flow.left else 1)
    return found


class _Series:
    """R near one place of a wall, or near its edge: E and its slopes by order, or by place in time (`_Later`)."""

    def __init__(self, lines, flow, *, lazy_slopes=False):
        self._lazy_slopes = lazy_slopes
        self._slope_sizes = None
        self.lines, self.flow, self.clock, (n, w, y) = lines, flow, flow.clock, lines
        self.places = np.meshgrid(n.x, w.x, y.x, indexing='ij', sparse=True)
        self.back, self.low = slice(0, int((n.x < 0).sum())), slice(0, int((w.x <= 0).sum()))
        self.speeds, self.pulls = _speeds(flow, y.x), []
        for power, parts in self.speeds.items():
            for c in range(3):
                self.pulls.append((power, c, *(self._at(part[c]) for part in parts)))
        bell = np.exp(-y.x**2/4)/math.sqrt(4*math.pi)
        self.bell = np.broadcast_to(bell, [len(v.x) for v in lines])
        self.e, self.slopes, self.sums, self.ends, self.rates, self.moved = {}, {0.: [None, None, self.bell]}, {}, {}, {}, {}
        self.nodal = None                           # E at the nodes, if that is all there is

    def put(self, m, e, ends=None):
        """``ends`` are the slopes along n that R has just past both ends."""
        self.e[m], self.ends[m] = e, ends
        if not self._lazy_slopes:
            self.slopes[m] = [self._derivative(e, c) for c in range(3)]

    def _derivative(self, e, c):
        if self.lines[c] is _Flat:
            return None
        return _apply(e, *(u.maps[int(a == c)] for a, u in enumerate(self.lines)))

    def slope(self, m, c):
        if m in self.slopes:
            return self.slopes[m][c]
        if self._lazy_slopes and m in self.e:
            return self._derivative(self.e[m], c)
        return None

    def follow(self, sums):
        """``sums`` are what R is far from the wall, by order: powers of n, and what is along w and y."""
        if self.clock.begin and self.lines[1] is not _Flat:
            self.nodal = np.array([np.tensordot(_vander(self.lines[0].places, len(sums[k]))[0], sums[k], 1) for k in self.clock.nodes])
            return self
        for m, v in sums.items():
            self.put(m, np.tensordot(_vander(self.lines[0].places, len(v))[0], v, 1))
        return self.settle()

    def settle(self):
        """Keep t dE/dt, if that isn't m E."""
        if self.clock.begin:
            self.rates = self.clock.fill(self.e, True)
        return self

    def parts(self):
        """This, or beside an edge in `_Later` one for each point, for all together take too much room."""
        if self.nodal is None:
            yield self
            return
        for k in self.clock.points:
            one = _Series(self.lines, self.flow)
            one.put(k, np.tensordot(self.clock.values[k-1], self.nodal, 1), self._ends(k) if self.sums else None)
            one.rates = {k: np.tensordot(self.clock.rates[k-1], self.nodal, 1)}
            yield one

    def _ends(self, k):
        """The slopes along n past both ends."""
        n, w, y = self.lines
        return [_apply(np.tensordot(_vander(n.edges[end], len(self.sums[end, k]))[1], self.sums[end, k], 1), w.maps[0], y.maps[0]) for end in (0, -1)]

    def ended(self):
        """E and `sums` when the speeds change."""
        if self.clock.begin:
            k = self.clock.nodes[-1]
            # Retain just the endpoint, never a view of all clock nodes.
            value = self.e[k] if self.nodal is None else self.nodal[-1]
            return value.copy(), {end: self.sums[end, k].copy() for end in (0, -1)}
        sums = {end: np.zeros((int(2*(_TOP+_MORE))+2, *self.sums[end, .5].shape[1:])) for end in (0, -1)}
        for (end, m), v in self.sums.items():
            sums[end][:len(v)] += self.clock.end**(2*m)*v
        return sum(self.clock.end**(2*m)*e for m, e in self.e.items()), sums

    def solve(self, beside=None, before=None):
        """``beside`` is a series without the edge, and ``before`` what this one was when the speeds changed, as `ended` has it."""
        if before is not None:
            return self._go_on(before, beside)
        n, w, y = self.lines
        for m in np.arange(.5, _TOP+self.clock.more+.1, .5):
            self._deep(m, beside)
            given = np.zeros([len(v.places) for v in self.lines])
            ends = []
            for end in (0, -1):
                given[end], slope = (np.tensordot(v, self.sums[end, m], 1) for v in _vander(n.edges[end], len(self.sums[end, m])))
                ends.append(_apply(slope, w.maps[0], y.maps[0]))
            if beside:
                given[:, 0] = beside.e[m][:, 0]
                given[:, -1] = np.tensordot(_vander(n.places, len(beside.sums[-1, m]))[0], beside.sums[-1, m], 1)[:, 0]
            self.put(m, _solve(self.lines, m, -self.pull(m), given), ends)
        return self

    def _deep(self, m, beside):
        """R at both ends of n, for this order. The wall doesn't matter there, but speeds grow with n: E is a polynomial in n, sum
        n^k F_k(w, y), so (m - k/2 - lap - x.grad/2) F_k = -pull_k + (k+2)(k+1) F_(k+2)."""
        _, w, y = self.lines
        size = int(2*m)+2
        for end in (0, -1):
            if end and beside:                      # there is only the plate
                self.sums[end, m] = np.broadcast_to(beside.sums[end, m], (size, len(w.places), len(y.places)))
                continue
            self._depth_coefficients(end, m, self._deep_load(end, m, size), beside)

    def _depth_coefficients(self, end, m, load, beside):
        _, w, y = self.lines
        size = len(load)
        sums = np.zeros((size, len(w.places), len(y.places)))
        for k in reversed(range(size)):
            if k+2 < size:
                load[k] += (k+2)*(k+1)*_apply(sums[k+2], w.maps[0], y.maps[0])
            if beside:
                sums[k, 0], sums[k, -1] = beside.sums[0, m][k, 0], beside.sums[-1, m][k, 0]
            if load[k].any() or sums[k].any():
                sums[k] = _solve((w, y), m-k/2, load[k], sums[k])
        self.sums[end, m] = sums

    def _deep_load(self, end, m, size):
        """What the speeds do there, by powers of n below ``size``."""
        _, w, y = self.lines
        load = np.zeros((size, len(w.x), len(y.x)))
        for source, (plate, rock) in self.clock.sources(m, self.speeds):
            before = self.sums.get((end, source))
            for k in range(1 if not source else 0 if before is None else len(before)):
                if source and not before[k].any():
                    continue
                value = None
                slopes = [None if v is _Flat or not source else _apply(before[k], w.maps[a], y.maps[1-a]) for a, v in ((1, w), (0, y))]
                if not source:
                    slopes[1] = self.bell[0]
                for part, where in ((plate, slice(None)), (rock, slice(0, 0) if end else self.low)):
                    for c, i in np.argwhere(part.any(-1)):
                        if c and slopes[c-1] is not None and k+i < size:
                            load[k+i, where] -= part[c, i]*slopes[c-1][where]
                        elif not c and k and k+i <= size:
                            if value is None:
                                value = _apply(before[k], w.maps[0], y.maps[0])
                            load[k+i-1, where] -= part[c, i]*k*value[where]
        return load

    def _advance_depth(self, found, loads):
        """Update the depth polynomial from its highest power down."""
        _, w, y = self.lines
        moved = 0.
        for i in reversed(range(len(loads[0]))):
            load = loads[:, i]
            if i+2 < len(loads[0]):
                load = load+(i+2)*(i+1)*_apply_rows(found[1:, i+2], w.mass, y.mass)
            if load.any() or found[:, i].any():
                moved = max(moved, _nearer((w, y), self.clock, found[:, i], load, i/2))
        return moved

    def _go_on(self, before, beside):
        """The same after the speeds have changed. Every round has them act once more on what was found."""
        (n, w, y), clock, (first, begin) = self.lines, self.clock, before
        nodes, size = clock.nodes, int(2*(_TOP+_MORE))+2
        for end in (0, -1):
            if end and beside:                      # there is only the plate
                self.sums.update({(end, k): np.broadcast_to(beside.sums[end, k], (size, len(w.places), len(y.places))) for k in clock.keys})
                continue
            found = np.array([begin[end]]*len(nodes))
            if beside:
                for at in (0, -1):
                    found[1:, :, at] = [beside.sums[at, k][:, 0] for k in nodes[1:]]
            for _ in range(_ROUNDS):
                self.sums.update({(end, k): v for k, v in zip(nodes, found, strict=True)})
                loads = np.array([_apply_rows(self._deep_load(end, k, size), w.tested, y.tested) for k in nodes[1:]])
                moved = self._advance_depth(found, loads)
                if moved <= _CLOSE:
                    break
            self.sums.update({(end, k): v for k, v in clock.fill(dict(zip(nodes, found, strict=True))).items()})
        found = np.array([first]*len(nodes))
        for at, k in enumerate(nodes[1:], 1):
            for end in (0, -1):
                found[at, end] = np.tensordot(_vander(n.edges[end], size)[0], self.sums[end, k], 1)
            if beside:
                found[at, :, 0] = beside.e[k][:, 0]
                found[at, :, -1] = np.tensordot(_vander(n.places, size)[0], beside.sums[-1, k], 1)[:, 0]
        for _ in range(_ROUNDS):
            loads = []
            for k, e in zip(nodes[1:], found[1:], strict=True):
                self.put(k, e)
                loads.append(-_apply(self.pull(k), *(v.tested for v in self.lines)))
                del self.slopes[k], self.e[k]
            # an edge is that much shorter than a wall
            if _nearer(self.lines, clock, found, loads, consume_load=True) <= (100*_CLOSE if beside else _CLOSE):
                break
        if beside:
            self.nodal = found
            return self
        for k, e in clock.fill(dict(zip(nodes, found, strict=True))).items():
            self.put(k, e, self._ends(k))
        return self.settle()

    def pull(self, m):
        """What the speeds do to the orders before, for this power."""
        out = np.zeros([len(v.x) for v in self.lines])
        for source, c, plate, rock in self.moves(m):
            if plate is None and rock is None:
                continue
            slope = self.slope(source, c)
            if slope is None:
                continue
            if plate is not None:
                out += plate[:, None]*slope
            if rock is not None:
                out[self.back, self.low] += rock[self.back, None]*slope[self.back, self.low]
            del slope
        return out

    def moves(self, m):
        """`clock.sources`, by component and at the points."""
        if not self.clock.begin:
            return [(m-power, *rest) for power, *rest in self.pulls]
        if m not in self.moved:
            sources = self.clock.sources(m, self.speeds)        # the same speeds act on each
            rows = [(c, *(self._at(part[c]) for part in sources[0][1])) for c in range(3)]
            self.moved[m] = [(source, *row) for source, _ in sources for row in rows]
        return self.moved[m]

    def _at(self, part):
        """A component's speeds at the points, by its powers of n."""
        return sum(self.lines[0].x[:, None]**i*v for i, v in enumerate(part)) if part.any() else None

    def orders(self):
        """All that `left_over` goes through."""
        if self.clock.begin:
            return [k for k in self.clock.points if k in self.e]
        top = max(self.e)
        last = top if self._lazy_slopes else max(self.slopes)
        return np.arange(.5, max(top+1, last+max(self.speeds, default=0.))+.1, .5)

    def left_over(self, take=None):
        """By power m of the time: t^(m-1) times this is r, or what ``take`` makes of m and that. And jumps of slope between
        elements, by (m, direction, where)."""
        found, jumps, lines = {}, {}, self.lines
        for m in self.orders():
            r = self.pull(m)
            self.moved.pop(m, None)                 # nothing needs them again
            far = np.zeros((*r.shape[:2], len(lines[2].edges)))
            # Across the trench R is 0 further off, but the step's slope isn't yet: y^k e^(-y^2/4) adds up to 2.05/y of it.
            far[..., 0], far[..., -1] = (2.05/lines[2].edges[-1]*r[..., i] for i in (0, -1))
            if m in self.e:
                r += _apply(self.rates[m], *(v.maps[0] for v in lines)) if self.rates else m*_apply(self.e[m], *(v.maps[0] for v in lines))
                for c, x in enumerate(self.places):
                    if lines[c] is _Flat:
                        continue
                    r -= x*self.slope(m, c)/2+_apply(self.e[m], *(v.maps[2*(a == c)] for a, v in enumerate(lines)))
                    jump = _apply(self.e[m], *(v.sides[1]-v.sides[0] if a == c else v.maps[0] for a, v in enumerate(lines)))
                    if c == 0:
                        jump[0] = 0. if self.ends[m] is None else jump[0]-self.ends[m][0]
                        jump[-1] = 0. if self.ends[m] is None else jump[-1]+self.ends[m][1]
                    jumps[m, c, ''] = jump
            jumps[m, 2, 'far'] = far
            found[m] = take(m, r) if take else r
        return found, jumps


def _tilted(series, axis, turn):
    """What moves at the wrong speed next to n = 0, or to w = 0 for the block's other side, as that turns by t in our frame: over
    y t. As jumps."""
    (n, w, y), line = series.lines, series.lines[axis]
    here, found = line.count//2, {}
    if not (turn or series.flow.begun) or line.edges[0] >= 0 or line.edges[-1] <= 0:
        return found
    orders = (0., *series.e) if series._lazy_slopes else series.slopes
    for power, c, _, rock in series.pulls:
        if rock is None:
            continue
        for m in orders:
            absent = series.slopes[m][c] is None if m in series.slopes else series.lines[c] is _Flat
            if absent or (m and c == 1 and w is _Flat):
                continue
            if m:
                rows = [v.maps[int(a == c)] for a, v in enumerate(series.lines)]
                rows[axis] = (line.sides[0]+line.sides[1])[here:here+1]/2 if c == axis else line.at([0.])
                slope = _apply(series.e[m], *rows)
            else:
                slope = series.bell[:1] if axis == 0 else series.bell[:, :1]
            speed = series.speeds[power][1][c]
            speed = speed[0] if axis == 0 else (sum(n.x[:, None]**i*v for i, v in enumerate(speed))*(n.x < 0)[:, None])[:, None]
            for to in [m] if m or not series.clock.begin else series.orders():
                to, by = series.clock.shift(to, power+1)
                found.setdefault((to, axis, 'tilt'), np.zeros([len(v.edges) if a == axis else len(v.x) for a, v in enumerate(series.lines)]))
                found[to, axis, 'tilt'][(slice(None),)*axis+(slice(here, here+1),)] += by*(
                    series.flow.turned(turn, series.clock.u[to]) if series.flow.begun else turn)*y.x*speed*slope
    return found


def _vander(n, count):
    """Powers of n and their slopes, in rows."""
    value = np.asarray(n, float)[..., None]**np.arange(count)
    return value, np.concatenate([0*value[..., :1], value[..., :-1]*np.arange(1, count)], -1)


def _waves(stack):
    """The most that polynomials along a wall can be, from what they are at the places of `_CHEB`."""
    return np.abs(np.tensordot(_CHEB, np.asarray(stack), 1)).sum(0)


def _extent(line, skip, parts):
    """Where parts of elements begin and end and how long they are, by element. ``skip``: the edges of elements alone."""
    if line is _Flat:
        return np.zeros((1, 1)), np.zeros((1, 1)), np.ones((1, 1))
    if skip:
        return line.edges[:, None], line.edges[:, None], np.ones((line.count+1, 1))
    low, high = line.cells(parts)
    return low, high, high-low


def _f_windowed(d, r0, r1, own):
    d_safe = np.maximum(d, 1e-300)
    t1 = np.exp(own * d_safe / 2.0 - d_safe * d_safe / (4.0 * r1))
    t0 = np.exp(own * d_safe / 2.0 - d_safe * d_safe / (4.0 * r0))
    return (t1 - t0) / d_safe


def _f_windowed_peak(r0, r1, own):
    """Peak for own**2*r1 <= 6.25 and r0 > 0. With x=d^2(1/r0-1/r1)/4 the log derivative
    is own/2 - Phi, Phi=d/(2r1)+(1-2x/expm1(x))/d. Phi increases up to x=4
    (4-2(1-exp(-x))/x > 2(cosh(x)-1)/x^2 on [0,2],[2,3],[3,4] by endpoints).
    Beyond that 2 sqrt(r1) Phi >= sqrt(8(1-8/expm1(4))) > 2.5.
    """
    def deriv_sign(d):
        e1 = math.exp(-d * d / (4.0 * r1))
        e0 = math.exp(-d * d / (4.0 * r0))
        return (own / 2.0 - 1.0 / d - d / (2.0 * r1)) * e1 - (own / 2.0 - 1.0 / d - d / (2.0 * r0)) * e0

    lo = 1e-6 * math.sqrt(r0)
    hi = max(2.0 * math.sqrt(r1), own * r1 + 4.0 * math.sqrt(r1))
    while deriv_sign(hi) > 0.0:
        hi *= 2.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if deriv_sign(mid) > 0.0:
            lo = mid
        else:
            hi = mid
    d_star = 0.5 * (lo + hi)
    f_star = max(float(_f_windowed(lo, r0, r1, own)), float(_f_windowed(d_star, r0, r1, own)), float(_f_windowed(hi, r0, r1, own))) * (1.0 + 1e-9)
    return d_star, f_star


def _prim_min_kernel(u, c_val, factor=0.5):
    """Exact primitive int_0^u min(factor/sqrt(pi*s), c_val/s) ds (factor=0.5 free, 2/3 base)."""
    if u <= 0.0 or c_val <= 0.0:
        return 0.0
    u_c = math.pi * (c_val / factor) ** 2
    if u <= u_c:
        return 2.0 * factor * math.sqrt(u / math.pi)
    return 2.0 * c_val + c_val * math.log(u / u_c)


def _windowed_again(counts_all, others1, r0_min, r0_max, r1, n_panels=64):
    """Upper bound on clock-0 Interval-2 strip exit perturbation share.
    - n=1 leg ending in [1/2, 1]: exact primitive of min(cap/sqrt(pi*u), c/u) with stage-1 speed.
    - n>=2 legs ending at U in [r0_min, r1]: exact infinite sum v^2 * erfcx(-v*sqrt(U)) with
      strictly increasing integrand in x = sqrt(U) -> right-endpoint Riemann upper sum.
      Free: every Gaussian leg has variance parameter between U and 2U after convolution.
      Rearranging against 1/r gives at most sqrt(pi/U)/2 (both parameters U).
      Hence C = S/(4*sqrt(pi))*exp(own^2/4), v = sqrt(2/e)*V_all (Hardy-Littlewood for anisotropic S_n, S_y >= U).
      Base: widen every y leg to 2s. The y derivative costs sqrt(2/e)/sqrt(s),
      the transverse gradient sqrt(2/pi)/sqrt(s) including y widening. Hence C = M1/sqrt(8*pi), v = sqrt(2/e)*vy_all + sqrt(2/pi)*nw_all (pays sqrt(2) in y on transverse legs).
    - n>=1 legs ending in [0, r0_max]: exact sum V/sqrt(pi*U) + V^2*erfcx(-V*sqrt(U)) times
      subset-inclusion upper envelope of most(U) on each [x_j, x_{j+1}].
    """
    S = counts_all.gap
    if not counts_all.base:
        v1 = float(others1.sum())
        c_val = math.sqrt(math.pi / (2.0 * math.e)) * S / (2.0 * math.pi) * math.exp(counts_all.own**2 / 4.0)
        one = (_prim_min_kernel(r1, c_val, 0.5) - _prim_min_kernel(r0_min, c_val, 0.5)) * v1
        V = float(counts_all.others.sum())
        v_eff = math.sqrt(2.0 / math.e) * V
        C = S / (4.0 * math.sqrt(math.pi)) * math.exp(counts_all.own**2 / 4.0)
        cap, scale_near = 0.5, 1.0
    else:
        cc = S / (2.0 * math.pi) * math.exp(counts_all.own**2 / 2.0)
        zz = 2.0 * cc
        mass = 4.0 / 3.0 * (S + zz + cc * math.log1p(8.0 / (zz * zz)))
        nw_all, vy_all = 1.12 * (counts_all.others[0] + counts_all.others[1]), counts_all.others[2]
        nw1, vy1 = 1.12 * (others1[0] + others1[1]), others1[2]
        c_nw, c_vy = mass / (2.0 * math.pi), mass / (2.0 * math.sqrt(2.0 * math.pi * math.e))
        one = nw1 * (_prim_min_kernel(r1, c_nw, 2.0 / 3.0) - _prim_min_kernel(r0_min, c_nw, 2.0 / 3.0)) + vy1 * (
            _prim_min_kernel(r1, c_vy, 2.0 / 3.0) - _prim_min_kernel(r0_min, c_vy, 2.0 / 3.0)
        )
        V = nw_all + vy_all
        v_eff = math.sqrt(2.0 / math.e) * vy_all + math.sqrt(2.0 / math.pi) * nw_all
        C = mass / math.sqrt(8.0 * math.pi)
        cap, scale_near = 2.0 / 3.0, 4.0 / 3.0

    xa, xb = math.sqrt(r0_min), math.sqrt(r1)
    xs = np.linspace(xa, xb, n_panels + 1)
    xr = xs[1:]
    dx = np.diff(xs)
    vp = math.sqrt(math.pi) * v_eff
    h1 = np.minimum(2.0 * cap * V * V * xr * erfcx(-V * xr), 2.0 * C * vp * vp * erfcx(-vp * xr))
    int1 = float(dx @ h1)

    int2 = 0.0
    if r0_max > 0.0:
        cuts = sorted({0.0, math.sqrt(r0_max), *([math.sqrt(r0_min)] if 0.0 < r0_min < r0_max else [])})
        for ca, cb in zip(cuts[:-1], cuts[1:], strict=True):
            n_sub = max(16, int(math.ceil(n_panels * (cb - ca) / math.sqrt(r0_max))))
            xs2 = np.linspace(ca, cb, n_sub + 1)
            for x0, x1 in zip(xs2[:-1], xs2[1:], strict=True):
                a_sup = r0_min - x1 * x1
                b_sup = r1 - x0 * x0
                if a_sup > 0.0:
                    _, fst = _f_windowed_peak(a_sup, b_sup, counts_all.own)
                    m_sup = min(cap, scale_near * S / (2.0 * math.pi) * fst)
                else:
                    m_sup = cap
                g1_sup = 2.0 * V / math.sqrt(math.pi) + 2.0 * V * V * float(x1 * erfcx(-V * x1))
                int2 += (x1 - x0) * m_sup * g1_sup
    return min(counts_all.again, one + int1 + int2)


class _Counts:
    """The most that heat counts: what a unit of it, put at a distance, sends through a half and through the gap between the
    contact and y = 0."""

    def __init__(self, walls, below=None, later=(), *, paired=False, history=None):
        """``walls`` have the flows at the places of `_CHEB`, for every part of the wall that is near. ``below``: also those of the
        plates below the base, for heat that can get round it. The first place of all is at the base. ``later`` has both for the
        intervals after that."""
        far, found = (_DEEP/_UNIT)**np.indices((3, 3, 3)).sum(0), []
        groups = [flows for near, base in ((walls, below), *later) for flows in (near if base is None else (*near, base))]
        # Include the resting right plate. Subtract the same signed drift before bounding each polynomial.
        low = high = 0.
        for flows in groups:
            for f in flows:
                for part in (*f.rock, f.left):
                    speed = part[2, 0, 0, 0]
                    low, high = min(low, speed), max(high, speed)
        drift = (float(low)+float(high))/2
        self.own = abs(drift)
        for flows in groups:
            gap = _waves([f.gap for f in flows])
            for part in [f.rock[0] for f in flows], [f.rock[1] for f in flows], [f.left for f in flows]:
                speeds = np.array(part)
                speeds[:, 2, 0, 0, 0] -= drift
                v = _waves(speeds)
                found.append([*(v*far).sum((1, 2, 3)), gap, v[0].sum()-v[0, 0, 0, 0]])
        *others, self.gap, self.bent = np.max(found, 0)
        self.others = others = np.array(others)
        others[2] = max(others[2], self.own)
        self.base, self.found, self.history = below is not None, {}, history
        self.target = self.gap
        self.speeds = others
        self.windows = {}
        self.paired = paired
        if paired and self.gap:
            # The second interval's speeds relative to the SAME drift, including the resting plate.
            stage = np.max(found[3*(len(walls)+int(self.base)):], 0)[:3]
            stage[2] = max(stage[2], self.own)
            self.stage = stage
        if history is not None:
            # Keep gap in source coordinates for _loose. The target is affine in physical time.
            begin = walls[0][0].clock.begin
            self.target = max(_waves([f.away(u)*u for f in group]) for group in walls for u in (begin, 1.))
            self.others = others*math.sqrt(1-begin**2)
        self.most = _count(*others)
        self.grown = None if self.base else float(erfcx(-others.sum()))
        self.again = self._again(self.gap, self.own, others, self.grown)

    def _again(self, gap, own, others, grown):
        if not gap:
            return 0.
        if self.base:
            c = gap/(2*math.pi)*math.exp(own**2/2)
            z = 2*c
            mass = 4/3*(gap+z+c*math.log1p(8/(z*z)))
            nw, vy = 1.12*(others[0]+others[1]), others[2]
            q = min(1., 3*mass/(4*math.sqrt(math.pi)))
            r = min(1., 3*mass/(4*math.sqrt(2*math.e)))
            return 4/(3*math.sqrt(math.pi))*(nw*q*(1-math.log(q))+vy*r*(1-math.log(r)))*float(erfcx(-nw-vy))
        else:
            q = min(gap*math.exp(own**2/4)/math.sqrt(2*math.e), 1.)
            return q/math.sqrt(math.pi)*(1-math.log(q))*float(others.sum())*grown

    def _window(self, low, high):
        """First-interval residuals reaching the strip in the second interval."""
        if low not in self.windows:
            a, b = max(0., .5-high*high), 1.-low*low
            if self.own**2*b > 6.25:
                self.windows[low] = None, self.again
            else:
                peak = (a, b, *_f_windowed_peak(a, b, self.own)) if a else None
                self.windows[low] = peak, _windowed_again(self, self.stage, a, .5-low*low, b)
        return self.windows[low]

    def __call__(self, m, lines, skip=None, clock=_BIRTH):
        """For r = t^(m-1), summed over the time: the root of the sum of squares over each element."""
        key = m, tuple(map(id, lines)), skip, clock
        if key not in self.found:
            n, w, y = (_extent(v, a == skip, 4 if lines[1] is _Flat else 2) for a, v in enumerate(lines))
            area = np.einsum('ab,cd,ef->abcdef', n[2], w[2], y[2])
            sums = self.sums(m, np.minimum(*map(np.abs, n[:2]))[:, :, None, None, None, None],
                             np.maximum(w[0], 0.)[:, :, None, None], np.minimum(*map(np.abs, y[:2])), clock)
            self.found[key] = np.sqrt((sums**2*area).sum((-5, -3, -1)))
        return self.found[key]

    def sums(self, m, n, w, y, clock=_BIRTH):
        """Charge both time windows in one pass at birth. After the change every exit
        is in both windows. Scale each propagation by the time still available.
        """
        out = 0.
        later = self.history is not None
        for low, high, share in clock.steps(m):
            t = math.sqrt(1-low*low) if later else 1.
            v, own, gap = self.speeds*t, self.own*t, self.target/t
            reach = np.minimum(erfc((n*low/t-v[0])/2), 1.)*np.minimum(erfc((w*low/t-v[1])/2), 1.)
            past = np.maximum(y*low-self.target, 0.)
            across = np.minimum(erfc((past/t-own-v[2])/2), 1.)
            grown = float(erfcx(-v.sum())) if later and not self.base else self.grown
            near, again = 0., self._again(gap, own, v, grown) if later else self.again
            if gap:
                d = np.sqrt((n*n+w*w)*low*low+past**2)/t
                peak = (own+math.sqrt(own**2-8))/2 if own**2 > 8 else 0.
                top = math.exp(own*peak/2-peak**2/4)/peak if peak else 0.
                near = np.minimum(.5, gap/(2*math.pi)*np.maximum(np.exp(own*d/2-d*d/4)/np.maximum(d, 1e-300), top*(d < peak)))

            def charges(strip, extra):
                if self.base:
                    most = _count(*v) if later else self.most
                    pair = most*reach, np.minimum(4/3*strip+extra, most*reach*across)
                else:
                    pair = grown/2*reach, np.minimum(strip+extra, (.5+extra)*reach*across)
                return np.array(np.broadcast_arrays(*pair))

            found = charges(near, again)
            if self.paired:
                current = found
                if gap:
                    window, extra = self._window(low, high)
                    strip = near
                    if window:
                        a, b, at, bound = window
                        strip = np.minimum(.5, gap/(2*math.pi)*np.where(d < at, bound, _f_windowed(d, a, b, own)))
                    current = charges(strip, extra)
                found = np.stack((current, found))
            out = out+share*(found**2 if clock.begin else found)
        return np.sqrt(out) if clock.begin else out


def _sizes(lines, a, skip=None):
    """The root of the sum of squares over each element."""
    a = np.broadcast_to(a, [len(v.edges) if k == skip else len(v.x) for k, v in enumerate(lines)])**2
    for axis, line in enumerate(lines):
        if axis != skip:
            a = np.moveaxis(a, axis, -1)*line.w
            a = np.moveaxis(a.reshape(*a.shape[:-1], line.count, -1).sum(-1), -1, axis)
    return np.sqrt(a)


def _loose(terms, slopes, places, seam):
    """What small speeds do that R leaves out, by the sizes of R's slopes, {m: [n, w, y]} by element, for `_Birth.add`. Every term is
    where it is, what it adds to the power of the time, its component, its powers and its size. ``places`` are where elements begin
    and end along n, w and y."""
    n, w, y = ((low+high)/2 for low, high in places)
    size, near = [np.maximum(np.abs(low), np.abs(high)) for low, high in places], np.minimum(*map(np.abs, places[2]))
    rock = (n < 0) & (w <= 0)
    for at, (where, power, c, powers, v) in enumerate(terms):
        if where is None:
            mask = 1.
        elif where == 'gap':
            mask = rock & (y*seam > 0) & (near < abs(seam))
        else:
            mask = (rock if where < 2 else ~rock) & ((y > 0) if where == 1 else (y < 0))
        reach = math.prod(a**k for a, k in zip(size, powers, strict=True))*mask*abs(v)
        for m, sizes in slopes.items():
            if sizes[c] is not None:
                yield m, power, (None, at), reach, sizes[c]


def _spans(lines):
    """Where elements begin and end along n, w and y, to go with sizes."""
    return [[np.reshape(v[:, 0], [-1 if a == b else 1 for b in range(3)]) for v in _extent(line, False, 1)[:2]] for a, line in enumerate(lines)]


def _small(flows, turn, x, along=False):
    """The terms that R leaves out: rock between the contact and y = 0 moves as on the other side, and in our frame the block's
    speeds and their places turn. ``x`` is the direction, n or w, from the ring's axis. ``along``: also all that grows along the wall. The
    ``flows`` are at the places of `_CHEB`, or only one."""
    found, first = {}, flows[0]
    turns = [(1, turn), (0, first.begun)] if first.begun*turn >= 0 else [(1, max(abs(first.turned(turn, u)) for u in (first.clock.begin, first.clock.end)))]
    for at, flow in enumerate(flows):
        turned, terms = [], [(('gap', (1+i+j+(1 if flow.start else 2)*k)/2, c, (i, j, 0)), v*abs(flow.gap if flow.start else flow.seam)**k)
                             for (c, i, j, k), v in np.ndenumerate(flow.rock[0]-flow.rock[1]) if k and v]
        for where, by, *seam in ((0, flow.rock[0], flow.seam, flow.start), (1, flow.rock[1], flow.seam, flow.start), (2, flow.left, 0.)):
            for c, i, j, k, power, v in _powers(by, *seam):
                if where < 2:                       # what is seen turned: the speed, and the place that it has it at
                    seen = [(x+2-c, [i, j, k], v if c == x else -v)] if c in (x, 2) else []
                    for old, new, sign in (x, 2, 1), (2, x, -1):
                        if (i, j, k)[old] and (along or new != 1):      # along a wall w is from each place
                            seen.append((c, at_ := [i, j, k], sign*at_[old]*v))
                            at_[old], at_[new] = at_[old]-1, at_[new]+1
                    turned += [((where, power+more, to, tuple(at_)), by_*v_) for to, at_, v_ in seen for more, by_ in turns if by_]
                if along and j:
                    terms.append(((where, power, c, (i, j, k)), v))
        for apart, rows in enumerate((terms, turned)):      # which way it turns depends on the end of the wall
            for key, v in rows:
                found.setdefault((apart, key), np.zeros(len(flows)))[at] += v
    return [(*key, float(_waves(v)) if len(flows) > 1 else abs(v[0])) for (_, key), v in found.items()]


def _between(line, seam, k, weight=None):
    """Rows for the sum over y from the contact to ``seam``, with a ``weight``."""
    edges = np.r_[line.edges[(line.edges > min(seam, 0)) & (line.edges < max(seam, 0))], 0., seam]
    edges = np.unique(edges)
    low, wide = edges[:-1, None], np.diff(edges)[:, None]
    y, share = (low+wide*_AT).ravel(), (wide*_SHARE).ravel()
    return (np.sign(seam)*share*(weight(y) if weight else 1.))@line.at(y, k)


def _parts(line, out, at, flow, lean=0., more=0.):
    """What leaves by y < 0 and y > 0 of the contact, and between the contact and where y = 0 in the world is (signed as
    that is). ``out`` leaves at n = 0 by order and unknown along y, and ``at`` is R there, whose slope along y counts as the
    wall turns: by ``lean`` times the time, or for `_Later` that is a function of its root."""
    found, clock, seam, turned = np.zeros(3), flow.clock, flow.seam, callable(lean)
    for m, v in out.items():
        if clock.begin:
            if m in clock.share:
                u = clock.u[m]
                share, turn, wide = clock.share[m]*u**(2*more), u*u*lean(u) if turned else u*u*lean, flow.away(u)
                found[:2] += [share*(line.w*(line.x*side > 0))@line.dense[0]@v for side in (-1, 1)]
                found[:2] += share*turn*at[m][line.middle]*np.array([1, -1])
                if wide:
                    found[2] += share*(_between(line, wide, 0)@v+turn*_between(line, wide, 1)@at[m])
            continue
        last = clock.end**(2*(m+more+1))
        # The sum over the time and then over y, the other way round.
        rows = lambda power, k: _between(line, seam*clock.end, k, lambda y: (clock.end**(2*power+2)-(y/seam)**(2*power+2))/(power+1))
        found[:2] += [(line.w*(line.x*side > 0))@line.dense[0]@v/(m+more+1)*last for side in (-1, 1)]
        found[:2] += lean*at[m][line.middle]/(m+more+2)*last*clock.end**2*np.array([1, -1])
        if seam:
            found[2] += rows(m+more, 0)@v+lean*rows(m+more+1, 1)@at[m]
    return found


def _charge(parts, small, counts, more=0., sized=False):
    """The most that what these leave out sends, each a series, what is left inside elements and the jumps between them. More
    than one are at the places of `_CHEB`. ``parts`` of the time add up. ``sized``: what is left has its sizes already."""
    first = next(parts := iter(parts))
    lines, clock = first[0][0].lines, first[0][0].clock
    entries, weigh = (_entries(runs, small, counts, more, sized) for runs in chain([first], parts)), lambda m, name: counts(m, lines, name[0], clock)
    del first                                       # or its arrays stay until the end
    if clock.begin:
        return clock.add(np.zeros(2), (v for each in entries for some in each for v in some), weigh)
    return sum(clock.add(np.zeros(2), some, weigh) for each in entries for some in each)


def _entries(runs, small, counts, more, sized):
    """For `_Birth.add`: what is left, and what small speeds do."""
    (first, found, _), lines, clock = runs[0], runs[0][0].lines, runs[0][0].clock
    cheb = np.ones((1, 1)) if len(runs) == 1 else _CHEB
    size = lambda take, skip=None: [_sizes(lines, v, skip) for v in np.tensordot(cheb, np.array([take(run) for run in runs]), 1)]
    nothing = np.zeros_like(next(iter(found.values())))

    def left():
        for m in {m: 0 for run in runs for m in run[1]}:   # where a speed is 0, some have fewer
            yield m, more, (None,), 1., [found[m]] if sized else size(lambda run, m=m: run[1].get(m, nothing))
        for key, like in {key: v for run in runs for key, v in run[2].items()}.items():
            yield key[0], more, key[1:], 1., size(lambda run, key=key, like=like: run[2].get(key, np.zeros_like(like)), key[1])
    slopes = first._slope_sizes
    if slopes is None:
        slopes = {m: [None if v is None else np.array(size(lambda run: run[0].slopes[m][c])) for c, v in enumerate(each)]
                  for m, each in first.slopes.items() if not m or clock.charges(m)}
    loose = ((m, power+more, *rest) for m, power, *rest in _loose(small, slopes, _spans(lines), math.copysign(counts.gap, first.flow.gap)))
    return left(), loose


def _wall_places(length):
    return length*(1+_CHEB_POINTS)/2


class _Wall:
    """R along a wall without its edges: a polynomial through the solutions at five places, of the fourth degree."""

    def __init__(self, flow_at, length, before=None, coupled=False, flows=None):
        """Only the endpoint of the previous clock is needed."""
        self.flow_at, self.length, self.lines = flow_at, length, (_line('across'), _Flat, _line('across'))
        self.places = _wall_places(length)
        self.flows = [flow_at(v) for v in self.places] if flows is None else flows
        at = legendre.leggauss(5)[0]
        self.fit = np.linalg.inv(legendre.legvander(at, 4))
        self.clock = self.flows[0].clock
        series_list = [_Series(self.lines, flow_at(length*(1+v)/2)) for v in at]
        if coupled:
            self._along(series_list, length*(1+at)/2, before)
        else:
            for k, one in enumerate(series_list):
                one.solve(None, before and before.ended[k])
            self.orders = list(self.clock.nodes if self.clock.begin else series_list[0].e)
        self.ended = [one.ended() for one in series_list]
        self.e = {m: np.array([one.e[m] for one in series_list]) for m in self.orders}
        self.sums = {(end, m): np.array([one.sums[end, m] for one in series_list]) for m in self.orders for end in (0, -1)}

    def _along(self, series_list, w_pts, before):
        """Couple the five block samples by the first and second along-wall derivatives
        of their interpolant. The exterior plates and the one-interval solve stay local.
        """
        D1 = np.array([self.row(w_p, 1) for w_p in w_pts])
        D2 = np.array([self.row(w_p, 2) for w_p in w_pts])
        n, w_line, y = self.lines

        if before is None:
            orders = list(np.arange(0.5, _TOP + self.clock.more + 0.1, 0.5))
            self.orders = orders
            d1_sums = {}
            for m in orders:
                size = int(2 * m) + 2
                if m > .5:
                    for end in (0, -1):
                        arr = np.array([s.sums[end, m-.5] for s in series_list])
                        d1_sums[end, m-.5] = np.tensordot(D1, arr, 1)
                d2_sums = {}
                if m - 1.0 in series_list[0].e:
                    for end in (0, -1):
                        arr = np.array([s.sums[end, m - 1.0] for s in series_list])
                        d2_sums[end] = np.tensordot(D2, arr, 1)
                for k, s in enumerate(series_list):
                    for end in (0, -1):
                        load = s._deep_load(end, m, size)
                        for source, (plate, rock) in self.clock.sources(m, s.speeds):
                            ms = source - 0.5
                            if (end, ms) not in d1_sums:
                                continue
                            d1 = d1_sums[end, ms][k]
                            for pk in range(len(d1)):
                                if not d1[pk].any():
                                    continue
                                d1_y = _apply(d1[pk], w_line.maps[0], y.maps[0])
                                for part, where in ((plate, slice(None)), (rock, slice(0, 0) if end else s.low)):
                                    for i in np.argwhere(part[1].any(-1)).ravel():
                                        if pk + i < size:
                                            load[pk + i, where] -= part[1, i] * d1_y[where]
                        if end in d2_sums:
                            d2 = d2_sums[end][k]
                            for pk in range(min(len(d2), size)):
                                load[pk] += _apply(d2[pk], w_line.maps[0], y.maps[0])
                        s._depth_coefficients(end, m, load, None)
                if m - 0.5 in series_list[0].e:
                    d1_e = np.tensordot(D1, np.array([s.e[m - 0.5] for s in series_list]), 1)
                d2_e = np.tensordot(D2, np.array([s.e[m - 1.0] for s in series_list]), 1) if (m - 1.0 in series_list[0].e) else None
                for k, s in enumerate(series_list):
                    given = np.zeros([len(v.places) for v in self.lines])
                    ends = []
                    for end in (0, -1):
                        given[end], slope = (np.tensordot(v, s.sums[end, m], 1) for v in _vander(n.edges[end], len(s.sums[end, m])))
                        ends.append(_apply(slope, w_line.maps[0], y.maps[0]))
                    rhs = -s.pull(m)
                    if d2_e is not None:
                        rhs = rhs + _apply(d2_e[k], *(v.maps[0] for v in self.lines))
                    s.put(m, _solve(self.lines, m, rhs, given), ends)
                    if m - 0.5 in series_list[0].e:
                        s.slopes[m][1] = _apply(d1_e[k], *(v.maps[0] for v in self.lines))
        else:
            nodes = list(self.clock.nodes)
            self.orders = nodes
            size = int(2 * (_TOP + _MORE)) + 2
            sums_found = {end: np.array([[before.ended[p][1][end]] * len(nodes) for p in range(5)]) for end in (0, -1)}
            for end in (0, -1):
                for _ in range(_ROUNDS):
                    for p, s in enumerate(series_list):
                        s.sums.update({(end, k): v for k, v in zip(nodes, sums_found[end][p], strict=True)})
                    d1_all = np.tensordot(D1, sums_found[end], (1, 0))
                    d2_all = np.tensordot(D2, sums_found[end], (1, 0))
                    moved = 0.0
                    for p, s in enumerate(series_list):
                        loads = []
                        for ni, k in enumerate(nodes[1:], 1):
                            ld = s._deep_load(end, k, size)
                            u_k = self.clock.u[k]
                            _, (plate, rock) = self.clock.sources(k, s.speeds)[1]
                            for pk in range(size):
                                if d1_all[p, ni, pk].any():
                                    d1_y = _apply(d1_all[p, ni, pk], w_line.maps[0], y.maps[0])
                                    for part, where in ((plate, slice(None)), (rock, slice(0, 0) if end else s.low)):
                                        for i in np.argwhere(part[1].any(-1)).ravel():
                                            if pk + i < size:
                                                ld[pk + i, where] -= u_k * part[1, i] * d1_y[where]
                                if d2_all[p, ni, pk].any():
                                    ld[pk] += (u_k * u_k) * _apply(d2_all[p, ni, pk], w_line.maps[0], y.maps[0])
                            loads.append(_apply_rows(ld, w_line.tested, y.tested))
                        moved = max(moved, s._advance_depth(sums_found[end][p], np.array(loads)))
                    if moved <= _CLOSE:
                        break
                for p, s in enumerate(series_list):
                    s.sums.update({(end, k): v for k, v in self.clock.fill(dict(zip(nodes, sums_found[end][p], strict=True))).items()})

            e_found = np.array([[before.ended[p][0]] * len(nodes) for p in range(5)])
            for p, s in enumerate(series_list):
                for at_i, k in enumerate(nodes[1:], 1):
                    for end in (0, -1):
                        e_found[p, at_i, end] = np.tensordot(_vander(n.edges[end], size)[0], s.sums[end, k], 1)
            for _ in range(_ROUNDS):
                d1_e = np.tensordot(D1, e_found, (1, 0))
                d2_e = np.tensordot(D2, e_found, (1, 0))
                moved = 0.0
                for p, s in enumerate(series_list):
                    loads = []
                    for at_i, k in enumerate(nodes[1:], 1):
                        u_k = self.clock.u[k]
                        s.put(k, e_found[p, at_i])
                        s.slopes[k][1] = u_k * _apply(d1_e[p, at_i], *(v.maps[0] for v in self.lines))
                        rhs = -s.pull(k) + (u_k * u_k) * _apply(d2_e[p, at_i], *(v.maps[0] for v in self.lines))
                        loads.append(_apply(rhs, *(v.tested for v in self.lines)))
                        del s.slopes[k], s.e[k]
                    moved = max(moved, _nearer(self.lines, self.clock, e_found[p], loads, consume_load=True))
                if moved <= _CLOSE:
                    break
            for p, s in enumerate(series_list):
                for k, e in self.clock.fill(dict(zip(nodes, e_found[p], strict=True))).items():
                    s.put(k, e, s._ends(k))
                s.settle()

    def row(self, place, slope=0):
        return np.array([legendre.legval(2*place/self.length-1, legendre.legder(c, slope)) for c in np.eye(5)])@self.fit*(2/self.length)**slope

    def known(self, place, lines, block, slope=0):
        """R's unknowns at this place, by order, or their slopes along the wall."""
        row = self.row(place, slope)
        if block and lines[0] is self.lines[0]:
            return self.clock.fill({m: np.tensordot(row, self.e[m], 1) for m in self.orders})
        far = self.far(place, 0 if block and lines[0].x[0] < 0 else -1, slope)
        return {m: np.tensordot(_vander(lines[0].places, len(v))[0], v, 1) for m, v in far.items()}

    def far(self, place, end, slope=0):
        """R far from the wall, for `_Series.follow`."""
        return self.clock.fill({m: np.tensordot(self.row(place, slope), self.sums[end, m], 1) for m in self.orders})

    def series(self, place, lines, block, along=True):
        """Put into the heat equation at this place. ``along``: with how it changes along the wall."""
        flow = self.flow_at(place)
        series = _Series(lines, flow if block else flow.plates())
        known, slopes, seconds = (self.known(place, lines, block, k) for k in range(3))
        far = [self.far(place, end if block else -1) for end in (0, -1)] if lines[0] is self.lines[0] else None
        for m, e in known.items():
            if self.clock.charges(m):
                ends = far and [_apply(np.tensordot(_vander(lines[0].edges[end], len(v[m]))[1], v[m], 1), *(v.maps[0] for v in lines[1:]))
                                for end, v in zip((0, -1), far, strict=True)]
                series.put(m, e, ends)
        if self.clock.begin:
            series.rates = self.clock.fill(known, True)
        if along:                                   # a slope along the wall comes half a power of the time later
            for m, e in slopes.items():
                if self.clock.charges(m):
                    to, by = self.clock.shift(m, .5)
                    series.slopes.setdefault(to, [None]*3)[1] = by*_apply(e, *(v.maps[0] for v in lines))
        found, jumps = series.left_over()
        if along:
            for m, e in seconds.items():
                if self.clock.charges(m):
                    to, by = self.clock.shift(m, 1)
                    found[to] -= by*_apply(e, *(v.maps[0] for v in lines))
        return series, found, jumps

    def regions(self, block):
        """The mesh, and all that is further off."""
        yield self.lines
        for kind in ('inward', 'far')[0 if block else 1:]:
            yield _line(kind), _Flat, _line('across')

    def charge(self, counts, turn, x):
        """Keep the most that all R leaves out sends, by a metre of wall."""
        self.off, small = np.zeros(2), _small(self.flows, turn, x)
        for lines in self.regions(True):
            runs = [self.series(v, lines, True) for v in self.places]
            for series, _, jumps in runs:
                if not x:
                    jumps.update(_tilted(series, 0, turn))
            self.off = self.off+_charge([runs], small, counts)
        return self

    def out(self, lean):
        """`_parts` by a metre of wall, in all of it."""
        found, line = 0., self.lines[2]
        slope = -(self.lines[0].sides[0]+self.lines[0].sides[1])[self.lines[0].count//2]/2
        for g, share in zip(_AT, _SHARE, strict=True):
            e = self.known(self.length*g, self.lines, True)
            found = found+share*_parts(line, {m: slope@v[:, 0] for m, v in e.items()}, {m: v[self.lines[0].middle, 0] for m, v in e.items()},
                                       self.flow_at(self.length*g), lean)
        return found


def _stays(run, counts, more=0.):
    """The most that comes from past an end of a wall, times the end's length, if what R leaves out goes on there as it is."""
    series, found, jumps = run
    lines = series.lines
    # The last factor is the most that gets back from there, over the distance.
    return (_SPREAD+counts.others[1])*series.clock.add(0., (
        *((m, more, (None,), 1., [_sizes(lines, v)]) for m, v in found.items()),
        *((key[0], more, key[1:], 1., [_sizes(lines, v, key[1])]) for key, v in jumps.items())), lambda m, name: counts(m, lines, name[0], series.clock))


def _past(wall, place, other, begins, counts, ends=True, direction=1):
    """The most that comes from past an end of a wall, times the end's length, if R is ``other``'s there and what they differ by
    at the end goes on as it is. Each has its own slope along the wall. It comes a whole power of the time later."""
    off = (_SPREAD+counts.others[1])*other.off
    for run, at in (wall, place), (other, begins):
        for lines in run.regions(True):
            off = off+_stays(run.series(at, lines, True, False), counts)
            if ends and run.clock is _BIRTH:
                off = run.clock.add(off, ((m, 1, None, 1., [_sizes(lines, _apply(e, *(v.maps[0] for v in lines)))])
                                          for m, e in run.known(at, lines, True, 1).items() if run.clock.charges(m)),
                                    lambda m, _, lines=lines: counts(m, lines, None, run.clock))
    if ends and wall.clock is not _BIRTH:
        # In a common orientation only the jump of the along-wall derivative remains.
        for lines in wall.regions(True):
            here, there = wall.known(place, lines, True, 1), other.known(begins, lines, True, 1)
            off = wall.clock.add(off, ((m, 1, None, 1., [_sizes(lines, _apply(direction*there[m]-v, *(u.maps[0] for u in lines)))])
                                       for m, v in here.items() if wall.clock.charges(m)),
                                 lambda m, _, lines=lines: counts(m, lines, None, wall.clock))
    return off


def _corner(wall, place, plates, flow, counts, turn, x, lean=0., before=None, direction=1):
    """What the edge between two walls of the block adds, times sqrt(D): what leaves, and the most that it can be off.

    E is what R would be with the edge, F what it would be without, both on a rough mesh, and K is the wall's R. R is K + E - F
    before the edge and past it, where K and F go on as they are at the edge. What is there without the block is P, by
    ``plates``. It changes along the wall too. The last that this gives is for ``before``, once the speeds have changed."""
    rough, w = _line('rough'), _line('along')
    small, off = _small([flow], turn, x, True), _past(wall, place, plates, 0., counts, direction=direction)
    clock, last = flow.clock, before or (None, None)
    plain = _Series((rough, _Flat, rough), flow).solve(None, last[0])
    lazy = not clock.begin
    edge = _Series((rough, w, rough), flow, lazy_slopes=lazy).solve(plain, last[1])
    alone = {m: plain.sums[-1, m] for m in plain.e}
    before = slice(0, int((w.x < 0).sum()))
    for n in rough, _line('inward'), _line('far'):
        lines = (n, _Flat, rough)
        plate = _Series(lines, flow.plates()).follow(alone)
        off += _stays((plate, *plate.left_over()), counts)
        end = 0 if n.x[0] < 0 else -1               # deep in the rock, or past it
        known = plain if n is rough else _Series(lines, flow).follow({m: plain.sums[end, m] for m in plain.e})
        left, steps = known.left_over()
        off += _stays((known, left, steps), counts)
        if end:                                     # there is only the plate
            continue
        fine = (_line('across') if n is rough else n), _Flat, _line('across')
        run = wall.series(place, fine, True, False)
        def moves():                                # K - F moves past the edge as the plates do, not as the rock
            for power, c, _, rock in run[0].pulls:
                for m, slopes in run[0].slopes.items():
                    if m and c != 1 and rock is not None:
                        value = slopes[c]-_apply(known.e[m], (rough.at(fine[0].x, int(c == 0)) if n is rough else n.maps[int(c == 0)]),
                                                 _Flat.maps[0], rough.at(fine[2].x, int(c == 2)))
                        yield m, power, (power, c), 1., [_sizes(fine, rock[:, None]*value)]
        for some in [moves()] if clock.begin else ([v] for v in moves()):
            off += (_SPREAD+counts.others[1])*clock.add(0., some, lambda m, _: counts(m, fine, None, clock))

        def beyond(m, v):
            v[:, before] -= left[m]
            return _sizes((n, w, rough), v)

        def adds():
            corner = edge if n is rough else _Series((n, w, rough), flow, lazy_slopes=lazy).follow(
                {m: edge.sums[0, m] for m in plain.e})
            for series in corner.parts():
                found, jumps = series.left_over(beyond)
                for key, v in jumps.items():
                    v[:, before] -= steps.get(key, 0.)
                jumps.update(_tilted(series, x, turn))
                series.slopes[0.] = [None]*3        # K and P have it
                if lazy:
                    series._slope_sizes = {0.: [None]*3}
                for m in series.e:
                    if lazy:
                        series._slope_sizes[m] = []
                    for c in range(3) if lazy else (0, 2):
                        slope = series.slope(m, c)
                        if c != 1:
                            slope[:, before] -= known.slopes[m][c]
                            slope[:, before.stop:] -= plate.slopes[m][c]
                        if lazy:
                            series._slope_sizes[m].append(np.array([_sizes(series.lines, slope)]))
                        del slope
                yield [(series, found, jumps)]
        off += _charge(adds(), small, counts, .5, True)
    slope = -(rough.sides[0]+rough.sides[1])[rough.count//2]/2
    beside = (w.w*(w.x < 0))@w.dense[0]
    rest = {m: np.einsum('j,ijk->ik', beside, e)-beside.sum()*plain.e[m][:, 0] for v in edge.parts() for m, e in v.e.items()}
    return _parts(rough, {m: slope@v for m, v in rest.items()}, {m: v[rough.middle] for m, v in rest.items()}, flow,
                  0. if x else lean, .5), off, (plain.ended(), edge.ended())


class _Round:
    """What the base's edge changes, C + J: at the distance r = q^3 from the edge and the angle f from the base, so that the
    wall is at pi/2, all below the base past pi and the block's side at 3 pi/2. J is the wall's R less that without the
    block, at n = r, below the base alone. So C has no jump there and nothing of the wall's thin layer."""

    def __init__(self, flow, wall, bare, changes, deep, past, before=None):
        """``wall`` and ``bare`` are R beside the edge with and without the block, by order, and ``changes`` and ``past`` their
        slopes along w, which end there: C has the opposite ones, half a power of the time later, but for ``deep``. ``before`` is C when the speeds changed."""
        self.lines = q, f, y = (_Line(np.cbrt(_EDGES), 7, 33), _Line(math.pi/2*np.arange(4), 10, 12), _Both(_EDGES, 8, 7))
        across, r = _line('across'), q.x**3
        self.flow, self.clock, self.q, self.r, self.below = flow, flow.clock, q.x[:, None, None], r[:, None, None], (f.x > math.pi)[:, None]
        self.cos, self.sin = np.cos(f.x)[:, None], np.sin(f.x)[:, None]
        self.n, self.w = -self.r*self.cos, -self.r*self.sin
        value, slope, _ = q.dense
        ring = q.w*np.exp(q.x**6/4)
        self.weight = ring*3*q.x**5                 # r dr
        self.radial, self.mass = slope.T@((ring*q.x/3)[:, None]*slope), value.T@(self.weight[:, None]*value)
        turns = np.zeros_like(self.mass)            # over r^2. The mean over the angle doesn't have it, and all else is 0 at r = 0
        turns[1:, 1:] = value[:, 1:].T@((ring*3/q.x)[:, None]*value[:, 1:])
        self._f_mass = f.dense[0].T@(f.w[:, None]*f.dense[0])
        lag, self.angles = eigh(f.dense[1].T@(f.w[:, None]*f.dense[1]), self._f_mass)
        self.modes = []
        for k, v in enumerate(lag):
            free = slice(1 if k else 0, -1)
            a, b = eigh((self.radial+(v*turns if k else 0.))[free, free], self.mass[free, free])
            self.modes.append((a, np.pad(b, ((free.start, 1), (0, 0)))))
        pf, pq = len(f.x)//f.count, len(q.x)//q.count
        self._rock_sl, self._below_sl = slice(0, pf), slice(2*pf, 3*pf)
        self._q_test_blocks = np.array([q.maps[0].blocks[e].T*self.weight[e*pq:(e+1)*pq] for e in range(q.count)])
        self._q_test = value.T*self.weight
        self._q_j10_test = (slope*(self.weight/(3*q.x**2))[:, None]).T
        self._q_breaks_test = value.T*(ring*3/q.x)
        self._f_test = f.dense[0].T*f.w
        self._f_below_test = (f.w*self.below[:, 0])@f.dense[0]
        self._f_breaks_test = f.at(f.edges).T
        self._y_j01_test = (y.dense[1]*(y.w*np.exp(y.x**2/4))[:, None]).T
        self._q_views = [SimpleNamespace(x=q.x[e*pq:(e+1)*pq], w=q.w[e*pq:(e+1)*pq], count=1) for e in range(q.count)]
        self.speeds, self.c, self.rates = _speeds(flow, y.x), {}, None
        across_at_r = tuple(across.at(r, a) for a in (0, 1, 2))
        self._across_neg_r = across.at(-r)
        apart = {m: (wall[m]-bare[m])[:, 0] for m in wall}
        self.j, self.bends = {}, {}
        for m, v in apart.items():
            av = [mat@v for mat in across_at_r]
            self.j[m] = {(a, b): (av[a]@across.dense[b].T)[:, None] for a, b in ((0, 0), (1, 0), (0, 1), (2, 0), (0, 2), (1, 1))}
            self.bends[m] = (av[0]@(across.sides[1]-across.sides[0]).T)[:, None]
        self.steps = {m: ((across.sides[1]-across.sides[0])[across.count//2:]@v@across.dense[0].T)[:, None] for m, v in apart.items()}
        self.breaks = {}
        for m, v in changes.items():                # times r, at the base and at its level past the wall
            u = np.zeros((len(r), f.count+1, len(y.x)))
            u[:, 0] = (_vander(-r, len(deep[m]))[0]@deep[m][:, 0]-self._across_neg_r@v[:, 0])@across.dense[0].T
            u[:, 2] = across_at_r[0]@(past[m]-v)[:, 0]@across.dense[0].T
            to, by = self.clock.shift(m, .5)
            self.breaks[to] = by*u*self.r
        if self.clock.begin:
            return self._go_on(before)
        for m in self.j:
            self.c[m] = self._solve(m, self._const_load(m, m*self.j[m][0, 0])+self._neg_pull_tested(m))

    def _const_load(self, m, still_m):
        """The c-independent tested load for order m, without full-grid expansion."""
        j, y = self.j[m], self.lines[2]
        jy = (self._q_test@still_m[:, 0, :]+self._q_j10_test@j[1, 0][:, 0, :])@y.tested.T
        jy += (self._q_test@j[0, 1][:, 0, :])@self._y_j01_test.T
        load = -self._f_below_test[None, :, None]*jy[:, None, :]
        if m in self.breaks:
            load = load+_apply(self.breaks[m], self._q_breaks_test, self._f_breaks_test, y.tested)
        return load

    def ended(self):
        """C when the speeds change."""
        return self.c[self.clock.nodes[-1]].copy() if self.clock.begin else sum(self.clock.end**(2*m)*c for m, c in self.c.items())

    def _go_on(self, first):
        """The same after the speeds have changed, as `_Series` does it, from what this was as they did."""
        clock, (_, _, y) = self.clock, self.lines
        nodes = clock.nodes
        self.still = clock.fill({k: self.j[k][0, 0] for k in nodes}, True)
        begun = np.multiply.outer(clock.rates[1:len(nodes), 0], _apply(first, self.mass, self._f_mass, y.mass))
        const_loads = np.array([self._const_load(k, self.still[k]) for k in nodes[1:]])-begun
        found = np.array([first]*len(nodes))
        for _ in range(_ROUNDS):
            last = found
            self.c = dict(zip(nodes, found, strict=True))
            loads = const_loads+np.array([self._neg_pull_tested(k) for k in nodes[1:]])
            found = np.concatenate([first[None], clock.march(self._solve, loads)])
            if np.abs(found-last).max() <= _CLOSE:
                break
        self.c = dict(zip(nodes, found, strict=True))
        self.rates, self.c = clock.fill(self.c, True), clock.fill(self.c)

    def _pre_slopes(self, c):
        _, f, y = self.lines
        c_y0 = _apply(c, _Flat.maps[0], _Flat.maps[0], y.maps[0])
        c_y1 = _apply(c, _Flat.maps[0], _Flat.maps[0], y.maps[1])
        c_f0_y0 = _apply(c_y0, _Flat.maps[0], f.maps[0])
        c_f1_y0 = _apply(c_y0, _Flat.maps[0], f.maps[1])
        c_f0_y1 = _apply(c_y1, _Flat.maps[0], f.maps[0])
        return c_y0, c_y1, c_f0_y0, c_f1_y0, c_f0_y1

    def _q_eval(self, blocks, arr, e):
        q, f, y = self.lines
        pq, deg = len(q.x)//q.count, q.degree
        return (blocks[e]@arr[e*deg:(e+1)*deg+1].reshape(deg+1, -1)).reshape(pq, len(f.x), len(y.x))

    def _slopes_chunk(self, m, e, c_f0_y0, c_f1_y0, c_f0_y1):
        q = self.lines[0]
        pq = len(q.x)//q.count
        q_sl = slice(e*pq, (e+1)*pq)
        q_e, r_e_q = self.q[q_sl], self.r[q_sl]
        q1 = self._q_eval(q.maps[1].blocks, c_f0_y0, e)
        out = q1/(3*q_e**2)
        out[:, self._below_sl, :] += self.j[m][1, 0][q_sl]
        turn_ = self._q_eval(q.maps[0].blocks, c_f1_y0, e)/r_e_q
        sn = -self.cos*out+self.sin*turn_
        sw = -self.sin*out-self.cos*turn_
        sy = self._q_eval(q.maps[0].blocks, c_f0_y1, e)
        sy[:, self._below_sl, :] += self.j[m][0, 1][q_sl]
        return (sn, sw, sy), q1

    def _solve(self, m, load):
        """(m - lap - x.grad/2) c = load, for c = 0 at both ends of y and at the last r."""
        y = self.lines[2]
        load = _apply(load, _Flat.maps[0], self.angles.T, y.modes.T)
        c = np.zeros(load.shape, load.dtype)
        for k, (lag, modes) in enumerate(self.modes):
            c[:, k] = modes@(modes.T@load[:, k]/(m+lag[:, None]+y.lag))
        return _apply(c, _Flat.maps[0], self.angles, y.modes)

    def _active_pull(self, m):
        terms = []
        for src, (plate, block) in self.clock.sources(m, self.speeds):
            if src not in self.c:
                continue
            parts = [(where, [(int(c), int(i), part[c, i]) for c, i in np.argwhere(part.any(-1))])
                     for part, where in ((plate, slice(None)), (block, self._rock_sl))]
            parts = [(w, items) for w, items in parts if items]
            if parts:
                terms.append((src, parts))
        return terms

    def _neg_pull_tested(self, m):
        q, f, y = self.lines
        active = self._active_pull(m)
        if not active:
            return np.zeros((len(q.places), len(f.places), len(y.places)))
        pq, deg = len(q.x)//q.count, q.degree
        acc_q = np.zeros((len(q.places), len(f.x), len(y.x)))
        pre = {src: self._pre_slopes(self.c[src])[2:] for src, _ in active}
        for e in range(q.count):
            q_sl = slice(e*pq, (e+1)*pq)
            pull_e = np.zeros((pq, len(f.x), len(y.x)))
            for src, parts in active:
                slopes_e = self._slopes_chunk(src, e, *pre[src])[0]
                for where, items in parts:
                    n_w = self.n[q_sl, where]
                    for comp, i, coef in items:
                        pull_e[:, where] += n_w**i*coef*slopes_e[comp][:, where]
                del slopes_e
            own = slice(e*deg, (e+1)*deg+1)
            acc_q[own] -= (self._q_test_blocks[e]@pull_e.reshape(pq, -1)).reshape(deg+1, len(f.x), len(y.x))
        return _apply(acc_q, _Flat.maps[0], self._f_test, y.tested)

    def weigh(self, counts, m, skip=None, q_power=0):
        """For what is 3 q^``q_power`` times its size, by dq, df and dy: the root of the sum of squares over each element."""
        (q, q_high, dq), (f, f_high, df), (y, y_high, dy) = (_extent(v, a == skip, 2) for a, v in enumerate(self.lines))
        q, q_high, dq = (v[:, :, None, None, None, None] for v in (q, q_high, dq))
        f, f_high, df = (v[:, :, None, None] for v in (f, f_high, df))
        away = np.minimum(np.abs(np.cos(f)), np.abs(np.cos(f_high))), np.maximum(np.minimum(-np.sin(f), -np.sin(f_high)), 0.)
        sums = counts.sums(m, *(q**3*v for v in away), np.minimum(np.abs(y), np.abs(y_high)), self.clock)
        return np.sqrt(((sums*(1. if skip == 0 else 3*q_high**q_power))**2*dq*df*dy).sum((-5, -3, -1)))

    def _charge_order(self, m, turn, rings, size, chunk_size):
        q, f, y = self.lines
        clock = self.clock
        pq = len(q.x)//q.count
        in_c = m in self.c
        charges = in_c and clock.charges(m)
        turn_here = bool(turn and charges)
        active = self._active_pull(m)
        r_size = np.empty((q.count, f.count, y.count))
        slope_sizes = [np.empty((q.count, f.count, y.count)) for _ in range(3)] if charges else None
        turn_size = np.empty((q.count, f.count, y.count)) if turn_here else None
        there_m = None
        if in_c:
            c, j = self.c[m], self.j[m]
            c_y0, c_y1, c_f0_y0, c_f1_y0, c_f0_y1 = self._pre_slopes(c)
            if clock.begin:
                rate_f0_y0 = _apply(_apply(self.rates[m], _Flat.maps[0], _Flat.maps[0], y.maps[0]), _Flat.maps[0], f.maps[0])
            c_f2_y0 = _apply(c_y0, _Flat.maps[0], f.maps[2])
            c_f0_y2 = _apply(_apply(c, _Flat.maps[0], _Flat.maps[0], y.maps[2]), _Flat.maps[0], f.maps[0])
            if turn_here:
                c_f1_y1 = _apply(c_y1, _Flat.maps[0], f.maps[1])
                there_m = _apply(c_y1[:, :1, :], q.maps[0])
        pre_other = {src: self._pre_slopes(self.c[src])[2:] for src, _ in active if src != m}
        for e in range(q.count):
            q_sl = slice(e*pq, (e+1)*pq)
            q_e, r_e_q = self.q[q_sl], self.r[q_sl]
            if in_c:
                slopes_e, q1 = self._slopes_chunk(m, e, c_f0_y0, c_f1_y0, c_f0_y1)
            pull_e = np.zeros((pq, len(f.x), len(y.x)))
            for src, parts in active:
                src_slopes = slopes_e if in_c and src == m else self._slopes_chunk(src, e, *pre_other[src])[0]
                for where, items in parts:
                    n_w = self.n[q_sl, where]
                    for comp, i, coef in items:
                        pull_e[:, where] += n_w**i*coef*src_slopes[comp][:, where]
                del src_slopes
            r_e = pull_e*q_e**5
            if in_c:
                if clock.begin:
                    rate_e = self._q_eval(q.maps[0].blocks, rate_f0_y0, e)
                    rate_e[:, self._below_sl, :] += self.still[m][q_sl]
                else:
                    rate_e = self._q_eval(q.maps[0].blocks, c_f0_y0, e)
                    rate_e[:, self._below_sl, :] += j[0, 0][q_sl]
                    rate_e *= m
                q0_f0_y2_e = self._q_eval(q.maps[0].blocks, c_f0_y2, e)
                inner_e = slopes_e[2]*y.x/2+q0_f0_y2_e
                inner_e[:, self._below_sl, :] += j[0, 2][q_sl]
                r_e += q_e**5*(rate_e-inner_e)
                sub1_e = q_e**6/6*q1
                sub1_e[:, self._below_sl, :] += q_e**5*(r_e_q*j[1, 0][q_sl]/2+j[2, 0][q_sl])
                sub1_e[:, self._below_sl, :] += q_e**2*j[1, 0][q_sl]
                r_e -= sub1_e
                q2_e = self._q_eval(q.maps[2].blocks, c_f0_y0, e)
                q0_f2_e = self._q_eval(q.maps[0].blocks, c_f2_y0, e)
                r_e -= (q_e*q2_e+q1)/9+q0_f2_e/q_e
            r_size[e] = chunk_size(r_e, e)
            if charges:
                for comp in range(3):
                    slope_sizes[comp][e] = chunk_size(slopes_e[comp]*r_e_q, e)
                if turn_here:
                    out1 = self._q_eval(q.maps[1].blocks, c_f0_y1, e)/(3*q_e**2)
                    out1[:, self._below_sl, :] += j[1, 1][q_sl]
                    turn1 = self._q_eval(q.maps[0].blocks, c_f1_y1, e)/r_e_q
                    turn_size[e] = chunk_size(2*turn*(-self.sin*out1-self.cos*turn1)*r_e_q, e)
        q_jump_size = y_jump_size = bends_size = None
        if in_c:
            q_jump_size = size(_apply(c_f0_y0, q.sides[1]-q.sides[0])*rings/3+self.below*self.steps[m]*rings**3, 0)
            bends = _apply(_apply(c_y0, _Flat.maps[0], f.sides[1]-f.sides[0]), q.maps[0])
            y_jump_size = size((_apply(_apply(_apply(c, _Flat.maps[0], _Flat.maps[0], y.sides[1]-y.sides[0]), _Flat.maps[0], f.maps[0]), q.maps[0])+self.below*self.bends[m])*self.r, 2)
            bends_size = size((bends+self.breaks.get(m, 0.))/self.q, 1)
        elif m in self.breaks:
            bends_size = size(self.breaks[m]/self.q, 1)
        return q_jump_size, y_jump_size, [r_size], bends_size, slope_sizes, turn_size, there_m

    def charge(self, counts, small, turn, step):
        """The most that what C + J leaves out sends. ``step`` has the slope along y of all of R at the base without C, by order:
        the base turns in our frame, over y t. That is as if the rock went along the wall and heat came through the base."""
        (q, f, y), clock = self.lines, self.clock
        size = lambda values, skip=None: [_sizes(self.lines, values, skip)]
        chunk_size = lambda arr_e, e: _sizes((self._q_views[e], f, y), arr_e)[0]
        weigh = lambda m, name: self.weigh(counts, m, *name[:2])

        turn = max(abs(self.flow.turned(turn, u)) for u in (clock.begin, clock.end)) if self.flow.begun else turn
        slopes, turn_sizes, there_by_m = {}, {}, {}

        def left():
            rings = q.edges[:, None, None]
            for m in clock.points if clock.begin else np.arange(.5, max(self.c)+max([.5, *self.speeds])+.1, .5):
                q_jump_size, y_jump_size, r_sizes, bends_size, slope_sizes, turn_size, there_m = self._charge_order(
                    m, turn, rings, size, chunk_size)
                if slope_sizes is not None:
                    slopes[m] = [arr[None] for arr in slope_sizes]
                if turn_size is not None:
                    turn_sizes[m] = turn_size
                if there_m is not None:
                    there_by_m[m] = there_m
                if q_jump_size is not None:
                    yield m, .5, (0, 0), 1., q_jump_size
                    yield m, .5, (2, 2), 1., y_jump_size
                yield m, .5, (None, 0), 1., r_sizes
                if bends_size is not None:
                    yield m, .5, (1, 0), 1., bends_size
            if turn:
                for m in (0., *self.c):
                    if m and not clock.charges(m):
                        continue
                    there = step[m]+(there_by_m[m] if m else 0.)
                    there = np.concatenate([there, np.zeros((len(q.x), f.count, len(y.x)))], 1)
                    yield m, 2., (1, 1), 1., size(turn*there*self.q, 1)
                    if m:
                        yield m, 2., (None, 2), 1., [turn_sizes[m]]
        if turn:
            small = [*small, (None, 1., 1, (0, 0, 1), turn)]
        total = clock.add(np.zeros(2), left(), weigh)
        far, angle = q.edges[1:, None, None]**3, (f.edges[:-1, None]+f.edges[1:, None])/2
        signs = -np.sign(np.cos(angle)), -np.sign(np.sin(angle))
        places = [*((far*v, far*v) for v in signs), [v[None, None] for v in (y.edges[:-1], y.edges[1:])]]
        loose = ((m, power+.5, *rest) for m, power, *rest in _loose(small, slopes, places, math.copysign(counts.gap, self.flow.gap)))
        return total+clock.add(np.zeros(2), loose, lambda m, _: self.weigh(counts, m, None, 2))

    def out(self):
        """`_parts` of what leaves by the wall, times sqrt(D)."""
        q, f, y = self.lines
        out = {m: -np.einsum('q,qi,ijk,j->k', 3*q.w/q.x, q.dense[0], c, (f.sides[0][1]+f.sides[1][1])/2) for m, c in self.c.items()}
        return _parts(y, out, out, self.flow, more=.5)


def _enters(flow, counts):
    """The most that rock sends that comes up through the base, times sqrt(D), as it's still the step and not the rock behind
    it. No place differs from the step by more than the chance that a path crosses y = 0. `Beyond.warmed` has what else it is."""
    low, high, wide = _extent(_line('across'), False, 4)
    n, dn = (v[:len(v)//2, :, None, None] for v in (low, wide))
    up = np.max([sum(-v*a**i*b**k for (c, i, j, k), v in np.ndenumerate(rock) if c == 1 and not j and max(i, k) < 2)
                 for rock in flow.rock for a in (n, n+dn) for b in (low, high)], 0)
    up = np.maximum(up+sum(np.abs(v[1, i, 0, k])*np.abs(n)**i*np.maximum(-low, high)**k for v in flow.rock
                           for i in range(3) for k in range(3) if max(i, k) == 2), 0.)
    crosses = np.minimum(erfc((np.minimum(np.abs(low), np.abs(high))-counts.own-counts.others[2])/2), 1.)
    return (flow.clock.end**2-flow.clock.begin**2)*counts.most*float((up*dn*wide*crosses*np.minimum(erfc((-(n+dn)-counts.others[0])/2), 1.)).sum())


def _base(wall, place, plates, flow, counts, turn, before=None):
    """The same as `_corner` where the wall ends at the base, below which there is no block and no heat gets out of it."""
    behind, bare, clock = wall.known(place, wall.lines, True), plates.known(0., wall.lines, False), flow.clock
    # Along w the wall's R has a slope at the base, and heat can't get out there. C takes what of it is near the wall. Deep in the
    # rock it is the same everywhere, so that goes into what is charged.
    deep, off = {m: -v for m, v in wall.far(place, 0, 1).items()}, 0.
    changes = {m: -v for m, v in wall.known(place, wall.lines, True, 1).items()}
    for lines in wall.regions(True):
        behind_ = lines[0].x < 0
        rows = lambda v: np.tensordot(_vander(lines[0].x, len(v))[0]*behind_[:, None], v, 1)
        off = clock.add(off, ((m, 1, None, 1., [_sizes(lines, _apply(rows(v), np.eye(len(lines[0].x)), *(u.maps[0] for u in lines[1:])))])
                              for m, v in deep.items() if clock.charges(m)), lambda m, _: counts(m, lines, None, clock))
    edge = _Round(flow, behind, bare, changes, deep, plates.known(0., wall.lines, False, 1), before)
    across, y = wall.lines[2], edge.lines[2]
    step = {m: _apply(e, edge._across_neg_r, _Flat.maps[0], across.maps[1]) for m, e in behind.items() if clock.charges(m)}
    step[0.] = _Series(wall.lines, flow).bell[0, 0]*np.ones((len(edge.lines[0].x), 1, len(y.x)))
    return edge.out(), edge.charge(counts, _small([flow], turn, 1, True), turn, step)+off+_past(wall, place, plates, 0., counts, False)+_enters(flow, counts.history or counts), edge.ended()


def _turning(interior, axis, up, place, unit, by, out=1):
    """The turn (-by*y, by*x, 0) in wall coordinates. World x runs along n on X walls and w on Z walls."""
    if axis:
        x, direction, sign = place, 1, out
    else:
        sign = 1 if up else -1
        x, direction = interior.middle[0]+sign*interior.step[0], 0
    found = np.zeros((3, 3, 3, 3))
    found[2, 0, 0, 0] = by*x/unit
    found[direction, 0, 0, 1] = -sign*by
    found[2, 1-direction, direction, 0] = sign*by
    return found


def _flow(interior, plates, axis, up, place, half, out=1, count=1):
    """The speeds beside the contact at this place along a wall, as the rock moves in the lower or upper ``half`` of it. ``out`` is
    which way w goes, and the unit of time is ``count`` intervals."""
    unit = _UNIT*math.sqrt(count)
    middle, step, other = np.array(interior.middle), np.array(interior.step), 2-axis
    at = middle.copy()
    at[axis] += step[axis]*(1 if up else -1)
    at[1], at[other] = 0., place
    order, signs = (axis, other, 1), (1 if up else -1, out, 1)
    frame = np.zeros((3, 3))
    frame[range(3), order] = signs
    spin = [count*float(np.ravel(plates(side, 1., 0., 0.)[1])[0]) for side in (0, 1)]

    right_turn = _turning(interior, axis, up, place, unit, spin[1], out)

    def rock(right):
        """The octant's own polynomial, about this place."""
        cell = [0, 0, 0]
        cell[axis], cell[1], cell[other] = int(up), right, half
        turns = [np.linalg.inv(np.vander(sign*(middle[a]+step[a]*(cell[a]-1+np.array([0., .5, 1.]))-at[a])/unit, increasing=True))
                 for a, sign in zip(order, signs, strict=True)]
        nodes = interior.nodes[tuple(cell)].transpose(0, *(a+1 for a in order))
        return np.einsum('cp,pijk,li,mj,nk->clmn', frame, nodes, *turns)*float(DURATION)*count/unit-right_turn
    left = _turning(interior, axis, up, place, unit, spin[0]-spin[1], out)
    return _Flow(np.array([rock(0), rock(1)]), left, -right_turn[2, 0, 0, 0])


def _during(moves, clock, *place):
    """`_flow` at this ``place`` along a wall while ``clock`` holds, and how the contact got there. ``moves`` has the interior and the plates
    by interval, and all of them together are the unit of time."""
    first = _flow(*moves[0], *place, count=len(moves))
    if not clock.begin:
        return first._replace(clock=clock)
    last = _flow(*moves[-1], *place, count=len(moves))
    return last._replace(clock=clock, start=(first.seam-last.seam)/2)


def _side(moves, axis, up, *, poll=None):
    """What leaves by this wall of the block for the contrast, in it times D: for each half of its length what leaves left of the
    contact, right of it, and between it and y = 0, in the last interval, then the most that one of the first two and the third can
    be off, then the same as the first since birth. Then the `_Counts`. ``moves`` has the interior and the plates by interval.

    With two the unit of time is both. `_Birth` has the first and `_Later` the second, in parts that begin as the last ended. The first clock
    charges both exit windows together. Later clocks contribute equally to both."""
    count, interior = len(moves), moves[0][0]
    unit, spins = _UNIT*math.sqrt(count), [count*float(np.ravel(plates(1, 1., 0., 0.)[1])[0]) for _, plates in moves]
    middle, step, x = interior.middle[2-axis], interior.step[2-axis], int(axis == 2)
    length, sign = step/unit, math.copysign(1., spins[0])
    clocks = [_BIRTH] if count == 1 else [_FIRST, *_LATER]

    def flow(clock, place, half, out=1, plates=False):
        found = _during(moves, clock, axis, up, place, half, out)
        if clock.begin:
            found = found._replace(begun=sign*(spins[0]-spins[-1])/2)
        return found.plates() if plates else found

    near = [[[flow(clock, middle+(half-1)*step+v*unit, half) for v in _wall_places(length)]
             for half in (0, 1)] for clock in clocks]

    def weights(below):
        later = list(zip(near[1:], below[1:], strict=True))
        full = _Counts(near[0], below[0], later, paired=bool(later))
        return [full, *(_Counts(pair, lower, history=full) for pair, lower in later)]

    main = weights([None]*len(clocks))
    lower = [[flow(clock, middle-step-v*unit, 0, -1, True) for v in _wall_places(_EDGES[-1])]
             for clock in clocks] if x else [None]*len(clocks)
    base_counts = weights(lower) if x else main
    befores, pasts, lasts = [None]*2, [None]*2, [None]*2
    parts, offs = [[], []], np.zeros((2, 2, 2))
    begun = (spins[0]-spins[-1])/2

    def finish_half(half, pair, counts, beside, below):
        wall = pair[half]
        clock = wall.clock
        out, edge = 2*half-1, middle+(2*half-1)*step
        base, end = x and not half, length*half
        lean = (lambda u: spins[-1]+begun/u**2) if clock.begin else spins[0]
        past = _Wall(lambda v: flow(clock, edge+out*v*unit, half, out, True),
                     _EDGES[-1], pasts[half], flows=below).charge(beside, 0., x)
        pasts[half] = SimpleNamespace(ended=past.ended)
        args = wall, end, past, flow(clock, edge, half, out), beside, sign*spins[-1 if clock.begin else 0]
        more, off_, lasts[half] = (_base(*args, lasts[half]) if base else
                                   _corner(*args, x, lean if count > 1 else abs(lean), lasts[half], out))
        # The last part is for rounding.
        offs[half] += unit*count*(off_+length*wall.off+_past(wall, length-end, pair[1-half], end, counts)+1e-9*length)
        # The wall turns less than the contact, so what goes along it crosses it, too.
        begin = wall.flow_at(0.)
        step_ = 0. if x else sum(share*lean(clock.u[k])*clock.u[k]**2*np.array([.5, .5, begin.away(clock.u[k])/math.sqrt(4*math.pi)])
                                 for k, share in clock.share.items()) if clock.begin else spins[0]*clock.end**4*np.array(
                                     [.25, .25, .4*clock.end*begin.seam/math.sqrt(4*math.pi)])
        parts[half].append(unit*count*(length*(wall.out(0. if x else lean)+step_)+more))
        if poll is not None:
            poll()

    def step_clock(clock, flows, counts, base, below):
        # Both halves must be charged before either reads the opposite wall.
        pair = [_Wall(lambda v, h=h: flow(clock, middle+(h-1)*step+v*unit, h),
                      length, befores[h], coupled=count == 2, flows=flows[h]) for h in (0, 1)]
        for h, wall in enumerate(pair):
            wall.charge(counts, sign*spins[-1 if clock.begin else 0], x)
            befores[h] = SimpleNamespace(ended=wall.ended)
        finish_half(0, pair, counts, base, below)
        finish_half(1, pair, counts, counts, None)

    for args in zip(clocks, near, main, base_counts, lower, strict=True):
        step_clock(*args)
    found = [(sum(p[count-1:]), *off[0], sum(p), *off[1]) for p, off in zip(parts, offs, strict=True)]
    return found, main[0]


def _reaches(flows):
    """How far the contact ever gets from y = 0, as `_strip` has it. It never crosses that in an interval or gets back to it:
    `contact_tiles.continuation_walls` refuses such a turn."""
    return max(abs(f.away(u)*u) for f, u in zip(flows, (1.,) if len(flows) == 1 else (_CHANGE, 1.), strict=True))


def _shares(flows, begin):
    """Fraction of the band reached by each stage's heating. Split at the change
    and at the corner in the absolute deviation from the time-weighted mean.
    """
    count = len(flows)
    reach = _reaches(flows)
    gp, gw = legendre.leggauss(16)
    gp, gw = (gp + 1.0) / 2.0, gw / 2.0
    b2 = .5 if begin else 0.
    # The width is affine within each interval. Integrate share*s exactly.
    stages = range(int(bool(begin)), count)
    def moment(k):
        a, b = k/count, (k+1)/count
        f = flows[k]
        return abs(f.start*(b*b-a*a)/2+f.seam*(b**3-a**3)/3)/reach
    even = sum(moment(k) for k in stages)/((1-b2*b2)/2)
    cuts = {b2, 1.}
    for k in stages:
        f = flows[k]
        a, b = k/count, (k+1)/count
        cuts.add(b)
        if f.seam:
            crossing = (math.copysign(even*reach, f.start+f.seam*b)-f.start)/f.seam
            if max(a, b2) < crossing < b:
                cuts.add(crossing)
    cuts = sorted(cuts)
    all_s, all_ds = [], []
    for sa, sb in zip(cuts[:-1], cuts[1:], strict=True):
        vmax = math.sqrt(sb - sa)
        vv = vmax * gp
        dv = vmax * gw
        all_s.append(sa + vv * vv)
        all_ds.append(2.0 * vv * dv)
    s_arr = np.concatenate(all_s)
    ds_arr = np.concatenate(all_ds)
    u_arr = np.sqrt(s_arr)
    share = np.abs(np.where(u_arr < _CHANGE, flows[0].away(u_arr), flows[1].away(u_arr)) * u_arr) / reach
    # Keep the strip weights independent of BLAS reduction order.
    whole_u = math.fsum(ds_arr * u_arr)
    loose_w = 1.01 * math.sqrt(math.pi) * np.abs(share - even) * ds_arr / whole_u
    loose = math.fsum(loose_w * (u_arr**3))
    bends = math.fsum(loose_w * s_arr)
    w0, still_k, steady_k, hk_list = np.zeros(count), np.zeros(count), np.zeros(count), []
    for k in range(count):
        ta, tb = k / count, (k + 1) / count
        w0[k] = ((1.0 - ta) ** 1.5 - max(0.0, 1.0 - tb) ** 1.5) - (max(0.0, b2 - ta) ** 1.5 - max(0.0, b2 - tb) ** 1.5)
        gk = np.sqrt(np.maximum(0.0, s_arr - ta)) - np.sqrt(np.maximum(0.0, s_arr - tb))
        denom_k = math.fsum(ds_arr * gk)
        still_k[k] = math.fsum(ds_arr * (share * gk)) / denom_k if denom_k > 0 else 0.0
        hk = np.minimum(s_arr, tb) - np.minimum(s_arr, ta)
        hk_list.append(hk)
        steady_k[k] = math.sqrt(math.pi) * math.fsum(ds_arr * (share * hk)) / whole_u
    return w0, still_k, steady_k, even, loose, bends, (loose_w, s_arr, hk_list)


def _drift_heat(flows, begin, length, both, drifts, sign, unit):
    """Heat from half the power difference. Integrate in w=sqrt(s-sa), v=sqrt(s-tau).
    The world seam moves with sign in the contact frame, so the contact lies
    at -sign*W in the world. Measuring from the seam towards the contact
    reverses the signed erf contribution and puts the drift at -sign*mu.
    On each panel charge h^2 sup|f'|/4 for the midpoint. F is the strip integral
    in metres, so its W, mu and sigma derivatives are bounded by 1, 2 and
    1/sqrt(pi), respectively. At fixed v, mu changes by the difference of
    the two drifts. For g=2w I(sa+w^2), g'=2I+4w^2 I'. Each moving v endpoint
    has |dv/dw| <= 1. The small rounding allowance on absolute terms is separate.
    """
    size = 800
    edges = np.linspace(0., 1., size+1)
    indices = np.arange(size)
    mid = (edges[:-1]+edges[1:])/2
    root = math.sqrt(math.pi)
    coefficient = float(HEAT_CAPACITY)*length*unit/(2*root)
    heat = error = 0.
    for k, (left, right) in enumerate(both):
        weight = coefficient*(right-left)/2
        if not weight:
            continue
        ta, tb = k/2, (k+1)/2
        for stage in range(max(k, int(bool(begin))), 2):
            sa, flow = stage/2, flows[stage]
            wa, wb = _CHANGE*edges[:-1], _CHANGE*edges[1:]
            wm, hw = _CHANGE*mid, _CHANGE/size
            width = lambda w: unit*np.abs(flow.start+flow.seam*(sa+w*w))
            span = lambda w: np.sqrt(sa-ta+w*w)-np.sqrt(np.maximum(0., sa-tb+w*w))
            widest = np.maximum(width(wa), width(wb))
            longest = np.maximum(span(wa), span(wb))
            slope = unit*abs(flow.seam)+2*abs(drifts[stage]-drifts[k])
            outer = 4*widest*(longest+wb*(1+(sa >= tb)))+8*wb**2*longest*slope
            error += abs(weight)*hw**2/4*outer.sum()
            # Batch rows to avoid retaining a full square for every intermediate.
            for w in wm.reshape(-1, 32):
                w = w[:, None]
                distance = width(w)
                v0 = np.sqrt(np.maximum(0., sa-tb+w*w))
                dv = span(w)/size
                va = v0+dv*indices
                v = va+dv/2
                mu = -sign*(drifts[k]*v**2+(drifts[stage]-drifts[k])*w**2)
                sigma = 2*unit*v
                z, end = -mu/sigma, (distance-mu)/sigma
                integral = sigma*(end*erf(end)-z*erf(z)+(np.exp(-end**2)-np.exp(-z**2))/root)
                heat -= weight*4*hw*np.sum(w*dv*integral.sum(axis=1, keepdims=True))
                ratio = distance/np.maximum(2*unit*va, 1e-30)
                by_mu = np.minimum(2., 2*ratio/root)
                by_sigma = np.minimum(1/root, ratio*math.sqrt(2/(math.pi*math.e)))
                inner = dv**2*(by_mu*abs(drifts[k])*(va+dv)+by_sigma*unit)
                error += abs(weight)*2*hw*np.sum(w*(inner+2**-45*2*dv*np.abs(integral)))
    return heat, error


def _strip_speeds(stage_moves, spins, cheb_flows, drifts_dim, axis, up, places, unit, widest_exact):
    """Undo the frame rotation and subtract the reference drift of each stage."""
    i_idx, j_idx, k_idx = np.indices((3, 3, 3))
    far = (_DEEP / _UNIT) ** (i_idx + j_idx) * ((_DEEP + widest_exact) / _UNIT) ** k_idx
    rates = []
    for idx, ((interior, _), spin, samples) in enumerate(zip(stage_moves, spins, zip(*cheb_flows, strict=True), strict=True)):
        dr = drifts_dim[idx]
        turn = np.array([_turning(interior, axis, up, v, unit, spin) for v in places])
        fw = sw = ry = py = 0.0
        for velocity, rock_side in (
            (np.array([f.rock[0] for f in samples]) + turn, True),
            (np.array([f.rock[1] for f in samples]) + turn, True),
            (np.array([f.left for f in samples]) + turn, False),
            (turn, False),
        ):
            velocity[:, 2, 0, 0, 0] -= dr
            normal, along, across = (_waves(velocity) * far).sum((1, 2, 3))
            fw = max(fw, float(normal))
            sw = max(sw, float(along))
            if rock_side:
                ry = max(ry, float(across))
            else:
                py = max(py, float(across))
        rates.append((fw, sw, ry, py, fw+sw+max(ry, py)))
    return zip(*rates, strict=True)


def _strip_prep(beyond, moves, patch, up, half, since):
    count, span, axis = len(moves), patch['span_m'], 'xyz'.index(patch['wall'][0])
    unit, length, begin = _UNIT*math.sqrt(count), span[1]-span[0], 0. if since else math.sqrt((count-1)/count)
    flow_at = lambda v: [_during(moves, clock, axis, up, v, half) for clock in ((_BIRTH,) if count == 1 else (_FIRST, _LATER[-1]))]
    flows = flow_at(sum(span)/2)
    seam = flows[-1].away(1.)
    wide = _reaches(flows)*unit
    alike = copy(beyond)
    alike.stages, alike.entry_k = tuple(map(copy, beyond.stages)), 0.
    for stage in alike.stages:
        power = np.asarray(stage.power, float)
        stage.power = (power+power[:, ::-1])/2
    alike.interior = alike.stages[-1]
    again = {'since_birth': True} if since else {}
    widest = None
    if count > 1 and wide and not (beyond.entry_k is None and axis and not half):
        widest = max(_reaches(flow_at(v)) for v in span)*unit
    return SimpleNamespace(count=count, span=span, axis=axis, unit=unit, length=length, begin=begin,
                           flow_at=flow_at, flows=flows, seam=seam, wide=wide, widest=widest, alike=alike, again=again)


def _strip_band_specs(prep, beyond, axis, half):
    """Second interval, in evaluation order for both the prefix and its remainder."""
    if prep.seam:
        yield (-prep.wide, 0.), 0.
        yield (0., prep.wide), 0.
    if not prep.wide or (beyond.entry_k is None and axis and not half):
        return
    if prep.seam and prep.widest != prep.wide:
        yield (-prep.widest, 0.), 0.
        yield (0., prep.widest), 0.
    if prep.seam and axis and not half:
        yield (-prep.widest, 0.), beyond.entry_k
        yield (0., prep.widest), beyond.entry_k


def _strip_band(prep, patch, y, entry_k, pre):
    key = y, entry_k
    if key not in pre:
        prep.alike.entry_k = entry_k
        pre[key] = prep.alike.warmed({**patch, 'y_m': y}, **prep.again)
    return pre[key]


def _strip(beyond, moves, patch, up, half, counts, since=False, *, _prep=None, _pre=None):
    """The heating between y = 0 and the contact, signed as that is, and the most that it can be off. ``since``: since birth, and not
    only in the last interval."""
    prep = _prep if _prep is not None else _strip_prep(beyond, moves, patch, up, half, since)
    count, span, axis = prep.count, prep.span, prep.axis
    unit, length, begin = prep.unit, prep.length, prep.begin
    flow_at, flows, seam, wide = prep.flow_at, prep.flows, prep.seam, prep.wide
    # The heating between y = 0 and the contact. That is as wide as the seam times t. Both rocks heat by the mean of the two and by
    # half their difference, one more and the other less.
    # The mean: what the wall gives grows with sqrt t, so .6 of it leaves there, and with t near an edge or for one drift, so
    # 2/3. The rest is t^1.5 at least: an order k of a speed V sends V^k t^((k+1)/2)/Gamma((k+3)/2) at most and a slope less than
    # itself, and .08 is the sum of t^1.5 (t - 2/3). The strip is always part of its band on one
    # side of y = 0, as wide as it gets, so it's off by no more than `Beyond.warmed` has for that: it adds up sizes only, of a p that is no
    # larger for the strip. Most of that is what strays and, if anything goes through the wall, the band's rim. Or else, if less: by the
    # metre what `Beyond.warmed` has for the 4 km beside y = 0, for rock that moves on past y = 0 as it does here; and what that leaves
    # out, as follows. Its means of squares are no share there: for a patch of 4 km or less its ``rim`` is 1 and adds the largest square.
    # What strays, and rock that enters, are charged as for the whole band.
    # Past y = 0 speeds through the wall differ by 2 V at most. That sends the sum of p dv.grad T, by the metre of y, too. At rest p is
    # 1/2 inside and -1/2 outside, and T falls by P t/2 on either side: 1/16 of the jump, which differs by 4 V. Speeds make
    # p and the slopes of T at most E = erfcx(-1.12 S) as large, S all speeds: (E^2 - 1)/2 V more. At each end of the wall p and T
    # differ from that where the walk gets to the edge, 2 sqrt(s/pi) of the wall in all. With p <= 2/3, and .56 P t for the slopes that heat
    # stopped by the block makes (sqrt(t/pi) P of it, by 1.12/sqrt(pi s)), that is less than (V + W) E^2, W the speed along the wall.
    # The mean of both bands is off by half of what they differ.
    # Birth bounds the difference. The continuation integrates it by stage. In world coordinates the wall n = 0 and cell seam y = 0 stay fixed.
    # Inside the halo a fixed-drift Volterra bound covers the moving strip, including both ends and
    # the extra width from tan(turn). Outside that range keep the unilateral bound.
    # With two intervals the unit of time is both, and p is until the end of both. The rock moves on past y = 0 as before. What
    # goes by t for one speed V can be off from that by what the other adds, t times how far they are apart. There the band's own bound
    # is the one: by the metre it wouldn't do, for `LaterBeyond` has the mean of the jump's square and never the largest.
    fast, pace = float(counts.others[0]), float(counts.others.sum())
    if count == 1:
        def bands(v, entry_k=0.):
            prep.alike.entry_k = entry_k
            return zip(*(prep.alike.warmed({**patch, 'y_m': y}, **prep.again) for y in ((-v, 0.), (0., v))), strict=True)
    else:
        pre = {} if _pre is None else _pre
        for y, ek in _strip_band_specs(prep, beyond, axis, half):
            _strip_band(prep, patch, y, ek, pre)

        def bands(v, entry_k=0.):
            return zip(pre[((-v, 0.), entry_k)], pre[((0., v), entry_k)], strict=True)
    heats, wide_err = bands(wide) if seam else ((0., 0.),)*2
    more = sum(heats)/2
    kelvins = [np.asarray(stage.power, float)*float(DURATION/HEAT_CAPACITY)*count for stage in beyond.stages]
    both_each = [
        [k_arr[tuple(side if a == 1 else int(up) if a == axis else half for a in range(3))] for side in (0, 1)]
        for k_arr in kelvins
    ]
    each = [np.take(v, int(up), axis).reshape(2, 2) if axis else np.take(v, int(up), 0).T for v in kelvins]
    drifts_dim = [float(f.rock[1][2, 0, 0, 0]-f.seam) for f in flows]
    if count == 1:
        both, cells = both_each[0], each[0]
        flat = float(HEAT_CAPACITY)*length*wide*math.sqrt(_D*count/math.pi)*2/3*(1-begin**3)
        more -= flat*sum(both)/2
        still, even, loose, steady = .6, 2/3, .12*math.sqrt(math.pi), math.sqrt(math.pi)/2
        strip = math.copysign(1., seam)*(still*flat*sum(both)/2+even*more)
    else:
        if not wide:
            return 0., 0.
        w0, still_k, steady_k, even, loose, bends, bends_aux = _shares(flows, begin)
        seam_sign = math.copysign(1., flows[0].seam or seam)
        flat_base = float(HEAT_CAPACITY) * length * wide * math.sqrt(_D * count / math.pi) * (2.0 / 3.0)
        flat = flat_base * (1.0 - begin**3)
        flat_k = flat_base * w0
        mean_k = np.array([0.5 * (b[0] + b[1]) for b in both_each])
        strip_still = math.fsum((still_k * flat_k) * mean_k)
        more -= math.fsum(flat_k * mean_k)

        anti, quadrature = _drift_heat(flows, begin, length, both_each, [d*unit for d in drifts_dim], seam_sign, unit)
        strip = seam_sign*(strip_still+even*more)+anti
    if beyond.entry_k is None and axis and not half:
        return strip, None
    widest = max(_reaches(flow_at(v)) for v in span)*unit if count == 1 else prep.widest
    warmest = max(np.abs(v).max() for v in each)
    slip, grown, near = float(counts.others[1]), float(erfcx(-1.12*pace))**2, 2*_DEEP
    whole = (wide_err if widest == wide else list(bands(widest))[1]) if seam else (0., 0.)
    off = max(whole)
    if count == 1:
        off = min(off, widest/near*max(list(bands(near))[1])+float(HEAT_CAPACITY)*warmest*(
            counts.most*_strays([v*unit for v in (fast, slip, counts.others[2]+counts.own)], (length, widest))
            + widest*unit*(length*fast*(.25+(grown-1)/2)+2*unit*(fast+slip)*grown)))
    enters = max(v-u for u, v in zip(whole, list(bands(widest, beyond.entry_k))[1], strict=True)) if seam and axis and not half else 0.
    off = off+enters+abs(heats[1]-heats[0])/2
    off += loose*flat*warmest*(fast*(fast*float(erfcx(-fast))+wide/unit)+counts.bent+2*unit/length*pace)
    stage_moves = (moves[0],) if count == 1 else (moves[0], moves[-1])
    spins = [count*float(np.ravel(plates(1, 1., 0., 0.)[1])[0]) for _, plates in stage_moves]
    angle = max(map(abs, spins))
    rho = angle**2/(3*math.cos(angle)**4) if angle < .5 else math.inf
    widest_exact = widest*(1+rho) if angle < .5 else math.inf
    in_range = widest > 0 and widest_exact < _DEEP
    if in_range or count > 1:
        places = span[0]+_wall_places(length)
        cheb_flows = [flow_at(v) for v in places]
    if in_range:
        fw_s, sw_s, ry_s, py_s, pw_s = _strip_speeds(stage_moves, spins, cheb_flows, drifts_dim, axis, up, places, unit, widest_exact)
    # The fallback keeps the unilateral allowance and three diffusion lengths for the ends.
    if count == 1:
        anti_fac = still+steady*pace*float(erfcx(-pace)) if widest > 0 else 0.
        end_fac = 3.
        if in_range:
            drift = drifts_dim[0]
            fast_w, slip_w, rock_y, plate_y, pace_w = fw_s[0], sw_s[0], ry_s[0], py_s[0], pw_s[0]
            growth = float(erfcx(-pace_w))
            a = widest/(2*math.sqrt(math.pi*_D*count))
            log = math.log(max(1., 1/(a*a)))
            still_anti = min(still, a/4*(7/3+log))
            conducted = steady*(.5*fast_w+.5*rock_y+.25*plate_y+_SPREAD*slip_w*unit/length)*growth
            anti_fac = min(anti_fac, still_anti+steady/(2*math.pi)*abs(drift)
                           +(1+rho)*(conducted+steady*fast_w)+rho*still)

            # Each open end contributes a differentiated kernel crossing and direct normal advection.
            end_open = (1+rho)*steady*(1/math.sqrt(2)+4/3*fast_w)*growth
            if axis and not half:
                # Reflect the finite source across the base, including its jump at L. The two tails
                # cover distances [0,L] and [L,2L] under one even kernel, so together cost one open end.
                # Only the constant-drift reference has zero w derivative there. Charge both residual
                # face loads for the variable flow. Each step of the _count chain keeps the same size
                # summed along y, so the strip gets its width times the count. Advection is separate.
                block = _count(fast_w, slip_w, max(rock_y, plate_y), True)
                base_cond = (1+rho)/(1-begin**3)*block*(
                    (_SPREAD+slip_w)*(3*math.pi/16)+(2*_SPREAD+slip_w+fast_w)*(2*math.sqrt(math.pi)/5)*pace_w*growth)
                base_adv = 2*(1+rho)*steady*fast_w*(_SPREAD+slip_w)
                end_fac = max(end_fac, base_cond+base_adv+end_open)
            else:
                end_fac = max(end_fac, 2*end_open)
        flat_max = float(HEAT_CAPACITY)*length*widest*math.sqrt(_D*count/math.pi)*2/3*(1-begin**3)
        off += flat_max/2*(abs(both[1]-both[0])*anti_fac+end_fac*unit/length*np.abs(np.diff(cells, axis=1)).max())
        return strip, off

    flat_max_base = float(HEAT_CAPACITY) * length * widest * math.sqrt(_D * count / math.pi) * (2.0 / 3.0)
    flat_max_k = flat_max_base * w0
    anti_diff_k = np.array([abs(b[1] - b[0]) for b in both_each])
    anti_fac_k = np.array([still_k[k] + steady_k[k] * pace * float(erfcx(-pace)) for k in range(count)]) if widest > 0 else np.zeros(count)
    end_fac_k = np.full(count, 3.0)

    if in_range:
        fw_all, sw_all, ry_all, py_all = max(fw_s), max(sw_s), max(ry_s), max(py_s)
        pw_all = fw_all + sw_all + max(ry_all, py_all)
        gr_all = float(erfcx(-pw_all))
        a = widest / (2.0 * math.sqrt(math.pi * _D * count))
        log = math.log(max(1.0, 1.0 / (a * a)))
        width_var = (widest - wide) / widest if widest > 0 else 0.0

        gp24, gw24 = legendre.leggauss(24)
        gp24, gw24 = (gp24 + 1.0) / 2.0, gw24 / 2.0
        num_p1 = num_r1 = den_0 = 0.0
        b2 = begin * begin
        if b2 < 0.5:
            vmax = math.sqrt(0.5 - b2)
            vv = vmax * gp24
            ds = 2.0 * vv * (vmax * gw24)
            si = b2 + vv * vv
            u_i = np.sqrt(si)
            sh_i = np.abs(flows[0].away(u_i) * u_i) / (wide/unit)
            den_0 += float(ds @ (sh_i * si))
        wmax = math.sqrt(0.5)
        wv = wmax * gp24
        dsw = 2.0 * wv * (wmax * gw24)
        for wi, dsi in zip(wv, dsw, strict=True):
            si = 0.5 + wi * wi
            u_i = math.sqrt(si)
            sh_i = abs(flows[1].away(u_i) * u_i) / (wide/unit)
            v0, v1 = wi, math.sqrt(si)
            vv = v0 + (v1 - v0) * gp24
            dtau = 2.0 * vv * ((v1 - v0) * gw24)
            alpha = wi / vv
            den_0 += dsi * sh_i * 0.5
            num_p1 += dsi * sh_i * float(dtau @ (2.0 * alpha - alpha * alpha))
            num_r1 += dsi * sh_i * float(dtau @ ((2.0 * alpha + alpha * alpha) / 3.0))
        fp1 = num_p1 / den_0 if den_0 > 0 else 0.0
        fr1 = num_r1 / den_0 if den_0 > 0 else 0.0
        fp0, fr0 = 1.0 - fp1, 1.0 - fr1

        for k in range(count):
            st_ratio = steady_k[k] * (1.0 - begin**3) / w0[k] if w0[k] > 0 else 0.0
            still_anti = min(still_k[k], 0.75 * (1.0 - begin**2) / (1.0 - begin**3) * a * (2.0 + log))
            rem_still = width_var * still_anti
            if k == 0:
                fw_c, sw_c, ry_c, py_c, pw_c, gr_c = fw_all, sw_all, ry_all, py_all, pw_all, gr_all
                first_y = (1.0 / (4.0 * math.pi)) * (fp0 * py_s[0] + fp1 * py_s[1]) + (3.0 / (4.0 * math.pi)) * (fr0 * ry_s[0] + fr1 * ry_s[1])
                higher_y = (0.25 * py_all + 0.50 * ry_all) * (gr_all - 1.0)
                conducted = st_ratio * ((0.5 * fw_all + _SPREAD * sw_all * unit / length) * gr_all + first_y + higher_y)
            else:
                fw_c, sw_c, ry_c, py_c, pw_c = fw_s[k], sw_s[k], ry_s[k], py_s[k], pw_s[k]
                gr_c = float(erfcx(-pw_c * _CHANGE))
                first_y = (1.0 / (4.0 * math.pi)) * py_c + (3.0 / (4.0 * math.pi)) * ry_c
                higher_y = (0.25 * py_c + 0.50 * ry_c) * (gr_c - 1.0)
                conducted = st_ratio * ((0.5 * fw_c + _SPREAD * sw_c * unit / length) * gr_c + first_y + higher_y)
            anti_fac_k[k] = min(anti_fac_k[k], rem_still + (1.0 + rho) * (conducted + st_ratio * fw_c) + rho * still_k[k])

            # Stage-weighted ends: stage 0 uses full-history maxima, stage 1 uses stage-1 speeds
            end_open_k = (1.0 + rho) * st_ratio * (1.0 / math.sqrt(2.0) + 4.0 / 3.0 * fw_c) * gr_c
            if axis and not half:
                block_k = _count(fw_c, sw_c, max(ry_c, py_c), True)
                rem_t = 1.0 / count
                base_cond_k = (
                    (1.0 + rho)
                    * (rem_t / w0[k] if w0[k] > 0 else 0.0)
                    * block_k
                    * ((_SPREAD + sw_c) * (3.0 * math.pi / 16.0) + (2.0 * _SPREAD + sw_c + fw_c) * (2.0 * math.sqrt(math.pi) / 5.0) * pw_c * gr_c)
                )
                base_adv_k = 2.0 * (1.0 + rho) * st_ratio * fw_c * (_SPREAD + sw_c)
                end_fac_k[k] = max(3.0, base_cond_k + base_adv_k + end_open_k)
            else:
                end_fac_k[k] = max(3.0, 2.0 * end_open_k)

    off_anti = 0.5 * float((flat_max_k * anti_diff_k) @ anti_fac_k) + quadrature
    ends_diff_k = np.array([float(np.abs(np.diff(v, axis=1)).max()) for v in each])
    off_ends = 0.5 * unit / length * float((flat_max_k * end_fac_k) @ ends_diff_k)
    change = _Counts([[b._replace(rock=b.rock - a.rock, left=b.left - a.left) for a, b in cheb_flows]])
    loose_w, s_arr, hk_list = bends_aux
    p_t = sum(mean_k[k] * hk_list[k] for k in range(count))
    dp_bends = min(float(loose_w @ np.abs(p_t - alpha * s_arr)) for alpha in (*mean_k, float(np.mean(mean_k))))
    off_change = flat * (bends * warmest * float(change.others[0]) + dp_bends * (fast + 2.0 * unit / length))

    return strip, off + off_anti + off_ends + off_change


def _axis_order(array):
    perm = tuple(int(i) for i in np.argsort(array.strides)[::-1])
    inv = tuple(int(i) for i in np.argsort(perm))
    rebuilt = np.ascontiguousarray(array.transpose(perm)).transpose(inv)
    return (perm, inv) if rebuilt.strides == array.strides else None


def _pack_interior(interior):
    return interior.to_saved(), _axis_order(interior._world), _axis_order(interior.power)


def _unpack_interior(packed):
    from .contact_interior import Interior, _node_views

    saved, world_order, power_order = packed
    obj = Interior.from_saved(saved)
    if world_order is not None:
        perm, inv = world_order
        obj._world = np.ascontiguousarray(obj._world.transpose(perm)).transpose(inv)
        obj.nodes = _node_views(obj._world)
    if power_order is not None:
        perm, inv = power_order
        obj.power = np.ascontiguousarray(obj.power.transpose(perm)).transpose(inv)
    return obj


def _side_worker(conn, packed_moves, axis, up):
    try:
        from atlas_tectonics.integration.parallel.execution import _process_initialise

        _process_initialise(1)
        moves = [(_unpack_interior(saved), plates) for saved, plates in packed_moves]
        ends, counts = _side(moves, axis, up)
        conn.send(('ok', (ends, (counts.others, float(counts.own), float(counts.most), float(counts.bent)))))
    except BaseException as exc:
        try:
            conn.send(('err', f'{type(exc).__name__}: {exc}'))
        except BaseException:
            pass
    finally:
        try:
            conn.close()
        except BaseException:
            pass


def _start_helper(sheet, stages, stop):
    """Give a collar helper its own copy of the inner sheet, which ``stop`` ends. What to ask of it comes later."""
    from atlas_tectonics.integration.parallel.execution import _process_initialise
    from .contact_interior import _endless

    global _SHEET
    _process_initialise(1)
    sheet.stages = tuple(map(_unpack_interior, stages))
    sheet.interior, sheet.endless = sheet.stages[-1], tuple(map(_endless, sheet.stages))
    sheet.cancel = stop.is_set
    _SHEET = sheet


def _ask_helper(ask):
    return _SHEET(*ask)


class _WallChild:
    """One spawned wall worker holding a durable optional WorkBudget charge until confirmed exit."""

    def __init__(self, wall, process, conn, charged, reserved_bytes):
        self.wall = wall
        self.process = process
        self.conn = conn
        self._charged = charged
        self._reserved_bytes = reserved_bytes
        self._conn_closed = False
        self.exited = False
        self.done = False
        self.result = None
        self.error = None

    def _close_conn(self):
        if not self._conn_closed:
            self._conn_closed = True
            try:
                self.conn.close()
            except OSError:
                pass

    def release_budget(self):
        if self._charged is not None:
            if not self.exited:
                raise RuntimeError(f'cannot release budget before wall worker {self.wall} exit is confirmed')
            from atlas_shared.execution.budgets import _release

            charged, self._charged = self._charged, None
            _release(charged, self._reserved_bytes)

    def rss_bytes(self):
        pid = self.process.pid
        if pid is None or not self.process.is_alive():
            return 0
        import psutil

        try:
            return psutil.Process(pid).memory_info().rss
        except (psutil.Error, OSError):
            return 0

    def _drain_message(self):
        try:
            tag, payload = self.conn.recv()
        except (EOFError, OSError) as exc:
            tag, payload = 'err', f'{type(exc).__name__}: {exc}'
        self._close_conn()
        return tag, payload

    def _apply_message(self, tag, payload):
        if tag == 'ok':
            ends, (others, own, most, bent) = payload
            self.result = (ends, SimpleNamespace(others=others, own=own, most=most, bent=bent))
        else:
            self.error = RuntimeError(payload)

    def poll(self):
        if self.done:
            return True
        if not self._conn_closed and self.conn.poll(0):
            tag, payload = self._drain_message()
            self.process.join(timeout=5.0)
            if self.process.is_alive():
                # Retain custody in session._active until stop() confirms exit.
                self.error = RuntimeError(f'wall worker {self.wall} did not exit after sending result')
                return False
            self.exited = True
            self.release_budget()
            self._apply_message(tag, payload)
            self.done = True
            return True
        if not self.process.is_alive():
            self.process.join(timeout=1.0)
            self.exited = True
            if not self._conn_closed and self.conn.poll(0):
                tag, payload = self._drain_message()
                self.release_budget()
                self._apply_message(tag, payload)
            else:
                self._close_conn()
                self.release_budget()
                self.error = RuntimeError(f'wall worker {self.wall} exited with code {self.process.exitcode}')
            self.done = True
            return True
        return False

    def stop(self):
        """Confirm worker exit; caller releases funding only after all children are confirmed stopped."""
        if self.exited and not self.process.is_alive():
            self._close_conn()
            return
        if self.process.is_alive():
            if not self._conn_closed and self.conn.poll(0):
                try:
                    self.conn.recv()
                except BaseException:
                    pass
            else:
                try:
                    self.process.terminate()
                except OSError:
                    pass
            self._close_conn()
            self.process.join(timeout=5.0)
            if self.process.is_alive() and hasattr(self.process, 'kill'):
                try:
                    self.process.kill()
                except OSError:
                    pass
                self.process.join(timeout=5.0)
        else:
            self._close_conn()
            self.process.join(timeout=1.0)
        if self.process.is_alive():
            raise RuntimeError(f'optional wall worker {self.wall} shutdown unconfirmed')
        self.exited = True


class _WallSession:
    """Bounded optional wall workers for `known_walls` (optional post-solve `prefetch` before `collect`), gated on physical room and WorkBudget."""

    def __init__(self, budget, cancel=None):
        self.budget = budget
        self.cancel = cancel
        self._packed_moves = None
        self._pending = []
        self._active = {}
        self._results = {}
        self._error = None
        self._claim_parent_rss = None
        self._field_cores = 0                           # that the collar's solve has beside its own first
        self._closing = False
        self._closed = False
        self.spawned_walls = []

    def _observe(self):
        if self.budget is None:
            return None
        import psutil
        from atlas_shared.machine import resources_gate, resources_monitor

        try:
            load = resources_monitor.launch_load()
            machine = resources_monitor.reading(load=load)
        except (psutil.Error, OSError):
            return None
        chosen = resources_gate.setting(machine)
        rss = resources_monitor.process_rss()
        if rss is None:
            return None
        kept = tuple((child.rss_bytes(), False) for child in self._active.values())
        parent_rss, tree_rss = rss
        cores, _ = resources_gate.run_cores(machine, chosen)
        if cores <= 1:
            return None
        if chosen['mode'] == 'manual':
            usable_cores = cores
        else:
            mine = len(self._active)+self._field_cores
            adjusted = dict(machine, busy_cores=max(0.0, machine['busy_cores'] - mine))
            usable_cores = int(resources_gate.available_cores(adjusted, cores))
        core_room = max(0, usable_cores - 1 - self._field_cores)

        def room_for(parent_growth_bytes, worker_bytes=WALL_WORKER_BYTES):
            if self._claim_parent_rss is None:
                growth = max(0, int(parent_growth_bytes))
            else:
                gained = max(0, parent_rss - self._claim_parent_rss)
                growth = max(0, int(parent_growth_bytes) - gained)
            return resources_gate.resource_room(
                available_bytes=machine['available_bytes'],
                worker_bytes=worker_bytes,
                tree_rss_bytes=tree_rss,
                rss_cap_bytes=self.budget.rss_cap_bytes,
                kept=kept,
                os_parent_growth_bytes=growth,
                cap_parent_growth_bytes=growth,
            )

        return room_for, core_room, parent_rss

    @contextmanager
    def field_helpers(self, sheet, parent_growth_bytes, early=None):
        """`contact_field.solve`'s ``ahead`` and ``run``: up to four processes for the inner sheet, as many as fit now,
        and up to four threads for the loops. Neither where only one core is free. The helpers go, and their booking with
        them, once the last answer is in. ``early`` has `prefetch`'s arguments: those walls start first, if all of them
        and the helpers fit. Give it only if `drop` runs when required work needs their memory, and no other wall is running."""
        from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, wait
        from threadpoolctl import threadpool_limits
        from atlas_shared.execution.budgets import _admit_budgets, _release
        from atlas_shared.machine import resources_gate
        from atlas_tectonics.regional.execution3d import _cancel

        seen = self._observe()
        if seen is None or seen[1] < 1:
            yield {}
            return
        room_for, core_room, _ = seen
        parent_growth_bytes += FIELD_ANSWER_BYTES
        if early is not None and self._start_early(*early, room_for, core_room, parent_growth_bytes):
            # What was seen is from before they started, so all they'll use is still to come.
            core_room -= len(self._active)
            parent_growth_bytes += len(self._active)*(WALL_WORKER_BYTES+resources_gate.LAUNCHER_BYTES)
        room = room_for(parent_growth_bytes, FIELD_HELPER_BYTES)
        count = resources_gate.step_down(min(4, core_room), room['admit_open'], floor=1)
        context = multiprocessing.get_context('spawn')
        stop = context.Event() if count else None               # can fail, so before the booking
        reserved = count*FIELD_HELPER_BYTES+FIELD_ANSWER_BYTES
        charged = _admit_budgets(reserved, self.budget, category='s8-collar-helper', _optional=True) if count else None
        helpers, count = None, count if charged else 0
        width = min(4, 1+core_room-count)
        waiting, held = deque(), 0

        def let_go():
            nonlocal charged, helpers
            if helpers is not None:
                stop.set()
                helpers.shutdown(cancel_futures=True)           # waits for the calls that run
                helpers = None
            waiting.clear()
            self._field_cores = width-1
            if charged is not None:
                _release(charged, reserved)
                charged = None

        def ahead(asks):
            nonlocal held

            def fill():
                nonlocal held
                while held < FIELD_ANSWER_BYTES//2 and (ask := next(asks, None)) is not None:
                    _cancel(self.cancel)
                    size = 32*np.broadcast(*ask[:3]).size               # a temperature and its slope at each place
                    waiting.append((helpers.submit(_ask_helper, ask), size))
                    held += size

            fill()
            while waiting:
                _cancel(self.cancel)
                if not wait([waiting[0][0]], timeout=.25).done:
                    continue
                answer, size = waiting.popleft()
                answer, held = answer.result(), held-size
                fill()
                if not waiting:
                    let_go()
                yield answer

        try:
            self._field_cores = count+width-1
            if count:
                light = copy(sheet)                             # its call reads neither of the first two
                light.incoming = light.cancel = light.interior = light.stages = light.endless = None
                helpers = ProcessPoolExecutor(count, context, _start_helper,
                                              (light, tuple(map(_pack_interior, sheet.stages)), stop))
            with ThreadPoolExecutor(width) if width > 1 else nullcontext() as threads, threadpool_limits(limits=1):
                yield dict(ahead=ahead if count else None, run=threads.map if threads else map)
        finally:
            let_go()
            self._field_cores = 0

    def _start_early(self, moves, walls, room_for, core_room, parent_growth_bytes):
        """Start every wall beside the collar's solve, or none: with one left for later, a solve with fewer helpers delays it."""
        from atlas_shared.execution import profiling
        from atlas_shared.execution.budgets import _admit_budgets, _release
        from atlas_shared.machine import resources_gate
        from atlas_tectonics.regional.execution3d import _cancel

        if len(walls) != 3 or any(not hasattr(interior, 'to_saved') for interior, _ in moves):
            return False
        count = min(4, core_room-len(walls))
        if count < 2:                                           # with fewer helpers the solve could outlast the walls
            profiling.checkpoint('s8-early-walls-refused-cores')
            return False
        beside = count*(FIELD_HELPER_BYTES+resources_gate.LAUNCHER_BYTES)
        room = room_for(parent_growth_bytes+beside)
        if not room['admit_open'](len(walls)):
            profiling.checkpoint(f's8-early-walls-refused-{room["admit_limiting"](len(walls))}')
            return False
        spare = count*FIELD_HELPER_BYTES+FIELD_ANSWER_BYTES     # for the helpers, who book it next
        left = len(walls)*WALL_WORKER_BYTES
        charged = _admit_budgets(left+spare, self.budget, category='s8-wall-worker', _optional=True)
        if charged is None:
            profiling.checkpoint('s8-early-walls-refused-booking')
            return False
        _release(charged, spare)
        try:
            _cancel(self.cancel)
            self._packed_moves = [(_pack_interior(interior), plates) for interior, plates in moves]
            for wall in walls:
                left -= WALL_WORKER_BYTES                       # `_spawn_one` returns it if this one can't start
                self._spawn_one(wall, charged)
        finally:
            if left:
                _release(charged, left)
        return True

    def _spawn_one(self, wall, charged=None):
        from atlas_shared.execution.budgets import _admit_budgets, _release

        reserved = WALL_WORKER_BYTES
        if charged is None:
            charged = _admit_budgets(reserved, self.budget, category='s8-wall-worker', _optional=True)
        if charged is None:
            return False
        parent_conn = child_conn = child = None
        launched = False
        try:
            axis, up = 'xyz'.index(wall[0]), wall[1] == '+'
            ctx = multiprocessing.get_context('spawn')
            parent_conn, child_conn = ctx.Pipe(duplex=False)
            process = ctx.Process(target=_side_worker, args=(child_conn, self._packed_moves, axis, up))
            child = _WallChild(wall, process, parent_conn, charged, reserved)
            self._active[wall] = child
            process.start()
            launched = True
            self.spawned_walls.append(wall)
            return True
        except BaseException:
            if not launched and (child is None or child.process.pid is None):
                self._active.pop(wall, None)
                if parent_conn is not None:
                    try:
                        parent_conn.close()
                    except OSError:
                        pass
                _release(charged, reserved)
            raise
        finally:
            if child_conn is not None:
                try:
                    child_conn.close()
                except OSError:
                    pass

    def _admit_more(self, parent_growth_bytes, *, parent_idle_if_all_taken=False):
        if self._closing or self._closed or self._error is not None or not self._pending:
            return
        from atlas_shared.machine import resources_gate

        obs = self._observe()
        if obs is None:
            return
        room_for, core_room, _ = obs
        if core_room <= len(self._active):
            return
        room_parent = room_for(parent_growth_bytes)
        room_idle = (room_for(0)
                     if parent_idle_if_all_taken and parent_growth_bytes > 0
                     and len(self._active) + len(self._pending) <= core_room
                     else room_parent)
        ceiling = min(core_room, len(self._active) + len(self._pending))

        def fits(target):
            if parent_idle_if_all_taken and (target - len(self._active) >= len(self._pending)):
                return room_idle['admit_open'](target)
            return room_parent['admit_open'](target)

        target = resources_gate.step_down(ceiling, fits, floor=1)
        while len(self._active) < target and self._pending:
            wall = self._pending.pop(0)
            try:
                if not self._spawn_one(wall):
                    self._pending.insert(0, wall)
                    break
            except BaseException:
                if wall not in self._active:
                    self._pending.insert(0, wall)
                raise

    def poll(self, *, refill=False, parent_idle_if_all_taken=False):
        from atlas_tectonics.regional.execution3d import _cancel

        _cancel(self.cancel)
        for wall, child in list(self._active.items()):
            finished = child.poll()
            if child.error is not None and self._error is None:
                self._error = child.error
            if finished:
                del self._active[wall]
                if child.error is None:
                    self._results[wall] = child.result
        if self._error is not None:
            raise self._error
        if refill and self._pending and not self._closing and not self._closed:
            self._admit_more(WALL_PARENT_DELTA_BYTES, parent_idle_if_all_taken=parent_idle_if_all_taken)

    def prefetch(self, moves, unique_walls):
        from atlas_tectonics.regional.execution3d import _cancel

        _cancel(self.cancel)
        if not unique_walls or self.budget is None or any(not hasattr(interior, 'to_saved') for interior, _ in moves):
            return
        if self._packed_moves is None:
            self._packed_moves = [(_pack_interior(interior), plates) for interior, plates in moves]
        self._pending = [wall for wall in unique_walls if wall not in self._results and wall not in self._active]
        self._admit_more(WALL_POST_SOLVE_DELTA_BYTES, parent_idle_if_all_taken=False)

    def collect(self, moves, unique_walls, *, work=None):
        if self._closing or self._closed:
            raise RuntimeError('wall session already closed')
        if not unique_walls:
            return {}
        if self.budget is None or any(not hasattr(interior, 'to_saved') for interior, _ in moves):
            return {wall: _side(moves, 'xyz'.index(wall[0]), wall[1] == '+') for wall in unique_walls}
        from atlas_shared.machine import resources_monitor

        if self._packed_moves is None:
            self._packed_moves = [(_pack_interior(interior), plates) for interior, plates in moves]
        self._pending = [wall for wall in unique_walls if wall not in self._results and wall not in self._active]
        start_rss = checked_active = None
        allowed = False
        while self._pending or self._active:
            self.poll(refill=True, parent_idle_if_all_taken=True)
            if self._pending:
                if not self._active:
                    claim = True
                    rss_now = resources_monitor.process_rss()
                    claim_rss = None if rss_now is None else rss_now[0]
                else:
                    obs = self._observe()
                    claim = obs is not None and obs[0](WALL_PARENT_DELTA_BYTES)['fits_now'](len(self._active))
                    claim_rss = None if obs is None else obs[2]
                if claim:
                    wall = self._pending.pop(0)
                    self._claim_parent_rss = claim_rss
                    try:
                        axis, up = 'xyz'.index(wall[0]), wall[1] == '+'
                        self._results[wall] = _side(
                            moves, axis, up,
                            poll=lambda: self.poll(refill=True, parent_idle_if_all_taken=False),
                        )
                    finally:
                        self._claim_parent_rss = None
                    continue
            if self._active:
                if not self._pending and work is not None:
                    # The last worker may have fitted only on the promise of an idle parent.
                    active = tuple(self._active)
                    if active != checked_active:
                        obs = self._observe()
                        allowed = False
                        if obs is not None:
                            room_for, _, rss = obs
                            if start_rss is None:
                                start_rss = rss
                            remaining = max(0, WALL_POST_SOLVE_DELTA_BYTES - max(0, rss-start_rss))
                            allowed = room_for(remaining)['fits_now'](len(active))
                        checked_active = active
                    if allowed:
                        step = next(work, None)
                        if step is not None:
                            try:
                                step()
                            except Refused:
                                # Retry at consumption, after worker errors and cancellation.
                                work = None
                            continue
                        work = None
                _wait_conns([child.conn for child in self._active.values()], timeout=_WALL_POLL_TIMEOUT_S)
        return {wall: self._results[wall] for wall in unique_walls}

    def close(self):
        self._closing = True
        self.drop()
        self._closed = True

    def drop(self):
        """Stop the walls that run and give their booking back. `collect` works them out again."""
        if self._active:
            from atlas_tectonics.integration.parallel.dispatch import _stop_all_children

            active = list(self._active.values())
            _stop_all_children(active)
            for child in active:
                child.release_budget()
            self._active.clear()


def _wall_moves(beyond):
    return list(zip(beyond.stages, beyond.plates_list, strict=True)) if beyond.since else [(beyond.interior, beyond.plates)]


def known_walls(layer, beyond, patches, *, session=None, _extra_work=None):
    """What leaves through every face that reaches the trench, from the end of the wall to its middle, as `Known` by target.

    ``beyond`` is the trial's `contact_outer.Beyond` with the plates, in the second interval `contact_later_far_walls.LaterBeyond`, and
    ``patches`` the first that `contact_tiles.birth_walls` gives."""
    interior = beyond.interior
    moves = _wall_moves(beyond)
    middle, step = np.array(interior.middle), np.array(interior.step)
    contrast = float(_q(layer['T_R'])-_q(layer['T_L']))
    joules = float(HEAT_CAPACITY)*contrast*_D
    found, sides, walls = {}, {}, {}
    for patch in patches:
        walls.setdefault((patch['wall'], tuple(map(float, patch['span_m']))), []).append(patch)
    pre_warm, pre_prep, pre_strip = {}, {}, {}
    halves = (-step[1], 0.), (0., step[1])
    windows = (False, True)[:len(moves)]

    def _work():
        for wall, span in walls:
            axis, up = 'xyz'.index(wall[0]), wall[1] == '+'
            half = int(span[0] >= middle[2-axis])
            patch = {'wall': wall, 'span_m': span}
            for since in windows:
                key = wall, span, since
                again = {'since_birth': True} if since else {}
                for y in halves:
                    def warm(key=key, patch=patch, y=y, again=again):
                        pre_warm[key, y] = beyond.warmed({**patch, 'y_m': y}, **again)
                    yield warm
                prep = pre_prep[key] = _strip_prep(beyond, moves, patch, up, half, since)
                out = pre_strip[key] = {}
                for y, ek in _strip_band_specs(prep, beyond, axis, half):
                    yield lambda p=prep, pt=patch, y=y, ek=ek, out=out: _strip_band(p, pt, y, ek, out)
        if _extra_work is not None:
            yield from _extra_work

    if session is not None:
        unique = list(dict.fromkeys(wall for wall, _ in walls))
        sides = session.collect(moves, unique, work=_work()) if len(moves) > 1 else session.collect(moves, unique)
    for (wall, span), faces in walls.items():
        axis, up = 'xyz'.index(wall[0]), wall[1] == '+'
        half = int(span[0] >= middle[2-axis])
        if wall not in sides:
            sides[wall] = _side(moves, axis, up)
        ends, counts = sides[wall]
        for since in windows:
            parts, off = ends[half][3 if since else 0], ends[half][4:6] if since else ends[half][1:3]
            again = {'since_birth': True} if since else {}
            key = wall, span, since
            patch = {'wall': wall, 'span_m': span}
            warm = [pre_warm[key, y] if (key, y) in pre_warm else beyond.warmed({**patch, 'y_m': y}, **again)
                    for y in halves]
            strip = _strip(beyond, moves, patch, up, half, counts, since,
                           _prep=pre_prep.get(key), _pre=pre_strip.get(key))
            cold = {None: (parts[0], off[0]), 0.: (parts[0]+parts[2], sum(off))}
            hot = {None: warm[0][0]-strip[0], 0.: warm[0][0]}
            for patch in faces:
                a, b = patch['y_m']
                low, high = (cold[v][0] if v in cold else (0. if v < 0 else parts[0]+parts[1]) for v in (a, b))
                low_, high_ = (hot[v] if v in hot else (0. if v < 0 else warm[0][0]+warm[1][0]) for v in (a, b))
                if a in cold and b in cold:
                    error, error_ = off[1], strip[1]
                else:
                    error, error_ = off[0]+(off[1] if 0. in (a, b) else 0.), warm[0 if a not in cold else 1][1]
                    if error_ is not None and None in (a, b):
                        error_ = None if strip[1] is None else error_+strip[1]
                known = Known(joules*(high-low), abs(joules)*error, high_-low_, error_)
                found[patch['target']] = found[patch['target']]._replace(since_birth=known) if since else known
    return found


def wall_terms(name, layer, beyond, near, outside, booked, faces, collar, booked_total=None, *, session=None):
    """For `contact_score.finish_outputs`: ``terms``, how far the solve's walls beside the trench can be off, in all, and ``scales``, what
    surely went through each face, by the contrast and by the heating alone.

    ``near`` and ``outside`` are what `contact_tiles.birth_walls` gives, and ``booked`` is the trial's, with the heat of each face
    from its first owner to its second as ``faces`` has them. ``booked_total`` has the same since birth, for the second interval."""
    pre_far = {}

    def far_work():
        if booked_total is not None:
            targets = {patch['target'] for patch in near}
            for i, patch in enumerate(outside):
                if patch['target'] not in targets:
                    def total_heat(i=i, patch=patch):
                        pre_far[True, i] = beyond.warmed(patch, since_birth=True)
                    yield total_heat
        for i, patch in enumerate(outside):
            if not beyond.booked.get((id(patch), beyond.entry_k)):
                def current_heat(i=i, patch=patch):
                    pre_far[False, i] = beyond.warmed(patch)
                yield current_heat

    extra = far_work() if session is not None and beyond.since > 0 else None
    known = known_walls(layer, beyond, near, session=session, _extra_work=extra)
    terms, scales = {}, {}

    def held(booked, since=False):
        far = {}
        for i, patch in enumerate(outside):
            # Known already covers the whole half-wall. Only the current error needs splitting.
            if since and patch['target'] in known:
                continue
            kept = None if since else beyond.booked.get((id(patch), beyond.entry_k))
            if kept:
                heat, error = kept[1]
            elif (since, i) in pre_far:
                heat, error = pre_far[since, i]
            else:
                heat, error = beyond.warmed(patch, **({'since_birth': True} if since else {}))
            before = far.get(patch['target'], (0., 0.))
            far[patch['target']] = before[0]+heat, None if None in (error, before[1]) else before[1]+error
        for face in known.keys() | far.keys():
            in_known, has_far = face in known, face in far
            heat, error = far.get(face, (0., 0.))
            out = float(booked['W'][face])*(1 if faces[face][1][0][0] in collar else -1)
            if in_known:
                near_ = known[face]
                if since:
                    near_ = near_.since_birth or near_
                heat = 0.
                off = near_.error_j
                if off is not None:
                    off = Q(abs(out-near_.contrast_j-near_.heating_j)+off)
            else:
                near_ = Known(0., 0., 0., 0.)
                off = Q(abs(out-heat))
            yield face, in_known, has_far, near_, heat, error, off
    total = {} if booked_total is None else {face: off for face, *_, off in held(booked_total, beyond.since > 0)}
    for face, in_known, has_far, near_, heat, error, off in held(booked):
        face_terms = {'field': Term(off, total.get(face))}
        sure = None
        if in_known:
            trench = 0.
            if has_far:
                bound = face not in beyond.guessed
                beyond_err = beyond.error_j.get(face)
                trench = None if not bound or None in (beyond_err, error) else max(0., beyond_err-error)
                face_terms['outside'] = Term(None if trench is None else Q(trench), bound=bound)
            if None not in (trench, near_.heating_error_j):
                sure = Q(max(0., abs(near_.contrast_j)-near_.contrast_error_j-trench)
                         + max(0., abs(near_.heating_j)-near_.heating_error_j))
        elif error is not None:
            trench = max(0., beyond.error_j.get(face, 0.)-error)
            sure = Q(max(0., abs(heat)-error-trench))
        terms[name, 'wall', face], scales[face] = face_terms, sure
    return terms, scales
