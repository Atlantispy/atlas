"""What nobody booked round a trench's opening, against the same formula worked out in 200 bits from other ends."""
from fractions import Fraction as Q
import math
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import numpy as np

from atlas_tectonics._private.integration.heat import contact_left_out, contact_reach
from atlas_tectonics._private.integration.heat.contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY
from atlas_tectonics._private.integration.heat.finish_arithmetic import exact_library
from atlas_tectonics.integration.heat.mimetic_heat import _enc

UNDER, BASE, FAR = 5853500, 5857500, 5861500
LINES = ([UNDER-900, UNDER-300, UNDER, BASE, FAR-600, FAR, FAR+400],            # X, then -Y and Z as the grid has them
         [-1000000, -2500, -1850, -1600, -300, 300, 1600, 1850, 2500, 1000000], [-1000000, -2300, -1900, -100, 100, 1900, 2300, 1000000])
# On each wall, in each corner of the opening, above it and far away: places in LINES.
CELLS = dict(below=(1, 4, 3), deeper=(0, 4, 3), left=(2, 7, 3), right=(2, 1, 3), south=(2, 4, 1), north=(2, 4, 5), above=(5, 4, 3),
             edge=(1, 7, 5), beside=(4, 7, 3), away=(4, 0, 0))


def coded(*values):
    return [_enc(Q(v)) for v in values]


class LeftOut(unittest.TestCase):
    def setUp(self):
        self.turns = [(Q(8, 10**6), Q(-3, 10**6))]
        self.ring, self.ray, self.half, self.contrast = (UNDER-2300, 6371000), (-1, 0, 1), (2000, 1800, 1900), 100
        self.jump = 100.
        self.collar, self.changes = 20., lambda graph, layer: None

    def found(self):
        count, layer = len(self.turns), dict(kind='trench', ring=coded(*self.ring), opening=coded(UNDER, FAR, 2*self.half[2]))
        some = NS(turn=3.1e-6*count, top=70.*count, contrast=self.jump, spread=float(DIFFUSED)*count, collar=self.collar)
        self.some, some.steep = some, contact_reach.steepest(self.jump, some.top, some.spread)
        segments = [dict(plate_angular_velocity_rad_s=dict(L=coded(0, 0, 7), R=coded(0, 0, 9)))]*2         # the ones before birth
        segments += [dict(plate_angular_velocity_rad_s=dict(L=coded(0, 0, left/DURATION), R=coded(0, 0, right/DURATION)))
                     for left, right in self.turns]
        rows = [dict(cell_id=name, voxel_index=[at[2], at[0], at[1]], end_volume_bounds_m3=coded(1, 5)) for name, at in CELLS.items()]
        rows += [dict(cell_id=name, end_volume_bounds_m3=coded(1, 5)) for name in ('lost', 'inside')]
        graph = dict(cells=rows, trajectory=dict(segments=segments), grid_origin_m=coded(7, 0, 0),
                     grid_lines=[coded(*LINES[2]), coded(*(v-7 for v in LINES[0])), coded(*LINES[1])],
                     grid_basis=[coded(0, 1, 0), coded(0, 0, -1), coded(1, 0, 0)])
        self.changes(graph, layer)
        contacts = dict(ridge=dict(birth_ray=coded(*self.ray), layer=dict(kind='ridge')), trench=dict(layer=layer, plates=['L', 'R']))
        ring = [(BASE+1000., -200., 0.), (BASE+2000., 200., 100.), (BASE+1500., 0., -100.)]
        trial = NS(interior=NS(step=list(map(float, self.half)), middle=(float(BASE+self.half[0]), 0., 0.)), collar={'inside': 0},
                   limits=NS(rock=(Q(1000), Q(1000+self.contrast))), rock=NS(faces=dict(f=(ring, [('below', 1), ('inside', -1)]))))
        self.request = contacts, 'trench', trial, [None]*count, some, graph, [*CELLS, 'lost', 'inside']
        found = contact_left_out.cell_terms(*self.request)
        for causes in found.values():
            held = causes['left out']
            self.assertEqual((held.interval_j, held.bound), (held.since_birth_j, True))
        return {cell: causes['left out'].interval_j for (_, _, cell), causes in found.items()}

    def test_contact_sources_and_no_second_charge_for_the_field(self):
        # The cell without a box sees all six sources at once. A unit seam must add that many K m3.
        cells = self.found()
        contacts, name, trial, flows, some, graph, scored = self.request
        def sink(entering=0, seams=0, strain=0):
            with patch.object(contact_left_out, '_stage', return_value=(Q(0), entering, seams, strain)):
                found, rows = contact_left_out.terms(*self.request)
            self.assertEqual({k[2]: v['left out'].interval_j for k, v in found.items()}, cells)
            return rows[name, 'sink', None].interval_j/HEAT_CAPACITY

        baseline = sink()
        self.assertGreater(baseline, 0)
        self.assertAlmostEqual(float((sink(seams=10**9)-baseline)*5*HEAT_CAPACITY/(10**9*cells['lost'])), 1., 12)
        self.assertGreater(sink(entering=10**12), baseline)
        self.assertGreater(sink(strain=Q(1, 100)), baseline)
        some.power, some.apart, some.entered, trial.limits.stock_k = 300, 400, 500, 80
        self.assertEqual(sink(), baseline)

    def test_each_volume_charge_in_isolation(self):
        up = contact_left_out._Up(DIFFUSED, Q(0))
        def cost(**changes):
            args = dict(cuts=0, area=0, volume=0, most=7, bend=2, speed=3, ceiling=400, entering=0, seams=0, strain=0)
            return contact_left_out._budget(up, 2, **(args | changes))
        self.assertEqual(cost(), 0)
        self.assertEqual(cost(cuts=5), 10)
        self.assertEqual(cost(area=5), 20*DIFFUSED)
        self.assertEqual(cost(entering=5), 35)
        self.assertEqual(cost(volume=5), 120)
        self.assertEqual(cost(seams=5), 2000)

    def test_cut_slope_and_plate_entry_reach_the_sink(self):
        # With a stationary trench there is no strip. Reversing the left turn at constant speed
        # adds inflow on the lower X wall and the negative Y wall only.
        a = Q(8, 10**6)
        def cost(turn, jump):
            self.turns, self.jump = [(turn, Q(0))], jump
            self.found()
            with patch.object(contact_left_out, '_stage', return_value=(Q(0), 0, 0, 0)):
                _, rows = contact_left_out.terms(*self.request)
            return rows['trench', 'sink', None].interval_j/HEAT_CAPACITY
        _, dy, dz = self.half
        plain = cost(a, 0.)
        entered = a*self.contrast*(dy*4*dy*dz+BASE*2*dz*(BASE-UNDER))
        self.assertAlmostEqual(float((cost(-a, 0.)-plain)/entered), 1., 12)
        extra = cost(a, 100.)-plain
        some = self.some
        slope = some.turn*some.steep+(contact_reach.aside(100., some.top, some.spread)+2*some.steep*some.top)/UNDER
        self.assertAlmostEqual(float(extra)/(4*dy*dz*float(DIFFUSED)*slope), 1., 8)

    def expected(self, clear):
        """K in each cell. ``clear`` is the way to the other contact."""
        G, count, M = exact_library(), len(self.turns), self.contrast
        dx, dy, dz = self.half
        D, wide = G.mpz(78894), G.sqrt(4*G.mpz(78894)*count)
        erfc = lambda way: G.erfc(max(way, 0)/wide)
        far = lambda v: G.mpq(v.numerator, v.denominator)
        plate = self.ring[1]*max(abs(far(w)) for pair in self.turns for w in pair)
        speed, lag, bent = max(plate, G.mpfr(self.collar)), 2*count*plate, 2*D/self.ring[0]
        r = min(G.sqrt(4*D), D/(4*plate))
        near = min(UNDER-self.ring[0], self.ring[1]-G.sqrt(G.mpz(FAR**2+dy**2+dz**2)))
        clear = far(clear)
        u = 2*M*(erfc(clear-G.sqrt(3)*r-lag)+erfc(near-G.sqrt(3)*r-bent*count))
        reach = 2*G.sqrt(8/G.sqrt(27))*G.sqrt(D*count)+speed*count
        some = self.some
        lean = some.turn*some.steep+(contact_reach.aside(some.contrast, some.top, some.spread)+2*some.steep*some.top)/UNDER
        angles = [sum((far(right) for _, right in self.turns[:n]), G.mpq(0)) for n in range(count+1)]
        ys = [UNDER*G.tan(a) for a in angles]
        come = lambda enters: min(M, max(0, enters)*M*reach/D)
        back = lambda way: 1/(1-2*erfc(min(near, way)/2-(speed+bent)*count))
        side = 3/r*2*M*erfc(dy-G.sqrt(3)*r-lag)
        turns = [tuple(map(far, pair)) for pair in self.turns]
        X, Y, Z = (UNDER, BASE), (-dy, dy), (-dz, dz)
        sources = [(((UNDER, UNDER), Y, Z), ((lean+8*u/r)*reach+come(max(v for left, right in turns for v in (
                        -left*dy, left*max(ys), right*min(ys), right*dy))))*back(BASE-UNDER)),
                   ((X, (-dy, -dy), Z), ((side+8*u/r)*reach+come(max(-left*BASE for left, _ in turns)))*back(2*dy)),
                   ((X, (dy, dy), Z), ((side+8*u/r)*reach+come(max(right*BASE for _, right in turns)))*back(2*dy)),
                   ((X, Y, (-dz, -dz)), 8*u/r*reach*back(2*dz)), ((X, Y, (dz, dz)), 8*u/r*reach*back(2*dz)),
                   (((BASE, FAR), Y, Z), 2*u+16*count*speed*u/r+8*u/r*reach*back(BASE-UNDER))]
        boxes = {name: ((LINES[0][i], LINES[0][i+1]), (-LINES[1][j+1], -LINES[1][j]), (LINES[2][k], LINES[2][k+1]))
                 for name, (i, j, k) in CELLS.items()}
        boxes['inside'] = (BASE+1000, BASE+2000), (-200, 200), (-100, 100)
        def arrives(box, wall):
            apart = G.sqrt(sum(G.mpz(max(low-top, bottom-high, 0))**2 for (low, high), (bottom, top) in zip(box, wall, strict=True)))
            return min(1, erfc(apart-(speed+bent)*count)+2*erfc(near/2-(speed+bent)*count))
        return {'lost': sum(size for _, size in sources),
                **{name: sum(size*arrives(box, wall) for wall, size in sources) for name, box in boxes.items()}}

    def compare(self, clear):
        clear -= Q(FAR+self.half[1], 10**12)                        # the contact's direction is rounded
        found = self.found()
        with exact_library().context(precision=200):
            expected = {cell: Q(*map(int, (value*5*int(HEAT_CAPACITY)).as_integer_ratio())) for cell, value in self.expected(clear).items()}
        self.assertEqual(found.keys(), expected.keys())
        for cell, value in expected.items():
            self.assertGreaterEqual(found[cell], value, cell)
            self.assertLess(found[cell], value*(1+Q(1, 10**8)), cell)
        return found

    def test_both_intervals_and_the_smooth_remainder_reach_the_budget(self):
        # Nothing comes in at the walls, and the trench's own layer has no slope. The collar is faster than the plates.
        self.turns, self.ring = [(Q(7, 10**6), Q(0))]*2, (UNDER-2700, FAR+2700)
        self.half, self.jump, self.collar = (2000, 3000, 1900), 0., 60.
        self.found()
        _, name, *_ = self.request
        stages = (Q(1), Q(2), Q(3), Q(1, 100)), (Q(5), Q(20), Q(30), Q(1, 10))
        costs = []
        for order in (stages, stages[::-1]):
            with (patch.object(contact_left_out, '_stage', side_effect=order),
                  patch.object(contact_left_out, '_budget', wraps=contact_left_out._budget) as asked):
                costs.append(contact_left_out.terms(*self.request)[1][name, 'sink', None])
        self.assertEqual(*costs)
        _, count, cuts, area, volume, _, bend, speed, _, *sums = asked.call_args.args
        dx, dy, dz = self.half
        self.assertEqual((count, area, volume, speed, sums), (2, 4*dy*dz, 8*dx*dy*dz, Q(60.)*Q(contact_reach._ROUND), [22, 33, Q(11, 100)]))
        self.assertAlmostEqual(float(cuts/(DIFFUSED*bend*(area+4*(dy+dz)*(BASE-UNDER)))), 1., delta=.1)

    def test_the_formula_in_200_bits(self):
        self.assertEqual(HEAT_CAPACITY.denominator, 1)
        clear = lambda x, y: Q((UNDER*y-1800*x)/math.hypot(x, y))
        angled = 1., 2700/UNDER, 5
        cases = dict(plain={}, colder=dict(contrast=30), fast_collar=dict(collar=130.),
                     deep_shell=dict(ring=(5711000, FAR+2100)), low=dict(half=(2000, 2600, 1500)),
                     apart=dict(turns=[(Q(-8, 10**6), Q(9, 10**6))]), swept=dict(turns=[(Q(9, 10**6), Q(4, 10**6))]),
                     left_away=dict(turns=[(Q(-9, 10**6), Q(4, 10**6)), (Q(-2, 10**6), Q(4, 10**6))]), swift=dict(turns=[(Q(1, 10**6), Q(13, 10**6))]*2),
                     back_again=dict(turns=[(Q(6, 10**6), Q(-3, 10**6)), (Q(5, 10**6), Q(3, 10**6)-Q(1, 10**30))]),
                     on=dict(turns=[(Q(7, 10**6), Q(-3, 10**6)), (Q(8, 10**6), Q(-2, 10**6))], ring=(UNDER-2700, 6371000), half=(2000, 2200, 1900)),
                     another=dict(ray=angled), slow=dict(turns=[(Q(4, 10**6), Q(-3, 10**6))]*2, ring=(5711000, FAR+2100)),
                     slower=dict(turns=[(Q(1, 10**6), Q(13, 10**6)), (Q(1, 10**6), Q(2, 10**6))]),
                     another_low=dict(ray=angled, ring=(5711000, 6371000), half=(2000, 1800, 700)))
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp()
                vars(self).update(change)
                self.compare(clear(*angled[:2]) if name.startswith('another') else Q(UNDER))

    def test_the_other_contact_counts_from_the_nearest_corner_ahead(self):
        up = contact_left_out._Up(DIFFUSED, Q(0))
        way = lambda x, y: contact_left_out._clear(
            dict(t={}, r=dict(birth_ray=coded(x, y, 3))), 't', Q(UNDER), Q(FAR), Q(1800), up)
        spare = Q(FAR+1800, 10**12)
        self.assertIsNone(way(0, 0))
        for x, y in ((0, 1), (0, -2)):
            self.assertAlmostEqual(float(way(x, y)), UNDER, 4)
        for x, y in ((-1, 0), (-3, 1)):                             # the axis is nearest, or the middle of the lower wall
            self.assertEqual(way(x, y), UNDER-spare)
        for side in (1, -1):
            self.assertAlmostEqual(float(way(3, side*4)), (4*UNDER-3*1800)/5, 4)
            self.assertIsNone(way(UNDER, side*1800))
            self.assertIsNotNone(way(UNDER, side*1801))

    def test_a_cell_stays_in_its_grid_box_and_in_the_globe(self):
        graph = dict(grid_lines=[coded(-9, 1, 9)]*3, grid_origin_m=coded(0, 0, 0), grid_basis=[coded(1, 0, 0), coded(0, 1, 0), coded(0, 0, 1)])
        up = contact_left_out._Up(DIFFUSED, Q(0))
        box = contact_left_out._voxel(graph, dict(voxel_index=[1, 0, 1]), Q(5), up)
        for (low, high), (want, top) in zip(box, ((1, 24), (-23, 1), (1, 24)), strict=True):
            self.assertAlmostEqual(math.copysign(float(low)**2, low), want, 12)
            self.assertAlmostEqual(math.copysign(float(high)**2, high), top, 12)
        self.assertGreaterEqual(box[0][1]**2, 24)

    def test_far_away_the_least_number_is_left_and_nothing_without_a_contrast(self):
        self.contrast, self.jump = 0, 0.
        self.assertEqual(set(self.found().values()), {0})
        up = contact_left_out._Up(DIFFUSED, Q(0))
        wary = contact_left_out._Up(DIFFUSED, Q(10))
        self.assertEqual(wary.chance(Q(510)), up.chance(Q(500)))
        self.assertEqual((up.chance(Q(10**7)), up.chance(Q(-1)), up.chance(Q(0))), (Q(sys.float_info.min), 1, 1))

    def test_what_the_argument_does_not_cover(self):
        def rates(z=0, **more):
            return lambda graph, _: graph['trajectory']['segments'][-1]['plate_angular_velocity_rad_s'].update(more)
        cases = dict(
            ridge=dict(changes=lambda _, layer: layer.update(kind='ridge')),
            forgotten=dict(changes=lambda graph, _: graph['trajectory'].update(segments=[])),
            tilted=dict(changes=rates(L=coded(Q(1, 10**30), 0, 0))), tipped=dict(changes=rates(R=coded(0, Q(1, 10**30), 0))),
            unmeasured=dict(changes=lambda graph, _: graph['cells'][3].pop('end_volume_bounds_m3')),
            met=dict(ray=(1, 0, 0)), touched=dict(ray=(UNDER, 2500, 0)), shell=dict(ring=(UNDER-900, 6371000), turns=[(Q(4, 10**6), Q(-3, 10**6))]),
            top=dict(ring=(5711000, FAR+600)), narrow=dict(half=(2000, 760, 1900)), returning=dict(half=(2000, 1800, 300)))
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp()
                vars(self).update(change)
                self.assertEqual(self.found(), {})


class StageControls(unittest.TestCase):
    def setUp(self):
        self.world = np.zeros((5, 5, 5, 3))
        self.unit = 2.**-37
        self.move = Q(self.unit)*DURATION

    def bounds(self, pair=(Q(0), Q(0))):
        from atlas_tectonics._private.integration.heat.contact_interior import _node_views
        interior = NS(nodes=_node_views(self.world), middle=(10., 0., 0.), step=(3., 5., 7.))
        return contact_left_out._stage(contact_left_out._Up(DIFFUSED, Q(0)), (interior, 0., 0.), pair)

    def test_quadratic_wall_and_basal_integral(self):
        # Across the first Y half, 3t-2t² peaks at 9/8 and integrates to 5/6.
        self.world[:, 1:, :, 0] = self.unit
        speed, entered, jumps, _ = self.bounds()
        self.assertGreaterEqual(speed, self.move*Q(9, 8))
        self.assertGreaterEqual(jumps, 4*5*7*self.move*Q(9, 8))
        self.assertEqual(entered, 2*5*7*self.move*(Q(5, 6)+1))

    def test_five_walls_and_exact_plate_turns(self):
        self.world[..., 0] = -3*self.unit
        self.world[..., 1] = self.unit*np.array([4, 2, 0, -2, -4])[:, None]
        self.world[..., 2] = 12*self.unit
        turn = 2+Q(1, 2**80)
        speed, entered, jumps, strain = self.bounds((turn*self.move, -self.move))
        self.assertGreaterEqual(speed, 13*self.move)
        self.assertEqual((entered, strain), (0, 4*self.move/5))
        # At X=13 the left and right Y jumps are 13*turn-4 and 13-4.
        expected = 4*(5*7*(3+5*turn)+3*7*(13*turn-4+9)+3*5*24)
        self.assertEqual(jumps, self.move*expected)

    def test_each_wall_has_its_own_plate_and_place(self):
        turn, y = 2*self.move, np.linspace(-5, 5, 5)
        self.world[..., 0] = -2*self.unit*y[:, None]            # as both plates move at the upper wall
        self.world[..., 1] = 2*self.unit*np.linspace(7, 13, 5)[:, None, None]
        self.assertEqual(self.bounds((turn, turn))[2:], (0, 0))
        self.assertEqual(self.bounds((turn, 0))[2], 4*(5*7*5+3*7*13)*turn)
        self.world[:] = 0
        self.world[1:, :, :, 0] = self.unit                     # nothing comes in at the base itself
        self.world[:, :, 4, 2] = self.unit
        _, entered, jumps, _ = self.bounds()
        self.assertEqual((entered, jumps), (0, 4*(5*7+3*5)*self.move))

    def test_nearly_constant_strain(self):
        low = 1.5*self.unit
        high = math.nextafter(low, math.inf)
        self.world.fill(low)
        for axis in range(3):
            np.moveaxis(self.world[..., axis], axis, 0)[2] = high
        # The one-ulp rise is quadratic in each half, with endpoint slope three times the mean.
        change = (Q(high)-Q(low))*DURATION
        self.assertEqual(self.bounds()[3], sum(3*change/size for size in (3, 5, 7)))



class ContactSheets(unittest.TestCase):
    ridge = ('ridge', 'crossing', None)
    trench = ('trench', 'crossing', None)
    sink = ('trench', 'sink', None)

    def sheets(self, **changes):
        contacts = dict(ridge=dict(layer=dict(kind='ridge')), trench=dict(layer=dict(kind='trench')))
        a = Q(3, 1000)
        values = dict(inner=3800, outer=15000, under=5000, base=6500, far=8500, dy=1800, dz=1200,
                      contrast=100, other=1400, ball=250, lag=360, near=1200, drift=50, r=140, lost=0, ceiling=0)
        turns = changes.pop('turns', [(a, -a), (2*a, -2*a)])
        travel = changes.pop('travel', [Q(18), Q(35)])
        values.update(changes)
        up = contact_left_out._Up(DIFFUSED*len(turns), Q(0))
        return contact_left_out._contacts(contacts, 'trench', up, turns=turns, travel=travel,
                                          **{k: Q(v) for k, v in values.items()})

    def test_two_bands_of_the_shell_layer_in_both_windows(self):
        # Zero wall and volume charges isolate the strip. Use independent high-precision trig and both radii.
        rows = self.sheets()
        G = exact_library()
        with G.context(precision=200):
            tilt = G.mpfr(9)/1000
            sec = 1/G.cos(tilt)
            area = 2*1200*sum(x*sec-x for x in (5000, 8500))
            d = G.mpfr(78894)
            tail = lambda way: G.erfc(way/G.sqrt(8*d))
            slope = 8*200*(tail(1400-5000*(sec-1)-250-360)+tail(1200-250-50))/140

            def compare(got, want):
                exact = Q(*map(int, want.as_integer_ratio()))*HEAT_CAPACITY
                self.assertGreaterEqual(got, exact)
                self.assertLess(got, exact*(1+Q(1, 10**12)))

            compare(rows[self.sink].interval_j, area*100*8500*sec*2*tilt)
            self.assertEqual(rows[self.sink].interval_j, rows[self.sink].since_birth_j)
            for n, got, relative in ((1, rows[self.trench].interval_j, G.mpfr(12)/1000),
                                     (2, rows[self.trench].since_birth_j, 2*tilt)):
                compare(got, area*(200*(G.sqrt(d*n/G.const_pi())+8500*sec*relative)+d*n*slope))
        self.assertEqual(rows[self.ridge].interval_j, 0)
        self.assertTrue(all(term.bound for term in rows.values()))

    def test_relative_travel_and_one_radius_on_the_six_edges(self):
        # The existing diagnostic supplies the stationary-shell and wall coefficient with zero mass.
        from atlas_tectonics._private.integration.heat import contact_build
        layer = dict(ring=coded(3800, 15000), opening=coded(5000, 8500, 2400))
        outside = NS(interior=NS(middle=(7500, 0, 0), step=(1000, 1800, 1200)))
        q, e, tilt = 10**9, 300, .009                  # e exceeds the rock range
        fixed, = contact_build._opening_crossing(layer, outside, tilt, e, 0, [(1, 0, 0)])
        fixed /= contact_build._SPARE
        sec = 1/math.cos(tilt)
        rim = 4*1200-1500+4000*sec+1500*math.hypot(1, sec)
        rho = math.sqrt(3*q/(math.pi*e*rim))
        edge = e*(rim*rho+6*rho**2)+3*q/(math.pi*rho)
        rows = self.sheets(contrast=0, lost=q, ceiling=e)
        self.assertEqual(rows[self.sink].interval_j, q*HEAT_CAPACITY)
        for n, got, moved, frame in ((1, rows[self.trench].interval_j, 35, .006),
                                     (2, rows[self.trench].since_birth_j, 53, .009)):
            expected = (n*fixed+(2+(2*frame+moved/5750)/(2*math.pi))*q
                        +(moved+15000*2*frame+8500*sec**2*math.tan(tilt)*frame)*edge)
            self.assertAlmostEqual(float(got/HEAT_CAPACITY)/expected, 1., 12)
        ridge = 2*q+((tilt+53/5000)*q+78894*2*e*(4*1200*1500+8*1800*1200)/5000)/(2*math.pi)
        self.assertAlmostEqual(float(rows[self.ridge].interval_j/HEAT_CAPACITY)/ridge, 1., 12)
        self.assertEqual(rows[self.ridge].since_birth_j, rows[self.ridge].interval_j)
        for mass, bound, expected in ((q, 0, (2+(.018+53/5750)/(2*math.pi))*q), (0, e, 2*fixed)):
            total = self.sheets(contrast=0, lost=mass, ceiling=bound)[self.trench].since_birth_j
            self.assertAlmostEqual(float(total/HEAT_CAPACITY)/expected, 1., 12)

    def test_the_faster_turn_counts(self):
        a, turned = Q(1, 1000), lambda row: (float(row.interval_j/HEAT_CAPACITY)/10**9-2)*2*math.pi*1000
        for left, right, sheet, axis in ((3, -1, 4, 3), (-1, -3, 3, 3)):
            rows = self.sheets(contrast=0, lost=10**9, turns=[(left*a, right*a)], travel=[Q(0)])
            self.assertAlmostEqual(turned(rows[self.trench]), sheet, 9)
            self.assertAlmostEqual(turned(rows[self.ridge]), axis, 9)

    def test_sheet_clearances_and_shared_strip_clearances(self):
        for change in (dict(dz=750), dict(outer=8584), dict(inner=5750)):
            with self.subTest(change=change):
                self.assertEqual(set(self.sheets(**change)), {self.ridge, self.sink})
        # The unshifted other-contact clearance is positive. Extending to the lower band consumes it.
        for change in (dict(other=Q(6101, 10)), dict(base=5000), dict(base=8500),
                       dict(turns=[(Q(2), Q(-2))], travel=[Q(0)])):
            with self.subTest(change=change):
                self.assertEqual(set(self.sheets(**change)), {self.ridge})
        one = self.sheets(turns=[(Q(1, 1000), Q(0))], travel=[Q(1)], lost=10, ceiling=1)
        self.assertEqual(one[self.trench].interval_j, one[self.trench].since_birth_j)
        self.assertEqual(one[self.sink].interval_j, 10*HEAT_CAPACITY)


if __name__ == '__main__':
    unittest.main()
