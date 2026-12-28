"""How far a finite stock strays from its once-per-interval mix (#138)."""
from fractions import Fraction as Q
import random
from types import SimpleNamespace
import unittest

from atlas_tectonics._private.integration.coupling.s8_layer import _index_transfers
from atlas_tectonics._private.integration.heat.contact_layer import HEAT_CAPACITY as C, Refused
from atlas_tectonics._private.integration.heat.contact_mixing import echo, stray, supplied
from atlas_tectonics._private.integration.heat.contact_score import Term
from atlas_tectonics._private.integration.heat.contact_streams import aggregate_basal, extract, mix_basal
from atlas_tectonics.integration.heat.mimetic_heat import _enc

NODE = 'finite-stock:base'
PLATES = dict(T_L=_enc(Q(1473)), T_R=_enc(Q(1573)))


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
        # Here it could grow without end.
        self.assertEqual(echo(*world(Q(5), {'a': Q(2)}, {'p': Q(4)}), {NODE: (Q(2), Q(3))}, {NODE: Q(2)}), (None, {inward('a'): None}))

    def test_the_bounds_go_into_the_record(self):
        streams, index = world(Q(10), {'a': Q(2)}, {'p': Q(4)})
        incoming, limits = {inward('a'): Q(10)}, {inward('a'): (Q(0), Q(9))}
        nothing = dict.fromkeys(incoming, Q(0))
        error, _ = stray(streams, index, {NODE: Q(0)}, incoming, limits, held_error_j={NODE: Q(0)}, incoming_error_j=nothing)
        found = aggregate_basal(streams, index, dict(age=0), {'trench': incoming}, incoming_error_j={'trench': nothing},
                                mixing_error_j={'trench': error})
        self.assertEqual(found.mixing_error_j, error)


class Supplied(unittest.TestCase):
    """Rock out of a stock that rock comes into."""
    OWN = {NODE: Q(1473)}

    def now(self, start, comes, goes, booked, *, used=None, off=0, side=0, **known):
        """``comes`` has m3 and K above the giver's plate as booked, by face. ``booked`` is K of all that leaves, and ``used``
        what the collar was solved with."""
        streams, index = world(start, {f: size for f, (size, _) in comes.items()}, goes)
        used = booked if used is None else used
        streams = streams._replace(m={inward(f): C*size*kelvin for f, (size, kelvin) in comes.items()} |
                                   {outward(f): C*size*(booked-used) for f, size in goes.items()})
        rock = SimpleNamespace(_side=lambda port: side, outside=SimpleNamespace(record=PLATES))
        trial = SimpleNamespace(rock=rock, streams=streams, carried=SimpleNamespace(bound={}), stock_outlet_k={NODE: used},
                                limits=SimpleNamespace(rock=(Q(1473), Q(1623))))
        exact = dict(path=Term(Q(0)), field=Term(Q(0)))
        return trial, index, {key: dict(exact, contents=Term(C*Q(off), **known)) if key[2] == NODE else exact for key in streams.ports}

    def swing(self, *temperatures):
        return {NODE: tuple(Q(t)-self.OWN[NODE] for t in temperatures)}

    def test_no_order_of_arrival_is_further_off(self):
        """Three intervals of rock that comes and goes in any order, from either plate, each inlet's heat out by some J.
        Some of what comes in left the stock before, and the collar took it to have another temperature then."""
        pick, tight = random.Random(138), 0
        for trial in range(150):
            side, volume = pick.randrange(2), Q(pick.choice((40, 200)))
            plate, own = Q((1473, 1573)[side]), self.OWN[NODE]
            kelvin = plate+pick.randint(0, 50)*pick.choice((0, 1))
            heat, swing, before, collar = volume*kelvin, self.swing(kelvin, kelvin), (Q(0), Q(0)), []
            share = pick.choice((0, .5, 1))
            for _ in range(3):
                start, off = volume, pick.choice((0, 1, 5))
                used = heat/volume+pick.randint(-3, 3)
                kinds = {f: Q(pick.randint(1473, 1623)) for f in 'ab'}
                sizes, goes = ({f: Q(pick.randint(1, 6)) for f in names} for names in ('ab', 'pq'))
                booked, sent, seen = dict.fromkeys('ab', Q(0)), dict.fromkeys('pq', Q(0)), [kelvin := heat/volume]
                events = [(way, f, size/4) for way, rows in (('in', sizes), ('out', goes)) for f, size in rows.items() for _ in range(4)]
                pick.shuffle(events)
                for way, f, size in events:
                    if way == 'out':
                        collar.append([size, heat/volume, used])
                        sent[f] += size*heat/volume
                        heat, volume = heat*(1-size/volume), volume-size
                        continue
                    volume += size
                    while size and collar and pick.random() < share:
                        old = pick.choice(collar)
                        part = min(size, old[0])
                        heat, booked[f] = heat+part*old[1], booked[f]+part*old[2]
                        size, old[0] = size-part, old[0]-part
                        collar = [row for row in collar if row[0]]
                    heat, booked[f] = heat+size*kinds[f], booked[f]+size*kinds[f]
                    seen.append(heat/volume)
                comes = {f: (sizes[f], booked[f]/sizes[f]-plate+pick.choice((-1, 1))*Q(off)/sizes[f]) for f in 'ab'}
                mean = (start*kelvin+sum(size*(plate+k) for size, k in comes.values()))/(start+sum(sizes.values()))
                found = supplied(*self.now(start, comes, goes, mean, used=used, off=off, side=side), self.OWN, swing, before)
                self.assertLessEqual(found.swing_k[NODE][0], min(seen)-own)
                self.assertGreaterEqual(found.swing_k[NODE][1], max(seen)-own)
                self.assertEqual(found.terms.keys(), set(map(outward, 'pq')))
                for f, value in sent.items():
                    terms = found.terms[outward(f)]
                    self.assertEqual((terms['path'], terms['field']), (Term(Q(0)), Term(Q(0))))
                    self.assertTrue(terms['contents'].bound)
                    most = terms['contents'].interval_j/C
                    self.assertLessEqual(abs(value-goes[f]*mean), most)
                    tight = max(tight, abs(value-goes[f]*mean)/most)
                swing, before = found.swing_k, found.returned
        self.assertGreater(tight, .7)

    def test_a_stock_that_nothing_comes_into_is_exact(self):
        for booked, off in ((1500, 0), (1498, 2)):
            found = supplied(*self.now(Q(10), {}, {'p': Q(4)}, Q(booked)), self.OWN, self.swing(1500, 1500))
            self.assertEqual((found.terms[outward('p')]['contents'].interval_j, found.swing_k), (4*C*off, self.swing(1500, 1500)))

    def test_it_is_the_heat_that_came_and_not_what_could(self):
        """Rock 1 K warmer than the stock, 2 m3 into 10. It could be 150 K warmer, but it is known not to be."""
        swing, booked = self.swing(1473, 1473), Q(1473)+Q(1, 6)
        found = supplied(*self.now(Q(10), {'a': (Q(2), Q(1))}, {'p': Q(4)}, booked), self.OWN, swing)
        # 1/3 K if all 4 m3 left first. The collar was told 1/6 K, so what comes back is out by e = 1/6 + e*2/6.
        self.assertEqual(found.returned, (Q(1, 4), 4*Q(1, 4)))
        self.assertEqual(found.swing_k, self.swing(1473, 1473+Q(2+2*Q(1, 4), 6)))
        self.assertEqual(found.terms[outward('p')]['contents'], Term(4*C*(Q(5, 12)-Q(1, 6))))
        # The other plate's rock is 100 K warmer than that.
        found = supplied(*self.now(Q(10), {'a': (Q(2), Q(1))}, {}, Q(1473), side=1), self.OWN, swing)
        self.assertEqual(found.swing_k, self.swing(1473, 1473+Q(2*101, 10)))
        found = supplied(*self.now(Q(10), {'a': (Q(2), Q(1))}, {'p': Q(4)}, booked), self.OWN, swing)
        # A route that was issued without rock changes nothing.
        same = self.now(Q(10), {'a': (Q(2), Q(1)), 'b': (Q(0), Q(0))}, {'p': Q(4)}, booked)
        self.assertEqual(supplied(*same, self.OWN, swing), found)
        # Booked a little colder than any rock is. Nothing left, so nothing comes back.
        found = supplied(*self.now(Q(10), {'a': (Q(2), Q(-1, 10))}, {}, Q(1473)), self.OWN, swing)
        self.assertEqual(found, ({}, self.swing(1473-Q(2, 100), 1473), (0, 0)))

    def test_rock_of_the_intervals_before_comes_back_too(self):
        """4 m3 that are out by 3 K are still in the collar, and 2 m3 come in, or 5 m3, more than there is of it."""
        for size, most in ((2, 6), (5, 12)):
            now = self.now(Q(10), {'a': (Q(size), Q(10))}, {}, Q(1473))
            found = supplied(*now, self.OWN, self.swing(1473, 1473), (Q(3), Q(12)))
            self.assertEqual(found.swing_k, self.swing(1473, 1473+Q(10*size+most, 10)))
            self.assertEqual(found.returned, (3, 12))

    def test_the_least_and_most_so_far_are_where_the_next_interval_starts(self):
        now = self.now(Q(10), {}, {'p': Q(4)}, Q(1474))
        found = supplied(*now, self.OWN, {NODE: (Q(-1), Q(2))})
        self.assertEqual(found.swing_k, {NODE: (-1, 2)})
        self.assertEqual(found.terms[outward('p')]['contents'], Term(4*C*2))

    def test_what_nobody_knows_keeps_its_charge(self):
        start, comes, goes, swing = Q(10), {'a': (Q(2), Q(1))}, {'p': Q(4)}, self.swing(1473, 1473)
        nothing = {}, {}, None
        for off, known, held in ((0, {}, {}), (0, dict(bound=False), swing)):
            self.assertEqual(supplied(*self.now(start, comes, goes, Q(1473), off=off, **known), self.OWN, held), nothing)
        now, index, known = self.now(start, comes, goes, Q(1473))
        known[inward('a')]['path'] = Term(None)
        self.assertEqual(supplied(now, index, known, self.OWN, swing), nothing)
        # Once it isn't known what is in the collar, it isn't in the next interval either.
        now, index, known = self.now(start, comes, goes, Q(1473))
        self.assertEqual(supplied(now, index, known, self.OWN, swing, None), nothing)
        # Nor is it if nothing leaves a stock then, or only rock that is known.
        for goes_now in {}, goes:
            now = self.now(start, {}, goes_now, Q(1473))
            self.assertIsNone(supplied(*now, self.OWN, swing, None).returned)
        # Without `contents` the charge that is there counts, if it is certain.
        now, index, known = self.now(Q(100), comes, {}, Q(1473))
        del known[inward('a')]['contents']
        self.assertEqual(supplied(now, index, known, self.OWN, swing).swing_k, self.swing(1473, 1473+Q(2*(1+100), 100)))
        now.carried.bound[inward('a')] = False
        self.assertEqual(supplied(now, index, known, self.OWN, swing).swing_k, {})
        # So much rock goes through that its error could grow without end.
        self.assertEqual(supplied(*self.now(Q(5), comes, goes, Q(1473)), self.OWN, swing), nothing)


if __name__ == '__main__':
    unittest.main()
