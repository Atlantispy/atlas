"""What late heating and traced rock can put a collar's booked heat out by (#138)."""
from fractions import Fraction as Q
import math
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from atlas_tectonics._private.integration.heat import contact_motion as M, contact_outer, contact_paths
from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet
from atlas_tectonics._private.integration.heat.contact_layer import DIFFUSED, DURATION, HEAT_CAPACITY
from atlas_tectonics._private.integration.heat.contact_score import CAUSES
from atlas_tectonics.integration.heat.mimetic_heat import _enc
from tests.integration.test_contact_paths import field
from tests.integration.test_contact_rock import ALONG, LAYER, SIDE, TIME, port, rock, sheet

C, D = float(HEAT_CAPACITY), float(DIFFUSED)
LINE = np.linspace(-1, 1, 5)
KEY = 'f', 'a', 'b'
TILE, UP, OUT = (None, 0, 4), (None, 0, 1), ('z1', 1, None)          # side, lower and upper cell


def trial(inner, where, m3, *, sign=1, giver=0, signed=None):
    ports = {KEY: port(m3, ('collar', giver), *where, sign, signed)}
    found = rock(inner, ports)
    return SimpleNamespace(rock=found, streams=found.streams, carried=found.book())


def most(*args, **more):
    term = M.path(trial(*args, **more))[KEY]
    assert term.bound
    return float(term.interval_j)/(C*100)                             # K m3 of the whole contrast


class Path(unittest.TestCase):
    def test_labels_and_clocks_stay_inside(self):
        """Against flows whose paths are known, with so few steps that the error shows."""
        near = 0
        for g, dx in ((.3, 0.), (-.3, 0.), (.2, 900.)):
            flow = field((80+g*SIDE*LINE)[:, None, None], dx) if not dx else field(80+g*150000*LINE, dx)
            for steps in (1, 2, 16):
                rate, shift, *_ = M._flow([flow], 0., steps)
                for f in (.3, 1.):
                    got = contact_paths.backtrace(flow, 6041000.+75000, 30000., 62500., f, steps=steps)
                    if dx:                                          # y' = 80 + g (x-middle)
                        y, clock = 30000-80*f-g*(75000*f-dx*f*f/2), f+g*g*f**3/3
                    else:                                           # y' = 80 + g y
                        y, clock = (30000+80/g)*math.exp(-g*f)-80/g, (1-math.exp(-2*g*f))/(2*g)
                    off = abs(float(got.point[1])-y)
                    self.assertLessEqual(off, shift*f*f*(1+1e-9)+1e-9)
                    near = max(near, off/(shift*f*f)) if steps == 1 else near
                    for value in (float(got.clock)/D/f, clock/f):
                        self.assertLessEqual(abs(math.sqrt(value)-1), rate*f)
        self.assertGreater(near, .005)                              # the bound ignores that a midpoint step is second order

    def test_labels_and_clocks_of_two_intervals_stay_inside(self):
        """The same, along a path through two flows. The bound is for both at once, by the part of both that has gone."""
        for g, dx, steps in ((.3, 0., 1), (-.3, 0., 2), (.2, 900., 1), (.2, 900., 16)):
            flow = field((80+g*SIDE*LINE)[:, None, None], dx) if not dx else field(80+g*150000*LINE, dx)
            rate, shift, *_ = M._flow([flow, flow], 0., steps)
            for t in 1.3, 2.:
                got = contact_paths.backtrace_stages((flow, flow), 6041000.+75000, 30000., 62500., t-1, steps=steps)
                y, clock = ((30000-80*t-g*(75000*t-dx*t*t/2), t+g*g*t**3/3) if dx else
                            ((30000+80/g)*math.exp(-g*t)-80/g, (1-math.exp(-2*g*t))/(2*g)))
                self.assertLessEqual(abs(float(got.point[1])-y), shift*t*t/4*(1+1e-9)+1e-9)
                for value in (float(got.clock)/D/t, clock/t):
                    self.assertLessEqual(abs(math.sqrt(value)-1), rate*t/2)

    def test_steady_rock_is_traced_exactly(self):
        for inner, where, m3 in ((sheet(0., 60., 0.), TILE, 60*150000*ALONG), (sheet(30., 0., 0.), UP, 30*SIDE*ALONG),
                                 (sheet(3., 0., 0.), OUT, 3*SIDE*ALONG)):
            self.assertLess(most(inner, where, m3, giver=where[1])/m3, 1e-8)

    def test_holds_what_coarse_steps_do_to_the_booked_heat(self):
        """The same rock with one step, against very many."""
        bend = sheet(0., lambda z: 60+40*z, 0.), TILE, 60*150000*ALONG
        turn = sheet(lambda z: 30+0*z, lambda z: 900*z, 40.), UP, 30*SIDE*ALONG
        real = BirthSheet.isolated_above
        for inner, where, m3 in (bend, turn):
            heat = {}
            for steps in (1, 200):
                with mock.patch.object(M, 'STEPS', steps), mock.patch.object(
                        BirthSheet, 'isolated_above', lambda *a, steps_=steps: real(*a, steps=steps_)):
                    inner.incoming = lambda wall, point, part, clock: np.full(len(wall), 1550.)
                    heat[steps] = trial(inner, where, m3).carried.m[KEY], most(inner, where, m3)
            self.assertLess(abs(float(heat[1][0]-heat[200][0]))/(C*100), heat[1][1])

    def test_rock_from_a_wall_may_have_any_heat(self):
        """How much rock has come through the walls and out again at the face by the end: half of what comes in a time."""
        layer = 2*(12*math.sqrt(D)+70)                                # what the trench and the rock's own way add is in the last
        for speeds, where, m3, want in (
                ((0., 60., 50.), TILE, 60*150000*ALONG, 60*25*150000), ((0., 60., 50.), (None, 2, 6), 60*150000*ALONG, 0),
                ((0., 60., -50.), TILE, 60*150000*ALONG, 0), ((0., 60., -50.), (None, 2, 6), 60*150000*ALONG, 60*25*150000),
                ((40., 60., 0.), TILE, 60*150000*ALONG, 60*20*ALONG), ((40., 60., 0.), (None, 1, 5), 60*150000*ALONG, 0),
                ((-40., 60., 0.), (None, 1, 5), 60*150000*ALONG, 60*20*ALONG),
                ((30., 0., 50.), UP, 30*SIDE*ALONG, 30*25*(layer+2*1.25**3*50))):
            self.assertAlmostEqual(most(sheet(*speeds), where, m3, giver=where[1])/m3, want/m3, delta=1e-8+.02*want/m3)

    def test_the_issued_volume_moves_the_labels_too(self):
        inner, even = sheet(0., 60., 0.), 60*150000*ALONG
        # 6 m more everywhere. Labels are off by that times f, and rock may come in by the two walls next to it.
        want = 66*(150000*ALONG*6*(2/3)/math.sqrt(4*math.pi*D)+6/2*(150000+ALONG))
        self.assertAlmostEqual(most(inner, TILE, even*1.1)/want, 1, delta=.01)

    def test_rock_that_turns_back_through_a_wall_counts(self):
        def turning(change):
            inner = sheet(lambda z: 30+change*z, 0., 0.)
            inner.incoming = lambda wall, point, part, clock: np.full(len(wall), 1550.)
            return most(inner, OUT, 30*SIDE*ALONG, giver=1, signed=(30-change/2)*SIDE*ALONG)
        # From z = -1 to 0. The lines of flow are straight, so only the walls' own part grows.
        self.assertGreater(turning(40), 2*turning(20))

    def test_rock_that_turns_round_at_the_base_counts_by_the_time_it_had(self):
        """It leaves by the base so slowly that it can have come in there. The speed for that grows with the time since birth."""
        from tests.integration.test_contact_stream_error import later
        flow = field(0., dx=300*LINE[None, :, None])                      # in where z > 0 and out where z < 0
        for n in (1, 2):
            now = later([flow]*n, ('z0', None, 0), 150*SIDE*ALONG, signed=-150*SIDE*ALONG, sign=-1)
            known = M._issued(now, 0.)
            speed = 300/ALONG*300/2*n
            with_it = M.path(now, known)[KEY].interval_j
            known.back[0, 0, -1] = 0.
            found = float(with_it-M.path(now, known)[KEY].interval_j)/(C*100)
            # In the slowest of 64 parts along z, all over y. No point lies there.
            # After birth the directional derivative detects zero acceleration:
            # the shear varies only in z, which stays fixed along each path.
            self.assertAlmostEqual(found/(speed*SIDE*ALONG/64), 1 if n == 1 else 0, delta=1e-6)

    def test_a_trickle_back_is_charged_by_its_own_speed(self):
        # The lower half has -10 m at its far end and 30 m at the middle.
        keys = ('f', 'a', 'b'), ('f', 'b', 'a')
        ports = {key: port(m3*150000*ALONG, ('collar', cell), None, 0, 4, sign, 10*150000*ALONG)
                 for key, m3, cell, sign in zip(keys, (11.25, 1.25), (0, 4), (1, -1), strict=True)}
        found = rock(sheet(0., lambda z: 30+40*z, 0.), ports)
        there, back = (float(M.path(SimpleNamespace(rock=found, streams=found.streams, carried=found.book()))[key].interval_j) for key in keys)
        self.assertAlmostEqual(there/back, 3, places=4)

    def test_rock_that_nobody_traces_has_no_path(self):
        ports = {('f', 'p', 'a'): port(5, ('plate', 'left'), 'z1', 1, None, -1),
                 ('b', 's', 'a'): port(5, ('reservoir', 's'), 'z0', None, 0, 1),
                 ('b', 'a', 's'): port(5, ('collar', 0), 'z0', None, 0, -1)}
        found = rock(sheet(-3., 0., 0.), ports)
        terms = M.path(SimpleNamespace(rock=found, streams=found.streams, carried=found.book()))
        self.assertEqual([terms[key].interval_j == 0 for key in ports], [True, True, False])


class Timing(unittest.TestCase):
    BOOKED = dict(I=dict(t=Q(1)), W=dict(w=Q(1)), dX={}, dS={})

    def cells(self, power, volumes, rocks, walled=()):
        inner = sheet(0., 0., 0.).interior
        inner.power = np.full((2, 2, 2), power[1])
        inner.power[0, 0, 0] = power[0]
        built = dict(group_fields=dict(capacity_j_k={c: _enc(HEAT_CAPACITY*v) for c, v in volumes.items()},
                                       DP={c: _enc(Q(1)) for c in walled}))
        return M.timing('one', built, SimpleNamespace(booked=self.BOOKED, interior=inner), rocks)

    def test_heat_that_is_solved_comes_evenly(self):
        """The field's own temperature grows with the time, and the walls away from the trench give 2/3, not 1."""
        inner = sheet(0., 0., 0.)
        inner.interior.power = inner.endless[0].power = np.full((2, 2, 2), 2*C/TIME)           # 2 K in all
        for f in (.25, 1.):
            self.assertAlmostEqual(float(inner(5966000., -50000., 62500., f)[0])-1500, 2*f)
        wall = contact_outer.Beyond(LAYER, inner.interior)(dict(
            wall='y-', target='w', x_m=(5891000., 6041000.), z_m=(-ALONG, 0.)))
        at_once = 2*C*150000*ALONG*math.sqrt(D/math.pi)
        self.assertAlmostEqual(at_once/wall, 1.5)
        terms = self.cells((1., 0.), {}, {})
        self.assertEqual(terms, {('one', kind, place): dict(timing=M.Term(Q(0))) for kind, place in (
            ('crossing', None), ('sink', None), ('tile', 't'), ('wall', 'w'))})
        self.assertTrue(all('timing' in CAUSES[kind] for _, kind, _ in terms))

    def test_a_cell_gets_rock_that_was_heated_too_long(self):
        """Steady rock from a heated cell through a cold one. All got the whole interval's heat, and half of it is true."""
        per = float(DURATION)
        rocks = {('f', 'hot', 'thin'): Q(60), ('g', 'thin', 'on'): Q(60), ('h', 'on', 'far'): Q(1)}
        volumes = dict(hot=Q(10**6), thin=Q(20), on=Q(500), far=Q(9))
        for power, spread in (((3., 1.), 3), ((-2., 1.), 3), ((-2., -1.), 2)):
            terms = self.cells(power, volumes, rocks, walled=['thin'])
            found = {place: float(row['timing'].interval_j)/per for (_, kind, place), row in terms.items() if kind == 'cell'}
            # What a cell passes on, or all it holds. Heat that walls gave it can stay, so then only the first counts.
            self.assertEqual(found, dict(hot=60*spread, thin=120*spread, on=61*spread, far=spread))
        self.assertLessEqual(3*60/2, 60*3)                            # what is really wrong with the first
        self.assertEqual(self.cells((3., 1.), dict(thin=Q(20)), rocks)[None, 'cell', 'thin']['timing'],
                         M.Term(Q(20)*3*DURATION))


if __name__ == '__main__':
    unittest.main()
