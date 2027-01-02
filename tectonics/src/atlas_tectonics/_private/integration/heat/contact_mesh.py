"""The faces of two plates and of the contact between them, read from the compact mesh (#138)."""
from typing import NamedTuple

import numpy as np

from .contact_layer import Refused


class Contact(NamedTuple):
    faces: list             # contact faces as [face, +1 where its first cell is on the left plate, otherwise -1]
    across: np.ndarray      # unit normal of the contact, from the left plate to the right
    away: np.ndarray        # unit vector in the contact, at right angles to the axis


def read(view, plates, *, include_collar=False):
    """Cell -> plate for the cells of these plates, and face -> its corners in m with (cell, outward sign) of its cells.

    A face has both its cells in the mesh's order, so the heat step's first owner comes first, also where only one of
    them is in these plates. With an opening, also keep the collar's own faces without assigning its cells to a plate.

    Cells have the names that the graph uses. Corners are rounded once each, so a corner that faces share is the same.
    The last map names the unique cut face per (owner, physical reservoir cell), or None for a split cut.
    """
    a = view._arrays
    home, collar = {}, set()
    for i in range(view.cell_count):
        tag = view._tag(int(a['c.tag'][i]))
        plate = tag.get('plate_id')
        if plate in plates:
            home[i] = plate
        elif include_collar and tag.get('kind') == 'collar':
            collar.add(i)
    if not home:
        return {}, {}, {}
    names = {i: view.cell_logical_id(i) for i in range(view.cell_count)}
    beside, wanted, extra = {}, {}, {}
    for i, name in names.items():
        linked = view._range('c.face_offset', i)
        for face, sign in zip(a['c.face'][linked].tolist(), a['c.sign'][linked].tolist(), strict=True):
            beside.setdefault(face, []).append((name, sign))
            if i in home:
                wanted[face] = beside[face]
            elif i in collar:
                extra[face] = beside[face]
    # Append inner faces after plate faces to preserve the order of the plate quadrature.
    wanted.update(extra)
    rows = {face: np.asarray(a['f.vertex'][view._range('f.vertex_offset', face)]) for face in wanted}
    used = np.unique(np.concatenate([row.ravel() for row in rows.values()]))
    metres = np.array([float(view.rational(int(i))) for i in used])
    faces, cuts = {}, {}
    for face, owners in wanted.items():
        fid = view.face_id(face)
        faces[fid] = metres[np.searchsorted(used, rows[face])], owners
        if len(owners) == 1 and int(a['f.mask'][face]) & 2:
            key = owners[0][0], view.ident(int(a['f.cut'][face, 0]))
            cuts[key] = None if key in cuts else fid
    return {names[i]: plate for i, plate in home.items()}, faces, cuts


def _between(home, faces, pair, pair_faces):
    if pair_faces is not None:
        return pair_faces.get(pair, ())
    return ((face, data) for face, data in sorted(faces.items())
            if frozenset(home.get(cell) for cell, _ in data[1]) == pair)


def _finish(between, normal, middle, axis):
    across = normal/np.linalg.norm(normal)
    away = np.cross(axis, across)
    away *= np.sign(middle@away)/np.linalg.norm(away)
    return Contact(between, across, away)


def _add_face(between, normal, middle, home, left, face, corners, owners):
    between.append([face, 1 if home[owners[0][0]] == left else -1])
    sign = next(sign for cell, sign in owners if home[cell] == left)
    normal += sign*np.cross(corners[1:-1]-corners[0], corners[2:]-corners[0]).sum(0)
    middle += corners.mean(0)


def contact(home, faces, left, right, axis, *, pair_faces=None):
    """The contact between two plates that turn about this unit axis: a half plane through it, or part of one."""
    between, normal, middle = [], np.zeros(3), np.zeros(3)
    for face, (corners, owners) in _between(home, faces, frozenset((left, right)), pair_faces):
        _add_face(between, normal, middle, home, left, face, corners, owners)
    if not between:
        raise Refused(f'plates {left} and {right} do not touch')
    return _finish(between, normal, middle, axis)


def meridian(ray, unit):
    radial = np.asarray(ray, dtype=float)
    radial -= (radial @ unit)*unit
    length = np.linalg.norm(radial)
    if not length:
        raise Refused('birth ray is collinear with pole')
    return radial/length


def partition_contact_faces(items, branches, *, home=None, allow_unmatched=False):
    """Each ray owns one meridian half-plane. At birth only the face order and first plate are needed."""
    from atlas_tectonics.integration.geometry.sphere import ATTACHMENT_BAND_RAD

    planes = {name: (away, np.cross(unit, away)) for name, (_, unit, away) in branches.items()}
    assigned = {name: [] for name in branches}
    if home is not None:
        sums = {name: (np.zeros(3), np.zeros(3)) for name in branches}
    for face, (corners, owners) in items:
        band = ATTACHMENT_BAND_RAD*np.linalg.norm(corners, axis=1)
        hits = []
        for name, (away, normal) in planes.items():
            if np.all(np.abs(corners @ normal) <= band):
                along = corners @ away
                if np.all(along >= -band) and np.any(along > band):
                    hits.append(name)
        if len(hits) > 1:
            raise Refused(f'colliding contact face {face} matches boundaries {hits}')
        if not hits:
            if allow_unmatched:
                continue
            raise Refused(f'unassigned contact face {face}')
        name = hits[0]
        left = branches[name][0]
        if home is None:
            assigned[name].append((face, owners[0]))
        else:
            _add_face(assigned[name], *sums[name], home, left, face, corners, owners)
    for name, between in assigned.items():
        if not between:
            raise Refused(f'plates do not touch at {name}')
        if home is not None:
            assigned[name] = _finish(between, *sums[name], branches[name][1])
    return assigned
