"""How wrong the heat in a cell beside a moving contact can be, for `contact_score.judge` (#138).

Beside the plates' contacts the true layer is v of `contact_score`, less than ``area`` K m off along every line into a
plate. v is a polynomial, so its heat in a cell with flat faces can be added up exactly if depth is measured straight
across and speed along the contact's plane. Both are really measured round the axis. Straight on x, the arc is longer by
hypot(x, y) atan2(x, y)-x, which counts times how steep v is. The distance from the axis differs by hypot(x, y)-y. Both
grow with x and fall with y. That is of no use close to the axis, except in a cell that is a thin wedge there. Otherwise
all that v can hold there is charged instead. A separate bound covers the difference between the one-dimensional
layer and diffusion in a spherical shell. Near the axis, random paths can also visit a second contact.
"""
from fractions import Fraction as Q
import math

import numpy as np
from numpy.polynomial import legendre
from scipy.special import erfc

from atlas_tectonics.integration.heat.mimetic_heat import _q
from . import contact_cells, contact_score as score
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY

_D = float(DIFFUSED)
_CORNER = 16*np.finfo(float).eps    # how far off a corner's coordinates and projections can be, for its distance from 0
_FAR = 1.6e-12                      # more than erfc(5)
_T, _S = legendre.leggauss(score.SPACE//2+score.SHARE//2+3), legendre.leggauss(score.SHARE//2+1)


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


def _deeper(faces, into, least):
    """Volume of the part of a cell that lies at least so deep. Its new face passes through the point that the volumes of
    all others are measured from, and so adds nothing."""
    total = 0.
    for ring, sign in faces:
        part = _above(ring, ring@into, least)
        if len(part) > 2:
            total += sign*float(contact_cells._areas(contact_cells._triangles([part])).sum(0)@(part[0]-least*into))/3
    return total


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


def true_shares(layer, right, away, into, faces, outer, spread, turned, contrast, ridge, *, prepared):
    """Cell -> heat of the layer, K m3, and the most it can be off.

    For this contact alone, spread is sqrt(4Dt) since birth, turned is age times peak angular speed, and contrast
    spans both plates and any new rock. The coefficients bound the effect of rigid rotation, reflection at the
    two spheres and (at a ridge) heat from new rock. Beyond the mesh only paths reaching the plane contribute.
    """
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

    def deeper(z, element, speed):
        return np.einsum('ps,pk,psk->p', legendre.legvander(2*speed-1, score.SHARE), legendre.legvander(2*z-1, count),
                         np.moveaxis(beyond, 0, 1)[element])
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
    found, sliced, extra = {}, {}, {}
    for cell, (depth, out, up) in shape.items():
        rows, _, reach, surface, volume = prepared[cell]
        extra[cell] = contrast*(anywhere if out else far_chance)*abs(volume)
        least = most = 0.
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
            arcs = np.minimum(slabs, worst*volume)
            if near >= 1:
                most = arcs[0]
            else:
                # An arc is no shorter than the straight way, so v is nowhere more than its most from there on.
                first = rows[0][0][0]
                home = first-first@into*into
                near_home = [(ring-home, sign) for ring, sign in rows]
                deep = [_deeper(near_home, into, edge) for edge in charge.fine[1:]]
                all_ = charge.most@np.clip(-np.diff(deep, prepend=volume), 0, None)
                rest = np.array([charge.rest(place, max(low, 0.)) for place in places])*height
                rest = np.minimum(rest, np.minimum(all_, tallest*(places-near)*np.maximum(most_x-low, 0)*height))
                best = int(np.argmin(arcs+rest))
                least, most = places[best], arcs[best]+rest[best]
                sliced[cell] = least
        # A line meeting the cell crosses the surface twice. Corners can be off in both heat and volume.
        found[cell] = most+layer.area*surface/2+rounding*surface+2*tallest*surface*_CORNER*reach
    parts = [(ring, whole) for ring, cells in faces if (whole := [row for row in cells if row[0] not in sliced])]
    for cell in sliced:
        parts += [(part, [(cell, sign)]) for ring, sign in prepared[cell][0]
                  if len(part := _above(ring, ring@away, sliced[cell])) > 2]
    heat = contact_cells.integrate(deeper, edges, outer, away, into, parts, _T, _S, straight=True)
    return {cell: (layer.unit*heat.get(cell, 0.), abs(layer.unit)*most+extra[cell]) for cell, most in found.items()}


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
        low = min((ring@out).min() for ring, _ in rows)
        near = max(low, 0.)
        edges = np.append(low, np.linspace(near, 5*wide, 65)[1:] if near < 5*wide else [])
        # A path rounding the axis can start at a projected distance as small as r cos(turned).
        s = np.where(edges > 0., cos_q*edges, edges)
        chance = erfc(np.maximum(s-(s+5*wide)*7*wide/outer, 0)/wide)+2*_FAR
        found[cell] = float(chance@-np.diff([_deeper(rows, out, edge) for edge in edges], append=0.))
        found[cell] += 2*chance[0]*surface*_CORNER*reach
    return found


def shares(record, contacts, faces, cells):
    """Plate-cell terms for contact_score.outputs and cells, including any scaling already in the booked shares.

    On the Earth shell, intervals 1 and 2, all contacts around the axis belong to one group of the same age.
    The sum of peak angular speeds times age must be below pi/2. Each plate ends within 270 degrees of its
    contact. Plates meeting without a contact share temperature and motion. Single-contact calls isolate the
    layer contribution only.

    Use the group's post_record and, per contact, the contact_score.reference layer, away vector and normal
    from left to right. Supply all oriented faces of both plates separately as in contact_cells.heat. Include
    scored plate cells only in faces and cells. The collar has its own terms, including its effect on plates.
    """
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
    layers = {name: row['layer'] for name, row in record['layers'].items()}
    common = next(iter(layers.values()))
    outer, age = _q(common['ring'][1]), common['age']
    wide = math.sqrt(4*_D*age)
    turned = {name: abs(float(_q(layer['fastest_m'])*age/outer)) for name, layer in layers.items()}
    outer = float(outer)
    limits = {name: (_q(layer['T_low']), _q(layer['T_high'])) for name, layer in layers.items()}
    booked, true, most = {}, {}, {}
    for name, (layer, away, across) in contacts.items():
        lo, hi = limits[name]
        ridge = layers[name]['kind'] == 'ridge'
        for right, side in enumerate(faces[name]):
            for cell, heat in record['layers'][name]['shares'][right].items():
                booked[cell] = booked.get(cell, Q(0))+_q(heat)
            if not side:
                continue
            result = true_shares(layer, bool(right), away, across if right else -across, side,
                                 outer, wide, turned[name], float(hi-lo), ridge, prepared=prepared)
            for cell, (heat, off) in result.items():
                true[cell] = true.get(cell, Q(0))+HEAT_CAPACITY*Q(heat)
                most[cell] = most.get(cell, Q(0))+HEAT_CAPACITY*Q(off)
    if len(contacts) > 1:
        contrast = max(hi for _, hi in limits.values())-min(lo for lo, _ in limits.values())
        angle = math.fsum(turned.values())
        touched = {name: beyond(away, across, angle, wide, outer, prepared)
                   for name, (_, away, across) in contacts.items()}
        # Pay twice for each other contact, four times for all but the largest of the cell's own.
        # Exclude the largest before summing so it cannot round away a small tail.
        for cell, names in own.items():
            both = sorted(touched[name][cell] for name in names)
            other = math.fsum(row[cell] for name, row in touched.items() if name not in names)
            most[cell] += HEAT_CAPACITY*contrast*Q(2*other+4*math.fsum(both[:-1]))
    found = {}
    for cell in cells:
        off = abs(booked.get(cell, Q(0))-true.get(cell, Q(0)))+most.get(cell, Q(0))
        found[None, 'cell', cell] = {'shares': score.Term(off, off), 'scaling': score.Term(Q(0))}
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
