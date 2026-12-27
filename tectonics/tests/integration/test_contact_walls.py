from fractions import Fraction as Q
import unittest

from atlas_tectonics._private.integration.heat import contact_walls
from atlas_tectonics._private.integration.heat.contact_layer import Refused


def rocks(**pieces):
    """ab=3 is 3 m3 from a to b; ab_=... a second face between them."""
    return {(name, name[0], name[1]): Q(v) for name, v in pieces.items()}


class Mix(unittest.TestCase):
    def test_a_cell_passes_on_what_it_held_and_what_it_was_given_by_volume(self):
        # a passes on 1 of 4, so b has 8+8 and passes on 1 of 2 into the sink s.
        kept, moved, *_ = contact_walls.mix(dict(a=Q(32), b=Q(8)), rocks(ab=1, bs=5, bz=0), dict(a=Q(3), b=Q(5), s=Q(9), z=Q(1)))
        self.assertEqual(kept, dict(a=24, b=8, s=8))
        self.assertEqual(moved, {('ab', 'a', 'b'): 8, ('bs', 'b', 's'): 8})

    def test_rounding_is_counted_in_what_may_lie_elsewhere(self):
        kept, moved, rest, rounding = contact_walls.mix(dict(a=Q(1)), rocks(ab=1), dict(a=Q(2), b=Q(1)))
        wrong = abs(moved['ab', 'a', 'b']-Q(1, 3))
        self.assertGreater(wrong, 0)
        self.assertEqual(sum(kept.values()), 1)
        self.assertEqual(rest, 0)
        self.assertTrue(2*wrong <= rounding < Q(1, 2**52))

    def test_heat_too_small_for_a_float_is_not_forgotten(self):
        kept, moved, rest, rounding = contact_walls.mix(dict(a=Q(1, 10**330)), rocks(ab=1), dict(a=Q(1), b=Q(1)))
        self.assertEqual((moved['ab', 'a', 'b'], kept['a']), (0, Q(1, 10**330)))
        self.assertEqual(rounding, Q(1, 10**330))

    def test_heat_that_stays_on_the_way_counts_twice(self):
        # It is missing from one place and too much in another. Nearly all of it goes round once more.
        volume = dict(a=Q(1), b=Q(10)**6)
        kept, _, rest, rounding = contact_walls.mix(dict(a=Q(1)), rocks(ab=10**6, ba=10**6), volume)
        a = Q(1)/(Q(10)**6+1)/(1-Q(10)**6/(Q(10)**6+1)/2)
        wrong = abs(kept['a']-a)+abs(kept['b']-(1-a))
        self.assertTrue(wrong <= rest+rounding < 1e-12)

    def test_an_emptied_cell_keeps_exactly_nothing(self):
        kept, moved, *_ = contact_walls.mix(dict(a=Q(1)), rocks(ab=1, ac=2, ad=4), dict(a=Q(0), b=Q(1), c=Q(1), d=Q(1)))
        self.assertEqual(kept['a'], 0)
        self.assertEqual(sum(moved.values()), 1)
        self.assertAlmostEqual(float(moved['ac', 'a', 'c']), 2/7, 15)

    def test_heat_that_circles_ends_where_one_solve_puts_it_and_none_is_lost(self):
        # Both pass on half: a = 6 + b/2 and b = a/2, so a = 8 and b = 4 in all, and each keeps half of that.
        volume = dict(a=Q(1), b=Q(1))
        kept, moved, rest, rounding = contact_walls.mix(dict(a=Q(6)), rocks(ab=1, ba=1), volume)
        self.assertEqual(sum(kept.values()), 6)
        self.assertAlmostEqual(float(kept['a']), 4, 12)
        self.assertAlmostEqual(float(moved['ba', 'b', 'a']), 2, 12)
        self.assertLess(rounding, 1e-13)
        self.assertEqual(rest, Q(12, 2**60))            # half is left after each round

    def test_not_even_the_last_crumb_stays_in_an_emptied_cell(self):
        # Half of a goes round through e, which keeps nothing.
        for heat in (6, 7, 11):
            kept, *_ = contact_walls.mix(dict(a=Q(heat)), rocks(ae=1, ea=1), dict(a=Q(1), e=Q(0)))
            self.assertEqual(kept, dict(a=heat, e=0))

    def test_both_signs_travel_as_one_amount(self):
        kept, *_ = contact_walls.mix(dict(a=Q(4), b=Q(-4)), rocks(ac=1, bc=1), dict(a=Q(0), b=Q(0), c=Q(2)))
        self.assertEqual({k: v for k, v in kept.items() if v}, {})

    def test_no_heat_without_rock_and_none_that_circles_for_ever(self):
        with self.assertRaisesRegex(Refused, 'no rock'):
            contact_walls.mix(dict(a=Q(1)), rocks(bc=1), dict(a=Q(0), b=Q(1), c=Q(1)))
        with self.assertRaisesRegex(Refused, 'circles'):
            contact_walls.mix(dict(a=Q(1)), rocks(ab=1, ba=1), dict(a=Q(0), b=Q(0)))


class Sink(unittest.TestCase):
    def test_only_what_the_walls_part_does_not_already_bring_is_added_and_emptied_cells_owe_it(self):
        keys = [('f', 'a', 's'), ('g', 'a', 's'), ('h', 'b', 's'), ('i', 'c', 's')]
        owed = dict(zip(keys, map(Q, (5, -7, 4, 3)), strict=True))
        moved = {keys[0]: Q(2), keys[2]: Q(4), keys[3]: Q(1), ('x', 'a', 'b'): Q(9)}
        taken, paid, unpaid = contact_walls.sink(owed, keys, moved, dict(a=Q(1), b=Q(1), c=Q(0)))
        self.assertEqual((taken, paid, unpaid), ({keys[0]: 3, keys[1]: -7}, dict(a=-4), {keys[3]: 2}))

    def test_an_outlet_without_a_change_of_its_own_still_gives_back_the_walls_part(self):
        keys = [('f', 'a', 's'), ('g', 'a', 's'), ('h', 'c', 's')]
        moved = {keys[0]: Q(2), keys[1]: Q(-2), keys[2]: Q(1)}
        for owed in ({}, dict.fromkeys(keys, Q(0))):
            taken, paid, unpaid = contact_walls.sink(owed, keys, moved, dict(a=Q(1), c=Q(0)))
            self.assertEqual((taken, paid, unpaid), ({keys[0]: -2, keys[1]: 2}, dict(a=0), {keys[2]: -1}))

    def test_a_change_at_an_outlet_that_is_not_the_trenchs_is_refused(self):
        with self.assertRaisesRegex(Refused, 'outlets'):
            contact_walls.sink({('x', 'a', 's'): Q(1)}, [('f', 'a', 's')], {}, dict(a=Q(1)))


class Ordinary(unittest.TestCase):
    def check(self, before=0, paid=0, out=0, final=0, room=10, coldest=1, **other):
        rows = [dict(a=Q(v)) for v in (before, paid, out, final)]
        for name, heat in other.items():
            rows[('before', 'paid', 'out', 'final').index(name[:-2])]['b'] = Q(heat)
        contact_walls.check_ordinary(Q(coldest), dict(a=Q(room), b=Q(20)), *rows)

    def test_the_ordinary_heat_must_last_at_each_of_the_three_steps(self):
        for amounts in (dict(before=-10), dict(paid=10, final=9), dict(out=10), dict(final=-10), dict(paid=3, out=4, final=-3),
                        dict(out=20, final=10)):
            with self.subTest(**amounts):
                with self.assertRaisesRegex(Refused, 'could run out'):
                    self.check(**amounts)
                self.check(**amounts, room=Q(101, 10))

    def test_a_neighbour_that_pays_can_cool_a_cell(self):
        # b falls to half, and a may follow it by conduction: 5 is left there.
        self.check(paid_b=10, out=4)
        with self.assertRaisesRegex(Refused, 'could run out'):
            self.check(paid_b=10, out=5)
        self.check(paid_b=-10, out=9)                   # what a cell gets back warms no other for certain
        with self.assertRaisesRegex(Refused, 'could run out'):
            self.check(paid_b=-10, out=10)

    def test_the_layers_heat_at_the_end_does_not_make_up_for_a_cell_that_paid_all(self):
        with self.assertRaisesRegex(Refused, 'could run out'):
            self.check(paid=10, final=9, final_b=1)

    def test_a_lower_bound_that_is_no_heat_at_all_is_refused(self):
        for coldest in (0, -1):
            with self.assertRaisesRegex(Refused, 'could run out'):
                self.check(coldest=coldest)

    def test_a_cell_without_rock_must_hold_nothing_at_all(self):
        self.check(room=0)
        for name in ('before', 'paid', 'out', 'final'):
            for heat in (1, -1):
                with self.assertRaisesRegex(Refused, 'no rock'):
                    self.check(**{name: heat}, room=0)


if __name__ == '__main__':
    unittest.main()
