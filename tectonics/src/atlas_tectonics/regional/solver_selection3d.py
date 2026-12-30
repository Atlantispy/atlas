"""Multigrid-first choice between the matrix-free and assembled 3D Stokes solvers.

SPDX-License-Identifier: AGPL-3.0-only

``method='auto'`` of ``regional_execution3d.PreparedRegionalStokes3D`` calls
``select`` once for each prepared operator. Nothing here solves, times or
caches: the choice is a deterministic function of the workload and the admitted
memory. It only decides which existing method prepares the plan; that method's
equations, tolerances, gates, cancellation and resource safeguards are unchanged.

Rule (policy v2), in order:

1. Admission. Each method's complete reservation is predicted with the formulas
   the method itself reserves with, and compared with the budget's available
   bytes. If the method rules 2 and 3 choose does not fit, the plan is refused;
   the other method is never substituted.
2. Multigrid for Q1 pressure whenever the workload lies inside the range where the matrix-free
   method has been shown to meet every gate at least as reliably as the
   assembled route: at least ``MIN_AXIS_CELLS`` cells along every axis, and
   either brick aspect at most ``MAX_ELEMENT_ASPECT`` with viscosity contrast at
   most ``10**MAX_LOG10_CONTRAST``, or aspect at most ``FLAT_ELEMENT_ASPECT``
   with contrast at most ``10**FLAT_LOG10_CONTRAST``.
3. Otherwise the assembled ``gmres`` route. Enriched (Q1-P0) pressure always takes
   it here; multigrid also solves that space, but only when requested by name.

Why multigrid first: on the 29 measured workloads (4^3-16x16x8, contrasts 1 to
1e4, closed and open boxes, held-out structures included) multigrid was faster
or within 3% in 27 and always met the gates; always choosing it took 177.8 s
against 177.5 s for the faster method of each workload and 752.8 s for gmres.
A probe of the range's edges set the limits: at contrast 1e5 multigrid never
failed where gmres succeeded (a layered case only multigrid solved), and 4:1
bricks with contrast up to 1e3 ran 1.8-7 times faster; at 1e6 each method fails
cases the other solves, and at 8:1 and 20:1 multigrid slows. The assembled route
stays outside that range, for boxes too thin to coarsen, and as the explicit
reference.
"""
from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np

from . import conservative3d
from . import multigrid3d as multigrid3d

SIDES = ('x0', 'x1', 'y0', 'y1', 'z0', 'z1')
POLICY = 'atlas.regional3d-solver-selection.v2'
MAX_LOG10_CONTRAST = 5.
MAX_ELEMENT_ASPECT = 2.
FLAT_ELEMENT_ASPECT = 4.
FLAT_LOG10_CONTRAST = 3.
MIN_AXIS_CELLS = 4
_TOLERANCE = 1e-9


def _round(x):
    return float(round(float(x), 6))


def workload_features(cells, spacing, viscosity, pattern):
    """Deterministic workload features (rounded as recorded).

    ``viscosity`` is the positive (cells, 27) quadrature field, or one value for all of it.
    """
    cells = tuple(int(n) for n in cells)
    spacing = np.asarray(spacing, dtype=float)
    low, high = np.float64(np.min(viscosity)), np.float64(np.max(viscosity))
    return dict(cells=list(cells), cell_count=math.prod(cells), min_axis_cells=min(cells),
                element_aspect=_round(np.max(spacing)/np.min(spacing)),
                log10_viscosity_contrast=_round(np.log10(high)-np.log10(low)),
                closed_box=all(pattern[side]['xyz'.index(side[0])] == 'velocity' for side in SIDES),
                traction_components=sum(kind == 'traction' for side in SIDES for kind in pattern[side]))


def _fixed_ends(pattern):
    """For each component and axis, whether its low and high end nodes are fixed (0 or 1)."""
    return [[tuple(int(pattern[axis+end][component] == 'velocity') for end in '01') for axis in 'xyz']
            for component in range(3)]


def _free_nodes(shape, pattern):
    """Free unknowns on a node grid. A side fixes a whole plane, so each component's free nodes form a box."""
    return sum(math.prod(n-low-high for n, (low, high) in zip(shape, ends, strict=True)) for ends in _fixed_ends(pattern))


def assembled_free_nonzeros(cells, pattern):
    """Stored entries and order of the assembled free-free Q2 velocity block.

    The assembled pattern couples two nodes when they share a brick: along each
    axis a vertex node reaches two nodes either side, a mid-edge node one. That
    is 8n+1 pairs along an axis of n >= 2 cells. A fixed end node takes out its
    row or column of three, and the pair shared by both is added back. The count
    factorises by axis, with every component pair coupled, and includes the
    explicitly stored zeros the assembly keeps.
    """
    ends = _fixed_ends(pattern)
    entries = sum(math.prod(8*n+1-3*(low+high+low2+high2)+low*low2+high*high2
                            for n, (low, high), (low2, high2) in zip(cells, rows, columns, strict=True))
                  for rows in ends for columns in ends)
    return entries, _free_nodes([2*n+1 for n in cells], pattern)


def multigrid_bytes(cells, spacing, pattern, pressure_space='q1'):
    """The multigrid plan's complete reservation (structure, work and factor allowance).

    ``spacing`` must be the scaled brick spacing the mesh uses; the nested levels
    follow ``regional_multigrid3d.StructuredGeometry`` without building transfers.
    """
    cells = tuple(int(n) for n in cells)
    projected = multigrid3d.projected_bytes(cells)
    coords = [np.arange(n+1)*h for n, h in zip(cells, np.asarray(spacing, dtype=float))]
    shape = tuple(n+1 for n in cells)
    free = _free_nodes(shape, pattern)
    fine = free
    levels = 0
    while free > multigrid3d.SETTINGS['coarse_dofs']:
        widths = [float(np.max(np.diff(c))) if len(c) > 1 else np.inf for c in coords]
        smallest = min(widths)
        keeps = []
        for axis in range(3):
            n = len(coords[axis])-1
            if n >= 2 and widths[axis] < 2*smallest*(1-1e-12):
                keeps.append(multigrid3d._coarse_line(coords[axis])[0])
            else:
                keeps.append(np.arange(n+1))
        coarse_shape = tuple(len(k) for k in keeps)
        if coarse_shape == shape:
            break
        coarse = _free_nodes(coarse_shape, pattern)
        if coarse == 0:
            break
        levels += 1
        shape, free = coarse_shape, coarse
        coords = [c[k] for c, k in zip(coords, keeps)]
    nc = math.prod(cells)
    geometry = SimpleNamespace(levels=[dict(free=range(free))] if levels else [], free1=range(fine),
                               np=int(np.prod(np.asarray(cells)+1)), nc=nc, pressure_space=pressure_space)
    enrichment = (conservative3d.assembly_bytes(nc) if pressure_space == 'q1-p0'
                  else conservative3d.p1_disc_assembly_bytes(nc) if pressure_space == 'p1-disc' else 0)
    return projected['structure']+projected['work']+enrichment+multigrid3d.factor_allowance(geometry)


def unsupported(features, pressure_space='q1'):
    """Reasons the workload lies outside multigrid's shown range (empty inside it)."""
    reasons = []
    if pressure_space == 'p1-disc':
        reasons.append('multigrid must be requested by name for discontinuous linear pressure')
    elif pressure_space != 'q1':
        reasons.append('multigrid must be requested by name for enriched pressure')
    contrast, aspect = features['log10_viscosity_contrast'], features['element_aspect']
    if contrast > MAX_LOG10_CONTRAST+_TOLERANCE:
        reasons.append('viscosity contrast above 1e%g' % MAX_LOG10_CONTRAST)
    if aspect > FLAT_ELEMENT_ASPECT+_TOLERANCE:
        reasons.append('element aspect ratio above %g' % FLAT_ELEMENT_ASPECT)
    elif aspect > MAX_ELEMENT_ASPECT+_TOLERANCE and contrast > FLAT_LOG10_CONTRAST+_TOLERANCE:
        reasons.append('element aspect ratio above %g with viscosity contrast above 1e%g'
                       % (MAX_ELEMENT_ASPECT, FLAT_LOG10_CONTRAST))
    if features['min_axis_cells'] < MIN_AXIS_CELLS:
        reasons.append('fewer than %d cells along an axis' % MIN_AXIS_CELLS)
    return reasons


def select(features, needs, available_bytes, pressure_space='q1'):
    """Resolve ``auto`` to ``multigrid`` or ``gmres``; ``method`` is None if the selected method cannot fit.

    ``needs`` maps each method to its complete predicted reservation in bytes.
    The returned record is deterministic in its arguments and is stored in the
    plan definition; the available byte count itself is not recorded there.
    """
    admitted = {m: int(needs[m]) <= available_bytes for m in ('gmres', 'multigrid')}
    outside = unsupported(features, pressure_space)
    record = dict(policy=POLICY, requested='auto', features=dict(features),
                  admission={m: dict(bytes=int(needs[m]), admitted=admitted[m]) for m in admitted},
                  multigrid_supported=not outside, unsupported=outside)
    if not any(admitted.values()):
        record.update(method=None, reason='neither method is admitted by the budget')
    elif not admitted['gmres' if outside else 'multigrid']:
        record.update(method=None, reason=('gmres' if outside else 'multigrid')+' is not admitted by the budget')
    elif not admitted['multigrid']:
        record.update(method='gmres', reason='only gmres is admitted by the budget')
    elif not admitted['gmres']:
        record.update(method='multigrid', reason='only multigrid is admitted by the budget')
    elif outside:
        record.update(method='gmres', reason='outside the range where multigrid has been shown to converge')
    else:
        record.update(method='multigrid', reason='inside the range where multigrid has been shown to converge')
    return record
