"""Rock that enters the collar must not make heat flow at its walls (#138)."""
import math
import unittest

import numpy as np
from scipy.special import erfc

from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet, Interior
from atlas_tectonics._private.integration.heat.contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused, birth_moving
from atlas_tectonics._private.integration.heat.contact_paths import backtrace
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot

if __package__:
    from .test_contact_interior import source
else:
    from test_contact_interior import source

D, RISE, BEND, WARM = float(DIFFUSED), 13.8, .004, .007           # m2, m, 1 and K an interval
LAYER = birth_moving('trench', 1500, 1600, low=1500, high=1600, inner_m=5711000, outer_m=6371000,
                     opening=(5891000, 6191000, 250000))
WALLS = {'x-': (0, 5891000.), 'x+': (0, 6191000.), 'z-': (2, -125000.), 'z+': (2, 125000.)}


class Skin(unittest.TestCase):
    def test_the_slope_at_every_wall_is_that_of_rock_there_since_birth(self):
        """Rock comes in through one wall and rises faster by BEND a metre behind it. The layer is then one error function,
        exactly, as wide as shear makes it. Nothing in it depends on where the wall is, or on how slowly rock comes in."""
        y = np.array([-300., -20., 0., 20., 300.])
        for name, (axis, wall) in WALLS.items():
            for speed in (100., 1., .01, 1e-6):
                enters = -speed if name[1] == '+' else speed
                stage = source()
                moves = np.zeros((5, 5, 5, 3))                           # by y, z, x, and so are the vectors
                away = np.linspace(-1, 1, 5)*(150000. if axis == 0 else 125000.)+(6041000. if axis == 0 else 0.)-wall
                moves[..., 0] = RISE+BEND*(away if axis == 0 else away[:, None])
                moves[..., 2 if axis == 0 else 1] = enters
                stage.source_stage.initial_mechanics = RegionalMechanicalSnapshot(
                    {}, dict(velocity_m_s=moves.reshape(-1, 3)/float(DURATION)))
                rock = Interior(stage)
                rock.power = np.full((2, 2, 2), WARM*float(HEAT_CAPACITY/DURATION))

                def entered(*_):
                    self.fail('the walls do not ask what came in')
                sheet, place = BirthSheet(rock, LAYER, None, incoming=entered), [6000000., y, 50000.]
                place[axis] = wall
                for f in (.001, .5, 1.):
                    with self.subTest(name, speed=speed, f=f):
                        kelvin, slope = sheet(*place, f)
                        wide = math.sqrt(4*D*(f+BEND**2*f**3/3))
                        up = (y-RISE*f+BEND*enters*f*f/2)/wide
                        across = 100/math.sqrt(math.pi)/wide*np.exp(-up**2)
                        np.testing.assert_allclose(kelvin, 1500+50*erfc(-up)+WARM*f, rtol=0, atol=1e-7)
                        np.testing.assert_allclose(slope[:, 1], across, rtol=1e-7)
                        np.testing.assert_allclose(slope[:, axis], -BEND*f*across, rtol=0, atol=1e-7)

    def test_it_is_not_followed_far_beyond_the_walls(self):
        stage = source()
        moves = np.zeros((5, 5, 5, 3))
        moves[..., 2] = 16000.
        stage.source_stage.initial_mechanics = RegionalMechanicalSnapshot({}, dict(velocity_m_s=moves.reshape(-1, 3)/float(DURATION)))
        sheet = BirthSheet(Interior(stage), LAYER, None)
        sheet(5891000., 20., 50000., .9)
        with self.assertRaisesRegex(Refused, 'reaches'):
            sheet(5891000., 20., 50000., .95)
        # The rock itself still ends at the walls, for whoever asks what it carries in.
        path = backtrace(sheet.interior, 5891000., 20., 50000., .9, stop_at_wall=True)
        self.assertEqual((path.wall, path.fraction), (-1, .9))


if __name__ == '__main__':
    unittest.main()
