"""Heat that rock carries through a trench collar (#138)."""
from fractions import Fraction as Q
from itertools import pairwise
import math
from types import SimpleNamespace
import unittest

import numpy as np
from scipy.integrate import quad
from scipy.special import erfc

from atlas_tectonics._private.integration.heat import contact_outer
from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet, Interior
from atlas_tectonics._private.integration.heat.contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY, Refused
from atlas_tectonics._private.integration.heat.contact_rock import CarriedRock
from atlas_tectonics._private.integration.heat.contact_streams import Port, Streams
from atlas_tectonics.integration.heat.mimetic_heat import _enc
from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
from tests.integration.test_contact_interior import source

C, D, TIME = float(HEAT_CAPACITY), float(DIFFUSED), float(DURATION)
LAYER = dict(kind='trench', age=0, T_L=_enc(Q(1500)), T_R=_enc(Q(1600)), ring=[_enc(Q(5800000)), _enc(Q(6191000))])
BASE, FAR, ALONG, SIDE = 5891000., 6191000., 125000., 100000.               # of the collar: x from and to, half z, half y


def sheet(*metres):
    """Rock that moves this far in x, y and z in the interval. Each may be a function of z, which runs from -1 to 1."""
    stage = source()
    z = np.linspace(-1, 1, 5)[:, None]              # the stage has y, z, x, and so have its vectors
    nodes = np.empty((5, 5, 5, 3))
    for i, move in enumerate((metres[1], metres[2], metres[0])):
        nodes[..., i] = (move(z) if callable(move) else move)/TIME
    stage.source_stage.initial_mechanics = RegionalMechanicalSnapshot({}, dict(velocity_m_s=nodes.reshape(-1, 3)))
    return BirthSheet(Interior(stage), LAYER, None)


def port(m3, donor, side, lower, upper, sign, signed=None):
    row = dict(face_id=f'{side}{lower}{upper}', side=side, lower=lower, upper=upper,
               signed_volume_m3=_enc(Q(signed or sign*m3)))
    return Port(Q(m3), donor, row, sign, None, ())


def cut(m3, donor, face='cut'):
    return Port(Q(m3), donor, None, None, None, ((face, 1),))


def rock(field, ports, faces=None, turned=lambda f: 0., contrast=100):
    streams = Streams({}, {key: HEAT_CAPACITY*contrast*p.volume_m3 for key, p in ports.items()}, ports, ())
    return CarriedRock(field, contact_outer.Beyond(LAYER, field.interior), streams, faces or {}, {'left': 0, 'right': 1},
                       70., turned, None)


def outer(x, turned, low, high, base):
    """K m of the rock outside from low to high along y, above this temperature, over the interval."""
    def line(f):
        front, width = x*math.tan(turned(f)), 9*math.sqrt(4*D*f)
        cuts = sorted({min(max(y, low), high) for y in (low, front-width, front, front+width, high)})
        return sum(quad(lambda y: float(contact_outer.temperature(LAYER, x, y, 70., f, turned(f)))-base, a, b,
                        epsrel=1e-9, epsabs=1e-3, limit=200)[0] for a, b in pairwise(cuts))
    return quad(lambda root: 2*root*line(root*root), 0, 1, epsabs=1e-2, epsrel=1e-7)[0]


def mean(function):
    """Over the interval, of a function of the part that has gone."""
    return quad(lambda root: 2*root*function(root*root), 0, 1, epsabs=0, epsrel=1e-11)[0]


class Rock(unittest.TestCase):
    TILE = 150000.*ALONG

    def test_rock_through_the_contact_has_part_of_the_other_plates_heat(self):
        for metres, giver, taker, sign, jump in ((60., 0, 4, 1, 100.), (-60., 4, 0, -1, -100.)):
            key, m3 = ('f', 'a', 'b'), abs(metres)*self.TILE
            found = rock(sheet(0., metres, 0.), {key: port(m3, ('collar', giver), None, 0, 4, sign)}).book()
            want = C*m3*jump/2*mean(lambda f: erfc(60*math.sqrt(f)/(2*math.sqrt(D))))
            self.assertAlmostEqual(float(found.m[key])/want, 1, places=9)
            self.assertIsInstance(found.m[key], Q)
            self.assertLess(float(found.error_j[key])/abs(want), 1e-6)
            self.assertFalse(found.bound[key])

    def test_rock_along_the_contact_takes_the_layer_on_its_side(self):
        for giver, side in ((0, -1), (4, 1)):
            for sign in (1, -1):
                a, b = giver, giver+1
                key, m3 = ('f', 'a', 'b'), 30.*SIDE*ALONG
                route = port(m3, ('collar', a if sign > 0 else b), None, a, b, sign)
                found = rock(sheet(sign*30., 8., 0.), {key: route}).book()

                def layer(f):
                    width = 2*math.sqrt(D*f)
                    return quad(lambda y: -side*50*erfc((side*y-side*8*f)/width), *sorted((0, side*9*width)),
                                epsrel=1e-11)[0]
                self.assertAlmostEqual(float(found.m[key])/(C*30*ALONG*mean(layer)), 1, places=7)

    def test_the_flow_is_the_issued_one_and_may_turn_round(self):
        # Up to z = 0.3 it goes one way and beyond the other. The volumes are issued with 5 m more everywhere.
        field = sheet(lambda z: 40*(.3-z)-5, 0., 0.)
        out, back = 40*.3**2/2, 40*.7**2/2
        ports = {(way, way, 'b'): port(m3*SIDE*ALONG, ('collar', cell), None, 2, 3, sign, (out-back)*SIDE*ALONG)
                 for way, m3, cell, sign in (('out', out, 2, 1), ('back', back, 3, -1))}
        found, strip = rock(field, ports).book(), mean(lambda f: 100*math.sqrt(D*f/math.pi))
        self.assertTrue(all(0 < found.error_j[key] < abs(heat)/1000 for key, heat in found.m.items()))
        for (way, *_), heat in found.m.items():
            self.assertAlmostEqual(float(heat)/(C*dict(out=out, back=back)[way]*ALONG*strip), 1, places=7)
        # What comes up from a reservoir isn't followed, so nobody needs to know where it has been.
        ports = {('b', 'a', 's'): port(back*SIDE*ALONG, ('collar', 2), 'z0', None, 2, -1, (out-back)*SIDE*ALONG),
                 ('b', 's', 'a'): port(out*SIDE*ALONG, ('reservoir', 's'), 'z0', None, 2, 1, (out-back)*SIDE*ALONG)}
        (key, heat), = rock(field, ports).book().m.items()
        self.assertEqual(key, ('b', 'a', 's'))
        self.assertAlmostEqual(float(heat)/(C*back*ALONG*strip), 1, places=7)

    def test_rock_that_hardly_moves_has_a_side_too(self):
        key, m3 = ('f', 'a', 'b'), 1e-9*SIDE*ALONG
        found = rock(sheet(1e-9, 0., 0.), {key: port(m3, ('collar', 0), None, 0, 1, 1)}).book()
        self.assertAlmostEqual(float(found.m[key])/(C*1e-9*ALONG*mean(lambda f: 100*math.sqrt(D*f/math.pi))), 1, places=6)

    def test_the_wall_takes_rock_from_inside_and_gives_rock_from_outside(self):
        key = 'f', 'a', 'b'
        out = rock(sheet(3., 0., 0.), {key: port(3*SIDE*ALONG, ('collar', 1), 'z1', 1, None, 1)}).book()
        want = C*3*ALONG*mean(lambda f: 50*2*math.sqrt(D*f/math.pi))
        self.assertAlmostEqual(float(out.m[key])/want, 1, places=8)
        into = rock(sheet(-3., 0., 0.), {key: port(3*SIDE*ALONG, ('plate', 'left'), 'z1', 1, None, -1)}).book()

        def beside(f):
            return quad(lambda y: float(contact_outer.temperature(LAYER, FAR, y, 70., f, 0.))-1500, -6000*math.sqrt(f), 0,
                        epsrel=1e-10, limit=200)[0]
        self.assertAlmostEqual(float(into.m[key])/(C*3*ALONG*mean(beside)), 1, places=6)

    def test_the_contact_may_turn_far_into_the_face(self):
        def turned(f):
            return 1.6e-3*f                         # 9.9 km at the far wall, and the layer is 4.5 km wide
        key = 'f', 'a', 'b'
        route = port(3*SIDE*ALONG, ('plate', 'right'), 'z1', 5, None, -1)
        into = rock(sheet(-3., 0., 0.), {key: route}, turned=turned).book()
        want = C*3*ALONG*outer(FAR, turned, 0., SIDE, 1600)
        self.assertAlmostEqual(float(into.m[key])/want, 1, places=5)
        self.assertLess(float(into.error_j[key])/abs(want), 1e-2)
        ring = np.array([[5853500., 0., 0.], [5853500., SIDE, 0.], [5853500., SIDE, ALONG], [5853500., 0., ALONG]])
        under = rock(sheet(0., 0., 0.), {key: cut(SIDE*ALONG, ('plate', 'right'))}, {'cut': (ring, ())}, turned).book()
        self.assertAlmostEqual(float(under.error_j[key])/(C*ALONG*-outer(5853500., turned, 0., SIDE, 1600)), 1, places=5)

    def test_rock_may_carry_the_layer_a_long_way(self):
        key = 'f', 'a', 'b'
        found = rock(sheet(30., 6000., 0.), {key: port(30*SIDE*ALONG, ('collar', 4), None, 4, 5, 1)},
                     turned=lambda f: -1e-3*f).book()

        def layer(f):
            front, width = 6000*f, 2*math.sqrt(D*f)
            cuts = sorted({min(max(y, 0.), SIDE) for y in (0., front-8*width, front, front+8*width)})
            return -sum(quad(lambda y: 50*erfc((y-front)/width), a, b, epsrel=1e-10)[0] for a, b in pairwise(cuts))
        self.assertAlmostEqual(float(found.m[key])/(C*30*ALONG*mean(layer)), 1, delta=1e-4)

    def test_a_little_rock_to_another_place_may_have_any_heat(self):
        most, least = ('f', 'a', 'b'), ('g', 'a', 'c')
        m3 = 60*self.TILE
        ports = {least: port(5, ('collar', 0), None, 0, 4, 1, m3), most: port(m3-5, ('collar', 0), None, 0, 4, 1, m3)}
        found = rock(sheet(0., 60., 0.), ports).book()
        alone = rock(sheet(0., 60., 0.), {most: port(m3, ('collar', 0), None, 0, 4, 1)}).book()
        self.assertEqual((found.m[least], found.error_j[least], found.bound[least]), (0, HEAT_CAPACITY*500, True))
        self.assertEqual(found.m[most], alone.m[most])
        self.assertEqual(found.error_j[most], alone.error_j[most]+HEAT_CAPACITY*500)

    def test_what_the_walls_change_goes_along(self):
        class Step:
            cuts = ([BASE-10, BASE+60000, FAR-500, FAR, FAR+10], [-70000., -300., 0., 300., 70000.],
                    [-126000., 0., 126000.])

            def __init__(self, start, end):
                self.start, self.end = start, end

            def at(self, x, y, z, f):
                x, y, z = np.broadcast_arrays(x, y, z)
                assert self.start < f < self.end
                narrow = abs(y-x*math.tan(4e-5*f)) < 300
                return np.where((x < FAR) & (abs(z) < ALONG), 2.+(x > BASE+60000)+narrow, 50.)*f, None

        def beside(x):                              # K m of that on the left side of y = 0, over the interval
            return 3*70000/2+300/2-4*x*4e-5/3
        for metres, sides, give, area, want in (((30., 0., 0.), (None, 0, 1), 0, SIDE*ALONG, 30*ALONG*beside(6041000)),
                                                ((3., 0., 0.), ('z1', 1, None), 1, SIDE*ALONG, 3*ALONG*beside(FAR))):
            key = 'f', 'a', 'b'
            field, ports = sheet(*metres), {key: port(sum(metres)*area, ('collar', give), *sides, 1)}
            plain, changed = (rock(field, ports, turned=lambda f: 4e-5*f) for _ in range(2))
            for start, end in ((0., .25), (.25, 1.)):
                changed(Step(start, end))
            self.assertAlmostEqual(float(changed.book().m[key]-plain.book().m[key])/(C*want), 1, places=6)
        # On the tile itself, where the contact has left it alone.
        ports = {key: port(60*self.TILE, ('collar', 0), None, 0, 4, 1)}
        plain, changed = (rock(sheet(0., 60., 0.), ports) for _ in range(2))
        Step.at = lambda self, x, y, z, f: (np.where(x > BASE+60000, x-BASE, 0.)**9*1e-45, None)
        changed(Step(0., 1.))
        before, after = plain.book(), changed.book()
        want = C*60*ALONG*1e-45*(150000.**10-60000.**10)/10
        self.assertAlmostEqual(float(after.m[key]-before.m[key])/want, 1, places=4)
        self.assertGreater(after.error_j[key]-before.error_j[key], 0)

    def test_far_from_the_contact_the_heat_has_a_bound(self):
        side = np.array([[5853500., -SIDE, 0.], [5891000., -SIDE, 0.], [5891000., -SIDE, ALONG], [5853500., -SIDE, ALONG]])
        ports = {('w', 'p', 'a'): port(7, ('plate', 'left'), 'x0', None, 0, 1), ('k', 'p', 's'): cut(7, ('plate', 'left'))}
        found = rock(sheet(0., 60., 0.), ports, {'cut': (side, ())}).book()
        for key, sure in zip(ports, (True, False), strict=True):
            self.assertEqual((found.m[key], found.bound[key]), (0, sure))
            self.assertTrue(0 < found.error_j[key] < 1e-200)
        side[:, 1] = -2000, -2000, -3000, -3000     # the rock may have been 1.25^3 times 60 m nearer
        found = rock(sheet(0., 60., 0.), {key: ports[key]}, {'cut': (side, ())}).book()
        self.assertAlmostEqual(float(found.error_j[key])/(7*C*100*math.exp(-(2000-60*1.25**3)**2/(4*D))), 1, places=6)

    def test_the_contact_may_turn_up_to_a_far_cut(self):
        def turned(f):
            return -1990/5853500*f
        key = 'k', 'p', 's'                         # and away from one that it touched
        for low, high, plate, base in ((-SIDE, -2000., 'left', 1500), (0., SIDE, 'right', 1600)):
            ring = np.array([[5853500., y, z] for y, z in ((low, 0.), (high, 0.), (high, ALONG), (low, ALONG))])
            route = cut((high-low)*ALONG, ('plate', plate))
            found = rock(sheet(0., 60., 0.), {key: route}, {'cut': (ring, ())}, turned).book()
            want = C*ALONG*abs(outer(5853500., turned, low, high, base))
            self.assertEqual((found.m[key], found.bound[key]), (0, False))
            self.assertAlmostEqual(float(found.error_j[key])/want, 1, delta=1e-3)

    def test_far_rock_of_another_plate_may_have_any_heat(self):
        def ring(end):
            return np.array([[5853500., y, z] for y, z in ((-SIDE, 0.), (end, 0.), (end, ALONG), (-SIDE, ALONG))])
        far, key = port(7, ('plate', 'left'), 'x0', None, 0, 1), ('w', 'p', 'a')
        for route, end, plates in ((far, 0., ('right', 'third')), (cut(7, None), -9000., ('right', 'third')),
                                   (cut(7, None), 0., ('third',))):
            for plate in plates:
                given = {key: route._replace(donor=('plate', plate))}
                found = rock(sheet(0., 60., 0.), given, {'cut': (ring(end), ())}, contrast=170).book()
                self.assertEqual((found.m[key], found.error_j[key], found.bound[key]), (0, HEAT_CAPACITY*170*7, False))

    def test_under_the_block_only_the_size_is_known(self):
        ring = np.array([[5853500., -SIDE, 0.], [5853500., 0., 0.], [5853500., 0., ALONG], [5853500., -SIDE, ALONG]])
        key = 'k', 'p', 's'
        found = rock(sheet(0., 0., 0.), {key: cut(SIDE*ALONG, ('plate', 'left'))}, {'cut': (ring, ())}).book()
        low = C*ALONG*mean(lambda f: quad(lambda y: float(contact_outer.temperature(LAYER, 5853500., y, 70., f, 0.))-1500,
                                          -6000*math.sqrt(f), 0,
                                          limit=200)[0])
        self.assertEqual((found.m[key], found.bound[key]), (0, False))
        self.assertAlmostEqual(float(found.error_j[key])/low, 1, places=5)

    def test_another_shape_is_refused(self):
        ring = np.array([[5853500., -SIDE, 0.], [5853600., 0., 0.], [5853500., 0., ALONG]])
        for given in (cut(1, ('plate', 'left')), cut(1, ('plate', 'left'))._replace(patches=())):
            with self.assertRaises(Refused):
                rock(sheet(0., 0., 0.), {('k', 'p', 's'): given}, {'cut': (ring, ())}).book()

    def test_rock_of_another_plate_may_have_any_heat(self):
        key, m3 = ('w', 'p', 'a'), 3*SIDE*ALONG
        for plate in 'right', 'third':
            found = rock(sheet(-3., 0., 0.), {key: port(m3, ('plate', plate), 'z1', 1, None, -1)}, contrast=170).book()
            self.assertEqual((found.m[key], found.error_j[key], found.bound[key]), (0, HEAT_CAPACITY*170*Q(m3), False))

    def test_a_reservoirs_rock_is_left_to_its_owner(self):
        stock = {('b', 's', 'a'): port(1, ('reservoir', 'x'), 'z0', None, 0, 1)}
        self.assertEqual(rock(sheet(0., 0., 0.), stock).book().m, {})


if __name__ == '__main__':
    unittest.main()
