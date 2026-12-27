"""The wall field at an interval boundary, through plain JSON."""
from fractions import Fraction as Q
import json
import math
import unittest

import numpy as np

from atlas_tectonics._private.integration.heat import contact_field, contact_layer, contact_outer, contact_profile


def values(shape):
    data = (np.arange(math.prod(shape), dtype=float)/17).reshape(shape)
    data.flat[0] = -0.
    return data


class MovingProfile(unittest.TestCase):
    def test_next_step_sees_the_same_field_and_wall_jumps(self):
        top = Q(205, 3)
        layer = contact_layer.birth_moving('trench', 0, 100, low=0, high=100,
                                           inner_m=3480000, outer_m=6371000, opening=(5891000, 6191000, 300000))
        case = contact_field._Case(layer, 1, top, None, lambda f: 0., None, None, 2)
        x, s, z = len(case.depth), case.shape[1], len(case.along)
        need = {'x+': values((s, z)), 'z-': values((x, s)), 'z+': -values((x, s))}
        source = dict(change=values(case.shape), need=need, outer=top, degree=2)
        prior = contact_profile.decode(json.loads(json.dumps(contact_profile.encode(source))))
        self.assertEqual(prior['degree'], 2)
        self.assertIsInstance(prior['outer'], Q)
        self.assertIsNone(contact_outer.changed(prior['outer'], 1, top))
        self.assertEqual(prior['change'].shape, case.shape)
        self.assertEqual(prior['change'].tobytes(), source['change'].tobytes())
        for wall, jump in need.items():
            self.assertEqual(prior['need'][wall].shape, jump.shape)
            self.assertEqual(prior['need'][wall].tobytes(), jump.tobytes())

        # Only the initial trace matters. Leave the three later stages fixed.
        case.data = lambda f: dict(need=need)

        def trace(profile):
            step = contact_field.Step(case, 0., .5, (profile['change'], dict(need=profile['need'])))
            return step.at([case.far-10, 6041000, 6041000], 15., [0., 10-case.side, case.side-10], 0.)

        for expected, actual in zip(trace(source), trace(prior), strict=True):
            np.testing.assert_array_equal(actual, expected)

    def test_changed_speed_keeps_the_outer_history_as_an_array(self):
        line, _ = contact_outer._line()
        outer = values((len(line.x), len(contact_layer.NODES))).T
        source = dict(change=np.zeros((1, 1, 1)), need={}, degree=4, outer=outer)
        prior = contact_profile.decode(json.loads(json.dumps(contact_profile.encode(source))))
        self.assertIsInstance(prior['outer'], np.ndarray)
        self.assertEqual(prior['outer'].shape, outer.shape)
        self.assertEqual(prior['outer'].tobytes(), outer.tobytes())
