from fractions import Fraction as Q
import unittest

from atlas_tectonics._private.integration.heat import contact_plan
from atlas_tectonics._private.integration.heat.contact_layer import Refused

WARM, COLD = (0, 100), (-100, 0)


class Divide(unittest.TestCase):
    def test_the_difference_is_spread_by_volume_over_the_cells_that_have_a_share(self):
        ends, moved = contact_plan.divide({'r': {'a': Q(80), 'b': Q(30)}}, {'r': Q(104)}, {'r': WARM},
                                          {'a': Q(1), 'b': Q(2), 'c': Q(9)})
        self.assertEqual(ends, {'r': {'a': 78, 'b': 26}})
        self.assertEqual(moved, {'a': 2, 'b': 4})

    def test_a_cell_too_warm_for_two_contacts_owes_it_to_both_by_what_they_brought(self):
        # 60 and 50 in one cell that may hold 100: the 10 too many go back 60 to 50, and each contact finds room elsewhere.
        shares = {'r': {'a': Q(60), 'b': Q(10)}, 't': {'a': Q(50), 'c': Q(10)}}
        volume = dict.fromkeys('abc', Q(1))
        ends, moved = contact_plan.divide(shares, {'r': Q(70), 't': Q(60)}, {'r': WARM, 't': WARM}, volume)
        self.assertEqual(ends['r'], {'a': 60-Q(60, 11), 'b': 10+Q(60, 11)})
        self.assertEqual(ends['t'], {'a': 50-Q(50, 11), 'c': 10+Q(50, 11)})
        self.assertEqual(moved, {'a': 10, 'b': Q(60, 11), 'c': Q(50, 11)})

    def test_shares_whose_total_is_nothing_are_refused_unless_all_are_nothing(self):
        # Spreading by volume would leave -1 and +1 here, as the other contact has taken the room.
        shares = {'r': {'a': Q(1), 'b': Q(3)}, 't': {'a': Q(5), 'b': Q(5)}}
        limits, volume = {'r': WARM, 't': WARM}, dict.fromkeys('ab', Q(1))
        with self.assertRaises(Refused):
            contact_plan.divide(shares, {'r': Q(0), 't': Q(10)}, limits, volume)
        shares['r'] = {'a': Q(0), 'b': Q(0)}
        self.assertEqual(contact_plan.divide(shares, {'r': Q(0), 't': Q(10)}, limits, volume)[0], shares)

    def test_a_contact_gets_only_the_room_the_others_leave(self):
        shares = {'r': {'a': Q(90), 'b': Q(1)}, 't': {'a': Q(5)}}
        volume = dict.fromkeys('ab', Q(1))
        ends, _ = contact_plan.divide(shares, {'r': Q(111), 't': Q(5)}, {'r': WARM, 't': WARM}, volume)
        self.assertEqual(ends, {'r': {'a': 95, 'b': 16}, 't': {'a': 5}})
        with self.assertRaisesRegex(Refused, 'no room'):
            contact_plan.divide(shares, {'r': Q(100), 't': Q(101)}, {'r': WARM, 't': WARM}, volume)

    def test_a_cell_of_two_contacts_may_be_as_warm_as_the_warmer_allows(self):
        shares, volume = {'r': {'a': Q(40)}, 't': {'a': Q(30)}}, {'a': Q(1)}
        ends, moved = contact_plan.divide(shares, {'r': Q(40), 't': Q(30)}, {'r': (0, 50), 't': WARM}, volume)
        self.assertEqual((ends, moved), (shares, {'a': 0}))

    def test_a_share_on_the_wrong_side_of_zero_goes_to_the_edge(self):
        ends, moved = contact_plan.divide({'r': {'a': Q(1, 10), 'b': Q(-50)}}, {'r': Q(-50)}, {'r': COLD},
                                          {'a': Q(1), 'b': Q(1)})
        self.assertEqual((ends, moved), ({'r': {'a': 0, 'b': -50}}, {'a': Q(1, 10), 'b': 0}))


class Plate(unittest.TestCase):
    """Three cells in a row behind a contact, a next to it. Rock moves away from it, or towards it and down."""
    VOLUME = {'a': Q(2), 'b': Q(2), 'c': Q(2), 'far': Q(5)}
    INNER = {'ab': ('a', 'b'), 'cb': ('c', 'b'), 'cf': ('c', 'far')}

    def balance(self, side, found, arcs, leaving):
        """Every cell's end share from its start, rock, sink, contact and inner faces, one amount at a time."""
        held = dict.fromkeys(self.VOLUME, Q(0))
        for cell, heat in (*side.start.items(), *side.supplied.items(), *side.cross.values()):
            held[cell] += heat
        for (_, giver, taker, _), heat in zip(arcs, found.moves, strict=True):
            held[giver] -= heat
            held[taker] += heat
        for (_, cell, _), heat in zip(leaving, found.out, strict=True):
            held[cell] -= heat
        for face, heat in found.flows.items():
            first, second = self.INNER[face]
            held[first] -= heat
            held[second] += heat
        ends = found.ends['r']
        self.assertEqual(held, {cell: ends.get(cell, 0) for cell in held})

    def test_new_rock_and_the_crossing_end_up_where_the_layer_has_them(self):
        side = contact_plan.Side(start={'a': Q(70), 'b': Q(24)}, wish={'a': Q(70), 'b': Q(24)},
                                 end={'a': Q(90), 'b': Q(30), 'c': Q(4)}, supplied={'a': Q(25)}, sink=Q(0),
                                 cross={'k1': ('a', Q(3)), 'k2': ('a', Q(8))}, limits=WARM)
        arcs = [('ab', 'a', 'b', Q(1, 2)), ('cb', 'b', 'c', Q(1, 2)), ('cf', 'c', 'far', Q(1, 2))]
        found = contact_plan.plate({'r': side}, self.VOLUME, arcs, [], self.INNER)
        self.balance(side, found, arcs, [])
        self.assertEqual(found.ends['r'], {'a': 92, 'b': 32, 'c': 6})           # 130 to share out, 124 found
        self.assertEqual(found.changed, dict.fromkeys('abc', 2))
        self.assertTrue(all(found.moves[:2]) and all(0 <= m <= 50 for m in found.moves))

    def test_the_sinking_plate_gives_up_exactly_what_the_solve_says(self):
        side = contact_plan.Side(start={'a': Q(-60), 'b': Q(-9)}, wish={'a': Q(-60), 'b': Q(-9)},
                                 end={'a': Q(-55), 'b': Q(-8)}, supplied={}, sink=Q(-14), cross={'k': ('a', Q(-8))},
                                 limits=COLD)
        arcs, leaving = [('ab', 'b', 'a', Q(1, 2)), ('cb', 'c', 'b', Q(1, 2))], [('s1', 'a', Q(1, 4)), ('s2', 'a', Q(1, 4))]
        found = contact_plan.plate({'r': side}, self.VOLUME, arcs, leaving, self.INNER)
        self.balance(side, found, arcs, leaving)
        self.assertEqual(found.out, [-7, -7])
        self.assertEqual(sum(found.ends['r'].values()), -63)


if __name__ == '__main__':
    unittest.main()
