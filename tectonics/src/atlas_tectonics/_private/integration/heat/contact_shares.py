"""How wrong the heat in a cell beside a moving contact can be, for `contact_score.judge` (#138).

Beside a contact the true layer differs from v of `contact_score` by at most ``area`` K m along each circular fibre
at fixed radius and axial height. v is polynomial, so heat in a flat cell can be added up exactly if depth is measured straight
across and speed along the contact's plane. Both are really measured round the axis. Straight on x, the arc is longer by
hypot(x, y) atan2(x, y)-x, which counts times how steep v is. The distance from the axis differs by hypot(x, y)-y. Both
grow with x and fall with y. That is of no use close to the axis, except in a cell that is a thin wedge there. Otherwise
all that v can hold there is charged instead. A separate bound covers the difference between the one-dimensional
layer and diffusion in a spherical shell. Near the axis, random paths can also visit a second contact.

A plate's cell ends at the globe's two spheres. `contact_cells.rounded` has that shape. Its flat sides get chords for arcs,
and `_Rims.caps` adds what flows through its curved top and floor by sums along their rims. All that is charged by a cell's
size, reach or volume takes the flat solid of `enclosed`, which holds the cell.
"""
from fractions import Fraction as Q
from itertools import pairwise
import math
from typing import NamedTuple

import numpy as np
from numpy.polynomial import legendre
from scipy.special import erfc
from threadpoolctl import threadpool_limits

from atlas_tectonics.integration.heat.mimetic_heat import _q
from . import contact_cells, contact_score as score
from .contact_cells import _CORNER, ends, meets
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY

_D = float(DIFFUSED)
_EPS = np.finfo(float).eps
_FAR = 1.6e-12                      # more than erfc(5)
_T, _S = legendre.leggauss(score.SPACE//2+score.SHARE//2+3), legendre.leggauss(score.SHARE//2+1)
_RIM = legendre.leggauss(20)
_AT, _BY = (_RIM[0]+1)/2, _RIM[1]/2
_POWERS = np.zeros((score.SHARE+1, score.SHARE+1))      # P_s(2b-1) in powers of b
for _s in range(score.SHARE+1):
    _POWERS[_s, :_s+1] = np.polynomial.Polynomial(legendre.leg2poly([0]*_s+[1]))(np.polynomial.Polynomial([-1, 2])).coef


def _angles(first, second, square):
    """The most of `_turned`, for each power, if the angle, z and y^2+z^2 are no more than these."""
    found = [first, second]
    for m in range(2, score.SHARE+1):
        found.append((second**m+(m-1)*square*found[m-2])/m)
    return np.abs(_POWERS)@found


_REAL = _angles(math.pi/2, 1., 1.)
_ROUND = math.cosh(.2125)                               # a cosine at most, on an ellipse with half axes up to 2.125 h = .2125
_COMPLEX = _angles(math.pi+math.log(10.125/5.875)/2, _ROUND, 2*_ROUND**2)


def _depths(layer, right):
    """v above the plate's own temperature, by share, element outwards and degree, and the elements' edges."""
    mid = layer.mesh.mid
    if right:
        w = layer.w[0][:, mid:]@score._VALUE.T
        w[0, :, 0] -= layer.right
        return w, layer.mesh.edges[mid:]
    w = layer.w[0][:, mid-1::-1]@score._VALUE.T
    return w*score._ALT, -layer.mesh.edges[mid::-1]


def _above(ring, out, least):
    """The part of a flat face where ``out``, given at its corners, is at least this."""
    found = []
    for p, q, a, b in zip(ring, np.roll(ring, -1, 0), out, np.roll(out, -1), strict=True):
        if a >= least:
            found.append(p)
        if (a < least) != (b < least):
            found.append(p+(least-a)/(b-a)*(q-p))
    return np.array(found)


def _deeper_edges(faces, into, edges, *, dots=None, lows=None):
    """Volume of a cell at least each sorted depth in ``edges`` deep, batching edges that keep the same corners."""
    edges = np.asarray(edges, dtype=float)
    n_edges = len(edges)
    totals = [0.]*n_edges
    if not n_edges:
        return totals
    for idx, (ring, sign) in enumerate(faces):
        d = ring@into if dots is None else dots[idx]
        lo = float(d.min()) if lows is None else lows[idx]
        i0 = int(np.searchsorted(edges, lo, 'right'))
        if i0 and len(ring) > 2:
            normal = contact_cells.areas([ring]).sum(0)
            for start in range(0, i0, 128):
                e = edges[start:min(start+128, i0)]
                v = ring[0]-e[:, None]*into
                for k in range(len(e)):
                    totals[start+k] += sign*float(normal@v[k])/3
                del v
        if i0 == n_edges:
            continue
        i1 = int(np.searchsorted(edges, float(d.max()), 'right'))
        if i1 <= i0:
            continue
        q, b = np.roll(ring, -1, 0), np.roll(d, -1)
        cuts = np.unique(np.searchsorted(edges[i0:i1], d, 'right'))
        for j0, j1 in pairwise(cuts):
            inside = d >= edges[i0+j0]
            after = np.roll(inside, -1)
            n_verts = int(inside.sum())+int((inside != after).sum())
            if n_verts <= 2:
                continue
            step = max(1, 128//(n_verts-2))
            for start in range(j0, j1, step):
                e = edges[i0+start:i0+min(start+step, j1)]
                parts = []
                for c in range(len(ring)):
                    if inside[c]:
                        parts.append(np.broadcast_to(ring[c], (len(e), 3)))
                    if inside[c] != after[c]:
                        parts.append(ring[c]+((e-d[c])/(b[c]-d[c]))[:, None]*(q[c]-ring[c]))
                p = np.stack(parts, 1)
                del parts
                tri = np.stack([np.broadcast_to(p[:, :1], (len(p), n_verts-2, 3)), p[:, 1:-1], p[:, 2:]], 2)
                p0 = p[:, 0].copy()
                del p
                area = contact_cells._areas(tri.reshape(-1, 3, 3)).reshape(len(e), n_verts-2, 3).sum(1)
                del tri
                v = p0-e[:, None]*into
                del p0
                for k in range(len(e)):
                    totals[i0+start+k] += sign*float(area[k]@v[k])/3
                del area, v
        del q, b, cuts
    return totals


def _prepare_cells(faces):
    """Gather each cell once. Use its first corner as origin to keep volumes accurate in thin cells."""
    own = {}
    for ring, cells in faces:
        ring = np.asarray(ring)
        areas = contact_cells._areas(contact_cells._triangles([ring]))
        normal = areas.sum(0)
        surface = float(np.linalg.norm(areas, axis=1).sum())
        reach = float(np.linalg.norm(ring, axis=1).max())
        for cell, sign in cells:
            if cell not in own:
                own[cell] = ([], 0., 0., 0.)
            rows, far, area, volume = own[cell]
            rows.append((ring, sign))
            volume += sign*float(normal@(ring[0]-rows[0][0][0]))/3
            own[cell] = (rows, max(far, reach), area+surface, volume)
    return {cell: (rows, np.concatenate([ring for ring, _ in rows]).mean(0), reach, surface, volume)
            for cell, (rows, reach, surface, volume) in own.items()}


class _Charge:
    """What arcs can change in a layer's heat, K m2 for each metre along the axis."""

    def __init__(self, w, edges, outer):
        parts = 8                                   # of each element, all as steep as its worst place
        fine = np.append((edges[:-1, None]+np.diff(edges)[:, None]*np.arange(parts)/parts).ravel(), edges[-1])
        half = np.diff(edges)/2

        def outwards(v):                            # the most from here on
            return np.repeat(np.maximum.accumulate(v[::-1])[::-1], parts)
        self.edges, self.fine, self.outer, self.half = edges, fine, outer, half
        self.tall = np.abs(w).sum((0, 2))
        self.steep = outwards(np.abs(w@score._slope(score.SPACE).T).sum((0, 2))/half)                       # K/m
        self.skew = outwards(2*np.abs(np.einsum('nm,mek->nek', score._slope(score.SHARE), w)).sum((0, 2)))  # K
        self.most = outwards(self.tall)
        self.held = 2*half*np.sqrt((w**2)@score._BY_X).sum(0)                           # K m, of either sign

    def off(self, near, high):
        """K by part of an element, for places at these distances ``near`` along the contact's plane, no deeper than
        ``high`` of each."""
        far, near = np.minimum(self.fine[1:], np.maximum(high, 0.)[:, None]), near[:, None]
        round_ = np.hypot(far, near)
        return np.minimum(self.steep*(round_*np.arctan2(far, near)-far)+self.skew*(round_-near)/self.outer, 2*self.most)

    def rest(self, near, low):
        """All heat at places closer than ``near`` or beyond the axis, on all circles about it. A circle further out
        than that comes so close only after the arc r acos(near/r)."""
        circles = near*1.1**np.arange(200)
        depth = np.append(0., circles[1:]*np.arccos(near/circles[1:]))[:, None]
        left = np.clip(self.edges[1:]-np.maximum(depth, low), 0, 2*self.half)
        held = np.minimum(self.held, self.tall*left).sum(1)
        return near*held[0]+(np.diff(circles)*held[:-1]).sum()


def _outwards(v):
    """The most from each element on."""
    return np.append(np.maximum.accumulate(v[::-1])[::-1], 0.)


class _Rims:
    """The layer's heat beyond a depth, D, on the globe's round faces. D and its slopes are bounded by their coefficients."""

    def __init__(self, beyond, w, edges, outer):
        half = np.diff(edges)/2
        self.beyond, self.edges, self.outer = beyond, edges, outer
        self.near = 2*_CORNER*outer                                                     # m, how far off a corner can be
        self.size = _outwards(np.abs(beyond).sum((0, 2)))                               # K m
        slope = np.abs(w).sum((0, 2))
        self.by_x = _outwards(slope)                                                    # K
        self.by_y = _outwards(2*np.abs(np.einsum('nm,mek->nek', score._slope(score.SHARE), beyond)).sum((0, 2)))/outer
        # Before anything cancels, by speed: from each element on for rounding, and on an ellipse where P_k <= (2+sqrt(5))^k.
        self.modes = np.append(_REAL@np.cumsum((2*half*np.abs(w).sum(2))[:, ::-1], 1)[:, ::-1], 0.)
        self.oval = np.append(_COMPLEX@(np.abs(beyond)@(2+math.sqrt(5))**np.arange(beyond.shape[2])), 0.)
        # An arc passes a depth three times at most. Within rounding of an edge it may take the element beside it.
        grow = legendre.legval(1+self.near/half, [0.]*score.SPACE+[1.])*slope
        self.split = 3*math.pi/2*self.near**2*float((np.append(0, grow)+np.append(grow, 0))@(edges+self.near))

    def element(self, x):
        """The element at a depth. Beyond the last there is nothing. Before the first the heat stays as it is."""
        return np.maximum(np.searchsorted(self.edges, x, 'right')-1, 0)

    def pace(self, x, sphere, radius, element):
        """The most that the sum along a rim changes with the angle."""
        rho = np.sqrt(sphere**2-x**2)
        size = self.size[element]
        return (math.pi/2*((radius**2+x*radius)*size+x*radius*(self.by_x[element]*radius+self.by_y[element]*x*radius/rho))
                + x*radius**2*size/rho)

    def chords(self, chords, into, away):
        """What chords for arcs and corners off their circles can change, K m3."""
        ends_, turn, radius = (chords[:, :3], chords[:, 3:6]), chords[:, 6], chords[:, 10]
        length = np.linalg.norm(ends_[1]-ends_[0], axis=1)
        bulge = contact_cells._bulge(turn)
        out = 2*radius*np.sin(turn/4)**2+np.divide(radius**2*bulge, length, out=np.zeros(len(turn)), where=length > 0)
        x, y = (np.sort([p@way for p in ends_], 0) for way in (into, away))
        element = self.element(x[0]-out)
        rest = radius**2*(turn**9/362880+4*_EPS*turn**3)
        first, second = chords[:, 11:].T
        rest += (radius*(first+second)+first*second)*np.sin(turn)/2
        slopes = self.by_x[element]*(x[1]-x[0]+out)+self.by_y[element]*(y[1]-y[0]+out)
        higher = legendre.legval(1+2*radius*turn**2/23/self.outer, [0.]*score.SHARE+[1.])   # a peak may leave the globe
        return float((np.abs(chords[:, 7:10]@into)*higher*(length**3/(160*radius)*slopes+rest*self.size[element])).sum())

    def caps(self, cells, into, away):
        """Cell -> what flows through its top and floor, K m3, and the most that sum can be off.

        On a sphere the flow is -x D dphi dx, with x along ``into`` and the angle phi about it. Integrate over phi exactly: K_m,
        for y^m, is atan2(z, y), z, and then (z y^(m-1)+(m-1)(y^2+z^2) K_(m-2))/m. What is left is a sum along the rim.
        """
        if not cells:
            return {}
        along, off, rows = np.cross(into, away), {cell: [] for cell in cells}, []
        names, invalid = list(cells), set()
        for i, found in enumerate(cells.values()):
            for disc in found:
                x, y, z = (disc.wave(way) for way in (into, away, along))
                for run, arc in disc.path:
                    if not arc:
                        continue
                    low = ends(x, *arc[:2])[0]
                    if low-self.near >= self.edges[-1]:
                        continue
                    if low <= -disc.sphere+1.:
                        invalid.add(names[i])  # the cap primitive is singular at the pole
                        continue
                    start, turn, *_ = arc
                    off[names[i]].append(self.split)
                    if len(run):
                        for end in (start, start+turn):
                            at = x[0]+x[1]*math.cos(end-x[2])
                            if at-self.near >= self.edges[-1]:
                                continue
                            element, miss = self.element(at-self.near), 2*self.near*disc.sphere/disc.radius
                            off[names[i]].append(miss*abs(at)*math.pi/2*self.size[element]+(miss/disc.radius)**2/2
                                                 * self.pace(abs(at), disc.sphere, disc.radius, element))
                    cuts = np.array(meets(x, self.edges, start, turn))
                    middle, half = (cuts[1:]+cuts[:-1])/2, np.diff(cuts)/2
                    rows += [(i, disc.sign, disc.sphere, disc.radius, *x, *y, *z, a, h) for a, h in zip(middle, half, strict=True)
                             if x[0]+x[1]*math.cos(a-x[2]) < self.edges[-1]]
        rows, done = np.array(rows).reshape(-1, 15), []
        while len(rows):
            sphere, middle, size, phase, a, h = rows[:, [2, 4, 5, 6, 13, 14]].T
            x, slant, flat = middle+size*np.cos(a-phase), np.abs(np.sin(a-phase)), np.abs(np.cos(a-phase))
            element = self.element(x)
            width = np.diff(self.edges)[element]
            local = np.abs(2*(x-self.edges[element])/width-1)+2*size*(slant*np.sinh(2.125*h)+flat*(np.cosh(2.125*h)-1))/width
            # The poles, where the rim's distance from the x axis is 0, are at least 8 h away.
            fine = (h <= .1) & (np.abs(x)+size*np.expm1(8*np.minimum(h, 1.)) < sphere) & ((x < 0) | (local <= 2))
            done.append(rows[fine])
            left, right = rows[~fine], rows[~fine]
            left[:, 14] /= 2
            right[:, 14] /= 2
            left[:, 13] -= left[:, 14]
            right[:, 13] += right[:, 14]
            rows = np.concatenate([left, right])
        flow = {cell: [] for cell in cells}
        rows = np.concatenate([rows, *done])
        for start in range(0, len(rows), 512):
            part = rows[start:start+512]
            sign, sphere, radius, a, h = part[:, [1, 2, 3, 13, 14]].T
            angle = a[:, None]+h[:, None]*_RIM[0]
            x, y, z = (part[:, [k]]+part[:, [k+1]]*np.cos(angle-part[:, [k+2]]) for k in (4, 7, 10))
            slope = -part[:, [5]]*np.sin(angle-part[:, [6]])
            middle = part[:, 4]+part[:, 5]*np.cos(a-part[:, 6])
            element = self.element(middle)
            left, width = self.edges[element], np.diff(self.edges)[element]
            depth = np.where(middle[:, None] < 0, -1, 2*(x-left[:, None])/width[:, None]-1)
            speeds = np.einsum('nqk,snk->nqs', legendre.legvander(depth, self.beyond.shape[2]-1), self.beyond[:, element])
            y, z, square = y/self.outer, z/self.outer, (y*y+z*z)/self.outer**2
            turned = [np.arctan2(z, y), z]
            for m in range(2, score.SHARE+1):
                turned.append((z*y**(m-1)+(m-1)*square*turned[m-2])/m)
            value = sign*h*((x*slope*np.einsum('nqs,sm,mnq->nq', speeds, _POWERS, np.array(turned), optimize=True))@_RIM[1])
            far = np.minimum(np.abs(middle)+part[:, 5]*h, sphere)
            fast = part[:, 5]*np.minimum(np.abs(np.sin(a-part[:, 6]))+h, 1)
            rest = (128*_EPS*(1+score.SPACE+score.SHARE)*far*fast*2*h*self.modes[element]
                    + 16*math.pi*_EPS*h*self.pace(far, sphere, radius, element)
                    + h*64/15*16/15*4.**-40*(sphere*_ROUND)**2*self.oval[element])
            for i, one, two in zip(part[:, 0].astype(int), value.tolist(), rest.tolist(), strict=True):
                flow[names[i]].append(one)
                off[names[i]].append(two)
        return {cell: (None, None) if cell in invalid else (math.fsum(flow[cell]), math.fsum(off[cell])) for cell in cells}


def _triangles(corners):
    """Duffy points, unit-area weights, oriented areas and their rounding scales."""
    a, b, c = (corners[:, i, None] for i in range(3))
    far, side = (v.ravel()[:, None] for v in np.meshgrid(_AT, _AT, indexing='ij'))
    by = 2*np.outer(_BY*_AT, _BY).ravel()
    return a+far*(b-a+side*(c-b)), by, *contact_cells._areas(corners, with_scale=True)


def _segments(disc, start, turn):
    """The same between chords and their arcs."""
    half = turn/2
    angle = half[:, None]*np.repeat(_RIM[0], len(_AT))
    chord = disc.radius*np.cos(half)[:, None]/np.cos(angle)
    out = chord+np.tile(_AT, len(_AT))*(disc.radius-chord)
    return (disc.centre+out[..., None]*(disc.at((start+half)[:, None]+angle)-disc.centre)/disc.radius,
            half[:, None]*np.repeat(_RIM[1], len(_BY))*np.tile(_BY, len(_BY))*out*(disc.radius-chord))


def _volume(found, middle, outer):
    """The volume of a round cell, and the most by which that is off besides how far its planes and corners are.

    The field rho theta, along theta about an axis square to the cell's ``middle``, has divergence 1 and runs along both
    spheres. So only the flat faces count, each of them chords and what lies between those and the arcs.
    """
    axis = np.cross(middle, np.eye(3)[np.abs(middle).argmin()])
    axis /= np.linalg.norm(axis)
    side, parts, sizes, areas, off = np.cross(axis, middle), [], [], [], []

    def add(disc, points, by, vectors=None, scale=None):
        u, v = points@middle, points@side
        angle = np.arctan2(v, u)
        if vectors is None:
            normal = disc.normal
            areas.append(float(by.sum()))
        else:
            normal = vectors[:, None, :]
            sizes.append(float(scale@np.max(np.abs(angle)*np.hypot(u, v), axis=1)))
            areas.append(float(np.linalg.norm(vectors, axis=1).sum()))
        value = angle*(u*(normal@side)-v*(normal@middle))*by
        parts.append(disc.sign*float(value.sum()))
        sizes.append(float(np.abs(value).sum()))

    def apart(points, half):
        return np.linalg.norm(np.cross(points, axis), axis=-1)-half >= 8*half
    for disc in found:
        ring = []
        for (run, arc), (after, _) in zip(disc.path, disc.path[1:]+disc.path[:1], strict=True):
            ring.append(run)
            if not arc:
                continue
            start, turn = arc[:2]
            count = math.ceil(turn/.03)
            while True:
                nodes = start+turn*np.arange(count+1)/count
                step = turn/count
                points = disc.at(nodes)
                half_chord = disc.radius*math.sin(step/2)
                if apart((points[1:]+points[:-1])/2, half_chord).all():
                    break
                count *= 2
            ring.append(points[1 if len(run) else 0:-1])
            for part in np.array_split(nodes[:-1], math.ceil(count/256)):
                add(disc, *_segments(disc, part, np.full(len(part), step)))
            if len(run):
                # Shared corners may also lie off the plane of the circle.
                d0, d1 = np.linalg.norm(run[-1]-points[0]), np.linalg.norm(after[0]-points[-1])
                tau = 2*_CORNER*outer
                off.append((d0+d1)*half_chord+(d0*d1/2 if count == 1 else 0.)+(d0+d1+tau)*tau)
        corners = contact_cells._triangles([np.concatenate(ring)])
        while len(corners):
            half = np.linalg.norm(corners-np.roll(corners, 1, 1), axis=2).max(1)/2
            middle_ = corners.mean(1)
            reach = np.linalg.norm(corners-middle_[:, None], axis=2).max(1)
            fine = np.linalg.norm(np.cross(middle_, axis), axis=1)-reach >= 8*half
            for part in np.array_split(corners[fine], math.ceil(fine.sum()/256) or 1):
                add(disc, *_triangles(part))
            a, b, c = corners[~fine].transpose(1, 0, 2)
            ab, bc, ca = (a+b)/2, (b+c)/2, (c+a)/2
            corners = np.concatenate([np.stack(four, 1) for four in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))])
    # 64 roundings hold numpy's own sums too.
    return math.fsum(parts), 1e-20*outer*math.fsum(areas)+64*_EPS*math.fsum(sizes)+math.pi/2*outer*math.fsum(off)


class Body(NamedTuple):
    """A plate's cell between the spheres, for `shares`."""
    round: contact_cells.Round
    inner: float                # radius of the inner sphere, m
    faces: list                 # corners of a flat solid that holds it
    vectors: np.ndarray         # oriented triangle areas of that solid, m2
    floor: float                # no less than the area of its floor on the inner sphere, m2
    volume: float               # m3
    off: float                  # the most by which that is off
    moved: float                # m3, what the error of its planes can add or take


def _shadow(rings, way):
    """The area of flat faces along ``way``, m2."""
    corners = contact_cells._triangles(rings)
    return float((contact_cells._areas(corners)@way).sum()) if len(corners) else 0.


def enclosed(cell, inner, outer, moved, bounds):
    """What `shares` needs of a round cell, or None if its volume isn't surely between ``bounds``.

    ``moved`` is how far all its planes can be off together, m. Within the globe a plane has no more area than a great circle.
    """
    solid, found, *_ = cell
    corners = contact_cells.corners(found, inner)
    if not len(corners):
        return None
    middle = corners.mean(0)
    middle /= np.linalg.norm(middle)
    rims = {sphere: [disc.at(np.linspace(arc[0], arc[0]+arc[1], 5)) for disc in found if disc.sphere == sphere
                     for _, arc in disc.path if arc] for sphere in (inner, outer)}
    whole, floor = solid, 0.
    if rims[outer]:
        up = np.concatenate(rims[outer]).mean(0)
        whole = contact_cells.cut(solid, up/np.linalg.norm(up), outer)
    faces = [whole.points[ring] for ring in whole.rings]
    if min((ring@middle).min() for ring in faces) <= 0:
        return None
    if rims[inner]:
        # The floor and the flat sides below it close, so its shadow is known. It lies nowhere steeper than at its rim.
        up = np.concatenate(rims[inner]).mean(0)
        up /= np.linalg.norm(up)
        discs = [disc for disc in found if disc.sphere == inner]
        steep = min(ends(disc.wave(up), *arc[:2])[0] for disc in discs for _, arc in disc.path if arc)/inner
        shadow = -sum(_shadow([solid.points[ring]], up) for ring in solid.rings if ((solid.points[ring]**2).sum(1) <= inner**2).all())
        for disc in discs:
            shadow -= _shadow([np.concatenate([run for run, _ in disc.path])], up)
            shadow -= disc.normal@up*disc.radius**2*sum(float(contact_cells._bulge(arc[1])) for _, arc in disc.path if arc)/2
        floor = max(shadow, 0.)/steep if steep > 0 else 4*math.pi*inner**2
    moved *= math.pi*outer**2
    volume, off = _volume(found, middle, outer)
    vectors = contact_cells.areas(faces)
    surface = np.linalg.norm(vectors, axis=1).sum()
    off += 2*float(surface+floor)*_CORNER*outer+moved
    if volume <= off or not bounds[0]-Q(off) <= Q(volume) <= bounds[1]+Q(off):
        return None
    return Body(cell, inner, faces, vectors, floor, volume, off, moved)


def _swept(body, into, away):
    """Bound the cross-section in (radius, axial height), m2. Each entering arc must also leave."""
    points = np.concatenate(body.faces)
    x, y = points@into, points@away
    a, b = body.vectors@into, body.vectors@away
    size = np.hypot(a, b)
    if (x.min() <= 0 and y.min() <= 0) or (np.hypot(x, y) <= 1e-3).any():
        return float(size.sum())/2
    # Behind x = 0 the faces' straight projections cover the clipping face at angle zero.
    angles = np.arctan2(np.maximum(x, 0.), y)
    low, high = float(angles.min()), float(angles.max())
    turn = np.arctan2(-b, a) % math.pi
    ends_ = np.maximum(np.abs(a*math.cos(low)-b*math.sin(low)), np.abs(a*math.cos(high)-b*math.sin(high)))
    return float(np.where((low <= turn) & (turn <= high), size, ends_).sum())/2


def true_shares(layer, right, away, into, faces, outer, spread, turned, contrast, ridge, *, prepared, bodies=None):
    """Cell -> heat of the layer, K m3, and the most it can be off.

    For this contact alone, spread is sqrt(4Dt) since birth, turned is age times peak angular speed, and contrast
    spans both plates and any new rock. The coefficients bound the effect of rigid rotation, reflection at the
    two spheres and (at a ridge) heat from new rock. Beyond the mesh only paths reaching the plane contribute.

    ``bodies`` has the round cells. For each of them ``faces`` holds the solid around it.
    A missing error means no slice was resolved. The caller must use the mesh for the entire cell.
    """
    bodies = bodies or {}
    w, edges = _depths(layer, right)
    charge = _Charge(w, edges, outer)
    half, count = charge.half, w.shape[2]
    beyond = np.zeros((*w.shape[:2], count+1))      # its integral from z to 1, and all elements further out
    beyond[..., 0], beyond[..., 1] = w[..., 0], -w[..., 0]
    for k in range(1, count):
        beyond[..., k-1] += w[..., k]/(2*k+1)
        beyond[..., k+1] -= w[..., k]/(2*k+1)
    beyond *= half[:, None]
    beyond[..., 0] += (np.cumsum((2*half*w[..., 0])[:, ::-1], 1)[:, ::-1])-2*half*w[..., 0]
    along, shape = np.cross(into, away), {}
    tallest = charge.tall.max()
    rounding = score.ROUND*charge.held.sum()
    if ridge:
        gone = turned*outer/(2*spread) if spread else 0.
        anywhere = (0.41+2.6*gone)*spread/outer+(7.6+8.6*gone)*turned
    else:
        anywhere = 0.41*spread/outer+0.75*turned
    gap = max(float(edges[-1])-turned*outer, 0.)
    far_chance = float(erfc(max(gap-(gap+5*spread)*7*spread/outer, 0.)/spread))+2*_FAR if spread else 0.
    for ring, cells in faces:
        ring = np.asarray(ring)
        within = _above(ring, -(ring@into), -edges[-1])
        if len(within):
            x, y, z = within@into, within@away, within@along
        for cell, _ in cells:
            row = shape.setdefault(cell, ([], [], []))
            if len(within):
                row[0].extend(x)
                row[1].extend(y)
                row[2].extend(z)
    found, sliced, extra, rims = {}, {}, {}, _Rims(beyond, w, edges, outer)
    rounds = {}
    for cell, (depth, out, up) in shape.items():
        rows, _, reach, surface, volume = prepared[cell]
        extra[cell] = contrast*(anywhere if out else far_chance)*abs(volume)
        most = 0.
        if out:
            low, high, near, far, height = min(depth), max(depth), min(out), max(out), max(up)-min(up)
            wide = np.clip(np.minimum(charge.fine[1:], high)-np.maximum(charge.fine[:-1], low), 0, None)
            places = np.geomspace(max(near, 1.), max(far, near, 1.)*1.01, 80)
            # x <= wedge y+over at every corner, and so all through the cell.
            x, y = np.array(depth), np.array(out)
            wedge = np.max(x[y > 1]/y[y > 1], initial=0.)
            most_x = np.minimum(wedge*places+np.max(x-wedge*y), high)
            off = charge.off(places, np.append(most_x[1:], high))
            slabs = np.append(np.cumsum((off[:-1]@wide*np.diff(places))[::-1])[::-1], 0.)*height
            worst = np.maximum.accumulate(np.where(wide > 0, off, 0).max(1)[::-1])[::-1]        # a wedge widens outwards
            del off
            arcs = np.minimum(slabs, worst*volume)
            if near >= 1:
                most = arcs[0]
            else:
                # An arc is no shorter than the straight way, so v is nowhere more than its most from there on.
                first = rows[0][0][0]
                home = first-first@into*into
                near_home = [(ring-home, sign) for ring, sign in rows]
                deep = _deeper_edges(near_home, into, charge.fine[1:])
                all_ = charge.most@np.clip(-np.diff(deep, prepend=volume), 0, None)
                rest = np.array([charge.rest(place, max(low, 0.)) for place in places])*height
                rest = np.minimum(rest, np.minimum(all_, tallest*(places-near)*np.maximum(most_x-low, 0)*height))
                if cell in bodies:
                    # Cut the solid itself, so that arcs and their chords end at the slice. Take the best place that is clear.
                    solid = bodies[cell].round.solid
                    for best in np.argsort(arcs+rest):
                        part = contact_cells.rounded(contact_cells.cut(solid, -away, -places[best]),
                                                     [(into, away)], bodies[cell].inner, outer, edges[-1])
                        if part is not None:
                            rounds[cell] = part
                            break
                    else:
                        found[cell] = None
                        continue
                else:
                    best = int(np.argmin(arcs+rest))
                    sliced[cell] = places[best]
                most = arcs[best]+rest[best]
            if cell in bodies:
                rounds.setdefault(cell, bodies[cell].round)
        # The layer error is per circular fibre, integrated over (r, z). Corners affect both heat and volume.
        projected = _swept(bodies[cell], into, away) if cell in bodies else surface/2
        found[cell] = most+layer.area*projected+rounding*surface+2*tallest*surface*_CORNER*reach
    curved = rims.caps({cell: part.discs for cell, part in rounds.items()}, into, away)
    for cell, (_, off) in curved.items():
        if off is None:
            found[cell] = None
            del rounds[cell]
        else:
            found[cell] += off+rims.chords(rounds[cell].chords, into, away)
    flat = shape.keys()-sliced.keys()-bodies.keys()
    parts = [(ring, whole) for ring, cells in faces if (whole := [row for row in cells if row[0] in flat])]
    parts += [(ring, [(cell, sign)]) for cell, part in rounds.items() for ring, sign in part.faces]
    for cell in sliced:
        parts += [(part, [(cell, sign)]) for ring, sign in prepared[cell][0]
                  if len(part := _above(ring, ring@away, sliced[cell])) > 2]
    with threadpool_limits(1):
        heat = contact_cells.integrate(np.ascontiguousarray(np.transpose(beyond, (1, 2, 0))),
                                       edges, outer, away, into, parts, _T, _S, straight=True)
    return {cell: (None, None) if most is None else
            (layer.unit*(heat.get(cell, 0.)+curved.get(cell, (0.,))[0]), abs(layer.unit)*most+extra[cell])
            for cell, most in found.items()}


def beyond(away, across, turned, wide, outer, prepared):
    """Cell -> the volume, m3, of the heat in these cells that can have met a contact, at most.

    Heat goes along random paths, and only those that met the contact can bring any of it. The contact is half a plane,
    and turned by up to ``turned`` rad past the rock on either side of the axis. Seen from the rock no path turns, so one
    must cross all that lies between the cell and a plane through the axis with all those half planes behind it: a chance
    of erfc(depth/wide). Each slab of the cell counts at its nearest. The globe's surfaces, up to ``outer`` from the axis,
    can bring a path nearer.

    shortcut: one such plane for each cell. One that goes far round the axis is charged too much, so cut it there first.
    """
    found, cos_q = {}, math.cos(turned)
    for cell, (rows, middle, reach, surface, _) in prepared.items():
        angle = max(math.atan2(abs(middle@across), middle@away), math.pi/2+turned)      # towards the cell's middle
        out = math.cos(angle)*away+math.copysign(math.sin(angle), middle@across)*across
        first = rows[0][0][0]
        home = first-first@out*out
        rows = [(ring-home, sign) for ring, sign in rows]
        dots = [ring@out for ring, _ in rows]
        lows = [float(d.min()) for d in dots]
        low = min(lows)
        near = max(low, 0.)
        edges = np.append(low, np.linspace(near, 5*wide, 65)[1:] if near < 5*wide else [])
        # A path rounding the axis can start at a projected distance as small as r cos(turned).
        s = np.where(edges > 0., cos_q*edges, edges)
        chance = erfc(np.maximum(s-(s+5*wide)*7*wide/outer, 0)/wide)+2*_FAR
        found[cell] = float(chance@-np.diff(_deeper_edges(rows, out, edges, dots=dots, lows=lows), append=0.))
        found[cell] += 2*chance[0]*surface*_CORNER*reach
    return found


def shares(record, contacts, faces, cells, bodies=None, volumes=None):
    """Plate-cell terms for contact_prefix.prepare, including any scaling already in the booked shares.

    On the Earth shell, intervals 1 and 2, all contacts around the axis belong to one group of the same age.
    The sum of peak angular speeds times age must be below pi/2. Each plate ends within 270 degrees of its
    contact. Plates meeting without a contact share temperature and motion. Single-contact calls isolate the
    layer contribution only.

    Use the group's post_record and, per contact, the contact_score.reference layer, away vector and normal
    from left to right. Supply all oriented faces of both plates separately as in contact_cells.heat. Include
    scored plate cells only in faces and cells. The collar has its own terms, including its effect on plates.

    ``bodies`` has each cell's `enclosed`, whose flat solid is then its part of ``faces``, and ``volumes`` the volume, m3,
    that its temperature is booked with. The result is a bound for these cells only.
    """
    bodies = bodies or {}
    whole, own = [], {}
    for name, sides in faces.items():
        for side in sides:
            for ring, row in side:
                first = []
                for cell, sign in row:
                    names = own.setdefault(cell, set())
                    names.add(name)
                    if len(names) == 1:
                        first.append((cell, sign))
                if first:
                    whole.append((ring, first))
    prepared = _prepare_cells(whole)
    for cell, body in bodies.items():
        if cell in prepared:
            rows, middle, reach, surface, volume = prepared[cell]
            prepared[cell] = rows, middle, reach, surface+body.floor, volume
    layers = {name: row['layer'] for name, row in record['layers'].items()}
    common = next(iter(layers.values()))
    outer, age = _q(common['ring'][1]), common['age']
    wide = math.sqrt(4*_D*age)
    turned = {name: abs(float(_q(layer['fastest_m'])*age/outer)) for name, layer in layers.items()}
    outer = float(outer)
    limits = {name: (_q(layer['T_low']), _q(layer['T_high'])) for name, layer in layers.items()}
    touched = {}
    if len(contacts) > 1:
        angle = math.fsum(turned.values())
        touched = {name: beyond(away, across, angle, wide, outer, prepared)
                   for name, (_, away, across) in contacts.items()}
    booked, true, most, invalid = {}, {}, {}, set()
    for name, (layer, away, across) in contacts.items():
        lo, hi = limits[name]
        ridge = layers[name]['kind'] == 'ridge'
        for right, side in enumerate(faces[name]):
            for cell, heat in record['layers'][name]['shares'][right].items():
                booked[cell] = booked.get(cell, Q(0))+_q(heat)
            if not side:
                continue
            result = true_shares(layer, bool(right), away, across if right else -across, side,
                                 outer, wide, turned[name], float(hi-lo), ridge, prepared=prepared, bodies=bodies)
            for cell, (heat, off) in result.items():
                if off is None:
                    invalid.add(cell)
                    continue
                heat, off = Q(heat), Q(off)
                true[cell] = true.get(cell, Q(0))+HEAT_CAPACITY*heat
                # A plate cell is on one side of this contact. Only paths reaching
                # it can change the birth temperature, by at most its own range.
                # Charge the computed layer too, even where the true heat is tiny.
                if touched:
                    off = min(off, abs(heat)+(hi-lo)*Q(touched[name][cell]))
                most[cell] = most.get(cell, Q(0))+HEAT_CAPACITY*off
    contrast = max(hi for _, hi in limits.values())-min(lo for lo, _ in limits.values())
    if touched:
        # Keep the largest contact. Until another is reached, the difference has the same
        # drift and a homogeneous ridge flux jump (-speed times the difference) on every
        # visit. This can only damp it. Pay one contrast on reaching another contact,
        # plus one for each other single-contact contribution included in the sum.
        # Exclude the largest before summing so it cannot round away a small tail.
        for cell, names in own.items():
            if cell in invalid:
                continue
            both = sorted(touched[name][cell] for name in names)
            other = math.fsum(row[cell] for name, row in touched.items() if name not in names)
            most[cell] += HEAT_CAPACITY*contrast*Q(other+2*math.fsum(both[:-1]))
    for cell, body in bodies.items():
        if cell in most and cell not in invalid:
            # All of it is per booked volume, while the shell's own cell has another.
            most[cell] += HEAT_CAPACITY*contrast*Q(body.moved)
            volume, off = Q(body.volume), Q(body.off)
            most[cell] += (abs(true[cell])+most[cell])*(abs(volume-volumes[cell])+off)/(volume-off)
    found = {}
    for cell in cells:
        off = abs(booked.get(cell, Q(0))-true.get(cell, Q(0)))+most.get(cell, Q(0))
        term = score.Term(None, bound=False) if cell in invalid else score.Term(off, off, cell in bodies)
        found[None, 'cell', cell] = {'shares': term, 'scaling': score.Term(Q(0))}
    return found


def strain(interior):
    """The most, per interval, that the collar's rock can shear or stretch: its velocity's gradient, whose polynomials
    never pass their Bernstein coefficients."""
    turn, total = np.array([[1., 0, 0], [-.5, 2, -.5], [0, 0, 1]]), 0.
    curve = np.einsum('...ijk,ai,bj,ck->...abc', interior.nodes, turn, turn, turn)      # cells first, then the component
    for axis, step in zip((-3, -2, -1), interior.step, strict=True):
        total += ((2*np.abs(np.diff(curve, axis=axis)).max((0, 1, 2, 4, 5, 6))/step)**2).sum()
    return float(DURATION)*math.sqrt(total)


def along(rate, contrast_k, area_m2, age):
    """The most heat, J, that the collar's own layer conducts since birth through faces across it, which its shares
    leave out. Its rock's heating isn't in it. They hold only what its fixed tiles pass and rock carries.

    ``rate`` is `strain`. With p the slope of the temperature and G the rate, T^2+2Dt exp(-2Gt) p^2 only falls, so
    p <= exp(Gt) contrast/sqrt(8Dt). The slope along the contact starts at zero and gains at most G p.
    """
    return float(HEAT_CAPACITY)*area_m2*contrast_k*rate*math.exp(rate*age)*math.sqrt(_D/2)*2/3*age**1.5


def mesh(record, capacity_j_k):
    """The same for the ordinary heat of the plates' cells, from the group's record after the heat step.

    Without the contacts and the collar's walls a plate keeps its birth temperature exactly. ``d_L`` and ``d_R`` are the
    furthest that the coarse cells of each side have been from it, less what the walls gave. Nothing is known for the
    collar's cells.
    """
    worst = {}
    for row in record['layers'].values():
        for side, own in zip('LR', row['shares'], strict=True):
            off = _q(row['d_'+side])
            for cell in own:
                worst[cell] = max(worst.get(cell, Q(0)), off)
    return {(None, 'cell', cell): {'mesh': score.Term(*[capacity_j_k[cell]*off]*2)} for cell, off in worst.items()}
