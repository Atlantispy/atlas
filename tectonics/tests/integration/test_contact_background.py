"""Opening background contributions for the first two moving intervals."""
from fractions import Fraction as Q
from itertools import pairwise
import math
import sys
from types import SimpleNamespace as NS
import unittest

import numpy as np
from scipy.integrate import quad
from scipy.special import erfc, erfcx

from atlas_tectonics._private.integration.heat import contact_background as bg, contact_build, contact_layer as layer, contact_score
from atlas_tectonics._private.integration.heat.finish_arithmetic import exact_library
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q

D, CAP = float(layer.DIFFUSED), layer.HEAT_CAPACITY
BASE, HALF = 5891000., 150000.
FAR = BASE+2*HALF


def fixture():
    interior = NS(step=np.full(3, HALF), middle=(BASE+HALF, 0., 0.), nodes=np.zeros((2, 2, 2, 3, 3, 3, 3)))
    tiles = {'bottom': (1, BASE, BASE+HALF, 0., HALF), 'top': (1, BASE+HALF, FAR, 0., HALF)}
    walls = {'end': [[FAR, y, z] for y, z in [(0, 0), (HALF, 0), (HALF, HALF), (0, HALF)]]}
    for name, (_, a, b, c, d) in tiles.items():
        walls[name] = [[a, HALF, c], [b, HALF, c], [b, HALF, d], [a, HALF, d]]
    faces = {key: (np.array(points), []) for key, points in walls.items()}
    trial = NS(opening='t', tiles=NS(tiles=tiles), booked={'W': dict.fromkeys(walls)},
               rock=NS(faces=faces), outside=NS(turns=(0., 0.)))
    return dict(ring=[_enc(Q(5711000)), _enc(Q(6371000))]), trial, interior


class Background(unittest.TestCase):
    def test_only_nonzero_histories_need_clearance(self):
        record, trial, interior = fixture()
        trial.tiles.tiles['below'] = (1, BASE-1, BASE+1, 0., HALF)
        short = trial.rock.faces['bottom'][0].copy()
        short[short[:, 0] > BASE, 0] = BASE+2000
        trial.rock.faces['short'] = short, []
        trial.booked['W']['short'] = None
        flows = [(interior, 0, 0)]*2
        zero = bg.background_terms('t', record, trial, flows, [(0, 0)]*2)
        covered = {('t', 'wall', 'end'), ('t', 'wall', 'top'), ('t', 'wall', 'bottom'),
                   ('t', 'tile', 'top'), ('t', 'tile', 'bottom')}
        self.assertEqual(set(zero), covered | {('t', 'wall', 'short'), ('t', 'tile', 'below')})
        for row in zero.values():
            self.assertEqual(row['background'], contact_score.Term(Q(0)))
        terms = bg.background_terms('t', record, trial, flows, [(0, _enc(Q(1))), (0, 0)])
        self.assertEqual(set(terms), covered)
        self.assertTrue(all(row['background'].bound and row['background'].interval_j > 0 for row in terms.values()))

    def test_a_smaller_prism_costs_more_and_a_larger_one_is_not_taken(self):
        record, trial, interior = fixture()
        found = [bg.background_terms('t', record, trial, [(interior, 68, 0)], [(1, 1)], **more)
                 for more in ({}, dict(margin_m=1e9), dict(margin_m=1000.))]
        self.assertEqual(found[0], found[1])
        for key, row in found[0].items():
            self.assertGreater(found[2][key]['background'].interval_j, row['background'].interval_j)

    def test_neumann_base_response(self):
        # Constant drift half-line solution at D = 78894, elapsed 1 and 2.
        previous = (0, 0)
        for speed, first, second in (
            (0., '0.00401728896156908668839138', '0.00568130453342272981584386'),
            (1e-12, '0.00401728896156909302600894', '0.00568130453342274249107899'),
            (68., '0.00446783947077712475292863', '0.00659855571329239309623533'),
            (208., '0.00551662880496301795350910', '0.00882330674878051546983724'),
        ):
            values = bg._neumann_u0(speed, 1), bg._neumann_u0(speed, 2)
            self.assertLess(*values)
            for actual, earlier, exact in zip(values, previous, (Q(first), Q(second)), strict=True):
                self.assertIsInstance(actual, Q)
                self.assertGreater(actual, earlier)
                self.assertGreaterEqual(actual, exact)
                self.assertLess(actual-exact, exact*Q(3, 10**12))
            previous = values

    def _tile_remainder(self, speeds, c, d):
        record, trial, interior = fixture()
        trial.tiles.tiles['bottom'] = (1, BASE, BASE+HALF, c, d)
        flows = [(interior, speed, 0) for speed in speeds]
        # Unit jump in the last interval alone. Subtract its padded flat
        # contribution exactly so the remaining floored tails are observable.
        offsets = [(0, 0)]*(len(flows)-1) + [(1, 0)]
        terms = bg.background_terms('t', record, trial, flows, offsets)
        term = terms['t', 'tile', 'bottom']['background']
        self.assertTrue(term.bound)
        self.assertIsInstance(term.interval_j, Q)
        area, width = HALF*(d-c)*bg._PAD, (d-c)*bg._PAD
        inlet = speeds[-1]*bg._PAD
        e = float(erfcx(-2*inlet*math.sqrt(1/D)*bg._PAD))*bg._PAD if inlet else 1.
        flat = Q(area)*Q(2*math.sqrt(D/math.pi)*e*bg._PAD) + Q(inlet)*Q(e)*Q(bg._slice(area, width, 1))
        return term.interval_j/CAP - flat, Q(area)

    def test_base_tile_uses_prefix_speed_and_elapsed_time(self):
        actual, _ = self._tile_remainder((208, 68), HALF-1000, HALF)
        # (2 + 68*u0(208, 2)) times the lag-one corner at velocity (68, 68, 0).
        self.assertAlmostEqual(float(actual)/14906330114.272831, 1., places=9)

    def test_base_tile_diffusion_cap_and_far_z(self):
        # R = sqrt(D) in both cases. A single quarter-disc reaches the tile.
        moving, _ = self._tile_remainder((1,), HALF-1000, HALF)
        self.assertAlmostEqual(float(moving)/7988610915.32572, 1., places=9)
        still, small = self._tile_remainder((0,), HALF-1000, HALF)
        self.assertAlmostEqual(float(still)/2/3982410538.29378, 1., places=9)
        whole, large = self._tile_remainder((0,), 0., HALF)
        # The corner cancels. Ten prism, two Y and one far Z tails survive.
        residual = (whole-still)/(2*(large-small)*Q(sys.float_info.min))
        self.assertAlmostEqual(float(residual)/(13*4*math.sqrt(12*D)), 1., places=12)
        # Both poles are far. Only the one at 700 m has a non-negligible tail.
        far, area = self._tile_remainder((0,), 0., HALF-700)
        self.assertAlmostEqual(float(far/(2*area))/1134.0185414573484, 1., places=9)

    def test_two_intervals_plate_motion_and_inflow(self):
        record, trial, interior = fixture()
        terms = bg.background_terms('t', record, trial, [(interior, 68, 0)]*2, [(1, 0), (0, 2)])
        actual = terms['t', 'wall', 'end']['background'].interval_j / (CAP*int(HALF)**2)
        # Two components at 68 m/interval. The two Abel increments telescope at lag two.
        first, second = (erfcx(-136*math.sqrt(r/D)) for r in (1, 2))
        bulk = 2*math.sqrt(D/math.pi)*(math.sqrt(2)-2 + second + 3*first)
        inflow = 68*(second + 4*first)
        self.assertAlmostEqual(float(actual)/(bulk+inflow), 1., places=9)

    def test_base_tile_uses_both_inlets_and_three_speed_components(self):
        record, trial, first = fixture()
        second = NS(**vars(first))
        second.nodes = first.nodes.copy()
        second.nodes[..., 1, :, :, :] = 100/float(layer.DURATION)
        second.nodes[..., 2, :, :, :] = 150/float(layer.DURATION)
        trial.tiles.tiles['bottom'] = (1, BASE, BASE+HALF, 149000., 150000.)
        flows = [(first, 208, 0), (second, 68, 0)]
        terms = bg.background_terms('t', record, trial, flows, [(1, 0), (0, 0)])
        actual = terms['t', 'tile', 'bottom']['background'].interval_j
        # Raw inlet maximum 208 exceeds 2*68. Lag two has speeds (208, 208, 150).
        flat, corners = 320863161659373.9, 261357787908.96103
        self.assertAlmostEqual(float(actual/CAP)/(flat+corners), 1., places=9)

    def test_collar_divergence_bounds_quadratic_and_mixed_velocity(self):
        _, _, interior = fixture()
        local = np.array([0., .5, 1.])
        x = np.arange(2)[:, None, None, None, None, None] + local[:, None, None]
        y = local[:, None]
        for field, slope in ((x*x, 4.), (x*4*y*(1-y), 1.)):
            interior.nodes[..., 0, :, :, :] = field/float(layer.DURATION)
            _, _, divergence = bg._motion((interior, 0, 0), Q(6371000))
            self.assertGreaterEqual(divergence, slope/HALF)
            # Both have peak Bernstein coefficient four in the X component.
            self.assertAlmostEqual(float(divergence)*HALF, 16., places=9)

    def test_lower_walls_at_birth_and_same_sign_retreat(self):
        record, trial, first = fixture()
        second = NS(**vars(first))
        second.nodes = first.nodes.copy()
        first.nodes[..., 2, :, :, :] = 100/float(layer.DURATION)
        second.nodes[..., 2, :, :, :] = 40/float(layer.DURATION)
        flows = [(first, 0, 1e-5), (second, 0, -5e-6)]
        trial.booked['W'].update(dict.fromkeys(('y-', 'z-', 'z+')))
        trial.rock.faces['y-'] = trial.rock.faces['bottom'][0]*[1, -1, 1], []
        # Signed-net bounds in K m³, including the swept width, the strip,
        # both tapers, raised remainders and two end triangles.
        for n, angle, y_bound, z_bound in (
            (1, 1e-5, 24313131033147.31, 16417945228.482695),
            (2, 5e-6, 58100096286963.9, 42829134507.1147),
        ):
            # At birth the outside history is zero. At continuation the
            # previous angle gives the larger slope but only half is lost.
            trial.outside.turns = (0., 0.) if n == 1 else (0., 1e-5, angle)
            end = BASE+HALF
            strip = [[BASE, 0., -HALF], [end, 0., -HALF],
                     [end, end*math.tan(angle), -HALF], [BASE, BASE*math.tan(angle), -HALF]]
            trial.rock.faces['z-'] = np.array(strip), []
            trial.rock.faces['z+'] = np.array(strip)*[1, 1, -1], []
            terms = bg.background_terms('t', record, trial, flows[:n], [(1, 0), (0, 0)][:n])
            for face in trial.booked['W']:
                term = terms['t', 'wall', face]['background']
                self.assertTrue(term.bound)
                self.assertIsInstance(term.interval_j, Q)
            for face, expected in (('bottom', y_bound), ('y-', y_bound), ('z-', z_bound), ('z+', z_bound)):
                actual = terms['t', 'wall', face]['background'].interval_j
                self.assertAlmostEqual(float(actual/CAP)/expected, 1., places=9)

    def test_small_clearances_on_each_side(self):
        inner = Q(5711000)
        step = (150000,)*3
        outer = math.hypot(FAR+10, HALF+10, HALF+10)
        small = bg._margin(Q(BASE), step, inner, Q(outer))
        self.assertAlmostEqual(small, 10., places=7)
        self.assertLessEqual((Q(FAR)+Q(small))**2 + 2*(Q(HALF)+Q(small))**2, Q(outer)**2)
        for gap, margin, index, count in [(10., HALF, 0, 2), (HALF, small, 1, 10)]:
            radius = min(gap, margin)/2
            elevated, _, _ = bg._remainder((0., 0., 0.), 1, margin, HALF)
            actual = elevated(gap)[index]
            expected = 4*math.sqrt(12)*D/radius*count*math.erfc(radius/math.sqrt(4*D))
            self.assertAlmostEqual(float(actual)/expected, 1., places=10)

    def test_large_gap_retains_both_tails_in_exact_joules(self):
        record, trial, interior = fixture()
        terms = bg.background_terms('t', record, trial, [(interior, 0, 0)], [(1, 0)])
        actual = terms['t', 'wall', 'end']['background'].interval_j
        area = Q(HALF**2*bg._PAD)
        flat = Q(2*math.sqrt(D/math.pi)*bg._PAD)
        residual = (actual/(CAP*area)-flat)/Q(sys.float_info.min)
        expected = 12*4*math.sqrt(12)*D/(HALF/2)
        self.assertAlmostEqual(float(residual)/expected, 1., places=12)

    def test_shrinking_wall_covers_both_turn_histories(self):
        _, trial, _ = fixture()
        cut = FAR*math.tan(-.005)
        points = np.array([[FAR, y, z] for y, z in [(-HALF, 0), (cut, 0), (cut, HALF), (-HALF, HALF)]])
        trial.rock.faces['end'] = points, []
        area, _, _ = next(info for kind, key, info in bg._faces(trial, HALF, (0., -.005)) if key == 'end')
        self.assertAlmostEqual(area/((HALF+1e-9*FAR)*HALF), 1., places=10)


class Axis(unittest.TestCase):
    """The other contact's change to a whole contact's crossing and sink."""
    RETURNED = Q(7)

    def terms(self, age, ridge=0, trench=0, *, ln_k=-801., returned=RETURNED):
        def row(kind, contrast, fastest):
            slow = Q(1) if age == 2 else fastest                # the most is what counts for the way, the sum for the heat
            return dict(layer=dict(kind=kind, T_low=_enc(Q(1000)), T_high=_enc(Q(1000+contrast)), fastest_m=_enc(fastest), age=age,
                                   travel_m=_enc(sum((fastest, slow)[:age])),
                                   ring=[_enc(Q(5711000)), _enc(Q(6371000))]))
        contacts = dict(ridge=row('ridge', ridge, Q(34)), trench=row('trench', trench, Q(68)))
        found = bg.axis_terms(contacts, 'trench', ln_k, returned)
        for key, held in found.items():
            self.assertEqual((held.interval_j, held.bound), (held.since_birth_j, True), key)
        return {key[:2]: held.interval_j for key, held in found.items()}

    def test_the_formula_in_200_bits_and_the_integrals_it_bounds(self):
        G, inner, outer = exact_library(), 5711000, 6371000
        least, ways = Q(sys.float_info.min), {1: (34, 68), 2: (35, 69)}
        for age in (1, 2):
            with G.context(precision=200):
                pi, wide = G.const_pi(), G.sqrt(4*G.mpz(78894)*age)
                turned = G.mpq(102*age, outer)
                k = 7*wide/outer
                start, slope = 5*k*wide, (1-k)*G.sin(pi/2-turned)
                split, cond = (start+6*wide)/slope, wide/G.sqrt(pi)
                low, all_ = 2*(outer-G.sqrt(inner**2-split**2)), 2*G.sqrt(G.mpz(outer**2-inner**2))
                far, tail = G.mpfr(1.6e-12), G.erfc(G.mpz(6))
                area = low*(start+cond)/slope+all_*(outer-split)*tail+pi*(outer**2-inner**2)*far
                sector = pi/2+turned
                wedge = (sector*low*(start**2/2+start*cond+wide**2/4)/slope**2
                         + sector*2*G.mpz(outer**3-inner**3)/3*(tail+2*far))
                ref = 8*pi*78894*age*(cond+turned*outer)
                exact = {name: Q(*map(int, v.as_integer_ratio())) for name, v in
                         dict(area=area, wedge=wedge, ref=ref, back=area*turned*cond).items()}
            rest, (opened, sunk) = 4*CAP*7+least, ways[age]
            hot, still = self.terms(age, ridge=3), self.terms(age, trench=5)
            want = {('ridge', 'crossing'): (hot, 3*(exact['back']+exact['ref']), 2),
                    ('trench', 'crossing'): (hot, 3*(exact['wedge']+opened*exact['area']), 1),
                    ('trench', 'sink'): (hot, 3*sunk*exact['area'], 1)}
            for key, (found, value, more) in want.items():
                self.above(found[key], CAP*value+rest+more*least)
            # A trench takes heat out and brings none in, so its contrast adds only the wedge at the ridge.
            self.above(still['ridge', 'crossing'], CAP*5*exact['wedge']+rest+2*least)
            self.above(still['trench', 'crossing'], CAP*5*(exact['back']+exact['ref'])+rest+least)
            self.above(still['trench', 'sink'], CAP*5*exact['ref']+rest+least)
            both = self.terms(age, ridge=3, trench=5)
            for key, value in both.items():
                self.assertAlmostEqual(float(value/(hot[key]+still[key]-rest)), 1, 14)

            spread, slant = float(wide), float(slope)
            height = lambda r: 2*(math.sqrt(outer**2-r*r)-math.sqrt(max(inner**2-r*r, 0)))
            chance = lambda r: erfc(max(slant*r-float(start), 0)/spread)+2*1.6e-12
            for name, weight in (('area', lambda r: 1), ('wedge', lambda r: r*float(sector))):
                true = sum(quad(lambda r: height(r)*chance(r)*weight(r), a, b, epsrel=1e-10, limit=200)[0]
                           for a, b in pairwise((0, float(start)/slant, float(split), 5e4, inner, outer)))
                self.assertGreater(float(exact[name]), true)
                self.assertLess(float(exact[name]), 1.0001*true)

    def above(self, found, exact):
        self.assertGreaterEqual(found, exact)
        self.assertLess(found, exact*(1+Q(1, 10**14)))

    def test_only_a_trench_sinks_and_nothing_is_said_without_the_gate(self):
        self.assertEqual(self.terms(1, 1, 1).keys(), {('ridge', 'crossing'), ('trench', 'crossing'), ('trench', 'sink')})
        rest, least = 4*CAP*7, Q(sys.float_info.min)            # without any contrast only this is left, and it is exact
        self.assertEqual(self.terms(2), {('ridge', 'crossing'): rest+3*least, ('trench', 'crossing'): rest+2*least,
                                         ('trench', 'sink'): rest+2*least})
        for more in (dict(ln_k=-800.), dict(ln_k=-763.), dict(returned=None)):
            self.assertEqual(self.terms(1, 1, 1, **more), {})


class Gate(unittest.TestCase):
    """The bound on what the rest of the world does to the rock in the collar, from what the graph and the contacts say."""

    def setUp(self):
        self.fields = NS(step=np.full(3, HALF), middle=(BASE+HALF, 0., 0.), nodes=np.zeros((2, 2, 2, 3, 3, 3, 3)))
        self.trial = NS(opening='t', interior=self.fields, collar={'box': 0},
                        limits=NS(rock=(Q(1000), Q(1300)), outlets={'finite-stock:r': (Q(900), Q(1200))}))
        opened = dict(layer=dict(age=0, ring=[_enc(5711000), _enc(6371000)], opening=[_enc(5853500), _enc(6191000), _enc(300000)],
                                 T_low=_enc(1000), T_high=_enc(1100)))
        ridge = dict(layer=dict(T_low=_enc(1000), T_high=_enc(1100)), birth_ray=[_enc(Q(v)) for v in (-.2, -.9, .3)])
        self.opened, self.ridge = opened, ridge
        self.layers = dict(active=dict(g=dict(layers=dict(t=opened, r=ridge))), retired={})
        self.rates = dict(L=[_enc(0), _enc(0), _enc(Q(68)/6371000/layer.DURATION)], R=[_enc(0)]*3)
        self.routes = []
        self.faces = {'f': (np.array([[5855000., 0, 0], [5800000., 1, 0], [5800000., 0, 1]]), [('low', 1), ('box', -1)]),
                      'h': (np.array([[5886000., 0, 0], [5800000., 1, 0], [5800000., 0, 1]]), [('high', 1)])}
        self.home, self.triggers = dict(low='L', high='L'), None

    def route(self, giver, taker, hi=1, **more):
        self.routes.append(dict(donor=giver, receiver=taker, volume_m3=_enc(0), volume_bounds_m3=[_enc(0), _enc(hi)], **more))

    def gate(self):
        graph = dict(trajectory=dict(segments=[dict(plate_angular_velocity_rad_s=self.rates)]),
                     selected_face_representatives=self.routes)
        kinds = dict(r='reservoir', n='source')
        return contact_build.background_gate(self.layers, self.triggers, graph, (None, kinds), self.home, self.faces, self.trial, self.opened)

    def values(self):
        found, fields = self.gate()
        return found, {key: value if value is True or key == 'collar_bg_taker_box' else _q(value) for key, value in fields.items()}

    def test_a_distant_contact_alone(self):
        for metres in 68, 272:
            self.rates['L'][2] = _enc(Q(metres)/6371000/layer.DURATION)
            found, kept = self.values()
            exact = math.log(12*100)-(95000-2*metres)**2/(16*D)
            self.assertGreaterEqual(found, exact)
            self.assertAlmostEqual(found, exact, 6)
            speed = float(kept.pop('collar_bg_speed_m'))
            self.assertGreaterEqual(speed, metres)
            self.assertAlmostEqual(speed, metres, 9)
            self.assertEqual(kept, dict(collar_bg_certified=True, collar_bg_ret_max_k=0, collar_bg_ret_r_top=0, collar_bg_ret_k_m3=0))
        self.fields.nodes[..., 0] = 3/float(layer.DURATION)         # the collar's own rock, in length
        self.fields.nodes[..., 1, :, :, :] = 400/float(layer.DURATION)
        self.assertGreater(self.values()[1]['collar_bg_speed_m'], 400)

    def test_nothing_distant_is_an_exact_zero(self):
        self.ridge['layer']['T_high'] = _enc(1000)
        del self.ridge['birth_ray']                                 # it isn't asked for without a contrast
        self.route('finite-stock:n', 'low')                         # new rock at the ridge is booked
        self.route('finite-stock:r', 'box')                         # so is what comes in at the collar's base
        self.route('finite-stock:r', 'high', 0)
        self.assertEqual(self.values()[0], -math.inf)

    def test_a_return_below_counts_with_the_whole_range_and_its_own_reach(self):
        self.route('finite-stock:r', 'low')
        # A lower face of the same cell doesn't hide the higher one.
        self.faces['g'] = np.array([[5800000., 0, 0], [5800000., 1, 0], [5800000., 0, 1]]), [('low', 1)]
        found, kept = self.values()
        room = 5891000-(5855000+68)-5000-2*68
        exact = math.log(3)+max(math.log(400)-room**2/(4*D), math.log(4800)-(95000-2*68)**2/(16*D))
        self.assertGreaterEqual(found, exact)
        self.assertAlmostEqual(found, exact, 6)
        self.assertEqual((kept['collar_bg_ret_max_k'], kept['collar_bg_ret_r_top']), (400, Q(math.nextafter(math.nextafter(5855000., 1e9), 1e9))))
        for corner, room in ((5870000., 5891000-5870068-5000-136), (5820000., 5891000-5853500-5000-136)):
            self.faces['f'][0][0, 0] = corner                       # near the base it decides; below the blocks, they do
            exact = math.log(3)+max(math.log(400)-room**2/(4*D), math.log(4800)-(95000-2*68)**2/(16*D))
            self.assertAlmostEqual(self.values()[0], exact, 5)

    def test_return_boxes_cover_both_intervals(self):
        from atlas_tectonics._private.integration.heat import contact_prefix

        self.route('finite-stock:r', 'low')
        key = 'collar_bg_taker_box'
        first = self.gate()[1]
        self.assertLessEqual(first[key][0][0], 5800000)
        self.assertGreaterEqual(first[key][1][0], 5855000)
        self.opened.update(first)
        self.opened['layer']['age'] = 1
        self.faces['f'][0][:, 0] += 5000
        second = self.gate()[1]
        self.assertLessEqual(second[key][0][0], 5800000)
        self.assertGreaterEqual(second[key][1][0], 5860000)
        built = dict(group_fields=dict(capacity_j_k={'c': _enc(CAP)}))
        point = np.array([5870000., 0., 0.])

        def charge(kept):
            opening = dict(kept, layer=dict(age=2))
            return contact_prefix._cell_background(
                built, {}, -1500., _q(kept['collar_bg_ret_k_m3']), {'c': Q(1000)},
                opening=opening, boxes={'c': (point, point+1, 0.)})[None, 'cell', 'c'].interval_j

        self.assertLess(charge(second), 800*CAP)
        del self.opened[key]
        legacy = self.gate()[1]
        self.assertNotIn(key, legacy)
        self.assertEqual(charge(legacy), 2*800*CAP+Q(sys.float_info.min))

    def test_every_return_adds_its_whole_volume(self):
        name = 'collar_bg_ret_k_m3'
        for giver, taker, hi, more in (('r', 'low', 1, {}), ('r', 'low', 3, {}), ('r', 'low', 0, {}), ('n', 'low', 5, {}),
                                       ('r', 'box', 7, {}), ('r', 'low', 9, dict(partition_total=True))):
            self.route('finite-stock:'+giver, taker, hi, **more)
        kept = self.gate()[1]
        self.assertEqual(_q(kept[name]), 400*(1+3))
        self.opened.update(kept)
        self.opened['layer']['age'] = 1
        found, again = self.gate()
        self.assertEqual(_q(again[name]), 2*400*(1+3))
        # A save without the sum loses only the sum.
        del self.opened[name]
        self.assertEqual(self.gate(), (found, {key: value for key, value in again.items() if key != name}))

    def test_what_the_argument_does_not_cover(self):
        def ray(x, y):
            return lambda: self.ridge.update(birth_ray=[_enc(Q(v)) for v in (x, y, 0)])
        def ring(inner, outer):
            return lambda: self.opened['layer'].update(ring=[_enc(inner), _enc(outer)])
        cases = dict(
            retired=lambda: self.layers.update(retired=dict(x=1)), triggered=lambda: setattr(self, 'triggers', dict(x=1)),
            another=lambda: self.layers['active'].update(x=dict(h_by_cell={})),
            tilted=lambda: self.rates.update(R=[_enc(Q(1, 10**30)), _enc(0), _enc(0)]),
            unknown=lambda: self.ridge.pop('birth_ray'), across=ray(1., .04),
            reached=ray(1., .043458),                               # only once the box has grown by the motion
            deep=ring(5753501, 6371000), shallow=ring(5711000, 6300000),
            high=lambda: self.route('finite-stock:r', 'high'), nowhere=lambda: self.route('finite-stock:r', 'gone'),
            old=lambda: self.opened['layer'].update(age=2), second=lambda: self.opened['layer'].update(age=1))
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp()
                change()
                self.assertEqual(self.gate(), (None, {}))
        for name, x, y in (('beside', 1., .05), ('other side', 1., -.05), ('behind', -1., 0.)):
            with self.subTest(name):
                self.setUp()
                ray(x, y)()
                self.assertIsNotNone(self.gate()[0])

    def test_the_second_interval_takes_the_worse_of_both(self):
        first, kept = self.gate()
        self.opened.update(kept)
        self.opened['layer']['age'] = 1
        second = self.gate()[0]
        self.assertAlmostEqual(second, math.log(1200)-(95000-4*68)**2/(32*D), 6)
        for change, value in (('collar_bg_speed_m', 272), ('collar_bg_ret_max_k', 500)):
            with self.subTest(change):
                self.opened.update(kept, **{change: _enc(value)}, collar_bg_ret_r_top=_enc(5870000))
                self.assertGreater(self.gate()[0], second)
        room = 5891000-(5870000+2*68)-5000-4*68
        self.assertAlmostEqual(self.gate()[0], math.log(3*500)-room**2/(8*D), 5)
        self.opened.update(kept, collar_bg_ret_max_k=_enc(500), collar_bg_ret_r_top=_enc(5890000))
        self.assertEqual(self.gate(), (None, {}))
