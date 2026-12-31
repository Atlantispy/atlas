"""How much of a moving contact's heat layer each cell holds (#138).

The layer is a temperature that depends on depth and speed, and both follow from where a point lies about the axis the
plates turn on: depth is its arc from the contact, speed goes with its distance from the axis. Mesh cells are closed
solids with flat faces, so Gauss's theorem turns a cell's share into a sum over its faces. A face between two cells
counts once for each with opposite signs, so the shares add up to the whole layer however the rock is cut.
"""
from fractions import Fraction as Q
from functools import cache, partial
from itertools import batched, pairwise
import math
from typing import NamedTuple

import numpy as np
from scipy.special import erfc

from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_layer import COUNT, DIFFUSED, NODES, REACH, Refused, _EDGES, _curve, shape, weights
from .hho_k2_coarse import _compile_route

_THREE = np.polynomial.legendre.leggauss(3)
_DEPTHS = np.array([float(edge) for edge in _EDGES[COUNT:]])
_BATCH = 4096                       # triangles that `integrate` cuts at once
_CORNER = 16*np.finfo(float).eps    # how far off a corner's coordinates and projections can be, for its distance from 0


def _beyond(record, right):
    """Per speed and element, outwards from the contact: a cubic in the depth within the element, for the heat, K m,
    that lies deeper."""
    rows = []
    for elements in record['profiles']:
        deeper, row = 0., []
        for i in (range(2*COUNT-1, COUNT-1, -1) if right else range(COUNT)):
            total, width = _q(elements[i][0]), _EDGES[i+1]-_EDGES[i]
            a, b, c = _curve(total/width, shape(elements[i]))
            if not right:
                a, b, c = a+b+c, -b-2*c, c
            row.append([deeper+float(total), *(float(-width*v) for v in (a, b/2, c/3))])
            deeper += float(total)
        rows.append(row[::-1])
    return np.array(rows)


@cache
def _compiled_deeper():
    """`_deeper` in blocks of points that stay in the processor's cache, with its order of operations."""
    def build():
        import numba
        if numba.config.DISABLE_JIT:
            return None

        @numba.njit(nogil=True, fastmath=False, cache=False)
        def deeper(beyond, nodes, z, element, speed, out):
            size = 256
            a, b, c, d, term = np.empty(size), np.empty(size), np.empty(size), np.empty(size), np.empty(size)
            for start in range(0, len(z), size):
                here = slice(start, min(start+size, len(z)))
                at, fast, which, value = z[here], speed[here], element[here], out[here]
                n = len(at)
                value[:] = 0.
                for j in range(len(nodes)):
                    for i in range(n):
                        row = beyond[j, which[i]]
                        a[i], b[i], c[i], d[i] = row[0], row[1], row[2], row[3]
                    for i in range(n):
                        term[i] = a[i]+at[i]*(b[i]+at[i]*(c[i]+at[i]*d[i]))
                    for k in range(len(nodes)):
                        if k != j:
                            other, gap = nodes[k], nodes[j]-nodes[k]
                            for i in range(n):
                                term[i] = term[i]*(fast[i]-other)/gap
                    for i in range(n):
                        value[i] += term[i]
        real = numba.types.float64[::1]
        deeper.compile((numba.types.float64[:, :, ::1], real, real, numba.types.int64[::1], real, real))
        deeper.disable_compile()
        return deeper
    return _compile_route(build)[0]


def _deeper(beyond, nodes, z, element, speed):
    kernel = _compiled_deeper()
    if kernel is not None:
        value = np.empty(len(z))
        kernel(beyond, nodes, z, element, speed, value)
        return value
    value = np.zeros(len(z))
    for j, node in enumerate(nodes):
        a, b, c, d = beyond[j][element].T
        term = a+z*(b+z*(c+z*d))
        for other in np.delete(nodes, j):
            term = term*(speed-other)/(node-other)
        value += term
    return value


def heat(records, right, away, into, faces):
    """Per record, cell -> heat of the layer in it, K m3 above the plate's temperature, for one plate.

    ``records`` are states of one contact, so they share its ring. ``away`` and ``into`` are unit vectors square to the axis: along the contact away from it, and into the plate.
    ``faces`` holds all faces of the plate's cells within the layer's reach, as (corners in m from the planet's centre,
    [(cell, sign), ...]), with sign +1 where the corners turn anticlockwise seen from outside that cell. The plate must end within 270 degrees of the contact, and no cell of it may
    lie behind another contact's rock.

    Three points a side are enough on Atlas's global meshes. A large cell that straddles the axis may need more.
    """
    nodes = np.array([float(node) for node in NODES])
    deeper = [partial(_deeper, _beyond(record, right), nodes) for record in records]
    return integrate(deeper, _DEPTHS, float(_q(records[0]['ring'][1])), away, into, faces, _THREE, _THREE)


def integrate(deeper, depths, outer, away, into, faces, by_t, by_s, *, straight=False):
    """`heat` for any layers. Each of ``deeper`` gives, from (z, element, speed), one layer's heat, K m, beyond the part z
    of an element between ``depths``. When ``straight`` is true, ``deeper`` is instead one layer's
    (n_elem, deg_k+1, deg_s+1) Legendre coefficients, and one dictionary comes back instead of a list. ``straight`` reads
    the depth straight across and the speed from the distance along ``away``: then the sum is exact for polynomials that
    the two rules hold."""
    shares = [{cell: 0. for _, cells in faces for cell, _ in cells} for _ in range(1 if straight else len(deeper))]
    widths = np.diff(depths)
    t_nodes, t_weights = by_t[0]/2+.5, by_t[1]/2
    s_nodes, s_weights = by_s[0]/2+.5, by_s[1]/2

    def triangles():
        for ring, cells in faces:
            ring = np.asarray(ring)
            depth, out = ring@into, ring@away
            if depth.min() < depths[-1] and out.max() > -depths[-1]:      # else all of it lies deeper than the layer
                for i in range(1, len(ring)-1):
                    yield (ring[0], ring[i], ring[i+1]), cells

    for batch in batched(triangles(), _BATCH):
        corners = np.array([triangle for triangle, _ in batch])
        twice = 2*_areas(corners)
        flat = np.stack([corners@into, corners@away], 2)            # depth and distance out of every corner
        normal = np.stack([twice@into, twice@away], 1)
        # Cut each triangle at its middle corner into two with one side at a constant depth, then at the elements' edges.
        order = np.argsort(flat[:, :, 0], 1, kind='stable')
        low, middle, high = (flat[np.arange(len(flat)), order[:, k]] for k in range(3))
        span = high[:, 0]-low[:, 0]
        part = np.divide(middle[:, 0]-low[:, 0], span, out=np.zeros(len(span)), where=span > 0)
        across = low+part[:, None]*(high-low)
        totals = np.zeros((len(shares), len(flat)))
        for tip, size in ((low, part), (high, 1-part)):
            run = middle[:, 0]-tip[:, 0]
            cuts = np.divide(depths[None]-tip[:, :1], run[:, None], out=np.ones((len(run), len(depths))),
                             where=run[:, None] != 0)
            cuts = np.sort(np.concatenate([np.zeros((len(run), 1)), np.clip(cuts, 0, 1), np.ones((len(run), 1))], 1), 1)
            which, k = np.nonzero(np.diff(cuts, axis=1) > 0)
            start, length = cuts[which, k], cuts[which, k+1]-cuts[which, k]
            if straight:
                tip_x, run_x = tip[which, 0], run[which]
                tip_y, mid_y = tip[which, 1], middle[which, 1]
                span_y = across[which, 1]-mid_y
                deg_k, deg_s = deeper.shape[1]-1, deeper.shape[2]-1
                for p, share_p in zip(t_nodes, t_weights, strict=True):
                    t = start+length*p
                    depth = np.maximum(tip_x+t*run_x, 0.)
                    ok = np.flatnonzero(depth < depths[-1])
                    if not ok.size:
                        continue
                    depth, row, t_ok = depth[ok], which[ok], t[ok]
                    element = np.searchsorted(depths, depth, 'right')-1
                    vz = np.polynomial.legendre.legvander(2.*(depth-depths[element])/widths[element]-1., deg_k)
                    coeff_s = np.empty((ok.size, deg_s+1))
                    for e in np.unique(element):
                        m = element == e
                        coeff_s[m] = vz[m]@deeper[e]
                    y0 = tip_y[ok]+t_ok*(mid_y[ok]-tip_y[ok])
                    dy = t_ok*span_y[ok]
                    acc = np.zeros(ok.size)
                    for s, share_s in zip(s_nodes, s_weights, strict=True):
                        y = y0+s*dy
                        vs = np.polynomial.legendre.legvander(2.*(y/outer)-1., deg_s)
                        acc += np.where(y > 0, share_s*np.einsum('ps,ps->p', vs, coeff_s), 0.)
                    totals[0] -= np.bincount(row, weights=share_p*size[row]*length[ok]*t_ok*normal[row, 0]*acc,
                                             minlength=len(flat))
            else:
                for p, share_p in zip(t_nodes, t_weights, strict=True):
                    t = start+length*p
                    for s, share_s in zip(s_nodes, s_weights, strict=True):
                        side = middle[which]+s*(across[which]-middle[which])
                        x, y = (tip[which]+t[:, None]*(side-tip[which])).T
                        radius, angle = np.hypot(x, y), np.arctan2(x, y)
                        depth = np.maximum(radius*np.where(angle < -math.pi/2, angle+2*math.pi, angle), 0)
                        inside = np.nonzero((depth < depths[-1]) & (radius > 0))[0]
                        depth, radius, row = depth[inside], radius[inside], which[inside]
                        element = np.searchsorted(depths, depth, 'right')-1
                        z, speed = (depth-depths[element])/widths[element], radius/outer
                        along = (normal[row, 0]*y[inside]-normal[row, 1]*x[inside])/radius
                        factor = share_p*share_s*size[row]*length[inside]*t[inside]*along
                        for total, layer in zip(totals, deeper, strict=True):
                            np.subtract.at(total, row, factor*layer(z, element, speed))
        for held, total in zip(shares, totals, strict=True):
            for (_, cells), amount in zip(batch, total.tolist(), strict=True):
                for cell, sign in cells:
                    held[cell] += sign*amount
    return shares[0] if straight else shares


class Solid(NamedTuple):
    """A convex solid with flat faces. Its faces share their corners, each rounded once."""
    points: np.ndarray
    rings: list                 # the corners of each face by number, anticlockwise seen from outside
    planes: list                # of each face: the unit normal outwards and its offset, m


def cut(solid, normal, limit):
    """The part of a solid where ``normal``@x is at most ``limit``. The plane meets an edge once for both its faces."""
    points, over, new = [*solid.points], solid.points@normal-limit, {}
    kept, rings, planes, after = over <= 0, [], [], {}
    if kept.all():
        return solid

    def met(a, b):
        a, b = sorted((a, b))
        if (a, b) not in new:
            new[a, b] = len(points)
            points.append(points[a]+over[a]/(over[a]-over[b])*(points[b]-points[a]))
        return new[a, b]
    for ring, plane in zip(solid.rings, solid.planes, strict=True):
        part, ways = [], []
        for a, b in zip(ring, ring[1:]+ring[:1], strict=True):
            if kept[a]:
                part.append(a)
            if kept[a] != kept[b]:
                part.append(met(a, b))
                ways.append((part[-1], kept[a]))
        if ways and not ways[0][1]:
            ways = ways[1:]+ways[:1]
        after.update((back, left) for (left, _), (back, _) in batched(ways, 2))     # the new face runs the other way
        if len(part) > 2:
            rings.append(part)
            planes.append(plane)
    while after:
        first, last = after.popitem()
        ring = [first]
        while last != first:
            ring.append(last)
            last = after.pop(last)
        if len(ring) > 2:
            rings.append(ring)
            planes.append((normal, limit))
    return Solid(np.array(points), rings, planes)


class Disc(NamedTuple):
    """The part of a solid's face inside one of the globe's spheres."""
    sign: int                   # -1 inside the inner sphere, where it comes off the face
    sphere: float               # its radius, m
    normal: np.ndarray
    centre: np.ndarray          # of the circle in which the sphere meets the face's plane
    frame: np.ndarray           # two unit vectors in the plane, the second a quarter turn anticlockwise from the first
    radius: float
    path: list                  # anticlockwise: corners in m, then the arc from the last of them to the next's first or
    #                             None. An arc has its start and turn, rad, and how far each end lies off the circle, m

    def at(self, angle):
        return self.centre+self.radius*(np.stack([np.cos(angle), np.sin(angle)], -1)@self.frame)

    def wave(self, way):
        """Middle, size and phase of the distance along ``way``, a cosine of the angle."""
        a, b = self.frame@way
        return self.centre@way, self.radius*math.hypot(a, b), math.atan2(b, a)


_TURN = 2*math.pi


def ends(wave, start, turn):
    """The least and the most of a wave on an arc."""
    middle, size, phase = wave
    here = math.cos(start-phase), math.cos(start+turn-phase)
    return (middle+size*(-1 if (phase+math.pi-start) % _TURN <= turn else min(here)),
            middle+size*(1 if (phase-start) % _TURN <= turn else max(here)))


def meets(wave, values, start, turn):
    """The angles inside an arc where a wave has one of these values, and the arc's ends, in order."""
    middle, size, phase = wave
    found = {start, start+turn}
    for value in values:
        if abs(value-middle) < size:
            half = math.acos((value-middle)/size)
            found.update(start+at for way in (-half, half) if 0 < (at := (phase+way-start) % _TURN) < turn)
    return sorted(found)


def discs(solid, inner, outer):
    """All faces cut by the globe's two spheres, or None where rounding hides whether an edge meets a circle.

    Every edge meets a sphere once for both its faces. So each arc's end is the start of another, and the rims close.
    """
    found, near = [], 2*_CORNER*outer
    normals, limits = (np.array([plane[i] for plane in solid.planes]) for i in (0, 1))
    points, squares = solid.points, (solid.points**2).sum(1)
    within = {sphere: squares <= sphere**2 for sphere in (inner, outer)}
    crossings = {}

    def met(a, b, sphere):
        """Where an edge from a to b crosses the sphere."""
        inside, low, high = within[sphere], min(a, b), max(a, b)
        if inside[a] and inside[b]:
            return ()
        if (low, high, sphere) not in crossings:
            p, length, at = points[low], float(np.linalg.norm(points[high]-points[low])), ()
            if length:
                e = (points[high]-p)/length
                b_ = float(p@e)
                w = b_*b_-float(squares[low])+sphere**2
                root = math.sqrt(max(w, 0.))
                if inside[low]:
                    at = (root-b_,)
                elif inside[high]:
                    at = (-root-b_,)
                elif w > 0 and 0 < -b_ < length:
                    at = -root-b_, root-b_
                at = [p+min(max(t, 0.), length)*e for t in at]
            crossings[low, high, sphere] = at
        at = crossings[low, high, sphere]
        return zip((-1,) if inside[a] else (1, -1), at if a == low else at[::-1], strict=False)

    for j, ring in enumerate(solid.rings):
        if within[inner][ring].all():
            continue                                # what the globe holds of it the inner sphere takes off again
        normal, limit = solid.planes[j]
        first = np.cross(normal, np.eye(3)[np.abs(normal).argmin()])
        first /= np.linalg.norm(first)
        frame, others = np.array([first, np.cross(normal, first)]), np.arange(len(limits)) != j
        for sign, sphere in ((1, outer), (-1, inner)):
            if abs(limit) >= sphere:
                continue
            disc = Disc(sign, sphere, normal, limit*normal, frame, math.sqrt(sphere**2-limit**2), [])
            steps = []
            for a, b in zip(ring, ring[1:]+ring[:1], strict=True):
                if within[sphere][a]:
                    steps.append((0, points[a]))
                steps += met(a, b, sphere)
            start = next((i for i, (way, _) in enumerate(steps) if way == 1), None)
            if start is None and steps:
                disc.path.append((np.array([x for _, x in steps]), None))
            elif start is None:                     # no edge reaches the circle: all of it lies in the face, or nothing
                sides = normals[others]
                over = (sides@disc.centre+disc.radius*np.linalg.norm(sides-np.outer(sides@normal, normal), axis=1)
                        - limits[others]).max()
                if abs(over) < near or over == near:
                    return None
                if over > 0:
                    continue
                disc.path.append((np.zeros((0, 3)), (0., _TURN, 0., 0.)))
            else:
                runs = []
                for way, x in steps[start:]+steps[:start]:
                    if way == 1:
                        runs.append([])
                    runs[-1].append(x)
                runs = [np.array(run) for run in runs]
                for run, after in zip(runs, runs[1:]+runs[:1], strict=True):
                    (a, b), (c, d) = frame@run[-1], frame@after[0]
                    begin = math.atan2(b, a)
                    turn = (math.atan2(d, c)-begin) % _TURN
                    if turn > _TURN-1e-6:           # nearly the whole circle, or two ends in one place
                        over = (normals[others]@disc.at(begin+turn/2)-limits[others]).max()
                        if abs(over) < near or over == near:
                            return None
                        turn = turn if over < 0 else 0.
                    off = [abs(math.hypot(*at)-disc.radius) for at in ((a, b), (c, d))]
                    disc.path.append((run, (begin, turn, *off) if turn else None))
            found.append(disc)
    return found


def _bulge(turn):
    """turn-sin(turn), up to turn^9/9! off where short."""
    return np.where(turn < .05, turn**3*(1/6-turn**2*(1/120-turn**2/5040)), turn-np.sin(turn))


def chorded(found, contacts, reach):
    """The faces with chords for arcs, as [(corners, sign)], and the chords. Only faces within reach of a contact count.

    ``contacts`` holds (into, away) by contact, as for `heat`. The middle of each chord is moved out until the area is the
    arc's. A chord has its two ends, its turn, the face's normal, the circle's radius and how far each end lies off it.
    """
    faces, chords = [], [np.zeros((0, 13))]
    for disc in found:
        waves = [(disc.wave(into), disc.wave(away)) for into, away in contacts]
        corners, arcs = np.concatenate([run for run, _ in disc.path]), [arc for _, arc in disc.path if arc]
        if not any(min([*(corners@into), *(ends(x, *arc[:2])[0] for arc in arcs)]) < reach and
                   max([*(corners@away), *(ends(y, *arc[:2])[1] for arc in arcs)]) > -reach
                   for (into, away), (x, y) in zip(contacts, waves, strict=True)):
            continue
        ring = []
        for (run, arc), (after, _) in zip(disc.path, disc.path[1:]+disc.path[:1], strict=True):
            ring.append(run)
            if not arc:
                continue
            start, turn, *off = arc
            cuts = np.unique([at for x, y in waves for wave, value in ((x, reach), (y, -reach))
                              for at in meets(wave, [value], start, turn)])
            cuts = np.unique(np.concatenate([np.linspace(a, b, math.ceil((b-a)/.1)+1) for a, b in pairwise(cuts)]))
            middle, wide = (cuts[1:]+cuts[:-1])/2, np.diff(cuts)
            steps = wide*disc.radius/2e5
            for (at, size, phase), (out, out_size, out_phase) in waves:
                within = (at+size*np.cos(middle-phase) < reach) & (out+out_size*np.cos(middle-out_phase) > -reach)
                fastest = size*np.minimum(np.abs(np.sin(middle-phase))+wide/2, 1)
                steps = np.maximum(steps, within*wide*np.maximum(disc.radius/1e4, fastest/2e3))
            nodes = np.unique(np.concatenate([np.linspace(a, b, max(math.ceil(n), 1)+1)
                                              for (a, b), n in zip(pairwise(cuts), steps, strict=True)]))
            points, turns = disc.at(nodes), np.diff(nodes)
            if len(run):
                points[0], points[-1] = run[-1], after[0]
            else:
                points[-1] = points[0]
            along = np.diff(points, axis=0)
            length = np.linalg.norm(along, axis=1)[:, None]
            peak = (points[1:]+points[:-1])/2+np.divide(
                disc.radius**2*_bulge(turns)[:, None]*np.cross(along, disc.normal), length**2, out=np.zeros_like(along), where=length > 0)
            ring.append(np.stack([points[:-1], peak], 1).reshape(-1, 3)[1 if len(run) else 0:])
            missed = np.zeros((len(turns), 2))
            missed[0, 0], missed[-1, 1] = off
            chords.append(np.column_stack([points[:-1], points[1:], turns, np.tile(disc.normal, (len(turns), 1)),
                                           np.full(len(turns), disc.radius), missed]))
        faces.append((np.concatenate(ring), disc.sign))
    return faces, np.concatenate(chords)


class Round(NamedTuple):
    """A plate's cell between the globe's two spheres."""
    solid: Solid                # its flat sides, and a plane below its floor
    discs: list
    faces: list
    chords: np.ndarray


def rounded(solid, contacts, inner, outer, reach=float(REACH)):
    """The part of a solid between the two spheres, or None where rounding hides its shape.

    The inner sphere isn't convex seen from the cell. A plane 1 mm below the lowest point of its rim keeps the solid close
    to it. Nothing of that plane's own face lies in the shell.
    """
    found = discs(solid, inner, outer)
    if found is None:
        return None
    floor = [disc.at(np.linspace(arc[0], arc[0]+arc[1], 5)) for disc in found if disc.sign < 0 for _, arc in disc.path if arc]
    if floor:
        down = np.concatenate(floor).mean(0)
        down /= np.linalg.norm(down)
        low = min((corners(found, inner)@down).min(initial=math.inf),
                  *(ends(disc.wave(down), *arc[:2])[0] for disc in found for _, arc in disc.path if arc))-1e-3
        if low > 0:
            solid = cut(solid, -down, -low)
            found = discs(solid, inner, outer)
            if found is None:
                return None
    return Round(solid, found, *chorded(found, contacts, reach))


def corners(found, inner):
    """The corners of a round cell. One a little below the floor may count too."""
    points = np.concatenate([np.zeros((0, 3)), *(run for disc in found for run, _ in disc.path)])
    return points[(points**2).sum(1) >= (inner-1)**2]


def _triangles(faces):
    return np.array([(ring[0], ring[i], ring[i+1]) for ring in faces for i in range(1, len(ring)-1)])


def _areas(corners, *, with_scale=False):
    """Keep cyclic orientation but omit the longest edge to avoid subtracting two large products on thin faces."""
    edges = np.roll(corners, -1, axis=1)-corners
    lengths2 = np.einsum('ijk,ijk->ij', edges, edges)
    longest = lengths2.argmax(axis=1)
    row, first, second = np.arange(len(edges)), (longest+1)%3, (longest+2)%3
    area = np.cross(edges[row, first], edges[row, second])/2
    if with_scale:
        return area, np.sqrt(lengths2[row, first]*lengths2[row, second])/2
    return area


def areas(faces):
    """The area vectors, m2, of the triangles that flat faces are made of."""
    return _areas(_triangles(faces))


def _far(corners):
    return np.linalg.norm(corners, axis=2).max(1)


def _rounding(corners, rate, far):
    """An estimate, m3, of what rounding can do to the rock that a turn by ``rate`` rad carries through triangles that reach
    ``far`` m from the centre."""
    one, two = (np.linalg.norm(corners[:, i]-corners[:, 0], axis=1) for i in (1, 2))
    return 16*np.finfo(float).eps*rate*far*(one*two+far*(one+two))


def carried_with_error(turn, ring):
    """The rock, m3, that a turn by ``turn`` (a vector, rad) carries through a flat face, along the face's normal, and
    an estimate of the most that rounding can put it off."""
    corners = _triangles([ring])
    return (float((np.cross(turn, corners.mean(1))*_areas(corners)).sum()),
            Q(float(_rounding(corners, np.linalg.norm(turn), _far(corners)).sum())))


class StripDomainRefused(Refused):
    """The contact sweeps along a face at too flat an angle for `left_out`."""


WAYS = 6            # a rule of thumb for walls that send heat back: it may come either way along three axes
_SPLIT = 10000


def exit_scratch(vertices):
    # At most one fan triangle and two strip triangles per vertex, then four children per split.
    # Allow for the fan list and its vertex views, or simultaneous parents, stacks, normals and cross products.
    return 768*max(3*vertices, 4*_SPLIT)


def left_out(record, into, turn, drift, faces, out=1):
    """An estimate of the most of the layer's heat, K m3 for each K of contrast, that rock turning by ``turn`` carries through these flat
    faces in one interval: both ways together, and against ``out``, which is 1 or -1 along their corners' normals. The
    faces may only move at their edge on the contact, in their own planes. ``into`` is as for `heat`, and ``drift`` is how
    the contact itself turns past the faces, about the same axis.

    Conduction reaches a depth d with no more than erfc((d-g)/sqrt(4 D t)) of the contrast, where g is how far the rock
    has moved away from the contact since birth. The contact counts as near as it came at any time, and a face that ends
    at it is extended in its own plane by the contact's travel measured along ``into``, and by more, as the contact also
    tilts by that angle. Such a face may not grow wider that way, as a rectangle doesn't. That chance counts `WAYS` times,
    an estimate. Triangles are cut into four until that no longer matters, and each piece takes its fastest corner and its
    nearest.
    """
    rate, total, back = np.linalg.norm(turn), 0., 0.
    if not faces or not rate:
        return total, back
    gone = np.linalg.norm(drift)
    strips = []
    if gone:
        # Add the strip along the contact edge, keeping even a face narrower than the sweep intact.
        for ring in faces:
            depth = np.abs(ring@into)
            edge = depth <= 32*np.finfo(float).eps*np.linalg.norm(ring, axis=1)
            hits = np.flatnonzero(edge & np.roll(edge, 1))
            if not hits.size or edge.all():  # A face in the contact plane has no transverse edge.
                continue
            first = hits[0]
            normal = np.cross(ring[first]-ring[first-1], ring[depth.argmax()]-ring[first])
            # Project into the face, then restore one metre of advance along the contact normal.
            step = np.cross(normal, np.cross(into, normal))
            ahead = step@into
            slant = np.linalg.norm(step/ahead-into)*math.tan(gone) if ahead > 0 and gone < math.pi/2 else 1.
            if slant >= 1:
                raise StripDomainRefused('the contact sweeps too much of a cut')
            step *= math.tan(gone)/(gone*(1-slant))*(1+1e-12)/ahead
            for i in hits:
                ends = ring[[i-1, i]]
                passed = np.linalg.norm(np.cross(drift, ends), axis=1)
                strips.append(np.vstack((ends[::-1], ends-passed[:, None]*step)))
    corners = _triangles([*faces, *strips])
    del strips
    if record['kind'] == 'ridge':
        gone += float(_q(record['travel_m'])/_q(record['ring'][1]))/2
    wide = math.sqrt(4*float(DIFFUSED)*record['age'])
    for level in range(14):                                         # 150 km becomes 20 m
        area, moved, far = _areas(corners), np.cross(turn, corners), _far(corners)
        near = (corners@into).min(1)-gone*np.linalg.norm(moved, axis=2).max(1)/rate
        near -= np.maximum(1e-6, 64*np.finfo(float).eps*(1+gone)*far)
        held = np.minimum(1, WAYS*erfc(np.maximum(near, 0)/wide)*(1+1e-12)+1e-300)
        flow, off = out*np.einsum('nij,nj->ni', moved, area), (level+2)*_rounding(corners, rate, far)
        part, against = (np.abs(flow).max(1)+off)*held, (np.maximum(-flow, 0).max(1)+off)*held
        coarse = part > (total+part.sum())/_SPLIT
        if level == 13 or not coarse.any():
            break
        total += part[~coarse].sum()
        back += against[~coarse].sum()
        a, b, c = np.moveaxis(corners[coarse], 1, 0)
        ab, bc, ca = (a+b)/2, (b+c)/2, (c+a)/2
        corners = np.concatenate([np.stack(new, 1) for new in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))])
    return float(total+part.sum())*(1+1e-10), float(back+against.sum())*(1+1e-10)


def _partition(flat, rims, side, axis, away, field=None):
    """Disjoint positive sections of a convex end face with its rim edges replaced.

    Sweep adjacent vertex rays. Radial extensions lie on the rays themselves:
    between them each crossing is the original straight edge or its true arc.
    Work in the meridian until the final projection to world X,Z.
    """
    from itertools import pairwise

    from atlas_tectonics.integration.coupling.exterior_mesh import _area, _lines
    from atlas_tectonics.integration.geometry.volume_overlap import _dot, _minus
    from atlas_tectonics.integration.geometry.wall_measures import _clip2, _rectangle
    from .contact_layer import Refused

    cosine = Q(float(away[0]))
    up = 1 if axis[2] > 0 else -1
    points = tuple((Q(float(x)), up*Q(float(z))) for x, z in flat)
    limit = max(max(map(abs, p)) for p in points)
    if not rims:
        ordered = points if side*up > 0 else points[::-1]
        yield tuple((x*cosine, z) for x, z in ordered), Q(0), 2*limit**2, float(cosine)
        return
    # z/(x+|z|) orders the entire positive half-plane, including both poles.
    keys = tuple(z/(x+abs(z)) for x, z in points)
    rays = dict(zip(keys, points, strict=True))
    order = sorted(rays)
    # Use the original orientation even if the arc reverses the entire signed area.
    ccw = _area(points) > 0
    edges = []
    for i, line in enumerate(_lines(points)):
        a, b = keys[i], keys[(i+1) % len(keys)]
        if a != b:
            inward = line if ccw else tuple(-v for v in line)
            edges.append((min(a, b), max(a, b), inward, rims.get(i)))
    limit = max(limit, *rims.values())
    box = _rectangle(((Q(0), limit), (-limit, limit)))

    def at(line, ray):
        scale = -line[2]/_dot(line[:2], ray)
        return tuple(scale*v for v in ray)

    for a, b in pairwise(order):
        left, right = rays[a], rays[b]
        polygon = _clip2(box, (-left[1], left[0], 0))
        polygon = _clip2(polygon, (right[1], -right[0], 0))
        lower, upper = Q(0), 2*limit**2
        lines = []
        for first, last, line, radius in edges:
            if first <= a and b <= last:
                if radius is None:
                    lines.append(line)
                    polygon = _clip2(polygon, line)
                elif line[2] < 0:
                    lower = radius**2
                else:
                    upper = radius**2

        # Replacing a chord can turn a Green integral into a signed difference.
        # Refuse only a reversal over positive area, allowing tangencies.
        if lower > upper:
            raise Refused('reversed contact rim sector')
        # A reversed strip at a lower arc has r² < lower, at an upper
        # arc r² > upper. Only the end-field correction needs unsigned
        # sections. through still integrates both signed strips in full.
        if (lower or upper < 2*limit**2) and not (
                field is not None and lower <= field[0] and field[1] <= upper):
            for line in lines:
                p, q = at(line, left), at(line, right)
                if line[2] < 0:
                    if max(_dot(p, p), _dot(q, q)) > upper:
                        raise Refused('outer arc crosses the inner face edge')
                else:
                    delta = _minus(q, p)
                    t = min(1, max(0, -_dot(p, delta)/_dot(delta, delta)))
                    foot = tuple(v+t*d for v, d in zip(p, delta, strict=True))
                    if _dot(foot, foot) < lower:
                        raise Refused('inner arc crosses the outer face edge')
        if polygon and lower < upper:
            yield tuple((x*cosine, z) for x, z in polygon), lower, upper, float(cosine)


def through(record, away, axis, faces, *, partitions=None):
    """Face -> what the layer of each speed counts for in it, m2: the part of the true contact the face stands for.

    ``faces`` gives the corners of all the contact's faces, in m from the planet's centre. The mesh cuts the shell's two
    rims short with straight edges; the true contact goes on along the radius and round the arc. An edge that only one
    face has is on a rim, on the axis, where both ways count for nothing, or beside the opening, which is straight.

    For a +X trench turning about world Z, pass an empty partitions dict to receive each convex face's
    unsigned end sections (world X,Z ring, squared radial bounds, cosine) on the opening's
    exterior field boxes only. The caller retains owner signs and clips to those boxes.
    """
    points, shares = np.polynomial.legendre.leggauss(20)     # exact on edges, and enough on an arc of 90 degrees
    points, ring = (points+1)/2, [float(_q(v)) for v in record['ring']]
    lease = getattr(partitions, 'lease', None)
    if lease is not None:
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        kept = 65536
        lease.resize(kept)
    field = None
    if partitions is not None and record['opening']:
        from .contact_tiles import _outside_boxes

        boxes = _outside_boxes(record['opening'])
        cosine = Q(float(away[0]))
        field = (min(a for a, _, _, _ in boxes)**2,
                 max((b/cosine)**2+max(c*c, d*d) for _, b, c, d in boxes))
    box = record['opening'] and [float(_q(v)) for v in record['opening']]
    # A metre more: the corners have been turned, and the rim is many kilometres away.
    beside = lambda p: box and box[0]-1 <= p[0] <= box[1]+1 and abs(p[1]) <= box[2]/2+1
    edges, found = {}, {}
    for face, corners in faces.items():
        for a, b in zip(corners.tolist(), np.roll(corners, -1, 0).tolist(), strict=True):
            edges.setdefault(frozenset((tuple(a), tuple(b))), []).append(face)
    for face, corners in faces.items():
        if lease is not None:
            # One convex face: at most n sectors, each a box with two
            # ray and two edge clips (at most eight rational vertices).
            lease.resize(kept + 32768*len(corners))
        flat = np.stack([corners@away, corners@axis], 1)
        x, rise = [], []                            # the outline's points and steps along the axis, for Green's theorem
        rims = {} if partitions is not None else None
        rows = zip(flat, np.roll(flat, -1, 0), corners.tolist(), np.roll(corners, -1, 0).tolist(), strict=True)
        for i, (a, b, c, d) in enumerate(rows):
            line = [(a, b)]
            if len(edges[frozenset((tuple(c), tuple(d)))]) == 1 and not (beside(a) and beside(b)):
                radius = min(ring, key=lambda v: abs(v-math.hypot(*a)))
                if rims is not None:
                    rims[i] = Q(radius)
                start, end = (math.atan2(v[1], v[0]) for v in (a, b))
                line = [(a, radius*np.array([math.cos(start), math.sin(start)])),
                        (radius*np.array([math.cos(end), math.sin(end)]), b)]
                turn = start+points*(end-start)
                x.append(radius*np.cos(turn))
                rise.append(shares/2*(end-start)*radius*np.cos(turn))
            for p, q in line:
                x.append(p[0]+points*(q[0]-p[0]))
                rise.append(shares/2*(q[1]-p[1]))
        speed, rise = np.concatenate(x)/ring[1], np.concatenate(rise)*ring[1]
        side = math.copysign(1, speed@rise)
        found[face] = weights(lambda n, speed=speed, rise=side*rise: 2*(Q(float(speed**(n+1)@rise))/(n+1),))
        if partitions is not None:
            partitions[face] = tuple(_partition(flat, rims, side, axis, away, field))
            if lease is not None:
                kept += 256 + 2*_width(partitions[face])
    if lease is not None:
        lease.resize(kept)
    return found
