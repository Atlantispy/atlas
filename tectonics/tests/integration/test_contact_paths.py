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

        # The full midpoint falls outside X-. The actual quarter leg
        # samples dY/dX at one metre from the wall, not on the wall.
        curve = field(1e-5*np.linspace(0., 300000., 5)**2, dx=8.)
        short = backtrace(curve, 5891002., 500., 62500., 1., steps=1, stop_at_wall=True)
        self.assertEqual(short.wall, -1)
        np.testing.assert_allclose(short.gradient, [-5e-6, 1., 0.], rtol=0, atol=1e-12)

    def test_entry_gradient_includes_hit_time_slip_clock_and_heating(self):
        layer = birth_moving('trench', 1573, 1473, low=1473, high=1573,
                             inner_m=5711000, outer_m=6371000, opening=(5853500, 6191000, 250000))
        # X speed varies with Y, so a sideways shift changes the entry time too.
        rock = field(0., (4+.01*(np.linspace(-100000., 100000., 5)-20))[:, None, None], -2.)
        rock.power = np.full((2, 2, 2), float(2*HEAT_CAPACITY/DURATION))

        def profile(wall, point, t, clock):
            np.testing.assert_array_equal(wall, -1)
            # Normal extension is arbitrary and must cancel from the answer.
            space = np.broadcast_to([17., 2., 3.], point.shape)
            rise = (point-[5891000., 20., 62500.]) @ space[0]
            return 1500+rise+5*t+7*clock/float(DIFFUSED), space, 5., 7/float(DIFFUSED)

        sheet = BirthSheet(rock, layer, None, incoming=profile)
        # Inside duration l = (X-base)/(4+.01*(Y-20)). At the stated Z
        # the profile plus heating is 1505 + 2*(Y-20) + (6-5+7+2)*l.
        k, g = sheet([5891000., 5891002., 5966000.], 20., 62500., 1.)
        np.testing.assert_allclose(k[:2], [1505., 1510.], rtol=0, atol=1e-8)
        np.testing.assert_allclose(g[:2], [[2.5, 2., 3.], [2.5, 1.9875, 3.]], rtol=0, atol=1e-6)
        reference = BirthSheet(rock, layer, None)
        value, slope = reference(5966000., 20., 62500., 1.)
        self.assertAlmostEqual(k[2], value)
        np.testing.assert_allclose(g[2], slope)
        with self.assertRaisesRegex(Refused, 'reaches the collar wall'):
            reference(5891000., 20., 62500., 1.)
        with self.assertRaisesRegex(Refused, 'change of entry'):
            sheet(5891003.999, 20., 62500., 1.)

        # A sub-ulp normal step at the base is already an entry. The
        # tangent Z wall is not a simultaneous entry. No shifted stencil.
        slow = field(14., dx=8.7e-7)
        f = .00642558
        slow.power = np.zeros_like(slow.power)

        def linear(wall, point, t, clock):
            np.testing.assert_array_equal(wall, -1)
            np.testing.assert_allclose(t, f, atol=0., rtol=2e-16)
            np.testing.assert_array_equal(clock, 0.)
            return 1500+t, np.zeros_like(point), 1., 0.

        k, g = BirthSheet(slow, layer, None, incoming=linear)(5891000., -.113, -125000., f)
        self.assertEqual(k, 1500+f)
        np.testing.assert_allclose(g, [-1/8.7e-7, 0., 0.])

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
