"""Isolated collar end-share targets from final carried streams and fixed tiles (#138)."""
from fractions import Fraction as Q
import math

import numpy as np

from atlas_tectonics.integration.heat.mimetic_heat import _q
from .contact_carry import share
from .contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused

_LAYER = np.array([0., .5, 1., 2., 3.5, 5.5, 8.])
_GL4_X, _GL4_W = np.polynomial.legendre.leggauss(4)


def _exact(value):
    return value if isinstance(value, Q) else Q(value) if isinstance(value, int) else _q(value)


def _nodes(breaks):
    low, size = breaks[:-1, None], np.diff(breaks)[:, None]
    return (low + size * (_GL4_X + 1.0) / 2.0).ravel(), (size * _GL4_W / 2.0).ravel()


def _isolated_wishes(sheet, collar_vol, collar_idx, moves):
    """Cell-average isolated layer anomaly at f = 1.0 (excluding ordinary source heating), in J."""
    interior = sheet.interior
    mid_x, mid_y, mid_z = interior.middle
    dx, dy, dz = interior.step
    if moves is None:
        moves = sum(1.25**3 * float(np.abs(stage.nodes).max()) * float(DURATION) for stage in sheet.stages)
    width = 2.0 * math.sqrt(float(DIFFUSED) * len(sheet.stages)) + moves

    x_halves = [_nodes(np.array([mid_x + (h - 1) * dx, mid_x + h * dx])) for h in (0, 1)]
    z_halves = [_nodes(np.array([mid_z + (h - 1) * dz, mid_z + h * dz])) for h in (0, 1)]
    y_breaks = (
        np.unique(np.clip(np.r_[mid_y - dy, mid_y - width * _LAYER[::-1], mid_y], mid_y - dy, mid_y)),
        np.unique(np.clip(np.r_[mid_y, mid_y + width * _LAYER, mid_y + dy], mid_y, mid_y + dy)),
    )
    y_halves = [_nodes(breaks) for breaks in y_breaks]

    active = [c for c, vol in collar_vol.items() if vol]
    wishes = {c: Q(0) for c in collar_vol}
    if not active:
        return wishes

    xs, ys, zs, weights, slices = [], [], [], [], []
    offset = 0
    for c in active:
        idx = collar_idx[c]
        hx, hz, hy = idx % 2, (idx // 2) % 2, idx // 4
        gx, wx = x_halves[hx]
        gy, wy = y_halves[hy]
        gz, wz = z_halves[hz]
        px, py, pz = np.meshgrid(gx, gy, gz, indexing='ij')
        pw = (wx[:, None, None] * wy[None, :, None] * wz[None, None, :]).ravel()
        n = pw.size
        xs.append(px.ravel())
        ys.append(py.ravel())
        zs.append(pz.ravel())
        weights.append(pw)
        slices.append((c, slice(offset, offset + n), hy))
        offset += n

    above = sheet.isolated_above(np.concatenate(xs), np.concatenate(ys), np.concatenate(zs), 1.0)

    box_vol = float(dx * dy * dz)
    for (c, part, _), pw in zip(slices, weights, strict=True):
        mean_k = float(np.dot(pw, above[part])) / box_vol
        wishes[c] = HEAT_CAPACITY * collar_vol[c] * Q(mean_k)
    return wishes


def _components(cells, opened):
    """Connected components of collar cells across open interior faces, deterministically ordered."""
    adj = {cell: [] for cell in sorted(cells)}
    for first, second in opened.values():
        if first in adj and second in adj:
            adj[first].append(second)
            adj[second].append(first)
    seen, groups = set(), []
    for start in sorted(adj):
        if start in seen:
            continue
        comp, stack = [], [start]
        seen.add(start)
        while stack:
            node = stack.pop()
            comp.append(node)
            for nxt in sorted(adj[node]):
                if nxt not in seen:
                    seen.add(nxt)
                    stack.append(nxt)
        groups.append(sorted(comp))
    return groups


def collar_targets(layer, graph, faces, *, births=None, start=None, names=None, moves=None):
    """Return a ``targets(sheet, tiles, streams)`` callable for birth or continuation (#138).

    Computes exact isolated collar end shares ``inner_j`` (J) and absolute birth
    temperature bounds ``share_bounds_k`` (K) using the final ``streams.m``
    (including reservoir outlets/inlets and carried rock), fixed-tile
    conduction ``tiles.by_face``, and the isolated ``sheet`` at ``f = 1.0``.

    On each connected component of open interior collar faces, the isolated
    cell shares from ``sheet`` (or cell-by-cell balance when ``sheet is None``)
    are clamped to ``[T_low, T_high]`` and brought to the exact conserved
    component total ``sum(start + net_m - net_I_out)`` by cell volume via
    ``contact_carry.share``, or refused if the component has no room.
    """
    t_low, t_high = _exact(layer['T_low']), _exact(layer['T_high'])
    t_left, t_right = _exact(layer['T_L']), _exact(layer['T_R'])

    collar_vol, collar_idx = {}, {}
    for row in graph['cells']:
        if row['kind'] == 'collar':
            cell = row['cell_id']
            collar_vol[cell] = _exact(row['end_volume_m3'])
            collar_idx[cell] = row['index']

    cell_birth = {}
    for cell, vol in collar_vol.items():
        if births is not None:
            if vol and cell not in births:
                raise Refused(f'missing birth temperature for collar cell {cell}')
            cell_birth[cell] = _exact(births[cell]) if cell in births else (t_left if collar_idx[cell] < 4 else t_right)
        else:
            cell_birth[cell] = t_left if collar_idx[cell] < 4 else t_right

    bounds = {cell: (t_low, t_high) for cell in collar_vol}

    def targets(sheet, tiles, streams):
        base = dict.fromkeys(collar_vol, Q(0))
        for old, heat in (start or {}).items():
            cell = old if names is None else names.get(old)
            if cell in base:
                base[cell] += _exact(heat)
        for (_, donor, receiver), heat in streams.m.items():
            if donor in base:
                base[donor] -= heat
            if receiver in base:
                base[receiver] += heat

        crossing = set(tiles.by_face)
        for face, pair in tiles.by_face.items():
            row = faces.get(face)
            if row is None or len(row[1]) != 2:
                raise Refused('fixed collar tile missing from end mesh')
            (a, _), (b, _) = row[1]
            heat = pair[0]
            if a in base:
                base[a] -= heat
            if b in base:
                base[b] += heat

        opened = {
            face: (owners[0][0], owners[1][0])
            for face, (_, owners) in faces.items()
            if len(owners) == 2 and owners[0][0] in base and owners[1][0] in base and face not in crossing
        }

        wishes = _isolated_wishes(sheet, collar_vol, collar_idx, moves) if sheet is not None else None
        end = {}
        for comp in _components(base, opened):
            vols = [collar_vol[c] for c in comp]
            clamped_abs = []
            for c, vol in zip(comp, vols, strict=True):
                if wishes is not None:
                    abs_km3 = t_left * vol + wishes[c] / HEAT_CAPACITY
                else:
                    abs_km3 = cell_birth[c] * vol + base[c] / HEAT_CAPACITY
                clamped_abs.append(min(max(abs_km3, t_low * vol), t_high * vol))
            target_abs = sum((cell_birth[c] * vol for c, vol in zip(comp, vols, strict=True)), Q(0))
            target_abs += sum((base[c] for c in comp), Q(0)) / HEAT_CAPACITY
            change_km3 = target_abs - sum(clamped_abs, Q(0))
            shared_abs = share(change_km3, clamped_abs, vols, vols, t_low, t_high)
            for c, vol, total_km3 in zip(comp, vols, shared_abs, strict=True):
                end[c] = (total_km3 - cell_birth[c] * vol) * HEAT_CAPACITY
        return end, dict(bounds)

    return targets
