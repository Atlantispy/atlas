"""Opening background contributions for the first two moving intervals."""
from fractions import Fraction as Q
import math
import sys
from types import SimpleNamespace as NS
import unittest

import numpy as np
from scipy.special import erfcx

from atlas_tectonics._private.integration.heat import contact_background as bg, contact_layer as layer, contact_score
from atlas_tectonics.integration.heat.mimetic_heat import _enc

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
