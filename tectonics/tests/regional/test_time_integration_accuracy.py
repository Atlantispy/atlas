"""#76. Off-chain regional Lie splitting and frozen-rate rotation controls."""
import json
import math
import sys
import unittest

import numpy as np

from atlas_tectonics._fixtures.tests.i04_fixtures import hemispheres
from atlas_tectonics.integration.geometry.differential_coupling import _motion_from_rates
from atlas_tectonics.kinematics import Rotation
from tests.fixtures.regional_evolution3d_fixtures import PLASTIC, advance, full_stocks, initial, prepare


def _split():
    cells = (3, 3, 3)
    x, _, z = (np.indices(cells)+.5)/3
    temperature = 1.5+.2*(x-z)
    _, y, height = np.indices((7, 7, 7)).reshape(3, -1)/6
    velocity = np.zeros((height.size, 3))
    velocity[:, 0] = .12*height*(1+y)
    fields = {}
    with prepare(PLASTIC, cells=cells, heating=True, mechanics_method='direct', pressure_space='q1-p0') as plan:
        start = initial(plan, T=temperature, histories={'formation': 0.})
        supply = full_stocks(plan)
        for n in (1, 2, 4, 8):
            state, stocks = start, supply
            for _ in range(n):
                step = advance(plan, state, .1/n, velocity_m_s=velocity, boundary_stocks=stocks)
                state, stocks = step.state, step.transport.boundary_stocks
            mass = state.array('component_mass_kg').sum(axis=0)
            fields[n] = (state.array('enthalpy_j'), state.array('tracer:accumulated_strain_ii')/mass)
    result = {}
    for i, name in enumerate(('enthalpy_j', 'specific_strain')):
        rms = [float(np.sqrt(np.mean((fields[n][i]-fields[2*n][i])**2))) for n in (1, 2, 4)]
        result[name] = dict(successive_rms=rms,
                            ratios=[a/b if min(a, b) > 1e-8 else None for a, b in zip(rms[:-1], rms[1:], strict=True)])
    return result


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
    def test_regional_split(self):
        for name, row in _split().items():
            for ratio in row['ratios']:
                self.assertIsNotNone(ratio, name)
                self.assertTrue(1.5 <= ratio <= 2.5, (name, ratio))

    def test_frozen_rates(self):
        row = _kinematics()
        self.assertLess(max(row['constant']), 1e-14)
        for coarse, fine in zip(row['feedback'][:-1], row['feedback'][1:], strict=True):
            self.assertGreater(coarse, fine)


if __name__ == '__main__':
    if sys.argv[1:] == ['--json']:
        print(json.dumps(dict(steps=[1, 2, 4, 8], off_chain_split=_split(),
                              frozen_rate_errors_rad=_kinematics()), allow_nan=False))
    else:
        unittest.main()
