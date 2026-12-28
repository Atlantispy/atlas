"""The certain bound on the heat through the collar's fixed Y=0 tiles against cases that are solved another way."""
import math
import unittest
from fractions import Fraction as Q
from itertools import pairwise
from unittest.mock import patch

import numpy as np
from scipy.linalg import solve_banded
from scipy.sparse import diags, identity, kron
from scipy.sparse.linalg import splu
from scipy.special import erf, erfc

from atlas_tectonics._private.integration.heat import contact_tile_bound
from tests.integration import test_contact_reach
from tests.integration.test_contact_reach import C, D, S, TOP, TURN, collar, layer

ALONE, INDEX = test_contact_reach.Cells.ALONE, test_contact_reach.Cells.INDEX
OUTER = 6191e3*(TURN+TOP/2/6371e3)                      # m an interval: both plates' mean at the top of the collar


def along(y_speed):
    """5x5x5 nodes for a speed along y that depends on where, in shares of the half widths from the middle."""
    part = np.linspace(-1, 1, 5)
    v = np.zeros((5, 5, 5, 3))
    v[..., 1] = y_speed(*np.meshgrid(part, part, part, indexing='ij'))
    return v


def plates(x, y, z):
    return (6041e3+150e3*x)*(TURN+TOP/2/6371e3)


class Tiles(unittest.TestCase):
    def terms(self, inside, heat=-ALONE, top=TOP, turn=TURN, sign=1):
        """What is left when ``heat`` J is booked through every tile, in the units of a tile that doesn't move."""
        ends = lambda k: ((f'c{k}', 1), (f'c{4+k}', -1))
        faces = {f't{k}': (None, ends(k) if sign == 1 else ends(k)[::-1]) for k in range(4)}
        heats = dict.fromkeys(faces, Q(heat)*sign)
        booked = dict(I={k: v*3/4 for k, v in heats.items()}, dI={k: v/4 for k, v in heats.items()})
        found = contact_tile_bound.tile_terms('t', layer(), inside, top, turn, booked, faces, INDEX)
        self.assertEqual(set(found), {('t', 'tile', face) for face in faces})
        self.assertTrue(all(row['field'].bound for row in found.values()))
        return np.array([float(found['t', 'tile', f't{k}']['field'].interval_j) for k in range(4)])/ALONE

    def test_rock_like_the_saved_run_is_within_the_limit(self):
        v = along(lambda x, y, z: plates(x, y, z)-2*(1-z*z)*(1-x)-30*y)
        v[..., 0] = 70*np.linspace(2, 0, 5)[:, None, None]*(np.linspace(-1, 1, 5)**2-1)
        self.assertLess(self.terms(collar(v, 3e-7)).max(), 1e-3)

    def test_it_is_the_same_whichever_cell_owns_the_tile(self):
        inside = collar(along(plates), 3e-7)
        np.testing.assert_allclose(self.terms(inside), self.terms(inside, sign=-1), rtol=1e-12)

    def test_booked_heat_counts_one_for_one(self):
        inside = collar(along(plates))
        right, less, turned = (self.terms(inside, heat) for heat in (-ALONE, -.9*ALONE, ALONE))
        np.testing.assert_allclose(less-right, .1, atol=1e-3)
        np.testing.assert_allclose(turned-right, 2, atol=1e-3)

    def test_even_motion_is_known_exactly(self):
        """Without walls: the step moves off at V. The exact heat is in, and what is left is only for the walls."""
        for speed in (14.549, 60.):
            root = speed/math.sqrt(4*D)
            exact = -ALONE*math.sqrt(math.pi)/2*math.erf(root)/root
            more, less = (self.terms(collar((0, speed, 0)), exact*part, top=0., turn=0.) for part in (1.2, .8))
            np.testing.assert_allclose(more, less, atol=3e-5)            # twice the part left out

    def test_a_chain_of_motion_adds_up(self):
        """q = first + the sum over s of k/sqrt(1-t-s) q(s). Exact if ``first`` doesn't change."""
        k, left = .5, contact_tile_bound._LEFT
        found = contact_tile_bound._grown(np.ones(len(left)), k)
        part = np.sin((np.arange(4000)+.5)/4000*math.pi/2)**2           # of the time so far
        step = np.sin((np.arange(4000)+.5)/4000*math.pi)*math.pi/2/4000
        for tau, q in zip(left[::8], found[::8], strict=True):
            before = np.exp(k*k*math.pi*tau*part)*np.array([1+math.erf(k*math.sqrt(math.pi*tau*v)) for v in part])
            self.assertAlmostEqual(1+k*math.sqrt(tau)*(before*step/np.sqrt(1-part)).sum(), q, 5)

    def test_slip_past_a_leaning_layer_is_charged(self):
        """The layer leans by ``bend`` t for each m along z, and rock goes along z. For p of rock at rest: 3/32 of both."""
        v = along(lambda x, y, z: 60*(1-abs(z))*(1-x)/2)
        with patch.object(contact_tile_bound, '_grown', lambda first, k: 0*first):
            none = self.terms(collar(v), top=0., turn=0.)
            v[..., 2] = 150.
            some = self.terms(collar(v), top=0., turn=0.)
        slip = 150*60/150e3*3/32
        self.assertGreater((some-none).min(), slip/math.sqrt(D/math.pi))
        self.assertLess((some-none)[1], 1.5*slip/math.sqrt(D/math.pi))          # a lower tile has the corner on top

    def test_what_motion_adds_counts_beside_the_wall_and_for_heating(self):
        """With q = 1 everywhere: at least 150 m of the plates' closing beside each wall, and all heat that is made."""
        inside = collar(along(plates))
        with patch.object(contact_tile_bound, '_grown', lambda first, k: 1+0*first):
            open_, shut = (self.terms(inside, top=top, turn=turn) for top, turn in ((0., TURN+TOP/2/6371e3), (TOP, TURN)))
            warm = self.terms(collar(along(plates), 3e-7))
        self.assertGreater((shut-open_)[0], TOP/2*150*150e3*C*100/ALONE)
        self.assertGreater((shut-open_)[1], 2*TOP/2*150*150e3*C*100/ALONE)
        np.testing.assert_allclose((warm-shut)[1::2], 3e-7*S*150e3**2/ALONE, rtol=1e-6)

    def test_a_layer_that_moved_off_the_middle_may_meet_more(self):
        """Heat that takes s to arrive meets the layer least if both are in the middle. The most for each s, added up."""
        v = np.arange(-6, 6.005, .01)
        for off in (21.5, 200.):
            meet, far = contact_tile_bound._meets(off)
            for i in (8, 20, 32):
                t, left = contact_tile_bound._T[i], contact_tile_bound._LEFT[i]
                root = (np.arange(120)+.5)/120*math.sqrt(left)
                most = np.zeros(2)
                for u in root:                                      # s = u^2
                    y, d = math.sqrt(4*D)*u*v, math.sqrt(4*D)*u*.01
                    here = np.abs(y)/2/u**2*np.exp(-y*y/(4*D*u*u))/math.sqrt(4*math.pi*D*u*u)
                    sums = []
                    for a in np.linspace(0, off*t, 7):
                        g = np.exp(-(y-a)**2/(4*D*t))/math.sqrt(4*math.pi*D*t)
                        sums.append((here@g*d, here@(g*np.abs(y-a))*d))
                    most += np.max(sums, 0)*2*u*math.sqrt(left)/120
                self.assertGreater(meet[i], most[0]*(1-1e-6))
                self.assertGreater(far[i], most[1]*(1-1e-3))
                self.assertLess(meet[i], most[0]*1.04)
                self.assertLess(far[i], most[1]*1.02+off)

    def test_a_layer_anywhere_within_its_shift_adds_up_to_no_more(self):
        """The most over all shifts at each y, added up over y."""
        y = np.arange(-6000, 6000.5, 1.)
        for off in (21., 200.):
            one, far = contact_tile_bound._spans(off)
            for i in (12, 25, 39):
                t = contact_tile_bound._T[i]
                near = np.maximum(np.abs(y)-off*t, 0)
                g = lambda u: np.exp(-u*u/(4*D*t))/math.sqrt(4*math.pi*D*t)
                most = np.max([np.abs(y-a)*g(y-a) for a in np.linspace(-off*t, off*t, 201)], 0).sum()
                self.assertAlmostEqual(g(near).sum()/one[i], 1, 4)
                self.assertGreater(far[i], most*(1-1e-4))
                self.assertLess(far[i], most*1.1)

    def test_rock_that_enters_at_the_base_is_charged_to_the_lower_tiles(self):
        """With any temperature between the plates' it brings contrast x speed, of which half erfc(|y|) passes the tile."""
        v = np.zeros((5, 5, 5, 3))
        v[..., 0] = np.array([2., 1, 0, 0, 0])[:, None, None]
        def more():
            return self.terms(collar(v), top=0., turn=0.)-self.terms(collar(v*[-1, 1, 1]), top=0., turn=0.)
        with_corner = more()[0]
        with patch.object(contact_tile_bound, '_corner', lambda *_: 0.):
            found = more()
            v[..., 1] = 100.
            fast = more()
        self.assertGreater(found[0], 2*4/3/150e3)
        self.assertLess(found[0], 2*4/3/150e3*1.5)
        self.assertAlmostEqual(found[1], 0, 12)
        self.assertGreater(fast[0], 1.2*found[0])                               # motion lets more of it reach the tile
        self.assertGreater(with_corner, 1.01*found[0])                          # and it isn't the same beside the hole

    def test_the_corner_of_the_hole_is_charged_to_the_lower_tiles(self):
        """What moves past the contact there makes the truth differ from rock with a flat base."""
        none = self.terms(collar(0.), top=0., turn=0.)
        some = self.terms(collar(0.), top=TOP, turn=0.)
        with patch.object(contact_tile_bound, '_corner', lambda *_: 0.):
            flat = self.terms(collar(0.), top=TOP, turn=0.)
        self.assertGreater((some-flat)[0], 1e-6)
        self.assertAlmostEqual((some-flat)[1], 0, 12)
        self.assertLess(none[0], 1e-6)

    def test_the_slope_beside_the_corner(self):
        """Still rock, warmed by 1 K sin(y/L) from the flat base beyond an edge: finite differences beside the adjoining tile."""
        long, d = 300., 25.
        x, z = np.arange(d/2, 1500, d), np.arange(-1500+d/2, 1500, d)        # the edge is at z = 0, and beyond it the base is held
        along_x = diags([np.ones(len(x)-1), -2*np.ones(len(x)), np.ones(len(x)-1)], [-1, 0, 1]).tolil()
        along_x[0, 0] = along_x[-1, -1] = -1
        along_z = diags([np.ones(len(z)-1), -2*np.ones(len(z)), np.ones(len(z)-1)], [-1, 0, 1]).tolil()
        along_z[0, 0] = along_z[-1, -1] = -1
        held = np.zeros((len(x), len(z)))
        held[0, z > 0] = 2.                                         # half a cell away
        a = D*((kron(along_x, identity(len(z)))+kron(identity(len(x)), along_z)-diags(held.ravel()))/d**2-identity(held.size)/long**2)
        step = splu((identity(held.size)-a/80).tocsc())
        warm, heat = np.zeros(held.size), 0.
        for _ in range(80):
            warm = step.solve(warm+D*held.ravel()/d**2/80)
            heat += warm.reshape(held.shape)[:, z < 0].sum()*d*d/long/80            # its slope along y, where that is greatest
        most = contact_tile_bound._corner(0., 0.)
        self.assertGreater(most, heat)
        self.assertLess(most, 100*heat)
        self.assertGreater(contact_tile_bound._corner(100., 0.), 1.5*most)      # smaller balls
        self.assertGreater(contact_tile_bound._corner(0., 100.), most*1.1)      # paths come from further

    def test_sheared_rock_with_uneven_heating_is_within_it(self):
        """Finite differences along x and y, in a collar 6 km wide along x. The rock's speed along y changes along x."""
        v = np.zeros((5, 5, 5, 3))
        v[..., 1], v[..., 0] = (np.array(row, float)[:, None, None] for row in ([120, 60, -30, -90, 0], [0, 60, 90, 60, 0]))
        inside, hx, hy = collar(v), 100., 50.
        inside.step, inside.middle = np.array([3000., 150e3, 150e3]), (5894e3, 0., 0.)
        kelvin = np.array([[0., 2.], [1., 0.]])
        inside.power = np.repeat(kelvin[:, :, None], 2, 2)*C/S
        x, y = np.arange(hx/2, 8000, hx), np.arange(-2500+hy/2, 2500, hy)
        speed, made = np.zeros((2, len(x), len(y))), np.zeros((len(x), len(y)))
        here = x < 6000
        at = np.meshgrid(5891e3+x[here], y, indexing='ij')
        speed[:, here] = np.moveaxis(inside.rock(at[0].ravel(), at[1].ravel(), 0*at[0].ravel()+10., 0.)[:, :2]*S, 1, 0).reshape(2, *at[0].shape)
        made[here] = kelvin[(x[here] > 3000).astype(int)[:, None], (y > 0).astype(int)]
        def slope(n, h, times):
            m = diags([-np.ones(n-1), np.ones(n-1)], [-1, 1]).tolil() if times == 1 else diags(
                [np.ones(n-1), -2*np.ones(n), np.ones(n-1)], [-1, 0, 1]).tolil()
            m[0, 0], m[-1, -1] = -1, 1 if times == 1 else -1
            return m/(2*h if times == 1 else h*h)
        one = identity(len(x)), identity(len(y))
        move = [diags(part.ravel()) for part in speed]
        a = (D*(kron(slope(len(x), hx, 2), one[1])+kron(one[0], slope(len(y), hy, 2)))
             - move[0]@kron(slope(len(x), hx, 1), one[1])-move[1]@kron(one[0], slope(len(y), hy, 1)))
        off, passed, k, root = np.zeros(made.size), np.zeros(len(x)), len(y)//2, np.linspace(0, 1, 31)
        for before, after in pairwise(root):                        # what differs from a step that stays
            dt, t = after**2-before**2, (after**2+after*before+before**2)/3
            g = 50*np.diff(erf(np.append(y-hy/2, y[-1]+hy/2)/math.sqrt(4*D*t)))/hy*2*(after-before)/dt*math.sqrt(t)
            new = splu((identity(a.shape[0])-dt/2*a).tocsc()).solve(off+dt/2*(a@off)+dt*(made-speed[1]*g).ravel())
            mean = ((off+new)/2).reshape(made.shape)
            passed += dt*D*(mean[:, k]-mean[:, k-1])/hy
            off = new
        tile = 100*math.sqrt(D/math.pi)*3000
        true = -C*150e3*(tile+np.array([passed[(x > 3000*i) & (x < 3000*(i+1))].sum()*hx for i in (0, 1)]))
        unit = ALONE*3000/150e3
        # Booked three times and minus once: half of what both leave, less the booked heat, is what is allowed.
        up, down = (np.array([self.terms(inside, times*true[i], top=0., turn=0.)[i] for i in (0, 1)])*ALONE/unit for times in (3, -1))
        allowed, apart = (up+down)/2-2*np.abs(true)/unit, np.abs((up-down)/2)
        self.assertTrue((apart < allowed).all())
        self.assertGreater(apart[0], 5e-3)

    def test_rock_that_spreads_is_within_it(self):
        """v = g y widens the layer: 4D(e^2gt-1)/2g instead of 4Dt. Exact for all of the tile but at the walls."""
        for spread in (30., -30., 300.):
            g = spread/150e3
            f = ((np.arange(20000)+.5)/20000)**2
            true = -ALONE*np.mean(np.sqrt(2*g*f/np.expm1(2*g*f)))
            left = self.terms(collar(along(lambda x, y, z: spread*y)), true, top=0., turn=0.)
            none = self.terms(collar(0.), top=0., turn=0.)
            off = abs(true/ALONE+1)
            self.assertGreater((left-none).min(), 2*off)            # booked right, but the bound can't know that
            self.assertLess((left-none).max(), 40*off)

    def test_warmer_rock_on_one_side_is_within_it(self):
        """Heat made on one side only passes the tile: power x 2/3 sqrt(D/pi)."""
        inside = collar(0.)
        inside.power = np.zeros((2, 2, 2))
        inside.power[:, 1] = 3e-7
        kelvin = 3e-7*S/C
        none, some = self.terms(collar(0.), top=0., turn=0.), self.terms(inside, top=0., turn=0.)
        passes = C*kelvin*2/3*math.sqrt(D/math.pi)*150e3**2/ALONE
        self.assertGreater((some-none).min(), passes*(1-1e-6))
        even = self.terms(collar(0., 3e-7), top=0., turn=0.)
        self.assertLess((even-none).max(), .1*passes)

    def slab(self, inside, outside, width, steps=160):
        """The true heat through y=0 for each metre of x, by finite differences in y and z beside a wall at z=0.

        ``inside(y, z)`` and ``outside(y, t)`` are speeds along y, and the rock goes nowhere else.
        """
        d = 25.
        y, z = np.arange(-2600+d/2, 2600, d), np.arange(-width+d/2, 1800, d)
        t = np.linspace(0, 1, steps+1)**2
        heat = np.zeros((len(z), len(y)))                           # off the layer that has only V of its own
        here = z < 0
        slow = inside(0., z)
        slow = np.where(here, slow, outside(0., 1.)[0])
        def own(t):
            u = (y-slow[:, None]*t)/math.sqrt(4*D*t)
            return 100/math.sqrt(4*math.pi*D*t)*np.exp(-u*u)
        def bands(n, r, ends):
            b = np.zeros((3, n)); b[0, 1:] = b[2, :-1] = -r; b[1] = 1+2*r
            b[1, [0, -1]] = 1+r if not ends else 1+2*r
            return b
        flux = 0.
        lap = lambda a, axis: np.diff(np.pad(a, [(1, 1) if k == axis else (0, 0) for k in (0, 1)], mode='edge'), 2, axis)/d**2
        def source(t):
            """What the layer with a sharp edge at the wall leaves out: speeds, and conduction along z."""
            v = np.where(here[:, None], inside(y[None], z[:, None]), outside(y, t)[1])
            full = 50*(1+np.vectorize(math.erf)((y-slow[:, None]*t)/math.sqrt(4*D*t)))
            return -(v-slow[:, None])*own(t), full, v
        for a, b in pairwise(t):
            m, h = (a+b)/2, b-a
            src, full, v = source(m)
            total = heat+h*(src-v*np.gradient(heat, d, axis=1)+D*lap(full, 0))
            r = D*h/d**2
            total = solve_banded((1, 1), bands(len(z), r, False), total)
            heat = solve_banded((1, 1), bands(len(y), r, True), total.T).T
            k = len(y)//2
            flux += h*D*((heat[here, k]-heat[here, k-1])/d).sum()*d
        own_flux = sum(math.sqrt(D/math.pi)*100*math.sqrt(math.pi)/2*math.erf(u)/u if (u := abs(s)/math.sqrt(4*D)) > 1e-9
                       else math.sqrt(D/math.pi)*100 for s in slow[here])*d
        return flux, own_flux

    def test_the_wall_beside_plates_that_close_in_is_within_it(self):
        """Finite differences beside a wall. Rock of the plates' mean speed inside, and outside the plates closing in."""
        mean = OUTER
        flux, _ = self.slab(lambda y, z: mean+0*z, lambda y, t: (mean, np.where(y < TURN*6191e3*t, mean+TOP/2, mean-TOP/2)), 2600.)
        off = abs(flux)*150e3*C/ALONE
        self.assertGreater(off, 1e-6)
        inside = collar(along(plates))
        with_, without = (self.terms(inside, top=top, turn=turn) for top, turn in ((TOP, TURN), (0., TURN+TOP/2/6371e3)))
        self.assertGreater((with_-without)[0], off)
        self.assertGreater((with_-without)[1], 2*off)               # it ends at two walls
        self.assertLess((with_-without)[0], 20*off)

    def test_the_wall_beside_plates_of_another_speed_is_within_it(self):
        flux, _ = self.slab(lambda y, z: 0*z+40., lambda y, t: (0., 0*y), 2600.)
        off = abs(flux)*150e3*C/ALONE
        fast, even = collar((0, 40., 0)), collar((0, 40., 0))
        root = 40/math.sqrt(4*D)
        exact = -ALONE*math.sqrt(math.pi)/2*math.erf(root)/root
        beside = self.terms(fast, exact, top=0., turn=0.)
        along_ = self.terms(even, exact, top=0., turn=40/6041e3)
        self.assertGreater(off, 1e-6)
        self.assertGreater((beside-along_)[0], off)


if __name__ == '__main__':
    unittest.main()
