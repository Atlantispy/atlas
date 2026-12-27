"""Isolated X+ and Z entrant trials for the birth trench (#138)."""
import math
import unittest

import numpy as np

from atlas_tectonics._private.integration.heat import contact_outer
from atlas_tectonics._private.integration.heat.contact_entrant import TrenchEntry
from atlas_tectonics._private.integration.heat.contact_layer import Refused

if __package__:
    from .test_contact_field import D, SIDE, SPEED, TOP, TURN, trench
else:
    from test_contact_field import D, SIDE, SPEED, TOP, TURN, trench


class Entrants(unittest.TestCase):
    def test_zero_inside_age_is_the_exterior_alone(self):
        record = trench(700, 800)
        incoming = TrenchEntry(record, SPEED, lambda f: TURN*f)
        wall = np.array([1, -3, 3])
        xyz = np.array([[TOP, -50., 100.], [6e6, 70., -SIDE], [6e6, 70., SIDE]])
        f = np.array([.125, .8, .8])
        t, grad, rate, curvature = incoming(wall, xyz, f, np.zeros(3))
        exterior = contact_outer.temperature(record, *xyz[:, :2].T, SPEED, f, TURN*f)
        np.testing.assert_allclose(t, exterior, rtol=0, atol=1e-10)
        np.testing.assert_array_equal(grad[:, 2], 0.)
        for a in (grad, rate, curvature):
            np.testing.assert_array_equal(a[1], a[2])

    def test_front_takes_the_mean_of_the_two_clock_limits(self):
        # With no rotation T_f = D*T_yy on the right and D*T_yy-v*T_y
        # on the left at Y=0. Their common time derivative fixes the mean.
        incoming = TrenchEntry(trench(), SPEED, lambda f: 0.)
        xyz = np.array([[TOP, 0., 100.]])
        _, grad, rate, curvature = incoming(np.array([1]), xyz, np.array([.5]), np.zeros(1))
        speed = float(SPEED)*TOP/6371000
        self.assertAlmostEqual(float(D*curvature[0]), float(rate[0]+.5*speed*grad[0, 1]), places=8)

    def test_inside_clock_smooths_the_entry_without_turning_the_plate_again(self):
        incoming = TrenchEntry(trench(), SPEED, lambda f: TURN*f)

        def sample(x=6e6, y=-105., f=.3, c=20000.):
            return incoming(np.array([3]), np.array([[x, y, SIDE]]), np.array([f]), np.array([c]))

        value, grad, rate, curvature = sample()
        # Independent physical-Y quadrature of the issued exterior profile.
        nodes, w = np.polynomial.legendre.leggauss(48)
        cut = 6e6*math.tan(TURN*.3)
        expected = 0.
        for a, b in ((-2105., cut), (cut, 1895.)):
            y = (a+b+(b-a)*nodes)/2
            donor = contact_outer.temperature(trench(), 6e6, y, SPEED, .3, TURN*.3)
            expected += .5*(b-a)*np.dot(w*np.exp(-(y+105.)**2/80000.), donor)/math.sqrt(80000.*math.pi)
        self.assertAlmostEqual(float(value[0]), float(expected), places=7)
        for name, at, delta, partial in (('x', 6e6, 20., grad[0, 0]), ('y', -105., .01, grad[0, 1]),
                                         ('f', .3, 1e-5, rate[0]), ('c', 20000., 1., curvature[0])):
            plus = sample(**{name: at+delta})[0][0]
            minus = sample(**{name: at-delta})[0][0]
            np.testing.assert_allclose(partial, (plus-minus)/(2*delta), rtol=1e-5, atol=1e-11)

    def test_no_birth_slope_or_unrelated_donor(self):
        with self.assertRaises(Refused):
            TrenchEntry(dict(trench(), age=1), SPEED, lambda f: TURN*f)
        incoming = TrenchEntry(trench(), SPEED, lambda f: TURN*f)
        for wall, f in ((-1, .25), (2, .25), (1, 0.)):
            with self.assertRaises(Refused):
                incoming(np.array([wall]), np.array([[TOP, 10., 0.]]), np.array([f]), np.zeros(1))
