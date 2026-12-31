import math
import unittest
from unittest.mock import patch

import numpy as np

from atlas_tectonics._private.integration.heat import contact_cells, contact_field, contact_layer, contact_tiles
from atlas_tectonics._private.integration.heat.contact_layer import COUNT, NODES, REACH, WIDTHS, _EDGES
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q

OUTER, REACH = 6371000., float(REACH)
AXIS, AWAY, INTO = np.array([0., 0, 1]), np.array([.6, .8, 0]), np.array([.8, -.6, 0])
CORNERS = [(0, 0, 0), (0, 0, 1), (0, 1, 1), (0, 1, 0), (1, 0, 0), (1, 0, 1), (1, 1, 1), (1, 1, 0)]
SIDES = [((0, 1, 2, 3), -1), ((4, 5, 6, 7), 1), ((0, 1, 5, 4), 1), ((3, 2, 6, 7), -1), ((0, 3, 7, 4), -1), ((1, 2, 6, 5), 1)]


def layer(mean, slope=0., rise=0, hump=0.):
    """A record whose layers hold ``mean(speed share)`` K, plus towards the right ``slope`` K over the width of each
    element, ``rise`` K from one element to the next and a hump of ``hump`` K in the middle of each."""
    return dict(ring=[_enc(5700000), _enc(int(OUTER))], profiles=[[
        [_enc(contact_layer.Q(mean(float(node))+rise*i)*width), [-slope/2, hump, slope/2], _enc(1)] for i, width in enumerate(WIDTHS)]
        for node in NODES])


def block(cell, depth, out, along, tilt=0.):
    """The six faces of a block, in m into the plate, away from the axis and along it. ``tilt`` slants its far side."""
    points = [(out[j]*AWAY+(depth[i]+(tilt*(out[j]-out[0]) if i else 0))*INTO+along[k]*AXIS) for i, j, k in CORNERS]
    faces = []
    for corners, _ in SIDES:
        ring = np.array([points[c] for c in corners])
        normal = np.cross(ring[1]-ring[0], ring[2]-ring[0])
        faces.append((ring, [(cell, 1 if normal@(ring.mean(0)-np.mean(points, 0)) > 0 else -1)]))
    return faces


INNER = 5711000.


def solid(*limits, size=2e7):
    """A cube round the planet cut by half spaces, given as (outward normal, offset in m)."""
    points = np.array([[x, y, z] for x, y, z in CORNERS])*2*size-size
    rings = [[*c] if sign < 0 else [*c][::-1] for c, sign in (((0, 1, 2, 3), -1), ((4, 5, 6, 7), 1), ((0, 1, 5, 4), 1),
                                                              ((3, 2, 6, 7), -1), ((0, 3, 7, 4), -1), ((1, 2, 6, 5), 1))]
    planes = []
    for i, ring in enumerate(rings):
        normal = np.cross(points[ring[1]]-points[ring[0]], points[ring[2]]-points[ring[0]])
        normal /= np.linalg.norm(normal)
        if normal@points[ring[0]] < 0:
            rings[i], normal = ring[::-1], -normal
        planes.append((normal, size))
    whole = contact_cells.Solid(points, rings, planes)
    for normal, limit in limits:
        normal = np.asarray(normal, float)
        whole = contact_cells.cut(whole, normal/np.linalg.norm(normal), limit/np.linalg.norm(normal))
    return whole


def slab(depth, out, along, *more):
    """Limits of a block in m into the plate, away from the axis and along it."""
    return [(INTO, depth[1]), (-INTO, -depth[0]), (AWAY, out[1]), (-AWAY, -out[0]), (AXIS, along[1]), (-AXIS, -along[0]), *more]


def inside(limits, value, first, second, spread, count, inner=INNER, outer=OUTER):
    """The integral of ``value(x)`` over the shell's part within the limits, and how far that is off at most, straight from
    the limits: along rays from the planet's centre, whose directions are even in the plane that touches the unit sphere
    where ``first`` x ``second`` leaves it. ``spread`` holds the two ranges in that plane."""
    top, (nodes, by) = np.cross(first, second), np.polynomial.legendre.leggauss(12)
    totals = []
    for n in (count, count//2):
        a, b = (lo+(np.arange(n)+.5)/n*(hi-lo) for lo, hi in spread)
        total, cell = 0., (spread[0][1]-spread[0][0])*(spread[1][1]-spread[1][0])/n**2
        for part in np.array_split(a, max(n//25, 1)):
            u, v = (w.ravel() for w in np.meshgrid(part, b, indexing='ij'))
            ray = top+u[:, None]*first+v[:, None]*second
            size = np.linalg.norm(ray, axis=1)
            ray /= size[:, None]
            low, high = np.full(len(u), inner), np.full(len(u), outer)
            for normal, limit in limits:
                slope = ray@np.asarray(normal, float)
                with np.errstate(divide='ignore', invalid='ignore'):
                    at = limit/slope
                high = np.where(slope > 0, np.minimum(high, at), high)
                low = np.where(slope < 0, np.maximum(low, at), low)
                high = np.where((slope == 0) & (limit < 0), low, high)
            kept = high > low
            low, long = low[kept], (high-low)[kept]
            r = low[:, None]+long[:, None]*(nodes+1)/2
            held = value(ray[kept][:, None]*r[..., None])*r**2
            total += float((held@by*long/2/size[kept]**3).sum())*cell
        totals.append(total)
    return totals[0], abs(totals[0]-totals[1])


def left_out(kind, age, travel, turn, ring, drift=0.):
    """`contact_cells.left_out` for one face, and the same limit added up here at very many points of it and, where the
    contact drifts over the face, at many times. The face is given as (depth, out, along) of three corners."""
    record = dict(kind=kind, age=age, travel_m=_enc(contact_layer.Q(travel)), ring=[_enc(5700000), _enc(int(OUTER))])
    a, b, c = (d*INTO+o*AWAY+z*AXIS for d, o, z in ring)
    found = contact_cells.left_out(record, INTO, turn*AXIS, drift*AXIS, [np.array([a, b, c])])[0]
    u, v = (w.ravel()/600 for w in np.meshgrid(np.arange(600)+.5, np.arange(600)+.5))
    u, v = np.where(u+v < 1, u, 1-u), np.where(u+v < 1, v, 1-v)
    points, normal = a+u[:, None]*(b-a)+v[:, None]*(c-a), np.cross(b-a, c-a)/2
    speed = np.abs(np.cross(turn*AXIS, points)@normal)
    gone = travel/2*np.hypot(points@INTO, points@AWAY)/OUTER if kind == 'ridge' else 0
    back, total = np.cross(drift*AXIS, points)@INTO, 0.         # how much farther away the contact was at the start
    times = (np.arange(40)+.5)/40 if drift else [1.]
    for time in times:
        wide = math.sqrt(4*float(contact_layer.DIFFUSED)*(age-1+time))
        limit = np.vectorize(math.erfc)(np.maximum((points@INTO+back*(1-time)-gone)/wide, 0))
        total += (speed*np.minimum(1, contact_cells.WAYS*limit)).mean()/len(times)
    return found, total


def heat(record, right, *blocks):
    return contact_cells.heat([record], right, AWAY, INTO, [face for faces in blocks for face in faces])[0]


class Cells(unittest.TestCase):
    def test_heat_left_out_is_never_less_than_its_limit_and_little_more(self):
        top = [(0, 6e6, 0), (150000, 6e6, 0), (0, 6e6, 150000)]
        for kind, age, travel, turn, ring in (
                ('trench', 333, 22600, 7e-6, top), ('trench', 2, 136, 7e-6, top[::-1]), ('ridge', 333, 22600, 7e-6, top),
                ('ridge', 333, 22600, 1e-5, [(0, 0, 6e6), (6e6, 3e5, 0), (3e5, 6e5, 5.5e6)]),       # as far as the axis
                ('trench', 333, 22600, -7e-6, [(20000, 6e6, 0), (150000, 6e6, 0), (20000, 6e6, 150000)])):
            with self.subTest(kind=kind, age=age, ring=ring):
                found, exact = left_out(kind, age, travel, turn, ring)
                self.assertGreater(found, exact*.999)
                self.assertLess(found, exact*(2 if ring[0][1] == 0 else 1.6))

    def test_a_far_face_counts_for_more_than_nothing(self):
        self.assertGreater(left_out('trench', 1, 68, 7e-6, [(9e5, 6e6, 0), (9e5+3000, 6e6, 0), (9e5, 6e6, 3000)])[0], 0)

    def test_a_contact_that_moves_away_counts_from_where_it_was(self):
        near = [(0, 6e6, 0), (3000, 6e6, 0), (0, 6e6, 3000)]
        for drift in (5e-5, -5e-5):                             # 300 m, about the width of a new layer
            found, exact = left_out('trench', 1, 68, 7e-6, near, drift)
            self.assertGreater(found, exact)
            # On sloping faces, through which rock flows at one speed: 1 km away counts as 700 m.
            far, nearer = ([(d+by, 6e6+d, z) for d, z in ((1000, 0), (4000, 0), (1000, 3000))] for by in (0, -300))
            self.assertAlmostEqual(left_out('trench', 1, 68, 7e-6, far, drift)[0]/left_out('trench', 1, 68, 7e-6, nearer)[0], 1, 1)
            # Speed through the face grows with absolute depth. The 300 m strip adds 3*(300/width)^2
            # times the original triangle's flux, even when the entire triangle is narrower than the strip.
            for width in (600, 100):
                ring = [(0, 6e6, 0), (width, 6e6, 0), (0, 6e6, 600)]
                found = left_out('trench', 333, 22600, 7e-6, ring, drift)[0]
                flux = 7e-6*600*(width**2/6+300**2/2)
                self.assertAlmostEqual(found/flux, 1, delta=.06)

    def test_swept_strip_stays_on_the_tilted_face(self):
        # On out = R + depth, flux per radian per unit depth and height is R + 2*depth.
        # The 300 m sweep is measured in depth, not distance along the slope.
        radius, width, height, sweep = 6e6, 100., 600., 300.
        ring = np.array([d*INTO+(radius+d)*AWAY+z*AXIS
                         for d, z in ((0, 0), (width, 0), (width, height), (0, height))])
        flux = 7e-6*height*(radius*(width+sweep)+width**2-sweep**2)
        found = contact_cells.left_out(dict(kind='trench', age=333), INTO, 7e-6*AXIS, sweep/radius*AXIS, [ring])[0]
        self.assertAlmostEqual(found/flux, 1, delta=.001)

    def test_a_slanted_strip_reaches_as_far_as_the_contact_swept(self):
        radius, turn, slope = 6e6, 1e-2, INTO-10*AWAY
        ring = np.array([radius*AWAY+d*slope+z*AXIS for d, z in ((0, 0), (100, 0), (100, 600), (0, 600))])
        run = lambda angle: contact_cells.left_out(dict(kind='trench', age=333), INTO, 7e-6*AXIS, angle*AXIS, [ring])
        with patch.object(contact_cells, '_triangles', wraps=contact_cells._triangles) as cut:
            run(turn)
        far = min((strip@INTO).min() for strip in cut.call_args.args[0])
        self.assertAlmostEqual(far/(-radius*math.tan(turn)/(1-10*math.tan(turn))), 1, 9)
        self.assertGreater(-far, radius*turn*(1+4*turn))
        for angle in (.11, 1.6):
            with self.assertRaises(contact_cells.StripDomainRefused):
                run(angle)

    def test_what_comes_back_is_told_from_what_leaves(self):
        # A plane at a fixed AWAY: rock passes it at turn times the depth, so one way beyond the contact and the other before.
        plane = lambda a, b: np.array([d*INTO+6e6*AWAY+z*AXIS for d, z in ((a, 0), (b, 0), (b, 1000), (a, 1000))])
        run = lambda ring, drift=0., out=1, turn=7e-6: contact_cells.left_out(
            dict(kind='trench', age=333), INTO, turn*AXIS, drift*AXIS, [ring], out)
        beyond = plane(0, 200)
        way = 1 if contact_cells.carried_with_error(7e-6*AXIS, beyond)[0] > 0 else -1
        for turn, out in ((7e-6, way), (-7e-6, -way)):
            both, back = run(beyond, out=out, turn=turn)
            self.assertAlmostEqual(both/(7e-6*200**2/2*1000), 1, 1)
            self.assertLess(back, .02*both)                     # what rounding could hide in many small pieces
            self.assertEqual(run(beyond, out=-out, turn=turn), (both, both))
        # The edge was 300 m further back at some time, where rock passes the other way.
        both, back = run(beyond, drift=5e-5, out=way)
        self.assertAlmostEqual(back/(7e-6*300**2/2*1000), 1, 1)
        self.assertGreater(both, run(beyond, out=way)[0]+.99*back)
        both, back = run(plane(-100, 100), out=way)
        self.assertAlmostEqual(both/back, 2, delta=.1)

    def test_the_rock_through_a_face(self):
        ring = np.array([d*INTO+o*AWAY+z*AXIS for d, o, z in [(0, 6e6, 0), (3000, 6e6, 0), (3000, 6e6, 2000), (0, 6e6, 2000)]])
        self.assertAlmostEqual(abs(contact_cells.carried_with_error(1e-5*AXIS, ring)[0])/(1e-5*1500*3000*2000), 1, 12)

    def test_nothing_is_left_out_far_from_the_contact_or_through_a_face_that_rock_runs_along(self):
        far = [(300000, 6e6, 0), (450000, 6e6, 0), (300000, 6e6, 150000)]
        self.assertLess(left_out('trench', 333, 22600, 7e-6, far)[0], 1e-100)
        along = left_out('trench', 333, 22600, 7e-6, [(0, 6e6, 0), (150000, 6e6, 0), (0, 6.1e6, 0)])[0]
        self.assertGreater(along, 0)                            # rounding could hide a little
        self.assertLess(along, 1e-6*3e11)

    def test_a_cell_inside_a_uniform_layer_holds_it_over_its_whole_volume(self):
        for right in (False, True):
            for tilt in (0., .003):
                with self.subTest(right=right, tilt=tilt):
                    size = (150000, 150000)
                    volume = (30000*size[0]+tilt*size[0]**2/2)*size[1]
                    found = heat(layer(lambda s: 40), right, block('a', (5000, 35000), (6e6, 6.15e6), (0, size[1]), tilt))
                    self.assertAlmostEqual(found['a']/(40*volume), 1, 12)

    def test_the_layer_ends_at_its_reach(self):
        # Depth follows the turning rock, so the layer ends on an arc: 44.3 km along it is 0.35 m less straight across.
        # The last block is close to the contact's plane but 200 degrees round the axis from it.
        near, far, round_ = heat(layer(lambda s: 40), True, block('a', (0, 1e5), (6e6, 6.1e6), (0, 1e5)),
                                 block('b', (1e5, 2e5), (6e6, 6.1e6), (0, 1e5)),
                                 block('c', (-2e4, -1e4), (-4e4, -3e4), (0, 1e5))).values()
        middle = 6.05e6
        self.assertAlmostEqual(near/(40*1e10*middle*math.sin(REACH/middle)), 1, 8)
        self.assertEqual((far, round_), (0, 0))

    def test_each_place_has_the_layer_of_its_own_speed(self):
        record, a, b = layer(lambda s: 100*s**3), 5.9e6/OUTER, 6.2e6/OUTER
        found = heat(record, True, block('a', (100, 1100), (5.9e6, 6.2e6), (0, 1e5)))['a']
        self.assertAlmostEqual(found/(100*1e8*OUTER*(b**4-a**4)/4), 1, 7)

    def test_the_layer_is_read_from_the_contact_outwards_on_both_sides(self):
        width = float(WIDTHS[COUNT])
        # Element i holds i K on average and rises by 12 K. The block is the half nearest the contact of the first one.
        for right, nearest in ((True, 40-3), (False, 39+3)):
            with self.subTest(right=right):
                found = heat(layer(lambda s: 0, slope=12., rise=1), right, block('a', (0, width/2), (6e6, 6.1e6), (0, 1e5)))
                self.assertAlmostEqual(found['a']/(nearest*width/2*1e10), 1, 7)

    def test_the_curve_within_an_element_counts(self):
        # A hump h over the ends of an element is 4h(z - z^2) - 2h/3 about its mean: -h/16 widths over the first quarter.
        width = float(WIDTHS[COUNT])
        for right in (True, False):
            with self.subTest(right=right):
                found = heat(layer(lambda s: 10, hump=16.), right, block('a', (0, width/4), (6e6, 6.1e6), (0, 1e5)))
                self.assertAlmostEqual(found['a']/((10/4-1)*width*1e10), 1, 7)

    def test_rock_beyond_the_axis_is_as_deep_as_its_way_round(self):
        # A 40 K layer over a small block with the axis in the middle of its side: all of it is within reach. Three points
        # a side are 0.2% out here, where the depth curves most.
        found = heat(layer(lambda s: 40), True, block('a', (0, 1000), (-1000, 1000), (0, 1000)))
        self.assertAlmostEqual(found['a']/(40*2e9), 1, delta=.003)

    def test_neighbours_share_a_face_and_add_up(self):
        record = layer(lambda s: 100*s, slope=5.)
        one = heat(record, True, block('a', (0, 60000), (6e6, 6.15e6), (0, 1e5)))['a']
        first, second = block('a', (0, 700), (6e6, 6.15e6), (0, 1e5), .02), block('b', (700, 60000), (6e6, 6.15e6), (0, 1e5))
        ring, (owner,) = first[1]
        second[0] = ring, [owner, ('b', -owner[1])]
        top = second[2][0], second[3][0]
        for face, sides in zip((2, 3), top, strict=True):
            sides[:2] = first[face][0][2:][::-1]
        for face in (4, 5):
            second[face][0][:2] = first[face][0][2:][::-1]
        two = heat(record, True, first[:1], first[2:], second)
        self.assertGreater(min(two.values()), 0)
        self.assertAlmostEqual(sum(two.values())/one, 1, 12)


class Rims(unittest.TestCase):
    """Cells whose top and bottom are the planet's spheres."""

    def rounded(self, *limits, reach=REACH, contacts=((INTO, AWAY),)):
        return contact_cells.rounded(solid(*limits), contacts, INNER, OUTER, reach)

    def area(self, found):
        """Twice the area vectors of the faces, by face."""
        return [sign*np.cross(ring[1:-1]-ring[0], ring[2:]-ring[0]).sum(0) for ring, sign in found.faces]

    def test_a_cut_solid_stays_closed(self):
        found = solid((AWAY, 3e6), (AWAY+INTO, 2e6), (AWAY-.3*AXIS, 1e6))
        used = {}
        for ring in found.rings:
            for a, b in zip(ring, ring[1:]+ring[:1], strict=True):
                used[a, b] = used.get((a, b), 0)+1
        self.assertEqual(set(used.values()), {1})
        self.assertEqual({(b, a) for a, b in used}, set(used))
        for ring, (normal, limit) in zip(found.rings, found.planes, strict=True):
            self.assertLess(np.abs(found.points[ring]@normal-limit).max(), 1e-7)
            self.assertLess((found.points[np.concatenate(found.rings)]@normal).max(), limit+1e-7)

    def test_every_arc_starts_where_another_ends(self):
        # So each sphere's rim closes: with a corner cut, a face past the rim and one that never meets the inner sphere.
        found = self.rounded(*slab((0, 9e4), (5.6e6, 7e6), (0, 1e5), (INTO+AXIS, 1.2e5), (AWAY+20*INTO, 7.5e6)))
        for sphere in (INNER, OUTER):
            starts, ends = [], []
            for disc in found.discs:
                if disc.sphere == sphere:
                    for (corners, arc), (after, _) in zip(disc.path, disc.path[1:]+disc.path[:1], strict=True):
                        if arc:
                            starts.append(tuple(corners[-1]))
                            ends.append(tuple(after[0]))
            self.assertGreater(len(starts), 3)
            self.assertEqual(sorted(starts), sorted(ends))

    def test_chords_keep_the_area_of_a_whole_disc(self):
        # A face with a hole where the inner sphere reaches it, and no edge near either. A face beyond the globe has none.
        found = self.rounded((-INTO, -3000), (INTO, 7e6))
        self.assertEqual([disc.sphere for disc in found.discs], [OUTER, INNER])
        exact = math.pi*(OUTER**2-3000**2), math.pi*(INNER**2-3000**2)
        for area, sign, disc in zip(self.area(found), (1, -1), exact, strict=True):
            self.assertAlmostEqual(-sign*float(area@INTO)/2/disc, 1, 13)

    def test_a_hidden_dip_below_the_inner_sphere_comes_off(self):
        # All corners of the floor lie above the inner sphere, and its middle below.
        found = self.rounded((-AWAY, -(INNER-10)), (AWAY, 7e6), (INTO, 2e4), (-INTO, 2e4), (AXIS, 2e4), (-AXIS, 2e4))
        floor = [disc for disc in found.discs if disc.normal@AWAY < -.99]
        self.assertEqual([disc.sphere for disc in floor], [OUTER, INNER])
        self.assertEqual(floor[1].path[0][1][1], 2*math.pi)
        self.assertAlmostEqual(floor[1].radius, math.sqrt(INNER**2-(INNER-10)**2), 6)

    def test_a_nearly_whole_disc_keeps_its_long_arc(self):
        # An edge takes 5e-7 rad off a rim, and one that only touches it nothing.
        whole = (-INTO, -3000), (INTO, 7e6)
        radius = math.sqrt(OUTER**2-3000**2)
        found = self.rounded(*whole, (AWAY, radius*math.cos(2.5e-7)))
        (_, arc), = found.discs[0].path
        self.assertAlmostEqual((2*math.pi-arc[1])/5e-7, 1, 1)
        self.assertIsNone(self.rounded(*whole, (AWAY, radius)))                             # nobody can tell
        self.assertEqual(self.rounded(*whole, (AWAY, radius+1e-3)).discs[0].path[0][1][1], 2*math.pi)

    def test_a_circle_past_a_face_s_corner_is_empty(self):
        # The face x = 0 comes no nearer than 5.8e6 m to the axis: nothing of it lies in the inner sphere.
        found = self.rounded(*slab((0, 9e4), (5.8e6, 7e6), (0, 1e5)))
        self.assertEqual({disc.sphere for disc in found.discs}, {OUTER})

    def test_the_inner_plane_lies_below_the_whole_rim(self):
        # The rim runs through the lowest point between its corners.
        found = self.rounded(*slab((0, 9e4), (5e6, 7e6), (-2e6, 2e6)))
        down, limit = found.solid.planes[-1]
        lowest = min((-disc.at(np.linspace(start, start+turn, 20001))@down).min() for disc in found.discs
                     for _, arc in disc.path if arc for start, turn, *_ in [arc])
        self.assertAlmostEqual(lowest+limit, .001, 5)
        self.assertTrue(((found.solid.points[found.solid.rings[-1]]**2).sum(1) < INNER**2).all())

    def test_one_that_misses_the_inner_sphere_needs_no_plane(self):
        found = self.rounded(*slab((0, 9e4), (6e6, 7e6), (0, 1e5)))
        self.assertEqual(len(found.solid.rings), 6)

    def test_chords_are_short_only_in_reach(self):
        limits = slab((0, 9e5), (5.6e6, 7e6), (0, 1e6))
        near, far = self.rounded(*limits).chords, self.rounded(*limits, contacts=((-INTO, -AWAY),)).chords
        depth, length = (np.abs((near[:, 3:6]-near[:, :3])@w) if w is INTO else np.linalg.norm(near[:, 3:6]-near[:, :3], axis=1)
                         for w in (INTO, None))
        within = np.maximum(near[:, :3]@INTO, near[:, 3:6]@INTO) < REACH+1
        self.assertLess(depth[within].max(), 2000.001)
        self.assertLess(length[within].max(), 10000.001)
        self.assertGreater(length[~within].max(), 1e5)
        self.assertLess(length.max(), 200000.001)
        self.assertLessEqual(near[:, 6].max(), .1)
        self.assertEqual(len(far), 0)

    def test_a_cell_holds_its_part_of_the_layer(self):
        # Against the shell itself: rays from its centre, cut by the limits. A sloping side and one that is gone at the top.
        record = layer(lambda s: 100*s**2)
        limits = slab((0, 40000), (5.6e6, 7e6), (-1e5, 2e5), (INTO+.3*AXIS, 7e4), (AWAY+30*INTO, 7.2e6))
        found = self.rounded(*limits)
        flat = [(ring, [('a', sign)]) for ring, sign in found.faces]
        for right, share in ((True, 1.), (False, 1.)):
            held = contact_cells.heat([record], right, AWAY, INTO, flat)[0]['a']
            def value(x):
                radius = np.hypot(x@INTO, x@AWAY)
                return share*100*(radius/OUTER)**2
            exact, off = inside(limits, value, INTO, -AXIS, ((0, .0072), (-.036, .018)), 1200)
            self.assertLess(off, 1e-5*exact)
            self.assertLess(abs(held-exact), 2*off)

    def test_triangles_in_batches_give_the_same_sums(self):
        found = self.rounded(*slab((0, 9e5), (5.6e6, 7e6), (0, 1e6)))
        faces = [(ring, [('a', sign)]) for ring, sign in found.faces]
        self.assertGreater(sum(len(ring)-2 for ring, _ in faces), 200)
        whole = contact_cells.heat([layer(lambda s: 40.)], True, AWAY, INTO, faces)[0]
        with patch.object(contact_cells, '_BATCH', 7):
            self.assertEqual(contact_cells.heat([layer(lambda s: 40.)], True, AWAY, INTO, faces)[0], whole)


class Through(unittest.TestCase):
    RING = 5711000, 6371000

    def faces(self, lift=lambda i: 0.):
        """The half ring in six slices of 30 degrees and three rows, its rim corners ``lift`` m off the true radius."""
        at = lambda radius, i: radius*(math.cos(math.pi*(i/6-.5))*AWAY+math.sin(math.pi*(i/6-.5))*AXIS)
        found = {}
        for i in range(6):
            rows = [[at(5711000+lift(k), k), at(5.9e6, k), at(6.1e6, k), at(6371000-lift(k), k)] for k in (i, i+1)]
            for row in range(3):
                (a, b), (d, c) = rows[0][row:row+2], rows[1][row:row+2]
                found[i, row] = np.array([a, b, c, d][::1 if i % 2 else -1])
        return found

    def adds_up(self, faces, opening=None):
        record = dict(ring=[_enc(v) for v in self.RING], opening=opening and [_enc(v) for v in opening])
        exact = contact_layer.weights(contact_layer.moments(record))
        found = contact_cells.through(record, AWAY, AXIS, faces)
        for mine, whole in zip(map(sum, zip(*found.values(), strict=True)), exact, strict=True):
            self.assertAlmostEqual(float((mine-whole)/sum(exact)), 0, 9)
        return found

    def test_the_faces_add_up_to_the_true_ring_wherever_the_mesh_puts_its_rim(self):
        true, moved = (self.adds_up(self.faces(lift)) for lift in (lambda i: 0., lambda i: 1000.*(i*7 % 5-2)))
        for face, whole in true.items():
            self.assertAlmostEqual(float(sum(moved[face])/sum(whole)), 1, 12)

    def test_a_face_inside_the_ring_counts_as_it_is(self):
        faces = self.faces()
        found = self.adds_up(faces)
        for face in ((1, 1), (2, 1)):               # one listed each way round
            x, z = faces[face]@AWAY, faces[face]@AXIS
            turns = x*np.roll(z, -1)-np.roll(x, -1)*z
            self.assertAlmostEqual(float(sum(found[face]))/abs(sum(turns)/2), 1, 9)
            speed = float(sum(w*node for w, node in zip(found[face], NODES, strict=True)))*OUTER
            self.assertAlmostEqual(speed/abs(sum((x+np.roll(x, -1))*turns)/6), 1, 9)

    def around(self):
        """The outlines, x and z, of the four faces around an opening, and that opening."""
        near, far, half = 5853500, 6191000, 150000
        rim = [math.sqrt(radius**2-half**2) for radius in self.RING]
        above = [(0, 5711000), (0, 6371000), (rim[1], half), (far, half), (near, half), (rim[0], half)]
        flat = dict(above=above, below=[(x, -z) for x, z in above],
                    inner=[(rim[0], half), (near, half), (near, -half), (rim[0], -half)],
                    outer=[(far, half), (rim[1], half), (rim[1], -half), (far, -half)])
        return {name: np.array(rows, float).T[..., None] for name, rows in flat.items()}, (near, far, 2*half)

    def test_the_sides_of_the_opening_stay_straight(self):
        faces, opening = self.around()
        self.adds_up({name: x*AWAY+z*AXIS for name, (x, z) in faces.items()}, opening)

    def test_the_sections_cover_the_contact_beside_the_opening_once(self):
        """The heat of a slope over all that the solve's field reaches at the contact, less the opening."""
        faces, opening = self.around()
        record = dict(ring=[_enc(v) for v in self.RING], opening=[_enc(v) for v in opening])
        away, partitions = np.array([1., 0, 0]), {}
        contact_cells.through(record, away, AXIS, {k: x*away+z*AXIS for k, (x, z) in faces.items()}, partitions=partitions)
        patches = list(contact_tiles._contact_patches(record['opening'], partitions, None, None))
        self.assertEqual({p['target'] for p in patches}, {'above', 'below', 'outer'})
        x, _, z = contact_field._axes(opening[0]+37500., float(opening[1]), opening[2]/2, 3)
        slope = lambda x, z: 1+(x-6.2e6)/4e5+z/7e5
        at = slope(*np.meshgrid(x.x, z.x, indexing='ij'))
        found = sum(contact_field._section_moment(p['section'](0.), x, z, 0*at, None, slope=at, tan=0.) for p in patches)
        near, far, length = opening
        reach = contact_field._AWAY[-1]                 # the shell ends further out
        true = ((far+reach-near)*(length+2*reach)*slope((near+far+reach)/2, 0.)-(far-near)*length*slope((near+far)/2, 0.))
        self.assertLess(abs(found/true-1), 1e-9)


if __name__ == '__main__':
    unittest.main()
