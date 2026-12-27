"""#138. The thin heat layer at a plate contact, on its own."""
from fractions import Fraction as Q
import json
import math
import unittest

import gmpy2
import numpy as np
from threadpoolctl import threadpool_limits

from atlas_tectonics._private.integration.heat import contact_layer as L
from atlas_tectonics._private.integration.heat.contact_history import Unresolved
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q

ROCK = dict(duration_s=94672800000, conductivity=3.3, heat_capacity=3960000)
AREA = Q(7, 3)


def record(**changes):
    """One pair with two cells behind each face; the nearer cut falls inside a layer element."""
    row = dict(L.birth(AREA, 1573, 1473, low=1473, high=1573), age=0, mixed=False, contact=['face', 1],
               cells_L=[['a0', _enc(Q(1234)), 'fa', -1], ['a1', _enc(Q(50000)), None, None]],
               cells_R=[['b0', _enc(Q(700)), 'fb', 1], ['b1', _enc(Q(50000)), None, None]])
    return row | changes


class ContactLayer(unittest.TestCase):
    def run_steps(self, row, count):
        for _ in range(count):
            closed, moves, after, heat = L.step({'pair': row}, **ROCK)
            row = json.loads(json.dumps(after['pair']))     # as a restart reads it
            yield closed, moves, row, heat['pair']

    def test_heat_follows_the_exact_solution(self):
        # Two half-spaces of one rock: C dT sqrt(D t / pi) crosses each square metre.
        rate = 3960000*100*float(AREA)*math.sqrt(3.3/3960000*94672800000/math.pi)
        with gmpy2.context(precision=200):
            area = gmpy2.mpq(396000000*AREA)*gmpy2.sqrt(gmpy2.mpq(L.DIFFUSED)/gmpy2.const_pi())
        total = 0.
        for n, (*_, heat) in enumerate(self.run_steps(record(), 12), 1):
            expected = rate*(math.sqrt(n)-math.sqrt(n-1))
            self.assertLess(abs(float(heat['transfer_j'])/expected-1), 1e-3)
            with gmpy2.context(precision=200):
                exact = area*(gmpy2.sqrt(gmpy2.mpfr(n))-gmpy2.sqrt(gmpy2.mpfr(n-1)))
                low, high = heat['reference_j']
                self.assertTrue(low < exact < high)
                self.assertLess(high-low, exact*gmpy2.mpfr('1e-16'))
            self.assertEqual(heat['error_j'], max(heat['transfer_j']-low, high-heat['transfer_j']))
            total += float(heat['transfer_j'])
        self.assertLess(abs(total/(rate*math.sqrt(12))-1), 1e-3)

    def test_every_cell_changes_by_exactly_what_crosses_its_faces(self):
        before = dict.fromkeys(('a0', 'a1', 'b0', 'b1'), Q(0))
        for closed, moves, row, heat in self.run_steps(record(), 3):
            self.assertEqual(closed, {'face'})
            self.assertEqual(moves['face'], heat['transfer_j'])
            after = {cell: _q(v) for cell, v in row['h_by_cell'].items()}
            # 'fa' has its first cell on the far side, so its outward sense runs towards the contact.
            self.assertEqual({k: after[k]-before[k] for k in after}, {
                'a0': -moves['face']+moves['fa'], 'a1': -moves['fa'],
                'b0': moves['face']-moves['fb'], 'b1': moves['fb']})
            self.assertLess(after['a0'], 0)
            self.assertGreater(after['b0'], 0)
            before = after

    def test_rock_the_front_has_not_reached_holds_no_heat(self):
        # The solver leaves about 1e-14 K there, which changes sign and size between intervals.
        ends = [0, 1, 2, -3, -2, -1]
        for *_, row, heat in self.run_steps(record(), 3):
            self.assertEqual([row['elements'][i][:2] for i in ends], [[_enc(Q(0)), [0., 0., 0.]]]*len(ends))
            left, right = (sum(_q(e[0]) for e in row['elements'][side]) for side in (slice(L.COUNT), slice(L.COUNT, None)))
            self.assertEqual(left, -right)

    def test_two_pairs_on_one_face_add_and_a_reversed_face_changes_sign(self):
        _, one, _, _ = L.step({'p': record()}, **ROCK)
        _, two, _, _ = L.step({'p': record(), 'q': record()}, **ROCK)
        self.assertEqual(two, {fid: 2*v for fid, v in one.items()})
        _, back, _, _ = L.step({'p': record(contact=['face', -1])}, **ROCK)
        self.assertEqual(back['face'], -one['face'])

    def test_joined_rock_keeps_its_heat_and_its_curve(self):
        *_, (_, _, old, _) = self.run_steps(record(), 5)
        *_, (_, _, young, _) = self.run_steps(record(), 1)
        sides = slice(None, L.COUNT), slice(L.COUNT, None)
        for right in (False, True):
            joined = L.join(young, old, AREA/4, right=right)
            n = sides[right]
            for was, given, new in zip(young['elements'][n], old['elements'][n], joined['elements'][n], strict=True):
                self.assertEqual(_q(new[0]), (4*_q(was[0])+_q(given[0]))/5)
                for a, b, c in zip(L.shape(was), L.shape(given), L.shape(new), strict=True):
                    self.assertEqual(c, (4*a+b)/5)
            self.assertEqual(joined['elements'][sides[not right]], young['elements'][sides[not right]])
        # The curve survives being saved before it conducts, and is then replaced by plain samples.
        (_, _, kept, heat), = self.run_steps(json.loads(json.dumps(dict(joined, mixed=True))), 1)
        self.assertEqual({len(e) for e in kept['elements']}, {3})
        self.assertIsNone(heat['reference_j'])
        self.assertIsNone(heat['error_j'])
        self.assertGreater(heat['transfer_j'], 0)

    def test_the_unit_transfer_bounds_the_exact_one(self):
        with gmpy2.context(precision=200):
            exact = gmpy2.mpfr(3960000)*gmpy2.sqrt(gmpy2.mpq(L.DIFFUSED)/gmpy2.const_pi())
            self.assertGreater(L.UNIT_TRANSFER, exact)
            self.assertLess(L.UNIT_TRANSFER, exact*(1+gmpy2.mpfr('1e-16')))

    def test_a_uniform_contact_carries_nothing(self):
        row = dict(record(), **L.birth(AREA, 1500, 1500, low=1473, high=1573))
        (_, moves, _, heat), = self.run_steps(row, 1)
        self.assertLess(abs(heat['transfer_j']), 1)
        self.assertEqual(moves['face'], heat['transfer_j'])

    def test_unqualified_rock_or_reach_is_refused(self):
        for change in (dict(duration_s=94672800001), dict(conductivity=3.4), dict(heat_capacity=3960001)):
            with self.subTest(change=change), self.assertRaisesRegex(L.Refused, 'qualified'):
                L.step({'pair': record()}, **(ROCK | change))
        short = record(cells_R=[['b0', _enc(Q(44000)), None, None]])
        with self.assertRaises(Unresolved) as caught:       # every refused pair is named, not only the first
            L.step({'one': short, 'good': record(), 'two': short}, **ROCK)
        self.assertEqual(set(caught.exception.reasons), {'one', 'two'})
        self.assertRegex(str(caught.exception), 'one: cells reach 44000')


class MovingContact(unittest.TestCase):
    """A ridge or a trench: rock moves straight away from the contact, or into it."""
    EARTH, TOP = dict(inner_m=5711000, outer_m=6371000), Q(68039, 1000)
    OPENING = (5853500, 6191000, 300000)

    def contact(self, kind, **changes):
        fields = dict(self.EARTH, opening=self.OPENING if kind == 'trench' else None, new_k=1523) | changes
        return L.birth_moving(kind, 1473, 1573, low=1473, high=1573, **fields)

    def run_steps(self, row, count, top_m=TOP):
        for _ in range(count):
            row, heat = L.move(row, top_m, **ROCK)
            row = json.loads(json.dumps(row))               # as a restart reads it
            yield row, heat

    def held(self, row):
        """Layer heat of each plate over the whole contact, J."""
        weights = L.weights(L.moments(row))
        return [3960000*sum(w*sum(_q(e[0]) for e in profile[side])
                            for w, profile in zip(weights, row['profiles'], strict=True))
                for side in (slice(L.COUNT), slice(L.COUNT, None))]

    @staticmethod
    def inverted(u, t, new):
        """The heat balance of two half-spaces of moving rock at 0 and 100 K: its Laplace transform, inverted on Talbot's
        contour. Crossing at a ridge, crossing and sink at a trench, for one square metre, and the ridge's temperature."""
        d, left, right = float(L.DIFFUSED), 0., 100.
        angle = -np.pi+(np.arange(32)+.5)*np.pi/16
        s = 32/t*(.5017*angle/np.tan(.6407*angle)-.6122+.2645j*angle)
        ds = 32/t*(.5017/np.tan(.6407*angle)-.5017*.6407*angle/np.sin(.6407*angle)**2+.2645j)
        still = np.sqrt(s/d)
        arriving, leaving = (u+np.sqrt(u*u+4*d*s))/(2*d), (np.sqrt(u*u/4+4*d*s)-u/2)/(2*d)
        middle = (d*leaving*(left+right)+u*new)/(2*d*leaving+u)
        ridge, trench, sink, contact = (float((np.exp(s*t)*f*ds).sum().imag/32) for f in (
            (middle-right)/s/leaving, (left-right)/s*arriving/(arriving+still)/still,
            u*(right-left)/s*still/(arriving+still)/s, middle/s))
        return dict(ridge=ridge-(new-right)*u*t/2, trench=trench, sink=sink), contact

    def test_the_formulas_match_the_inverted_heat_balance(self):
        for u in (0, 17, 68.039):
            for t in (1, 17, 333):
                for kind, value in self.inverted(u, t, 20.)[0].items():
                    with self.subTest(kind=kind, u=u, t=t):
                        low, high = L.since_birth(kind, Q(str(u)), t, lambda n: (Q(1), Q(1)))
                        self.assertLess(abs(float(low)*(100 if kind == 'sink' else -100)-value), 1e-9*max(abs(value), 1000))
                        self.assertTrue(0 <= high-low < Q(1, 10**15)*max(high, 1))

    def test_new_rock_sets_the_temperature_of_a_ridge(self):
        # The transfer alone can't show this: new rock warms or cools both plates alike.
        for new in (1480, 1523):
            *_, (row, _) = self.run_steps(self.contact('ridge', new_k=new), 17)
            for node, profile in zip(L.NODES, row['profiles'], strict=True):
                with self.subTest(new=new, speed=float(node)):
                    ends = [profile[i][1][k] for i, k in ((L.COUNT-1, 2), (L.COUNT, 0))]
                    exact = self.inverted(68.039*float(node), 17, new-1473)[1]
                    self.assertAlmostEqual(ends[0], exact, 2)
                    self.assertAlmostEqual(ends[1]+100, exact, 2)

    def test_equal_plates_at_the_edge_of_the_range_are_not_refused(self):
        # Nothing happens where nothing moves, so there must be no rounding that could count as out of range.
        for new in (1473, 1523, 1573):
            with self.subTest(new=new):
                for record, heat in self.run_steps(dict(self.contact('ridge', new_k=new), T_L=_enc(Q(1573))), 3):
                    self.assertTrue(all(element[1] == [0., 0., 0.] for element in record['profiles'][0]))
                    self.assertLessEqual(abs(heat['transfer_j']), Q(1, 10**12)*abs(sum(heat['supply_j']))+Q(1, 10**9))

    def test_the_whole_contact_follows_the_exact_solution(self):
        for kind, new in (('ridge', 1523), ('ridge', 1480), ('trench', None)):
            for n, (_, heat) in enumerate(self.run_steps(self.contact(kind, new_k=new), 17), 1):
                for name in ('transfer', 'sink') if kind == 'trench' else ('transfer',):
                    with self.subTest(kind=kind, new=new, interval=n, heat=name):
                        value, (low, high), error = (heat[name+end] for end in ('_j', '_reference_j', '_error_j'))
                        self.assertEqual(error, max(abs(value-low), abs(value-high)))
                        self.assertLess(error, Q(1, 10000)*min(abs(low), abs(high)))
                        self.assertLess(high-low, Q(1, 10**15)*abs(low))

    def test_heat_that_reaches_the_end_of_the_layer_is_not_lost(self):
        # At a ridge's fastest place the rock carries heat past the last element before a million years are up.
        row, u = self.contact('ridge'), Q(68039, 1000)
        elements = row['profiles'][0]
        with threadpool_limits(1):
            for _ in range(333):
                elements, crossed, *_ = L._conduct(row, elements, u)
        now, last = (L.since_birth('ridge', u, n, lambda n: (Q(1), Q(1)))[0] for n in (333, 332))
        self.assertLess(abs(float(crossed/(-100*(now-last)))-1), 1e-4)

    def test_each_plate_changes_by_exactly_what_is_booked(self):
        for kind in ('ridge', 'trench'):
            row, before = self.contact(kind), [0, 0]
            for row, heat in self.run_steps(row, 3):
                after = self.held(row)
                self.assertEqual(after[0]-before[0], heat['supply_j'][0]-heat['transfer_j']-heat['sink_j'])
                self.assertEqual(after[1]-before[1], heat['supply_j'][1]+heat['transfer_j'])
                before = after
            if kind == 'ridge':                             # new rock is 50 K from each plate, and half joins each
                half = 25*3960000*L.moments(row)(1)[0]*Q(68039, 1000)
                self.assertEqual(heat['sink_j'], 0)
                for supply, sign in zip(heat['supply_j'], (1, -1), strict=True):
                    self.assertAlmostEqual(float(supply/half), sign, 14)
            else:
                self.assertEqual(heat['supply_j'], (0, 0))
                self.assertGreater(heat['sink_j'], 0)

    def test_a_contact_at_rest_is_the_still_layer(self):
        moving, still = self.contact('trench'), dict(record(), **L.birth(AREA, 1473, 1573, low=1473, high=1573))
        for _ in range(3):
            moving, heat = L.move(moving, Q(0), **ROCK)
            still = L.step({'pair': still}, **ROCK)[2]['pair']
            self.assertEqual(moving['profiles'], [still['elements']]*len(moving['profiles']))
            self.assertEqual(heat['sink_j'], 0)

    def test_the_area_leaves_out_the_opening(self):
        ring = math.pi/2*(6371000**2-5711000**2)
        for kind, area in (('ridge', ring), ('trench', ring-300000*(6191000-5853500))):
            self.assertAlmostEqual(float(L.moments(self.contact(kind))(0)[0])/area, 1, 14)

    def test_a_contact_outside_the_tested_ages_and_speeds_is_refused(self):
        for row, top, change, reason in ((self.contact('ridge'), Q(137), {}, 'tested'),
                                    (self.contact('ridge') | dict(age=333), Q(1), {}, 'tested'),
                                    (self.contact('ridge'), Q(1), dict(conductivity=3.4), 'qualified')):
            with self.subTest(reason=reason), self.assertRaisesRegex(L.Refused, reason):
                L.move(row, top, **(ROCK | change))

    @staticmethod
    def finer(kind, speeds):
        """Heat crossing to the right and heat sinking in each interval, K m: plates at 0 and 100 K, new rock at 50 K, one speed for the
        whole contact. Elements of half the size, five times the steps, and one temperature kept throughout."""
        widths = np.repeat([float(w)/2 for w in L.WIDTHS], 2)
        half, n = 2*L.COUNT, 4*2*L.COUNT+1
        found, u = [], None
        for k, speed in enumerate(speeds):
            plate = (-speed/2, speed/2) if kind == 'ridge' else (speed, 0.)
            mass, flow, load, own, new = np.zeros((n, n)), np.zeros((n, n)), np.zeros(n), np.zeros(n), np.zeros(n)
            for i, h in enumerate(widths):
                at, right = slice(2*i, 2*i+3), i >= half
                mass[at, at] += h/30*np.array([[4., 2, -1], [2, 16, 2], [-1, 2, 4]])
                flow[at, at] += float(L.DIFFUSED)/(3*h)*np.array([[7., -8, 1], [-8, 16, -8], [1, -8, 7]])
                flow[at, at] += plate[right]/6*np.array([[-3., 4, -1], [-4, 0, 4], [1, -4, 3]])
                own[at] += right*h/6*np.array([1., 4, 1])
            if kind == 'ridge':
                flow[2*half, 2*half] += speed
                new[2*half] = speed*50
            load, sunk = 100*own if u is None else mass@u, 0.
            before = 100*widths[half:].sum() if u is None else own@u
            solved, times = {}, np.linspace(0, 1, 161) if k else np.linspace(0, 1, 401)**4
            for step, dt in enumerate(np.diff(times)):
                late = .5 if k or step >= 8 else 1.                     # Crank-Nicolson, once the jump is damped
                key = round(dt, 15), late
                if key not in solved:
                    solved[key] = np.linalg.inv(mass+flow*dt*late)
                old, u = u, solved[key]@(load-(flow@u*dt*(1-late) if late < 1 else 0)+new*dt)
                sunk += dt*(late*u[2*half]+((1-late)*old[2*half] if late < 1 else 0))
                load = mass@u
            found.append((own@u-before+(speed/2*50 if kind == 'ridge' else 0), 0. if kind == 'ridge' else speed*sunk))
        return found

    def test_the_layer_follows_a_speed_that_changes(self):
        speeds = [68., 59.4, 59.4, 130., 30.]
        for kind in ('ridge', 'trench'):
            row, profile = dict(self.contact(kind, new_k=50), T_L=_enc(Q(0)), T_R=_enc(Q(100)), T_low=_enc(Q(0)),
                                T_high=_enc(Q(100))), L._blank()
            for n, (speed, (want, gone)) in enumerate(zip(speeds, self.finer(kind, speeds), strict=True), 1):
                with self.subTest(kind=kind, interval=n), threadpool_limits(1):
                    profile, crossed, _, sunk = L._conduct(row, profile, Q(speed))
                    self.assertLess(abs(float(crossed)/want-1), 1e-4)
                    self.assertLessEqual(abs(float(sunk)-gone), 1e-4*gone)

    def test_the_exact_solution_is_used_only_while_the_speed_stays_the_same(self):
        row = self.contact('trench')
        for top, exact in ((self.TOP, True), (self.TOP, True), (self.TOP*Q(99, 100), False), (self.TOP, False)):
            row, heat = L.move(row, top, **ROCK)
            with self.subTest(age=row['age']):
                self.assertEqual({key for key in heat if key.endswith(('_reference_j', '_error_j', '_estimate_j'))},
                                 {'transfer_reference_j', 'transfer_error_j', 'sink_reference_j', 'sink_error_j'} if exact
                                 else {'transfer_estimate_j'})
        self.assertEqual(heat['transfer_estimate_j'], abs(heat['transfer_j'])/10000)
        self.assertEqual([_q(row[key]) for key in ('slowest_m', 'fastest_m', 'travel_m')],
                         [self.TOP*Q(99, 100), self.TOP, self.TOP*Q(399, 100)])


if __name__ == '__main__':
    unittest.main()
