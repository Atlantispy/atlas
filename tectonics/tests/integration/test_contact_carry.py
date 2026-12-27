"""#138. The layer heat that moving rock carries between cells and into the sink."""
from fractions import Fraction as Q
import unittest

from atlas_tectonics._private.integration.heat.contact_carry import carry, settle, share
from atlas_tectonics._private.integration.heat.contact_layer import Refused

RANGE = 0, 100


class Carry(unittest.TestCase):
    def moved(self, start, wanted, volume, arcs=(), leaving=None, sink=0, supplied=None):
        """Runs the rule and checks what always holds: heat is exact, and a cell without rock keeps none."""
        still = [0]*len(start)
        transfers, out, after, past = carry(start, supplied or still, wanted, volume, arcs, leaving or still, sink, RANGE)
        self.assertEqual(sum(start)+sum(supplied or still), sum(after)+sink)
        self.assertEqual(sum(out), sink)
        balance = [Q(a)+b-c for a, b, c in zip(start, supplied or still, out, strict=True)]
        for (giver, taker, _), heat in zip(arcs, transfers, strict=True):
            balance[giver] -= heat
            balance[taker] += heat
        self.assertEqual(balance, after)
        self.assertFalse(any(heat for heat, rock in zip(after, volume, strict=True) if not rock))
        return transfers, out, after, past

    def test_rock_brings_each_cell_the_heat_it_wants(self):
        transfers, _, after, past = self.moved([95, 35], [60, 70], [2, 2], [(0, 1, 1)])
        self.assertAlmostEqual(float(transfers[0]), 35, 10)
        self.assertEqual([round(float(v), 10) for v in after], [60, 70])
        self.assertEqual(past, 0)

    def test_a_cell_spreads_what_it_is_out_by_over_the_rock_it_keeps_and_sends(self):
        # The first cell is 6 short: 4 stay in the two parts it keeps, 2 go on with the third.
        transfers, _, after, _ = self.moved([89, 35], [60, 70], [2, 2], [(0, 1, 1)])
        self.assertAlmostEqual(float(transfers[0]), 33, 10)
        self.assertEqual([round(float(v), 10) for v in after], [56, 68])

    def test_an_emptied_cell_feeds_two_that_want_different_heat(self):
        thin = Q(1, 1000)
        arcs = [(0, 1, 2), (1, 2, 1), (1, 4, 1), (2, 3, 1)]
        for near, far in ((0, 100), (100, 0)):
            with self.subTest(near=near, far=far):
                _, _, after, _ = self.moved([near+far, 0, thin*near, near, far], [0, 0, thin*near, 2*near, 2*far],
                                            [0, 0, thin, 2, 2], arcs)
                for heat, rock, kelvin in zip(after[2:], (thin, 2, 2), (near, near, far), strict=True):
                    self.assertAlmostEqual(float(heat/rock), kelvin, 9)

    def test_an_emptied_cell_keeps_exactly_nothing(self):
        # What it is out by, a third, isn't exact in binary, so a rounded solve would leave a trace.
        self.moved([Q(100, 3), 0, 0, 0], [0, 0, 10, 20], [0, 0, 1, 2], [(0, 1, 2), (1, 2, 1), (1, 3, 1)])

    def test_the_sink_takes_exactly_its_heat_and_no_rock_leaves_past_the_range(self):
        thin = Q(1, 1000)
        _, out, _, past = self.moved([50, 50, 0], [40, 40, 0], [1, 1, 1], leaving=[1, thin, 0], sink=60)
        self.assertEqual(out[1], 100*thin)                  # at the limit; the thick outflow takes the rest
        self.assertEqual(out[0], 60-100*thin)
        self.assertEqual(past, 0)

    def test_heat_past_the_range_is_reported(self):
        # The emptied cell is 1 K too cold and has no choice but to send that on.
        *_, past = self.moved([-1, 40], [0, 30], [0, 1], leaving=[1, 1], sink=9)
        self.assertEqual(past, 1)

    def test_new_rock_brings_its_own_heat(self):
        transfers, _, after, _ = self.moved([45, 35], [60, 70], [2, 2], [(0, 1, 1)], supplied=[50, 0])
        self.assertAlmostEqual(float(transfers[0]), 35, 10)
        self.assertEqual([round(float(v), 10) for v in after], [60, 70])

    def test_heat_between_cells_past_the_range_is_reported(self):
        transfers, *_, past = self.moved([-1, 0], [0, 0], [0, 1], [(0, 1, 1)])
        self.assertEqual((transfers, past), ([-1], 1))

    def test_each_outflow_is_held_inside_the_range_before_the_rest_is_shared(self):
        # On its own the first cell would send 102.5 K and the second 50, half a kelvin more than the sink takes.
        _, out, _, past = self.moved([230, 125], [50, 50], [1, 1], leaving=[1, 1], sink=152)
        self.assertEqual((out, past), ([100, 52], 0))

    def test_the_sink_may_be_given_as_a_float(self):
        self.moved([50, 50, 50], [40, 40, 40], [1, 1, 1], leaving=[1, 1, 1], sink=20.1)

    def test_a_case_without_an_answer_is_refused(self):
        for reason, case in (
                ('no room', dict(start=[50, 50], wanted=[0, 0], volume=[1, 1], leaving=[Q(1, 10)]*2, sink=30)),
                ('no room', dict(start=[1, 1], wanted=[0, 1], volume=[0, 1], leaving=[1, 0], sink=2)),
                ('circles', dict(start=[1, 1], wanted=[0, 0], volume=[0, 0], arcs=[(0, 1, 1), (1, 0, 1)])),
                ('keeps no rock', dict(start=[1], wanted=[1], volume=[0], leaving=[1], sink=1)),
                ('keeps no rock', dict(start=[20, 0], wanted=[0, 0], volume=[1, 0], arcs=[(0, 1, 1)])),
                ('has no rock', dict(start=[1, 1], wanted=[0, 1], volume=[0, 1])),
                ('takes no rock', dict(start=[1], wanted=[1], volume=[1], sink=1))):
            with self.subTest(reason=reason, case=case), self.assertRaisesRegex(Refused, reason):
                self.moved(**case)


class Share(unittest.TestCase):
    def test_cells_share_a_change_by_the_heat_they_hold(self):
        for change, held, limits, expected in (
                (-10, (100, 50), (0, 100), (Q(280, 3), Q(140, 3))),
                (10, (98, 50), (0, 100), (100, 58)),        # the first is full, the second takes the rest
                (6, (60, 0), (0, 100), (66, 0)),
                (8, (-60, -20), (-100, 0), (-54, -18)),
                (-60, (-60, -20), (-100, 0), (-100, -40)),
                (0, (60, 20), (0, 100), (60, 20))):
            with self.subTest(change=change, held=held):
                held = [Q(v) for v in held]
                self.assertEqual(share(Q(change), held, [Q(1)]*2, held, *limits), list(expected))

    def test_no_room_or_two_signs_is_refused(self):
        for reason, change, held in (('no room', 5, (0, 0)), ('no room', 5, (99, 99)), ('both signs', 5, (10, -10))):
            with self.subTest(reason=reason, held=held), self.assertRaisesRegex(Refused, reason):
                share(Q(change), [Q(v) for v in held], [Q(1)]*2, [Q(v) for v in held], -100, 100)



class Settle(unittest.TestCase):
    FACES = {'ab': ('a', 'b'), 'cb': ('c', 'b'), 'ac': ('a', 'c'), 'cd': ('c', 'd'), 'dx': ('d', 'x')}

    def test_every_cell_gets_what_it_needs_through_the_faces(self):
        need = dict(a=Q(5), b=Q(-1, 3), c=Q(-7), d=Q(7, 3))
        moves = settle(need, self.FACES)
        got = dict.fromkeys(need, 0)
        for face, heat in moves.items():
            first, second = self.FACES[face]
            got[first] -= heat
            got[second] += heat
        self.assertEqual(got, need)

    def test_the_answer_does_not_depend_on_the_order_given(self):
        need = dict(a=Q(5), b=Q(-1, 3), c=Q(-7), d=Q(7, 3))
        turned = settle(dict(reversed(need.items())), dict(reversed(self.FACES.items())))
        self.assertEqual(list(turned.items()), list(settle(need, self.FACES).items()))

    def test_pieces_without_a_common_face_balance_by_themselves(self):
        faces = {'ab': ('a', 'b'), 'cd': ('c', 'd')}
        self.assertEqual(settle(dict(a=Q(2), b=Q(-2), c=Q(-3), d=Q(3)), faces), {'ab': -2, 'cd': 3})
        with self.assertRaisesRegex(Refused, 'balance'):
            settle(dict(a=Q(2), b=Q(-1), c=Q(-3), d=Q(2)), faces)


if __name__ == '__main__':
    unittest.main()
