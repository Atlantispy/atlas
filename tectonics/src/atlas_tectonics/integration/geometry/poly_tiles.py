"""Private exact prefix-reusing subdivision of an already clipped convex cell.

This changes neither physical support nor the planar radial approximation. The
input is an outward-oriented convex polyhedron contained in ``voxel``. Tiles
are Cartesian in that voxel's exact rational orthogonal chart. All clipping
and positive-volume decisions use the existing exact geometry predicates.

Only the live recursion path retains clip scratch. Completed predicate work
is still charged cumulatively to the caller's arena, including generator
close or failure. A caller retaining a yielded polyhedron after advancing the
generator must reserve its storage, just as for other borrowed geometry.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import contextmanager
from fractions import Fraction as Q
from operator import add

from . import volume as V
from . import volume_bounds as B
from . import volume_overlap as O


@contextmanager
def _scratch(account):
    """Release transient geometry, retaining exactly its predicate charge."""
    scratch = B._Arena(account.resource)
    try:
        with scratch:
            yield scratch
    finally:
        # ExitStack has returned both scratch and temporary work reservations.
        # Transfer only this arena's own operations, not nested child work.
        account.work(scratch.work_units)


def clipped_tiles(voxel, angular_poly, *, subdivisions=1, shared_lines=None,
                  arena, kernel=B, layer=None):
    """Yield exact positive-volume ``(tile, angular_poly intersect tile)``.

    ``shared_lines`` is the existing full shared grid: each axis is strictly
    increasing and includes both voxel endpoints. No missing endpoint is
    inserted. Without it, ``subdivisions`` equal intervals divide each axis.
    Empty and boundary-only intersections are discarded by exact predicates,
    never by a size threshold. The uncut one-tile route returns ``voxel``.
    ``angular_poly`` and every yielded piece belong to ``kernel`` (the
    reference by default); a native piece lives only until the generator is advanced.
    With a ``layer``, tiles whose ``_radial_bounds`` miss it are left out, and a
    block of tiles that misses it is dropped before it is cut. Like those bounds,
    this relies on the cell's orthogonal basis.
    """
    if not angular_poly:
        return
    with _scratch(arena) as setup:
        if shared_lines is None:
            # Reserve the new coordinate rows before constructing them.
            with arena.resource.reserve(1024+3*(subdivisions+1)*256,
                                        category='curved-volume-scratch'):
                with V._work(voxel.lower_m+voxel.upper_m, arena.resource, convert_values=False):
                    lines = tuple(tuple(a+(b-a)*Q(i, subdivisions)
                                        for i in range(subdivisions+1))
                                  for a, b in zip(voxel.lower_m, voxel.upper_m))
                setup.keep(tuple(q for axis in lines for q in axis))
        else:
            values = tuple(q for axis in shared_lines for q in axis)
            setup.work(6+len(values))
            with V._work(values+voxel.lower_m+voxel.upper_m, arena.resource, convert_values=False):
                lines = tuple(tuple(Q(q) for q in shared_lines[j]
                                    if voxel.lower_m[j] <= q <= voxel.upper_m[j])
                              for j in range(3))
            setup.keep(tuple(q for axis in lines for q in axis))

        points = kernel._points(angular_poly)
        coordinates = tuple(q for p in points for q in p)
        setup.work(8+24*len(points))
        with kernel._arithmetic(coordinates+voxel.origin_m+tuple(q for row in voxel.basis for q in row),
                           arena.resource):
            normals = tuple(tuple(voxel.basis[i][j] for i in range(3)) for j in range(3))
            offsets = tuple(O._dot(n, voxel.origin_m) for n in normals)
        setup.keep(tuple(q for n in normals for q in n)+offsets)
        indices = [0, 0, 0]
        whole_cell = all(len(row) == 2 for row in lines)
        if layer is not None:
            bottom, top = layer.bottom_radius_m, layer.top_radius_m
            knots = tuple(q for axis in lines for q in axis)
            setup.work(2+2*len(knots))
            with V._work((bottom, top)+offsets+knots, arena.resource, convert_values=False):
                inner, outer = bottom*bottom, top*top
                low, high = voxel._radial_bounds()
                if low >= outer or high <= inner:
                    return
                if whole_cell or low >= inner and high <= outer:
                    # No block is left to test: the cell is one tile, or wholly in the layer.
                    layer = inner = outer = None
                else:
                    ends = tuple(tuple(q+o for q in axis) for axis, o in zip(lines, offsets, strict=True))
                    squares = tuple(tuple(q*q for q in axis) for axis in ends)

                    def reach(axis, first, stop):
                        """The axis's least and greatest part of the squared radius, as volume._radial_bounds has it."""
                        a, b = squares[axis][first], squares[axis][stop]
                        return 0 if ends[axis][first] <= 0 <= ends[axis][stop] else min(a, b), max(a, b)

                    # rest[axis]: what the axes after it add while they are uncut.
                    rest = [reach(axis, 0, len(lines[axis])-1) for axis in (1, 2)]
                    rest = tuple(map(add, *rest)), rest[1], (0, 0)
                    table = (inner, outer)+tuple(q for rows in (ends, squares, rest) for row in rows for q in row)
                    setup.keep(table)
                    # Funds the walk's sums, each of a few of these: walked for up to three axes, and one split's own.
                    setup.stack.enter_context(V._work(table, arena.resource, convert_values=False))
                del low, high       # not held while the walk waits

        def visit(poly, axis, first, stop, walked):
            """walked: the axes before this one in the block's least and greatest squared radius, or () without a layer."""
            if not poly:
                return
            if axis == 3:
                with _scratch(arena) as leaf:
                    if kernel._volume(poly, leaf) > 0:
                        if whole_cell:
                            tile = voxel
                        else:
                            tile = V.CartesianCell(
                                tuple(lines[j][indices[j]] for j in range(3)),
                                tuple(lines[j][indices[j]+1] for j in range(3)),
                                voxel.origin_m, voxel.basis, budget=arena.resource)
                        yield tile, poly
                return
            if stop-first == 1:
                indices[axis] = first
                if walked and axis < 2:
                    walked = tuple(map(add, walked, reach(axis, first, stop)))
                yield from visit(poly, axis+1, 0, len(lines[axis+1])-1 if axis < 2 else 0, walked)
                return
            middle = (first+stop)//2
            below = above = True
            with V._work(normals[axis]+(lines[axis][middle], offsets[axis]), arena.resource, convert_values=False):
                plane = normals[axis]+(ends[axis][middle] if walked else lines[axis][middle]+offsets[axis],)
                if walked:
                    low, high = map(add, walked, rest[axis])
                    below, above = (low+a < outer and high+b > inner
                                    for a, b in (reach(axis, first, middle), reach(axis, middle, stop)))
                    del low, high       # not held by the splits that wait for their halves
                    if not below:
                        plane = tuple(-q for q in plane)
            # One pass gives both children when both are needed, so the right one stays charged while the left is walked:
            # at most one polyhedron per level. Parent prefixes are reused; no unbounded tile cache is retained.
            with _scratch(arena) as branch:
                try:
                    left = right = ()
                    if below and above:
                        right, left = kernel._split(poly, kernel._plane(plane), branch)
                    elif below:
                        left = kernel._clip(poly, kernel._plane(plane), branch)
                    elif above:
                        right = kernel._clip(poly, kernel._plane(plane), branch)
                    yield from visit(left, axis, first, middle, walked)
                    left = None
                    yield from visit(right, axis, middle, stop, walked)
                finally:
                    left = right = None     # native values go before their charge, also on close or failure

        yield from visit(angular_poly, 0, 0, len(lines[0])-1, () if layer is None else (0, 0))
