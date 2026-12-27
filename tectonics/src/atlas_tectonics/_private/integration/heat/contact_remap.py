"""Carry one accepted group's contact scores to the next interval (#138)."""
from typing import NamedTuple


class Match(NamedTuple):
    before: dict            # for contact_score.judge, including all preceding cells
    sign: dict              # multiply signed first-owner heat by this, never the absolute score
    lost: set               # preceding keys without a unique successor
    missing: set            # continuing results without a unique predecessor


def supports(rows, faces, ports, rocks):
    """Keep only the identities needed after the mesh and graph views close.

    Use contact_score.outputs for the whole group, contact_mesh.read's faces,
    trial.streams.ports and transfer_index[4]. Several sink segments can leave
    the same donor. Only some pay K, so count them on the full rock graph.
    """
    outlets = {place[1:]: 0 for _, kind, place in rows if kind == 'outlet'}
    if outlets:
        for (_, giver, taker), volume in rocks.items():
            if volume and (giver, taker) in outlets:
                outlets[giver, taker] += 1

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
        elif kind == 'outlet':
            pair = place[1:]
            result[key] = pair, place[0] if outlets[pair] == 1 else None, 1
    return result


def _unique(rows, support, cell_map, step):
    """Index by contact, age, kind, ordered endpoints and physical support."""
    found = {}
    for key, row in rows.items():
        name, kind, place = key
        if kind == 'cell' or (not step and row['age'] == 1):
            continue
        if kind in ('wall', 'tile', 'stream', 'outlet'):
            info = support.get(key)
            if info is None or info[1] is None:
                continue
            cells, token, sign = info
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

    # judge takes the worst preceding temperature error over the entire group.
    cells = {key for key in before if key[1] == 'cell'}
    live = {key for key in missing if key[1] == 'cell'}
    if cells and live and {before[key]['age']+1 for key in cells} == {rows[key]['age'] for key in live}:
        mapped.update((key, before[key]) for key in cells)
        lost -= cells
        missing -= live
    return Match(mapped, signs, lost, missing)
