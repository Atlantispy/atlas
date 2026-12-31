"""Carry one accepted group's contact scores to the next interval (#138)."""
from fractions import Fraction as Q
from typing import NamedTuple

from .contact_score import CAUSES, Term


class Match(NamedTuple):
    before: dict            # for contact_score.judge, including all preceding cells
    sign: dict              # multiply signed first-owner heat by this, never the absolute score
    lost: set               # preceding keys without a unique successor
    missing: set            # continuing results without a unique predecessor


def supports(rows, faces, ports):
    """Keep only the identities needed after the mesh and graph views close.

    Use contact_score.booked_rows for the whole group, contact_mesh.read's faces
    and trial.streams.ports.
    """
    # birth_walls admits only fixed X/Z spans cut in Y by the turning
    # trench, or a fixed Y end. The collar owner identifies the Y half.
    # A wall and both directed streams share the same physical support.
    walls = {}

    def wall(face):
        if face not in walls:
            x, y, z = zip(*faces[face][0], strict=True)
            walls[face] = min(x), max(x), min(z), max(z), y[0] if min(y) == max(y) else None
        return walls[face]

    result = {}
    for key in rows:
        _, kind, place = key
        if kind in ('wall', 'tile'):
            # Only fixed tiles keep their mesh id. Put the positive owner first.
            (a, sign), (b, _) = faces[place][1]
            token = wall(place) if kind == 'wall' else place
            result[key] = ((a, b) if sign == 1 else (b, a), token, sign)
        elif kind == 'stream':
            port = ports[place]
            patches = port.patches
            if port.native is None:
                # Exterior basal exchange needs the unique issued cut.
                token = patches if len(patches) == 1 else None
            elif port.port is not None and len(patches) != 1:
                token = None  # no unique wall support for the swept component
            else:
                # A patch sign is relative to mesh order. The stream already
                # has both its ordered endpoints and the native normal sign.
                span = wall(patches[0][0]) if port.port is not None else frozenset(face for face, _ in patches)
                token = port.native['face_id'], port.sign, port.port, span
            result[key] = place[1:], token, 1
    return result


def _unique(rows, support, cell_map, step):
    """Index by contact, age, kind, ordered endpoints and physical support."""
    found = {}
    for key, row in rows.items():
        name, kind, place = key
        if kind in ('cell', 'outlet') or (not step and row['age'] == 1):
            continue
        if kind in ('wall', 'tile', 'stream'):
            info = support.get(key)
            if info is None or info[1] is None:
                continue
            cells, token, sign = info
            if kind == 'stream' and len(token) == 1:
                # A single exterior cut per cell and reservoir. Its mesh id
                # turns with the plate. Keep the saved patch format intact.
                token = 'basal', token[0][1]
            if cell_map is not None:
                cells = tuple(cell_map.get(cell) for cell in cells)
                if None in cells:
                    continue
        else:
            cells, token, sign = (), place, 1
        identity = name, row['age']+step, kind, cells, token
        found[identity] = None if identity in found else (key, sign)
    return found


def remap(rows, before, old, current, cell_map):
    """Return judge's preceding rows and both sides of any unresolved join.

    Pass the last accepted judge result and its supports (empty dicts at
    birth), this interval's supports and s8_layer.start_cell_map. A missing
    map means unchanged names, as in contact_build. Keep lost and missing
    results unresolved in the group verdict, even if all live rows pass.
    A stream direction that first appears in interval two starts from zero on
    an interior or basal native face, including after a full reversal. A new
    wall direction, or any new direction later on, remains unresolved.
    Never bridge a gap, divide a prefix between children or sum two parents.
    """
    previous = _unique(before, old, cell_map, 1)
    now = _unique(rows, current, None, 0)
    lost = set(before)
    missing = {key for key, row in rows.items() if row['age'] != 1}
    mapped, signs = {}, {}
    for identity, target in now.items():
        source = previous.get(identity)
        if source and target:
            parent, a = source
            child, b = target
            mapped[child] = before[parent]
            signs[child] = a*b
            lost.remove(parent)
            missing.remove(child)

    # A native face without a wall port bounds its volume both ways, so no row
    # at birth means exactly zero. Only interval two follows birth directly.
    for (name, age, kind, cells, token), target in now.items():
        if not (age == 2 and kind == 'stream' and target and target[0] in missing
                and len(token) == 4 and token[2] is None):
            continue
        face, direction, _, span = token
        if previous.get((name, age, kind, cells[::-1], (face, -direction, None, span))) and not any(
                other == 'stream' and (contact, ends, support[:2]) == (name, cells, (face, direction))
                for contact, _, other, ends, support in previous):
            child, sign = target
            mapped[child] = dict(terms=dict.fromkeys(CAUSES['stream'], Term(Q(0), Q(0))), scale_j=(Q(0), Q(0)))
            signs[child] = sign
            missing.remove(child)

    # All directed collar transfers have rows. A flow on a native face can
    # stop while its counterflow continues on the same support. Never carry
    # its prefix into the other direction or bridge an interval if it starts
    # again.
    if any(key[1] == 'stream' for key in lost):
        live_routes = {(name, place[1:]) for name, kind, place in rows if kind == 'stream'}
        reverse = set()
        for (name, age, kind, cells, token), target in now.items():
            if kind == 'stream' and target and target[0] in mapped and len(token) == 4:
                face, direction, _, span = token
                reverse.add((name, age, cells[::-1], face, -direction, span))
        for (name, age, kind, cells, token), source in previous.items():
            if (kind == 'stream' and source and source[0] in lost and len(token) == 4
                    and (name, cells) not in live_routes
                    and (name, age, cells, token[0], token[1], token[3]) in reverse):
                lost.remove(source[0])

    # judge takes the worst preceding temperature error over the entire group.
    cells = {key for key in before if key[1] == 'cell'}
    live = {key for key in missing if key[1] == 'cell'}
    if cells and live and {before[key]['age']+1 for key in cells} == {rows[key]['age'] for key in live}:
        mapped.update((key, before[key]) for key in cells)
        lost -= cells
        missing -= live
    # judge tracks the worst preceding outlet ratio per trench sink.
    for unmatched in (lost, missing):
        unmatched -= {key for key in unmatched if key[1] == 'outlet' and (key[0], 'sink', None) in mapped}
    return Match(mapped, signs, lost, missing)
