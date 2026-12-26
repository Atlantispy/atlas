"""#76. How a rate frozen at the start of a step affects plate rotation."""
import math
import unittest

from atlas_tectonics._fixtures.tests.i04_fixtures import hemispheres
from atlas_tectonics.integration.geometry.differential_coupling import _motion_from_rates
from atlas_tectonics.kinematics import Rotation


def _kinematics():
    network = hemispheres(4)
    result = {}
    for b in (0., .5):
        a = .2
        exact = a if b == 0 else a*math.expm1(b)/b
        errors = []
        for n in (1, 2, 4, 8):
            turn = Rotation((1., 0., 0., 0.))
            theta = 0.
            for _ in range(n):
                rates = [(0., 0., a+b*theta) if p == 'north' else (0., 0., 0.) for p in network.plate_ids]
                motion = _motion_from_rates(network, network.step+1, 1/n, rates, (), ())
                turn = turn.then(dict(motion.rotations)['north'])
                x, y, _ = turn.matrix[:, 0]
                theta = math.atan2(y, x)
            errors.append(abs(theta-exact))
        result['constant' if not b else 'feedback'] = errors
    return result


class TimeAccuracy(unittest.TestCase):
    def test_frozen_rates(self):
        row = _kinematics()
        self.assertLess(max(row['constant']), 1e-14)
        for coarse, fine in zip(row['feedback'][:-1], row['feedback'][1:], strict=True):
            self.assertGreater(coarse, fine)


if __name__ == '__main__':
    unittest.main()
