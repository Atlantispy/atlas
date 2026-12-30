"""Private S8 collar field tests (#138)."""
from fractions import Fraction as Q
from types import SimpleNamespace
import unittest

import numpy as np

from atlas_tectonics._private.integration.heat.contact_interior import Interior, fixed_tiles, tile_heat
from atlas_tectonics._private.integration.heat.contact_layer import CONDUCTIVITY, DURATION, Refused
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot


def source():
    # Local coordinates are east, north, up. Use unequal widths to expose a wrong gradient scale.
    owner = SimpleNamespace(cells=(2, 2, 2), _native=SimpleNamespace(cells=(2, 2, 2)),
                            _exact=((5891000, -100000, -125000),
                                    ((0, 0, 1), (1, 0, 0), (0, 1, 0)), (100000, 125000, 150000)))
    grid = np.linspace(-1, 1, 5)
    y, z, x = np.meshgrid(grid, grid, grid, indexing='ij')
    nodes = np.stack((3*x*z+y*y, x*x*y*y*z*z, 5*x+abs(y)-z), axis=-1)
    velocity = RegionalMechanicalSnapshot({}, dict(velocity_m_s=nodes.reshape(-1, 3)))
    audit = RegionalMechanicalSnapshot({}, dict(total_heat_source_w_m3=np.arange(8.).reshape(2, 2, 2),
                                                viscous_dissipation_w_m3=np.full((8, 27), 42.)))
    return SimpleNamespace(_owner=owner, source_stage=SimpleNamespace(initial_mechanics=velocity, source_audit=audit))


class Issued(unittest.TestCase):
    def test_frozen_rock_on_broadcast_volume_and_wall(self):
        field = Interior(source())
        x, y, z = np.ogrid[-1:1:21j, -1:1:23j, -1:1:19j]
        velocity = field.rock(6041000+150000*x, 100000*y, 125000*z, 0.)
        exact = np.stack((5*x+abs(y)-z, 3*x*z+y*y, (x*y*z)**2), axis=-1)
        np.testing.assert_allclose(velocity, exact, atol=1e-14, rtol=0)
        np.testing.assert_array_equal(field.rock(5891000, 0, 0, 1.), velocity[0, 11, 9])

    def test_off_grid_tensor_and_physical_jacobian_in_all_eight_cells(self):
        x, y, z = np.ogrid[-.75:.75:2j, -.4:.4:2j, -.625:.625:2j]
        u, grad, power = Interior(source()).sample(6041000+150000*x, 100000*y, 125000*z)
        for i, j, k in np.ndindex(2, 2, 2):
            a, b, c = x[i, 0, 0], y[0, j, 0], z[0, 0, k]
            expect = [5*a+abs(b)-c, 3*a*c+b*b, (a*b*c)**2]
            derivative = np.array([[5, np.sign(b), -1], [3*c, 2*b, 3*a],
                                   [2*a*(b*c)**2, 2*b*(a*c)**2, 2*c*(a*b)**2]])
            np.testing.assert_allclose(u[i, j, k], expect, atol=1e-14, rtol=0)
            np.testing.assert_allclose(grad[i, j, k], derivative/[150000, 100000, 125000], atol=1e-18, rtol=0)
            self.assertEqual(power[i, j, k], 4*j+2*k+i)

    def test_shared_velocity_but_distinct_traces_at_wall_and_midplane(self):
        field = Interior(source())
        high, right, p1 = field.sample(6191000, 0, 0)
        low, left, p0 = field.sample(6191000, 0, 0, lower=(False, True, True))
        np.testing.assert_array_equal(high, [5, 0, 0])
        np.testing.assert_array_equal(low, high)
        self.assertEqual((p0, p1), (1, 7))
        self.assertAlmostEqual(left[0, 1]*100000, -1)
        self.assertAlmostEqual(right[0, 1]*100000, 1)
        with self.assertRaises(Refused):
            field.sample(6191001, 0, 0)
        with self.assertRaises(Refused):
            field.sample(5890999, 0, 0)

    def test_a_side_for_each_point_broadcasts_with_the_places(self):
        field = Interior(source())
        lower = np.array([[True], [False]]), False, np.array([True, False, True])
        found = field.sample(6041000, np.array([0., 5e4, -5e4]), 0, lower=lower)
        for i, j in np.ndindex(2, 3):
            alone = field.sample(6041000, [0., 5e4, -5e4][j], 0, lower=(lower[0][i, 0], False, lower[2][j]))
            for some, one in zip(found, alone, strict=True):
                np.testing.assert_allclose(some[i, j], one, atol=1e-14, rtol=0)

    def test_other_axes_or_an_off_centre_box_are_outside_the_trial(self):
        stage = source()
        origin, basis, spacing = stage._owner._exact
        for pos, axes in ((origin, ((0, 0, 1), (0, -1, 0), (1, 0, 0))),
                          ((5891000, -99999, -125000), basis)):
            with self.subTest(pos=pos, axes=axes), self.assertRaises(Refused):
                stage._owner._exact = pos, axes, spacing
                Interior(stage)

    def test_no_padded_extrapolation(self):
        stage = source()
        stage._owner._native.cells = (1, 2, 2)
        with self.assertRaises(Refused):
            Interior(stage)

    def test_fixed_tiles_keep_split_faces_and_mesh_order(self):
        index = {name: i for i, name in enumerate('abcdefgh')}
        faces = {pair: (None, [(name, 1) for name in pair])
                 for pair in ('ae', 'fb', 'gc', 'dh', 'ab', 'ac', 'dx', 'e')}
        faces['another'] = faces['ae']
        self.assertEqual(fixed_tiles(faces, index),
                         {'ae': (0, 0, 1), 'fb': (1, 0, -1), 'gc': (0, 1, -1), 'dh': (1, 1, 1),
                          'another': (0, 0, 1)})


class TileHeat(unittest.TestCase):
    def test_birth_jump_and_separate_correction_over_split_windows(self):
        def slopes(x, z, f):
            return -1/np.sqrt(f), (x-6041000)*z**2*f

        # Mean of (X-mid) Z² is 3*4 across [1,5] x [-4,2].
        unit = 24*CONDUCTIVITY*DURATION
        for window, expect in [((0, .25), (1, -.375)), ((.25, 1), (1, -5.625))]:
            pair = tile_heat(1, (6041001, 6041005), (-4, 2), window, slopes)
            for heat, multiple in zip(pair, expect, strict=True):
                self.assertIsInstance(heat, Q)
                self.assertAlmostEqual(float(heat/unit), multiple, places=13)

    def test_all_four_first_owner_signs_and_small_counterflow(self):
        index = {name: i for i, name in enumerate('abcdefgh')}
        faces = {pair: (None, [(name, 1) for name in pair]) for pair in ('ae', 'fb', 'gc', 'dh')}
        for face, (i, j, sign) in fixed_tiles(faces, index).items():
            x0, z0 = 5891000+150000*i, -150000+150000*j
            a, b = tile_heat(sign, (x0, x0+150000), (z0, z0+150000), (0, 1),
                             lambda x, z, f: (1., -2.**-60))
            scale = CONDUCTIVITY*DURATION*150000**2
            self.assertAlmostEqual(float(a/scale), 1 if face in ('fb', 'gc') else -1, places=14)
            self.assertEqual(b, -a/2**60)
