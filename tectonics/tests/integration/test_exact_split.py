"""One split in place of two mirror clips (wave 5-6 unit T-4).

`_outside_holes` used to clip each part by the negated plane and then by the plane. It now calls `K._split` once.
In both kernels, over the clip test's generated solids (boxes cut by random planes, and named cuts through a vertex,
an edge, a face, or missing on either side) used as holes, the new partition must equal the two-clip partition
rebuilt here: the same parts (faces, vertex order, admission rows), volumes, arena work units, retained bytes and a
peak reservation no larger. Either half must stay intact when the other is dropped first (shared crossing points).

`clipped_tiles` cut each block of tiles twice as well. Its polyhedra and work units must equal those of two clips, and its
tiles, their order and their volumes those of the solid cut to each tile of the grid by itself. Given a radial layer, it
must return the same tiles without those whose own radial bounds miss the layer.
"""
from fractions import Fraction as Q
import gc
from itertools import islice, pairwise, product
import random
import unittest
from unittest import mock

from atlas_tectonics._exact_runtime import BACKEND
from atlas_shared.execution import budgets as R
from atlas_tectonics.integration.geometry import poly_tiles as T, volume as V, volume_bounds as B


def described(result):
    if not result:
        return ('empty',)
    if not hasattr(result, 'info'):
        return ('poly', tuple(result))
    return ('poly', tuple(result), result.points, tuple(sorted(result.info.items())),
            result.bits, result.quarters, result.extra, result.unpaid)


def negated(K, plane):
    return K._plane(tuple(-v for v in getattr(plane, 'source', plane)))


def two_clips(K, poly, holes, arena):
    """`_outside_holes` as it was before T-4."""
    parts = [poly]
    for hole_planes in holes:
        remaining = []
        for part in parts:
            inside = part
            for plane in hole_planes:
                outside = K._clip(inside, negated(K, plane), arena)
                if outside:
                    remaining.append(outside)
                inside = K._clip(inside, plane, arena)
                if not inside:
                    break
        parts = remaining
        if not parts:
            break
    return parts


def run(K, cell, holes, partition):
    budget = R.WorkBudget(1 << 36)
    with B._Arena(budget) as arena:
        try:
            poly = K._owned_box(cell, arena)
            parts = partition(K, poly, [[K._plane(p) for p in hole] for hole in holes], arena)
            outcome = [described(p) for p in parts], [K._volume(p, arena) for p in parts]
        except Exception as error:
            outcome = ('refused', type(error).__name__, str(error))
        return outcome, arena.work_units, budget.reserved_bytes, budget.peak_reserved_bytes


def cases(rng, count=200):
    unit = V.CartesianCell((-1, -1, -1), (1, 1, 1))
    named = [[(Q(1), Q(1), Q(1), Q(3))], [(Q(1), Q(1), Q(0), Q(0))], [(Q(1), Q(1), Q(0), Q(2))],
             [(Q(1), Q(0), Q(0), Q(0)), (Q(0), Q(1), Q(0), Q(0))], [(Q(1), Q(0), Q(0), Q(1))],
             [(Q(1), Q(2), Q(3), Q(7))], [(Q(1), Q(2), Q(3), Q(-7))], [(Q(0), Q(0), Q(0), Q(1))],
             [(Q(0), Q(0), Q(0), Q(-1))], [(Q(0), Q(0), Q(0), Q(0))],
             [(Q(1), Q(1), Q(1), Q(-1)), (Q(-1), Q(0), Q(0), Q(1)), (Q(0), Q(-1), Q(0), Q(1)),
              (Q(0), Q(0), Q(-1), Q(1)), (Q(1), Q(1), Q(1), Q(-2)), (Q(1), Q(0), Q(0), Q(-1, 2))]]
    yield unit, named
    for hole in named:
        yield unit, [hole]
    for _ in range(count):
        lo = tuple(Q(rng.randint(-9, 0), rng.randint(1, 4)) for _ in range(3))
        cell = V.CartesianCell(lo, tuple(x+Q(rng.randint(1, 9), rng.randint(1, 4)) for x in lo))
        yield cell, [[tuple(Q(rng.randint(-6, 6), rng.randint(1, 5)) for _ in range(4))
                      for _ in range(rng.randint(1, 6))] for _ in range(rng.randint(1, 3))]


def kernels():
    yield 'python', B._python
    if BACKEND == 'gmpy2':
        from atlas_tectonics.integration.geometry import exact_gmp
        yield 'gmp', exact_gmp


class SplitTests(unittest.TestCase):
    def test_split_equals_two_clips(self):
        for name, K in kernels():
            for n, (cell, holes) in enumerate(cases(random.Random(20261127))):
                with self.subTest(kernel=name, case=n):
                    old = run(K, cell, holes, two_clips)
                    new = run(K, cell, holes, lambda K, *a: B._outside_holes(*a, K))
                    self.assertEqual(new[:3], old[:3])
                    self.assertLessEqual(new[3], old[3])

    def test_either_half_survives_the_other(self):
        cell = V.CartesianCell((-1, -1, -1), (1, 1, 1))
        plane = (Q(1), Q(2), Q(3), Q(1, 2))
        for name, K in kernels():
            for keep in (0, 1):
                with self.subTest(kernel=name, keep=keep), B._Arena(R.WorkBudget(1 << 36)) as arena:
                    halves = list(K._split(K._owned_box(cell, arena), K._plane(plane), arena))
                    expected = described(halves[keep])
                    del halves[1-keep]
                    gc.collect()
                    self.assertEqual(described(halves[0]), expected)
                    self.assertGreater(K._volume(halves[0], arena), 0)

    def walk(self, K, cell, lines, solid, layer=None, size=1 << 36, count=None):
        """The first tiles (all by default), the work and the peak booking. The walk must leave nothing booked."""
        budget = R.WorkBudget(size, max_predicate_work_units=1 << 40)      # work is counted apart from memory
        with B._Arena(budget) as arena:
            poly = K._owned_box(cell, arena)
            for plane in solid:
                poly = K._clip(poly, K._plane(plane), arena)
            held = budget.reserved_bytes
            tiles = T.clipped_tiles(cell, poly, shared_lines=lines, arena=arena, kernel=K, layer=layer)
            try:
                seen = []
                for tile, part in islice(tiles, count):
                    self.assertEqual(tile is cell, all(len(axis) == 2 for axis in lines))
                    with B._Arena(R.WorkBudget(1 << 36)) as apart:
                        seen.append((tile.lower_m, tile.upper_m, K._volume_exact(part, apart),
                                     described(part), getattr(part, 'clean', None)))
            finally:
                tiles.close()
                self.assertEqual(budget.reserved_bytes, held)
            return seen, arena.work_units, budget.peak_reserved_bytes

    def test_tiles_equal_two_clips(self):
        turned = V.CartesianCell((-2, -1, 0), (3, 2, 4), (Q(1, 3), 0, -1),
                                 ((Q(3, 5), Q(-4, 5), 0), (Q(4, 5), Q(3, 5), 0), (0, 0, 1)))
        # Knots on, inside and outside the cell, unevenly spaced.
        lines = ((-9, -2, -1, Q(1, 7), 2, 3), (-1, Q(1, 2), 2, 5), (0, 1, Q(3, 2), 2, 3, 4))

        solid = (Q(1), Q(2), Q(3), Q(4)), (Q(-1), Q(1), Q(-1), Q(1, 2))

        def one_by_one(K):
            """(lower, upper, volume) of each tile that holds part of the solid."""
            found = []
            inside = [[q for q in axis if a <= q <= b]
                      for axis, a, b in zip(lines, turned.lower_m, turned.upper_m, strict=True)]
            for ends in product(*map(pairwise, inside)):
                lower, upper = zip(*ends, strict=True)
                with B._Arena(R.WorkBudget(1 << 36)) as arena:
                    poly = K._owned_box(V.CartesianCell(lower, upper, turned.origin_m, turned.basis), arena)
                    for plane in solid:
                        poly = K._clip(poly, K._plane(plane), arena)
                    if volume := K._volume_exact(poly, arena):
                        found.append((lower, upper, volume))
                    poly = None
            return found

        def walk(K, **options):
            return self.walk(K, turned, lines, solid, **options)

        for name, K in kernels():
            with self.subTest(kernel=name):
                tiles, work, peak = walk(K)
                self.assertGreater(len(tiles), 10)
                self.assertEqual([tile[:3] for tile in tiles], one_by_one(K))
                self.assertEqual(walk(K, count=1)[0], tiles[:1])        # closed after one tile
                with self.assertRaises(R.MemoryLimitError):
                    walk(K, size=peak-1)
                with mock.patch.object(K, '_split', lambda poly, plane, arena: (
                        K._clip(poly, negated(K, plane), arena), K._clip(poly, plane, arena))):
                    self.assertEqual(walk(K)[:2], (tiles, work))

    def test_a_layer_leaves_out_only_the_tiles_that_miss_it(self):
        turn = (Q(3, 5), Q(-4, 5), 0), (Q(4, 5), Q(3, 5), 0), (0, 0, 1)
        mirror = (Q(3, 5), Q(4, 5), 0), (Q(4, 5), Q(-3, 5), 0), (0, 0, 1)
        plain = (1, 0, 0), (0, 1, 0), (0, 0, 1)
        around = (-4, -1, 1, Q(5, 2), 5), (-3, 0, 2, 4), (-5, -2, Q(1, 2), 3)
        corner = (0, 2, 3, 6, 8), (0, 1, 2), (0, 2, 3, 6)
        ahead = (2, 3, 4, 5), (-1, 1), (1, 2, 3)
        oblique = [(Q(1), Q(2), Q(3), Q(4))]
        # origin, basis, grid lines, solid, inner and outer radius, whether some and whether all tiles miss the layer
        cases = dict(
            turned=((Q(1, 3), 0, -1), turn, around, oblique, 2, 4, True, False),
            mirrored=((Q(-1, 3), 1, 2), mirror, around, oblique, 2, 3, True, False),
            full_ball=((0, 0, 0), turn, around, oblique, 0, 3, True, False),
            touching=((0, 0, 0), plain, corner, [], 3, 6, True, False),     # corner (2, 1, 2) and face x = 6
            one_axis_around_zero=((0, 0, 0), plain, ahead, [], 3, 4, True, False),
            no_thickness=((0, 0, 0), plain, corner, [], 3, 3, True, False),
            inside=((0, 0, 0), plain, ahead, [], 1, 9, False, False),
            outside=((0, 0, 0), plain, ahead, [], 1, 2, True, True),
            hollow=((0, 0, 0), plain, ahead, [], 9, 10, True, True),
            one_tile=((0, 0, 0), plain, ((2, 5), (-1, 1), (-2, 1)), [], 3, 4, False, False),
            one_tile_missed=((0, 0, 0), plain, ((2, 5), (-1, 1), (-2, 1)), [], 1, 2, True, True))
        for name, K in kernels():
            for case, (origin, basis, lines, solid, inner, outer, some, every) in cases.items():
                with self.subTest(kernel=name, case=case):
                    cell = V.CartesianCell(*zip(*((axis[0], axis[-1]) for axis in lines), strict=True), origin, basis)
                    layer = V.RadialLayer(outer, 0, outer-inner)
                    tiles, work, _ = self.walk(K, cell, lines, solid)
                    kept = []
                    for tile in tiles:
                        low, high = V.CartesianCell(*tile[:2], origin, basis)._radial_bounds()
                        if low < outer**2 and high > inner**2:
                            kept.append(tile)
                    self.assertEqual((len(kept) < len(tiles), not kept), (some, every))
                    found, less, peak = self.walk(K, cell, lines, solid, layer)
                    self.assertEqual(found, kept)
                    if some:
                        self.assertLess(less, work)     # what misses the layer is dropped before it is cut or measured
                    if kept:
                        self.assertEqual(self.walk(K, cell, lines, solid, layer, count=1)[0], kept[:1])
                        with self.assertRaises(R.MemoryLimitError):
                            self.walk(K, cell, lines, solid, layer, size=peak-1)


if __name__ == '__main__':
    unittest.main()
