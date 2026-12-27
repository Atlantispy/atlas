"""Fixed heat faces as an element edge sweeps across them."""
from fractions import Fraction as Q
import math
from types import SimpleNamespace
import unittest
import weakref

import numpy as np

from atlas_tectonics._private.integration.heat.contact_layer import CONDUCTIVITY, DURATION, Refused
from atlas_tectonics._private.integration.heat.contact_tiles import FixedTiles


def face(a, b, pair):
    return np.array([[a, 0, -2], [b, 0, -2], [b, 0, 0], [a, 0, 0]]), [(cell, 1) for cell in pair]


def field(slope):
    def evaluate(x, y, z, f):
        x, y, z = np.broadcast_arrays(x, y, z)
        gradient = np.zeros(x.shape+(3,))
        gradient[..., 1] = slope(x, z, f)
        return y*gradient[..., 1], gradient
    return evaluate


class Step:
    cuts = ([1., 2.25, 5.], [-5., 0., 1., 5.], [-2., -.6, 2.])

    def __init__(self, start, end, turned):
        self.start, self.end = start, end
        self.case = SimpleNamespace(base=1., far=5., side=2., turned=turned,
                                    inner=field(lambda x, z, f: -1/math.sqrt(f)))
        self.at = field(lambda x, z, f: 3*(x > 2.25)+2*(z > -.6)+(-x*math.tan(turned(f)) > 1))


class Tiles(unittest.TestCase):
    def test_swept_edge_and_split_faces(self):
        start, end = math.atan(.25), math.atan(.75)
        speed = end-start
        watch = FixedTiles({'a': face(1, 2, 'ae'), 'b': face(2, 3, 'ea')}, {'a': 0, 'e': 4}, None)
        for low, high in [(0., .25), (.25, 1.)]:
            step = Step(low, high, lambda f: -start-speed*f)
            ref = weakref.ref(step)
            watch(step)
            del step
            self.assertIsNone(ref())

        # The width beyond the swept edge grows as b - cot(angle), then stays at b - a.
        def beyond(b):
            birth = math.atan(1/b)
            if birth >= end:
                return 0.
            return (b*(end-birth)-math.log(math.sin(end)/math.sin(birth)))/speed

        unit = CONDUCTIVITY*DURATION
        for name, sign, width in [('a', 1, beyond(2)), ('b', -1, beyond(3)-beyond(2)+3*.75)]:
            windows = [(a, b, pair) for (key, a, b), pair in watch.windows.items() if key == name]
            self.assertIn(.25, [b for _, b, _ in windows])
            self.assertEqual(watch.by_face[name], tuple(sum(pair[i] for _, _, pair in windows) for i in (0, 1)))
            for a, b, (heat, change) in windows:
                self.assertIsInstance(change, Q)
                self.assertAlmostEqual(float(heat/unit), 4*sign*(math.sqrt(b)-math.sqrt(a)), places=12)
            self.assertAlmostEqual(float(watch.by_face[name][1]/unit), -sign*(2*width+1.2), places=7)

    def test_no_bounding_box_or_extrapolation(self):
        corners, owners = face(1, 2, 'ae')
        index = {'a': 0, 'e': 4}
        with self.assertRaises(Refused):
            FixedTiles({'cut': (corners[:3], owners)}, index, None)
        watch = FixedTiles({'whole': (corners, owners)}, index, None)
        with self.assertRaises(Refused):
            watch(Step(0., 1., lambda f: -math.atan(3)*f))
