"""First-interval Q2 path trial (#138)."""
import math
import unittest

import numpy as np

from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet, Interior
from atlas_tectonics._private.integration.heat.contact_layer import (
    DIFFUSED, DURATION, HEAT_CAPACITY, Refused, birth_moving,
)
from atlas_tectonics._private.integration.heat.contact_paths import backtrace
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot

if __package__:
    from .test_contact_interior import source
else:
    from test_contact_interior import source


def field(dy, dx=0., dz=0.):
    stage = source()
    # Mechanical node and component order is Y,Z,X.
    nodes = np.zeros((5, 5, 5, 3))
    nodes[..., 0] = dy
    nodes[..., 1] = dz
    nodes[..., 2] = dx
    stage.source_stage.initial_mechanics = RegionalMechanicalSnapshot(
        {}, dict(velocity_m_s=nodes.reshape(-1, 3)/float(DURATION)))
    return Interior(stage)


class BirthPaths(unittest.TestCase):
    def test_field_receives_the_box_and_a_sheared_birth_step(self):
        from atlas_tectonics._private.integration.heat import contact_field
        from atlas_tectonics.integration.heat.mimetic_heat import _q

        layer = birth_moving('trench', 1573, 1473, low=1473, high=1573,
                             inner_m=5711000, outer_m=6371000, opening=(5853500, 6191000, 250000))
        # One interval moves Y by 8 + .02*(X-mid) m. Uniform heating adds 2 K.
        rock = field(8+.02*np.linspace(-150000., 150000., 5))
        rock.power = np.full((2, 2, 2), float(2*HEAT_CAPACITY/DURATION))
        inner = BirthSheet(rock, layer, None)
        case = contact_field._Case(inner.field_record(layer), 0, 68., None, lambda f: 0., inner, rock.rock, 4)
        self.assertEqual((case.base, case.far, case.side), (5891000, 6191000, 125000))
        self.assertEqual(_q(layer['opening'][0]), 5853500)
        x = np.array([[6042000.], [6043000.]])
        y = np.array([14., 66.])
        kelvin, grad = case.inner(x, y, 125000., .5)
        width = math.sqrt(4*float(DIFFUSED)*(.5+.02**2*.5**3/3))
        normal = (y-.5*(8+.02*(x-6041000)))/width
        expected = 1524-50*np.vectorize(math.erf)(normal)
        slope = -100*np.exp(-normal**2)/(math.sqrt(math.pi)*width)
        np.testing.assert_allclose(kelvin, expected, rtol=0, atol=1e-10)
        np.testing.assert_allclose(grad, slope[..., None]*[-.01, 1., 0.], rtol=0, atol=1e-9)
        with self.assertRaises(Refused):
            BirthSheet(rock, dict(layer, age=1), None)

    def test_broadcast_crossings_and_outgoing_side_at_zero(self):
        # In the +Z half the two X columns have powers (2,6) and (3,7).
        y = np.array([0., 1., 7.])
        paths = backtrace(field(8.), np.array([[5966000.], [6116000.]]), y, 62500., .5, steps=1)
        np.testing.assert_allclose(paths.point[..., 1], [y-4, y-4], atol=1e-13)
        np.testing.assert_allclose(paths.clock, float(DIFFUSED)/2)
        expected = np.array([[1., 1.5, 3.], [1.5, 2., 3.5]])
        np.testing.assert_allclose(paths.heating, expected*float(DURATION/HEAT_CAPACITY))
        reverse = backtrace(field(-8.), 5966000., 0., 62500., .5)
        self.assertAlmostEqual(float(reverse.heating)/float(DURATION/HEAT_CAPACITY), 3.)

        # Opposite X departures below one ulp. Y=+1 also cuts the first step.
        rock = field(60., dx=np.linspace(-2e-14, 2e-14, 5)[None, :, None])
        tiny = backtrace(rock, 6041000., [-1., 1.], [[62500.], [-62500.]], .5)
        np.testing.assert_array_equal(tiny.point[..., 0], 6041000.)
        np.testing.assert_allclose(tiny.point[..., 1], [[-31., -29.], [-31., -29.]])
        np.testing.assert_allclose(tiny.heating*float(HEAT_CAPACITY/DURATION),
                                   [[1., 1.+4/60], [.5, .5+4/60]])

    def test_shear_only_in_last_quarter_of_forward_history(self):
        # x crosses from -3 to +1. The label has zero X slope up to that
        # crossing, then -2*(t-.75), so the clock gains 4*(.25)^3/3.
        rock = field(2*np.maximum(0., np.linspace(-150000., 150000., 5)), dx=4.)
        paths = backtrace(rock, 6041001., 500., 62500., 1., steps=4)
        np.testing.assert_allclose(paths.point, [6040997., 499.75, 62500.], atol=1e-9, rtol=0)
        np.testing.assert_allclose(paths.gradient, [-.5, 1., 0.], atol=1e-12)
        self.assertAlmostEqual(float(paths.clock)/float(DIFFUSED), 1+1/48, places=11)

        # At X = mid + 1 m the diffused 4 K/interval step adds 1.997309 K
        # and 0.008010 K/m to the sheet, alongside the shear and clock slopes.
        rock.power = np.zeros_like(rock.power)
        rock.power[1] = float(4*HEAT_CAPACITY/DURATION)
        layer = birth_moving('trench', 1500, 1600, low=1500, high=1600,
                             inner_m=5711000, outer_m=6371000, opening=(5853500, 6191000, 250000))
        kelvin, grad = BirthSheet(rock, layer, None)(6041001., 500., 62500., 1.)
        clock = float(DIFFUSED)*(1+1/48)
        across = 100*math.exp(-499.75**2/(4*clock))/math.sqrt(4*math.pi*clock)
        self.assertAlmostEqual(float(kelvin), 1550+50*math.erf(499.75/math.sqrt(4*clock))+1.997309, delta=1e-5)
        x_slope = -.5*across-.5*across*499.75/clock*float(DIFFUSED)/16+.008010
        np.testing.assert_allclose(grad, [x_slope, across, 0.], rtol=0, atol=1e-2)

        # The full midpoint falls outside X-. The actual quarter leg
        # samples dY/dX at one metre from the wall, not on the wall.
        curve = field(1e-5*np.linspace(0., 300000., 5)**2, dx=8.)
        short = backtrace(curve, 5891002., 500., 62500., 1., steps=1, stop_at_wall=True)
        self.assertEqual(short.wall, -1)
        np.testing.assert_allclose(short.gradient, [-5e-6, 1., 0.], rtol=0, atol=1e-12)

    def test_stop_each_path_at_its_own_wall_or_birth(self):
        # The second path crosses the Y seam before entering from the base.
        # The third reaches Y- first even though the full step passes X- too.
        rock = field(8., 4., -2.)
        for steps in (1, 4):
            path = backtrace(rock, [5891000., 5891003., 5891003., 5966000., 5966000.],
                             [20., 2., -99999., 20., 20.],
                             [62500., 62500., 62500., 124999., 62500.], 1.,
                             steps=steps, stop_at_wall=True)
            np.testing.assert_array_equal(path.wall, [-1, -1, -2, 3, 0])
            np.testing.assert_allclose(path.fraction, [1., .25, .875, .5, 0.], atol=1e-12)
            np.testing.assert_allclose(path.point[:, 1], [20., -4., -100000., 16., 12.])
            np.testing.assert_allclose(path.clock, float(DIFFUSED)*(1-path.fraction), atol=1e-10)
            np.testing.assert_allclose(path.heating*float(HEAT_CAPACITY/DURATION), [0., 2.5, .25, 3., 6.])
        for axis, point in [(1, (6191000., 20., 62500.)), (2, (5966000., 100000., 62500.)),
                            (-3, (5966000., 20., -125000.))]:
            hit = backtrace(field(-8., -4., 2.), *point, .5, stop_at_wall=True)
            self.assertEqual((hit.wall, hit.fraction, hit.heating), (axis, .5, 0.))
        with self.assertRaisesRegex(Refused, 'simultaneous'):
            backtrace(rock, 5891000., -100000., 62500., .5, stop_at_wall=True)
        self.assertEqual(backtrace(rock, 5891004., 20., 62500., 1., steps=1).wall, 0)

    def test_birth_and_unsupported_continuations(self):
        still = field(0.)
        at_birth = backtrace(still, 5966000., 0., 62500., 0.)
        np.testing.assert_array_equal(at_birth.inverse, np.eye(3))
        self.assertEqual((at_birth.heating, at_birth.clock), (0., 0.))
        with self.assertRaises(Refused):
            backtrace(still, 5966000., 0., 62500., 1.)
        with self.assertRaises(Refused):
            backtrace(field(8.), 5966000., -99994., 62500., 1., steps=1)

    def test_even_motion_on_seams_uses_contributing_weight_roundoff_bound(self):
        def uniform(dy, dx=0., dz=0.):
            rock = field(dy, dx=dx, dz=dz)
            rock.power = np.zeros_like(rock.power)
            return rock

        # 400 non-dyadic uniform-motion tangent paths across z=0 and x=mid_x.
        rng = np.random.default_rng(138)
        xs = np.concatenate((rng.uniform(5891000., 6191000., 200), np.full(200, 6041000.)))
        ys = rng.uniform(-99990., 99990., 400)
        zs = np.concatenate((np.zeros(200), rng.uniform(-125000., 125000., 200)))
        paths = backtrace(uniform(14.), xs, ys, zs, .5)
        np.testing.assert_allclose(paths.point[:, 0], xs, rtol=0, atol=1e-12)
        np.testing.assert_allclose(paths.point[:, 1], ys-7., rtol=0, atol=1e-12)
        np.testing.assert_allclose(paths.point[:, 2], zs, rtol=0, atol=1e-12)
        np.testing.assert_allclose(paths.clock, .5*float(DIFFUSED), rtol=1e-13, atol=0)

        # Transverse affine motion and even normal shear across 29 non-dyadic points on z=0.
        x_nodes = np.linspace(-1., 1., 5)[None, None, :]
        z_nodes = np.linspace(-1., 1., 5)[None, :, None]
        trans = backtrace(uniform(14.+.02*x_nodes), 6191000., -50000., 0., .5)
        np.testing.assert_allclose(trans.point, [6191000., -50007.01, 0.], rtol=1e-15, atol=1e-12)
        sx = rng.uniform(5891000., 6191000., 29)
        sy = rng.uniform(-99990., 99990., 29)
        for amp in (3., .02):
            sheared = backtrace(uniform(14.+amp*z_nodes), sx, sy, np.zeros(29), .5)
            np.testing.assert_allclose(sheared.point[:, 0], sx, rtol=0, atol=1e-12)
            np.testing.assert_allclose(sheared.point[:, 1], sy-7., rtol=0, atol=1e-12)
            np.testing.assert_allclose(sheared.point[:, 2], 0., rtol=0, atol=1e-12)

        # Power jump across the same seam must still refuse.
        with self.assertRaisesRegex(Refused, 'unresolved tangent trace on a collar seam'):
            backtrace(field(14.), 6191000., -10., 0., .5)

        # 1e-12 slope kink must refuse, including with 1e6 in a non-incident cell or a
        # zero-weight 1e3 node on the upper chart.
        with self.assertRaisesRegex(Refused, 'unresolved tangent trace on a collar seam'):
            backtrace(uniform(14.+1e-12*np.maximum(0., z_nodes)), 6191000., -10., 0., .5)
        far_large = uniform(14.+1e-12*np.maximum(0., z_nodes))
        far_large.nodes = far_large.nodes.copy()
        far_large.nodes[0, 0, 0, 1, 0, 0, 0] = 1e6/float(DURATION)
        with self.assertRaisesRegex(Refused, 'unresolved tangent trace on a collar seam'):
            backtrace(far_large, 6191000., -10., 0., .5)
        zero_wt = uniform(np.maximum(0., z_nodes)*1e-12)
        zero_wt.nodes = zero_wt.nodes.copy()
        zero_wt.nodes[1, 0, 1, 1, 1, 1, 2] = 1e3
        with self.assertRaisesRegex(Refused, 'unresolved tangent trace on a collar seam'):
            backtrace(zero_wt, 6191000., -50000., 0., .5)
        with self.assertRaisesRegex(Refused, 'unresolved tangent trace on a collar seam'):
            backtrace(uniform(14., dz=1e-12*np.maximum(0., z_nodes)), 6191000., -10., 0., .5)
        nan_field = uniform(14.)
        nan_field.nodes = nan_field.nodes.copy()
        nan_field.nodes[1, 0, 1, 1, 0, 0, 0] = np.nan
        with self.assertRaisesRegex(Refused, 'unresolved tangent trace on a collar seam'):
            backtrace(nan_field, 6191000., -10., 0., .5)


class CarriedPaths(unittest.TestCase):
    def _layer(self, age):
        return dict(birth_moving('trench', 1573, 1473, low=1473, high=1573,
                                 inner_m=5711000, outer_m=6371000, opening=(5853500, 6191000, 250000)),
                    age=age)

    def test_single_stage_parity_and_two_stage_analytical_shear_clock(self):
        from atlas_tectonics._private.integration.heat.contact_paths import backtrace_stages

        a0, a1, f = .2, -.15, .6
        s0 = field(40.+a0*np.linspace(-150000., 150000., 5), dx=30., dz=1.)
        s1 = field(60.+a1*np.linspace(-150000., 150000., 5), dx=-15., dz=1.)
        pts = (np.array([6020000., 6060000., 6041000.]), np.array([-300., 120., 500.]),
               np.array([-20000., 0., 25000.]))
        ref = backtrace(s0, *pts, .75)
        got = backtrace_stages([s0], *pts, .75)
        np.testing.assert_array_equal(got.point, ref.point)
        np.testing.assert_array_equal(got.clock, ref.clock)
        np.testing.assert_array_equal(got.heating, ref.heating)

        # Two stages with simple shear u_y = c_k + (a_k/T)(x - x_mid) have closed-form G_YY:
        # (1 + f) + a0^2 * (1/3 + f) + a0 * a1 * f^2 + a1^2 * f^3 / 3.
        r1 = backtrace_stages([s1], *pts, f)
        r0 = backtrace_stages([s0], r1.point[..., 0], r1.point[..., 1], r1.point[..., 2], 1.)
        chained = backtrace_stages([s0, s1], *pts, f)
        g_yy = (1+f)+a0**2*(1/3+f)+a0*a1*f**2+a1**2*f**3/3
        np.testing.assert_allclose(chained.clock, float(DIFFUSED)*g_yy, rtol=1e-13, atol=0)
        np.testing.assert_allclose(chained.heating, r1.heating+r0.heating, rtol=1e-13)
        np.testing.assert_allclose(chained.inverse, r0.inverse @ r1.inverse, rtol=1e-13)
        self.assertGreater(np.abs(chained.clock-(r0.clock+r1.clock)).max(), 1e-3*chained.clock.max())

    def test_stage_boundary_wall_touch_uses_earlier_stage_velocity(self):
        from atlas_tectonics._private.integration.heat.contact_paths import backtrace_stages

        # Inward stage-0 velocity: touching X+ exactly at t = 1 must pass back to birth.
        s0_in = field(0., dx=50.)
        s1_out = field(0., dx=-50.)
        reached = backtrace_stages([s0_in, s1_out], 6191000.-25., 100., 100., .5, stop_at_wall=True)
        self.assertEqual(int(reached.wall), 0)
        np.testing.assert_allclose(reached.point, [6191000.-50., 100., 100.], atol=1e-12)
        np.testing.assert_allclose(reached.clock, 1.5*float(DIFFUSED), rtol=1e-13, atol=0)

        # Outward stage-0 velocity: touching X+ at t = 1 must stop at wall == 1, fraction == 1.0.
        s0_out = field(0., dx=-50.)
        stopped = backtrace_stages([s0_out, s1_out], 6191000.-25., 100., 100., .5, stop_at_wall=True)
        self.assertEqual(int(stopped.wall), 1)
        np.testing.assert_allclose(stopped.fraction, 1., atol=1e-12)

    def test_carried_sheet_continuous_at_boundary_and_shares_birth_call(self):
        from atlas_tectonics._private.integration.heat.contact_interior import CarriedSheet

        s0 = field(25.+1e-4*np.linspace(-150000., 150000., 5), dx=10., dz=1.)
        s1 = field(20.+1.2e-4*np.linspace(-150000., 150000., 5), dx=12., dz=1.)
        s0.power = np.full((2, 2, 2), 2e-7)
        s1.power = np.full((2, 2, 2), 3e-7)
        bs = BirthSheet(s0, self._layer(0), None)
        cs = CarriedSheet(s1, [s0], self._layer(1), None)
        self.assertIsInstance(cs, BirthSheet)
        self.assertIs(type(cs).__call__, BirthSheet.__call__)
        self.assertEqual(s0.past, 0.)
        self.assertEqual(s1.past, 0.)
        x = np.array([5891000., 6041000., 6191000.])
        y = np.array([-400., 25., 700.])
        z = np.array([-125000., 0., 125000.])
        t_ref, g_ref = bs(x, y, z, 1.)
        t_got, g_got = cs(x, y, z, 0.)
        np.testing.assert_array_equal(t_got, t_ref)
        np.testing.assert_array_equal(g_got, g_ref)
        self.assertEqual(cs.field_record(self._layer(1)), bs.field_record(self._layer(1)))

    def test_three_stage_stop_at_wall_live_shrink(self):
        from atlas_tectonics._private.integration.heat.contact_paths import backtrace_stages

        # 3 stages exercise slice -> index array -> shrunk index array transitions.
        s0, s1, s2 = field(0., dx=-5.), field(0., dx=-50.), field(0., dx=-50.)
        got = backtrace_stages([s0, s1, s2], np.array([6190990., 6190950., 6041000.]),
                               np.array([100., 50., -50.]), np.array([100., 100., 100.]), .5, stop_at_wall=True)
        np.testing.assert_array_equal(got.wall, [1, 1, 0])
        np.testing.assert_allclose(got.fraction[:2], [2.3, 1.5], atol=1e-12)
        np.testing.assert_allclose(got.clock[2], 2.5*float(DIFFUSED), rtol=1e-13, atol=0)

    def test_refusals_for_birth_age_empty_stages_age_mismatch_and_horizon(self):
        from atlas_tectonics._private.integration.heat.contact_interior import CarriedSheet
        from atlas_tectonics._private.integration.heat.contact_layer import MOST_AGE
        from atlas_tectonics._private.integration.heat.contact_paths import backtrace_stages

        s0 = field(14.)
        with self.assertRaisesRegex(Refused, 'at least one stage'):
            backtrace_stages((), 6041000., 0., 0., .5)
        with self.assertRaisesRegex(Refused, 'BirthSheet'):
            CarriedSheet(s0, [], self._layer(0), None)
        with self.assertRaisesRegex(Refused, 'stage history length'):
            CarriedSheet(s0, [], self._layer(1), None)
        with self.assertRaisesRegex(Refused, 'collar horizon'):
            CarriedSheet(s0, [s0]*MOST_AGE, self._layer(MOST_AGE), None)
        with self.assertRaisesRegex(Refused, 'no pointwise slope'):
            BirthSheet(s0, self._layer(0), None)(6041000., 0., 0., 0.)
        with self.assertRaisesRegex(Refused, 'carried profile'):
            BirthSheet(s0, self._layer(1), None)
