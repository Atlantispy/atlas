"""How far a finite stock strays from its once-per-interval mix (#138)."""
from fractions import Fraction as Q
import random
import unittest

from atlas_tectonics._private.integration.coupling.s8_layer import _index_transfers
from atlas_tectonics._private.integration.heat.contact_layer import Refused
from atlas_tectonics._private.integration.heat.contact_mixing import echo, stray
from atlas_tectonics._private.integration.heat.contact_streams import aggregate_basal, extract, mix_basal

NODE = 'finite-stock:base'


def world(start, comes, goes):
    """One stock with this much rock, m3, and what comes in and goes out by face."""
    stock = dict(stock_id='base', stock_kind='reservoir', start_volume_m3=start,
                 stock_lineage=dict(kind='finite-basal-reservoir', physical_cell_id='block'))
    graph = dict(selected_finite_inventory_volumes=[stock],
                 native_directed_volumes=dict(faces=[dict(face_id='base', side='z0', upper=0)]))
    rows = [dict(face_id=f, direction=d, physical_cell_id='c', stock_id='base', volume_m3=v)
            for d, side in (('export', comes), ('supply', goes)) for f, v in side.items()]
    index = _index_transfers(graph, rows)
    return extract(graph, index, {}, {}, {}, {'c': 0}, Q(100)), index


def inward(face):
    return face, 'c', NODE


def outward(face):
    return face, NODE, 'c'


def possible(volume, events):
    """The same, but nothing leaves before there is enough rock."""
    done, events = [], list(events)
    while events:
        event = events.pop(next(i for i, e in enumerate(events) if e[0] == 'in' or e[2] < volume))
        volume += event[2] if event[0] == 'in' else -event[2]
        done.append(event)
    return done


def follow(start, held, events):
    """Mix after every small event: ('in', face, m3, J per m3) or ('out', face, m3). Gives what left, kept and the range."""
    volume, heat, sent, seen = start, held, {}, [held/start]
    for way, face, size, *value in events:
        if way == 'in':
            volume, heat = volume+size, heat+size*value[0]
        else:
            part = size*heat/volume
            volume, heat, sent[outward(face)] = volume-size, heat-part, sent.get(outward(face), Q(0))+part
        if volume:
            seen.append(heat/volume)
    return sent, heat, (min(seen), max(seen))


class Mixing(unittest.TestCase):
    def test_no_order_of_arrival_strays_further(self):
        pick, tight = random.Random(138), 0
        for trial in range(120):
            start = Q(pick.choice((11, 20, 200)))
            comes, goes = ({f: Q(pick.randint(1, 6)) for f in names} for names in ('ab', 'pq'))
            limits = {inward(f): (Q(low), Q(low+pick.randint(1, 9))) for f in comes for low in [pick.randint(-9, 5)]}
            held = start*pick.randint(-4, 4)
            events, heat = [], dict.fromkeys(limits, Q(0))
            for face, size in comes.items():
                for _ in range(4):
                    value = pick.choice(limits[inward(face)])
                    events.append(('in', face, size/4, value))
                    heat[inward(face)] += size/4*value
            events += [('out', face, size/4) for face, size in goes.items() for _ in range(4)]
            if trial % 3:
                pick.shuffle(events)
            elif trial % 2:
                events.reverse()
            events = possible(start, events)
            streams, index = world(start, comes, goes)
            error, swing = stray(streams, index, {NODE: held}, heat, limits, held_error_j={NODE: Q(0)},
                                 incoming_error_j=dict.fromkeys(heat, Q(0)))
            mixed = mix_basal(streams, index, {NODE: held}, heat, held_error_j={}, incoming_error_j={})
            sent, kept, (low, high) = follow(start, held, events)
            self.assertLessEqual(swing[NODE][0], low)
            self.assertGreaterEqual(swing[NODE][1], high)
            for key, value in sent.items():
                self.assertLessEqual(abs(value-mixed.outlet_j[key]), error[key])
                tight = max(tight, abs(value-mixed.outlet_j[key])/error[key] if error[key] else 0)
            self.assertLessEqual(abs(kept-mixed.retained_j[NODE]), error[NODE])
        self.assertGreater(tight, Q(1, 2))

    def test_the_size_is_the_heat_over_the_least_rock(self):
        # 6 J more than the stock's own come in with 2 m3, all of it warmer. All 4 m3 may have left before.
        streams, index = world(Q(10), {'a': Q(2)}, {'p': Q(1), 'q': Q(3)})
        error, swing = stray(streams, index, {NODE: Q(20)}, {inward('a'): Q(10)}, {inward('a'): (Q(2), Q(9))},
                             held_error_j={NODE: Q(0)}, incoming_error_j={inward('a'): Q(0)})
        self.assertEqual(swing, {NODE: (2, 3)})     # 2 + 6/(10-4), and once per interval it is 2.5
        self.assertEqual(error, {outward('p'): Q(1, 2), outward('q'): Q(3, 2), NODE: 2})
        # Nothing can be warmer than the warmest that comes in.
        streams, index = world(Q(10), {'a': Q(2)}, {'p': Q(9)})
        error, swing = stray(streams, index, {NODE: Q(20)}, {inward('a'): Q(10)}, {inward('a'): (Q(2), Q(11, 2))},
                             held_error_j={NODE: Q(0)}, incoming_error_j={inward('a'): Q(0)})
        self.assertEqual((error, swing), ({outward('p'): 27, NODE: 9}, {NODE: (2, Q(11, 2))}))
        streams, index = world(Q(4), {'a': Q(2)}, {'p': Q(4)})
        self.assertEqual(stray(streams, index, {NODE: Q(8)}, {inward('a'): Q(10)}, {inward('a'): (Q(2), Q(11, 2))},
                               held_error_j={NODE: Q(0)}, incoming_error_j={inward('a'): Q(0)})[1], {NODE: (2, Q(11, 2))})

    def test_what_is_uncertain_may_also_arrive_early(self):
        streams, index = world(Q(10), {'a': Q(2)}, {'p': Q(4)})
        key, limits = inward('a'), {inward('a'): (Q(-50), Q(50))}
        exact, errors = {NODE: Q(20)}, dict(held_error_j={NODE: Q(3)}, incoming_error_j={key: Q(1)})
        error, swing = stray(streams, index, exact, {key: Q(4)}, limits, **errors)
        # At most 96 J come in above 2 J/m3, so 96 J may be missing first, and 4 J more. mix_basal charges 4 J in 12 m3.
        self.assertEqual(swing[NODE][0], 2-Q(100, 6))
        self.assertEqual(error[outward('p')], 4*(2-(2-Q(100, 6))-Q(4, 12)))
        mixed = mix_basal(streams, index, exact, {key: Q(4)}, **errors, mixing_error_j=error)
        for held, heat in ((23, 5), (17, 3), (23, 3)):
            for order in (1, -1):
                events = [('in', 'a', Q(2), Q(heat, 2)), ('out', 'p', Q(4))][::order]
                sent, kept, _ = follow(Q(10), Q(held), events)
                self.assertLessEqual(abs(sent[outward('p')]-mixed.outlet_j[outward('p')]),
                                     mixed.outlet_error_j[outward('p')]+mixed.mixing_error_j[outward('p')])
                self.assertLessEqual(abs(kept-mixed.retained_j[NODE]), mixed.retained_error_j[NODE]+mixed.mixing_error_j[NODE])

    def test_a_loose_input_never_earns_credit(self):
        # Nothing can leave 2 to 3 J/m3, but 40 J in 12 m3 are unsure. mix_basal's own charge covers more than that.
        streams, index = world(Q(10), {'a': Q(2)}, {'p': Q(4)})
        error, swing = stray(streams, index, {NODE: Q(20)}, {inward('a'): Q(5)}, {inward('a'): (Q(2), Q(3))},
                             held_error_j={NODE: Q(0)}, incoming_error_j={inward('a'): Q(40)})
        self.assertEqual((error, swing), ({outward('p'): 0, NODE: 0}, {NODE: (2, 3)}))

    def test_an_unknown_input_leaves_the_stock_unknown(self):
        streams, index = world(Q(10), {'a': Q(2)}, {'p': Q(4)})
        given = {NODE: Q(20)}, {inward('a'): Q(4)}, {inward('a'): (Q(0), Q(9))}
        for held, came in (({}, {inward('a'): Q(0)}), ({NODE: Q(0)}, {})):
            error, swing = stray(streams, index, *given, held_error_j=held, incoming_error_j=came)
            self.assertEqual((error, swing), ({outward('p'): None, NODE: None}, {NODE: None}))
            self.assertEqual(echo(streams, index, swing, {NODE: Q(2)}), (None, {inward('a'): None}))
        with self.assertRaisesRegex(Refused, 'outside its limits'):
            stray(streams, index, given[0], given[1], {inward('a'): (Q(3), Q(9))},
                  held_error_j={NODE: Q(0)}, incoming_error_j={inward('a'): Q(0)})

    def test_an_empty_stock_starts_with_what_comes(self):
        streams, index = world(Q(0), {'a': Q(3)}, {'p': Q(1)})
        error, swing = stray(streams, index, {}, {inward('a'): Q(12)}, {inward('a'): (Q(1), Q(6))},
                             held_error_j={}, incoming_error_j={inward('a'): Q(0)})
        self.assertEqual((error, swing), ({outward('p'): 3, NODE: 3}, {NODE: (1, 6)}))
        self.assertEqual(stray(*world(Q(0), {}, {}), {}, {}, {}, held_error_j={}, incoming_error_j={}), ({}, {}))

    def test_a_stock_at_rest_doesnt_stray(self):
        streams, index = world(Q(5), {}, {})
        self.assertEqual(stray(streams, index, {NODE: Q(10)}, {}, {}, held_error_j={NODE: Q(1)}, incoming_error_j={}),
                         ({NODE: 0}, {NODE: (Q(9, 5), Q(11, 5))}))

    def test_rock_that_goes_round_brings_its_error_back(self):
        # The collar was solved with 2 J/m3 below. Rock comes back wrong by as much as the stock is, and so on.
        streams, index = world(Q(10), {'a': Q(1), 'b': Q(1)}, {'p': Q(4)})
        for used in 2, 3:
            found, wrong = echo(streams, index, {NODE: (Q(2), Q(3))}, {NODE: Q(used)})
            self.assertEqual(found, Q(3, 2))        # e = 1 + e*2/(10-4)
            self.assertEqual(wrong, dict.fromkeys(map(inward, 'ab'), Q(3, 2)))
        last = Q(0)
        for _ in range(60):
            last = 1+last*2/6
        self.assertAlmostEqual(float(found), float(last), places=12)
        # Much rock comes back, but little of it, and of its heat, was below before.
        found, wrong = echo(*world(Q(12), {'a': Q(50)}, {'p': Q(2)}), {NODE: (Q(2), Q(3))}, {NODE: Q(2)})
        self.assertEqual((found, wrong), (Q(5, 4), {inward('a'): Q(5, 2)}))
        self.assertEqual(echo(*world(Q(10), {'a': Q(2)}, {}), {NODE: None}, {}), (0, {inward('a'): 0}))
        with self.assertRaisesRegex(Refused, 'too much'):
            echo(*world(Q(5), {'a': Q(2)}, {'p': Q(4)}), {NODE: (Q(2), Q(3))}, {NODE: Q(2)})

    def test_the_bounds_go_into_the_record(self):
        streams, index = world(Q(10), {'a': Q(2)}, {'p': Q(4)})
        incoming, limits = {inward('a'): Q(10)}, {inward('a'): (Q(0), Q(9))}
        nothing = dict.fromkeys(incoming, Q(0))
        error, _ = stray(streams, index, {NODE: Q(0)}, incoming, limits, held_error_j={NODE: Q(0)}, incoming_error_j=nothing)
        found = aggregate_basal(streams, index, dict(age=0), {'trench': incoming}, incoming_error_j={'trench': nothing},
                                mixing_error_j={'trench': error})
        self.assertEqual(found.mixing_error_j, error)


if __name__ == '__main__':
    unittest.main()
