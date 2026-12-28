"""Isolated X+ and Z entrant trials for the birth trench (#138)."""
import math
import unittest

import numpy as np
from scipy.special import erfc

from atlas_tectonics._private.integration.heat import contact_outer
from atlas_tectonics._private.integration.heat.contact_entrant import TrenchEntry
from atlas_tectonics._private.integration.heat.contact_layer import Refused

if __package__:
    from .test_contact_field import SIDE, SPEED, TOP, TURN, trench
else:
    from test_contact_field import SIDE, SPEED, TOP, TURN, trench


class Entrants(unittest.TestCase):
    def test_zero_inside_age_is_the_exterior_alone(self):
        record = trench(700, 800)
        incoming = TrenchEntry(record, SPEED, lambda f: TURN*f)
        wall = np.array([1, -3, 3])
        xyz = np.array([[TOP, -50., 100.], [6e6, 70., -SIDE], [6e6, 70., SIDE]])
        f = np.array([.125, .8, .8])
        t = incoming(wall, xyz, f, np.zeros(3))
        exterior = contact_outer.temperature(record, *xyz[:, :2].T, SPEED, f, TURN*f)
        np.testing.assert_allclose(t, exterior, rtol=0, atol=1e-10)

    def test_inside_clock_smooths_the_entry_without_turning_the_plate_again(self):
        incoming = TrenchEntry(trench(), SPEED, lambda f: TURN*f)

        value = incoming(np.array([3]), np.array([[6e6, -105., SIDE]]), np.array([.3]), np.array([20000.]))
        # Independent physical-Y quadrature of the issued exterior profile.
        nodes, w = np.polynomial.legendre.leggauss(48)
        cut = 6e6*math.tan(TURN*.3)
        expected = 0.
        for a, b in ((-2105., cut), (cut, 1895.)):
            y = (a+b+(b-a)*nodes)/2
            donor = contact_outer.temperature(trench(), 6e6, y, SPEED, .3, TURN*.3)
            expected += .5*(b-a)*np.dot(w*np.exp(-(y+105.)**2/80000.), donor)/math.sqrt(80000.*math.pi)
        self.assertAlmostEqual(float(value[0]), float(expected), places=7)

    def test_rock_that_came_in_at_birth_spreads_from_the_step(self):
        incoming, y = TrenchEntry(trench(), SPEED, lambda f: TURN*f), np.array([-300., 0., 105.])
        value = incoming(np.full(3, 1), np.stack((np.full(3, TOP), y, 0*y), axis=-1), np.zeros(3), np.full(3, 20000.))
        np.testing.assert_allclose(value, 50*erfc(-y/math.sqrt(80000.)), rtol=0, atol=1e-10)

    def test_no_missing_speed_history_or_unrelated_donor(self):
        with self.assertRaises(Refused):
            TrenchEntry(dict(trench(), age=1), SPEED, lambda f: TURN*f)
        incoming = TrenchEntry(trench(), SPEED, lambda f: TURN*f)
        for wall in (-1, 2):
            with self.assertRaises(Refused):
                incoming(np.array([wall]), np.array([[TOP, 10., 0.]]), np.array([.25]), np.zeros(1))
