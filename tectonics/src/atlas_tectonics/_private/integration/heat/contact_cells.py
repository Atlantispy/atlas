"""How much of a moving contact's heat layer each cell holds (#138).

The layer is a temperature that depends on depth and speed, and both follow from where a point lies about the axis the
plates turn on: depth is its arc from the contact, speed goes with its distance from the axis. Mesh cells are closed
solids with flat faces, so Gauss's theorem turns a cell's share into a sum over its faces. A face between two cells
counts once for each with opposite signs, so the shares add up to the whole layer however the rock is cut.
"""
from fractions import Fraction as Q
import math

import numpy as np
from scipy.special import erfc

from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_layer import COUNT, DIFFUSED, NODES, REACH, Refused, _EDGES, _curve, shape, weights

_THREE = np.polynomial.legendre.leggauss(3)
_DEPTHS = np.array([float(edge) for edge in _EDGES[COUNT:]])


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


def heat(record, right, away, into, faces):
    """Cell -> heat of the layer in it, K m3 above the plate's temperature, for one plate.

    ``away`` and ``into`` are unit vectors square to the axis: along the contact away from it, and into the plate.
    ``faces`` holds all faces of the plate's cells within the layer's reach, as (corners in m from the planet's centre,
    [(cell, sign), ...]), with sign +1 where the corners turn anticlockwise seen from outside that cell. The plate must end within 270 degrees of the contact, and no cell of it may
    lie behind another contact's rock.

    Three points a side are enough on Atlas's global meshes. A large cell that straddles the axis may need more.
    """
    beyond, nodes = _beyond(record, right), [float(node) for node in NODES]

    def deeper(z, element, speed):
        value = np.zeros(len(z))
        for j, node in enumerate(nodes):
            a, b, c, d = beyond[j][element].T
            term = a+z*(b+z*(c+z*d))
            for other in nodes[:j]+nodes[j+1:]:
                term = term*(speed-other)/(node-other)
            value += term
        return value
    return integrate(deeper, _DEPTHS, float(_q(record['ring'][1])), away, into, faces, _THREE, _THREE)


def integrate(deeper, depths, outer, away, into, faces, by_t, by_s, *, straight=False):
    """`heat` for any layer. ``deeper(z, element, speed)`` is its heat, K m, beyond the part z of an element between
    ``depths``. ``straight`` reads the depth straight across and the speed from the distance along ``away``: then the sum is
    exact for polynomials that the two rules hold."""
    corners, owners = [], []
    for ring, cells in faces:
        ring = np.asarray(ring)
        depth, out = ring@into, ring@away
        if depth.min() < depths[-1] and out.max() > -depths[-1]:      # else all of it lies deeper than the layer
            corners += [(ring[0], ring[i], ring[i+1]) for i in range(1, len(ring)-1)]
            owners += [cells]*(len(ring)-2)
    shares = {cell: 0. for _, cells in faces for cell, _ in cells}
    if not corners:
        return shares
    corners = np.array(corners)
    twice = np.cross(corners[:, 1]-corners[:, 0], corners[:, 2]-corners[:, 0])
    flat = np.stack([corners@into, corners@away], 2)                # depth and distance out of every corner
    normal = np.stack([twice@into, twice@away], 1)
    # Cut each triangle at its middle corner into two with one side at a constant depth, then at the elements' edges.
    order = np.argsort(flat[:, :, 0], 1, kind='stable')
    low, middle, high = (flat[np.arange(len(flat)), order[:, k]] for k in range(3))
    span = high[:, 0]-low[:, 0]
    part = np.divide(middle[:, 0]-low[:, 0], span, out=np.zeros(len(span)), where=span > 0)
    across = low+part[:, None]*(high-low)
    total = np.zeros(len(flat))
    for tip, size in ((low, part), (high, 1-part)):
        run = middle[:, 0]-tip[:, 0]
        cuts = np.divide(depths[None]-tip[:, :1], run[:, None], out=np.ones((len(run), len(depths))),
                         where=run[:, None] != 0)
        cuts = np.sort(np.concatenate([np.zeros((len(run), 1)), np.clip(cuts, 0, 1), np.ones((len(run), 1))], 1), 1)
        which, k = np.nonzero(np.diff(cuts, axis=1) > 0)
        start, length = cuts[which, k], cuts[which, k+1]-cuts[which, k]
        for p, share_p in zip(by_t[0]/2+.5, by_t[1]/2, strict=True):
            t = start+length*p
            for s, share_s in zip(by_s[0]/2+.5, by_s[1]/2, strict=True):
                side = middle[which]+s*(across[which]-middle[which])
                x, y = (tip[which]+t[:, None]*(side-tip[which])).T
                if straight:
                    radius, depth = y, np.maximum(x, 0)
                else:
                    radius, angle = np.hypot(x, y), np.arctan2(x, y)
                    depth = np.maximum(radius*np.where(angle < -math.pi/2, angle+2*math.pi, angle), 0)
                inside = np.nonzero((depth < depths[-1]) & (radius > 0))[0]
                depth, radius, row = depth[inside], radius[inside], which[inside]
                element = np.searchsorted(depths, depth, 'right')-1
                value = deeper((depth-depths[element])/np.diff(depths)[element], element, radius/outer)
                along = normal[row, 0] if straight else (normal[row, 0]*y[inside]-normal[row, 1]*x[inside])/radius
                np.subtract.at(total, row, share_p*share_s*size[row]*length[inside]*t[inside]*along*value)
    for cells, amount in zip(owners, total.tolist(), strict=True):
        for cell, sign in cells:
            shares[cell] += sign*amount
    return shares


def _triangles(faces):
    return np.array([(ring[0], ring[i], ring[i+1]) for ring in faces for i in range(1, len(ring)-1)])


def _areas(corners):
    return np.cross(corners[:, 1]-corners[:, 0], corners[:, 2]-corners[:, 0])/2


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


def through(record, away, axis, faces):
    """Face -> what the layer of each speed counts for in it, m2: the part of the true contact the face stands for.

    ``faces`` gives the corners of all the contact's faces, in m from the planet's centre. The mesh cuts the shell's two
    rims short with straight edges; the true contact goes on along the radius and round the arc. An edge that only one
    face has is on a rim, on the axis, where both ways count for nothing, or beside the opening, which is straight.
    """
    points, shares = np.polynomial.legendre.leggauss(20)     # exact on edges, and enough on an arc of 90 degrees
    points, ring = (points+1)/2, [float(_q(v)) for v in record['ring']]
    box = record['opening'] and [float(_q(v)) for v in record['opening']]
    # A metre more: the corners have been turned, and the rim is many kilometres away.
    beside = lambda p: box and box[0]-1 <= p[0] <= box[1]+1 and abs(p[1]) <= box[2]/2+1
    edges, found = {}, {}
    for face, corners in faces.items():
        for a, b in zip(corners.tolist(), np.roll(corners, -1, 0).tolist(), strict=True):
            edges.setdefault(frozenset((tuple(a), tuple(b))), []).append(face)
    for face, corners in faces.items():
        flat = np.stack([corners@away, corners@axis], 1)
        x, rise = [], []                            # the outline's points and steps along the axis, for Green's theorem
        for a, b, c, d in zip(flat, np.roll(flat, -1, 0), corners.tolist(), np.roll(corners, -1, 0).tolist(), strict=True):
            line = [(a, b)]
            if len(edges[frozenset((tuple(c), tuple(d)))]) == 1 and not (beside(a) and beside(b)):
                radius = min(ring, key=lambda v: abs(v-math.hypot(*a)))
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
    return found
