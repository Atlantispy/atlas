"""Adjacent accepted intervals of one moving contact group."""
from fractions import Fraction as Q
import unittest

from atlas_tectonics._private.integration.coupling.s8_layer import start_cell_map
from atlas_tectonics._private.integration.heat import contact_score as score
from atlas_tectonics._private.integration.heat.contact_remap import remap, supports
from atlas_tectonics._private.integration.heat.contact_streams import Port


def claims(age, *keys):
    return {key: dict(age=age, heat_j=Q(100), scale_j=Q(100), capacity_j_k=Q(1),
                      terms=dict.fromkeys(score.CAUSES[key[1]], score.Term(Q(0)))) for key in keys}


def side(edge, x=6):
    return [(x, y, z) for y in (-150, edge) for z in (0, 150)]


class ContactRemap(unittest.TestCase):
    def test_swapped_first_owner_and_renamed_counterflows(self):
        wall = 'trench', 'wall', 'w'
        crossing = 'trench', 'crossing', None

        def interval(age, plate, owners):
            outward = 'trench', 'stream', ('out'+plate, 'collar', plate)
            inward = 'trench', 'stream', ('in'+plate, plate, 'collar')
            rows = claims(age, wall, crossing, inward, outward)
            ports = {key[2]: Port(Q(2), (), dict(face_id='native'), sign, port, (('w', sign*owners[0][1]),))
                     for key, sign, port in [(outward, 1, 'out'), (inward, -1, 'in')]}
            return rows, supports(rows, {'w': (side(-age), owners)}, ports), outward, inward

        first, old, out, back = interval(1, 'a', [('a', -1), ('collar', 1)])
        first[out]['scale_j'] = Q(7)
        before = score.judge(first)
        rows, current, sent, got = interval(2, 'b', [('collar', 1), ('b', -1)])
        names = start_cell_map(dict(cells=[dict(cell_id='b'), dict(cell_id='collar', kind='collar')],
                                    identity_start_cells=[dict(parent_cell_id='a', cell_id='b')]))
        match = remap(rows, before, old, current, names)
        self.assertEqual((match.sign[wall], match.lost, match.missing), (-1, set(), set()))
        self.assertIs(match.before[got], before[back])
        done = score.judge(rows, match.before)
        self.assertEqual((done[sent]['scale_j'][1], done[got]['scale_j'][1]), (107, 200))
        self.assertTrue(all(row['passed'] for row in done.values()))

    def test_split_changed_and_vanished_faces_leave_both_sides_unresolved(self):
        wall = 't', 'wall', 'w'
        tile = 't', 'tile', 'v'
        gone = 't', 'tile', 'gone'
        new = 't', 'wall', 'new'
        first, rows = claims(1, wall, gone, tile), claims(2, wall, new, tile)
        owners = [('c', 1), ('p', -1)]
        face = side(-1), owners
        faces = dict(w=face, gone=face, v=face, new=(side(-1, 7), owners))
        old = supports(first, faces, {})
        current = supports(rows, faces, {})
        match = remap(rows, score.judge(first), old, current, {'c': 'c', 'p': None})
        self.assertEqual((match.lost, match.missing), (set(first), set(rows)))
        self.assertFalse(any(row['passed'] for row in score.judge(rows, match.before).values()))
        match = remap(rows, score.judge(first), old, current, None)
        self.assertEqual((match.lost, match.missing), ({gone}, {new}))

    def test_outlets_follow_their_trench_sink_across_renames_and_splits_but_not_gaps(self):
        sink = 't', 'sink', None
        old_out = 't', 'outlet', ('seg1', 'p', 'finite-stock:sink')
        new_out = 't', 'outlet', ('seg2', 'orphan', 'finite-stock:sink')
        split_out = 't', 'outlet', ('seg3', 'orphan', 'finite-stock:sink')
        # 0 payers in interval 1 -> new face ID, parentless cell, and split outlet in interval 2
        b1 = score.judge(claims(1, sink))
        r2 = claims(2, sink, new_out, split_out)
        m2 = remap(r2, b1, {}, supports(r2, {}, {}), {'p': None})
        self.assertEqual((m2.lost, m2.missing), (set(), set()))
        # Payers in interval 1 -> 0 payers in interval 2 (ignored past outlets are not copied into mapped).
        b1p = score.judge(claims(1, sink, old_out))
        r2z = claims(2, sink)
        m2z = remap(r2z, b1p, supports(claims(1, sink, old_out), {}, {}), {}, {'p': None})
        self.assertEqual((m2z.lost, m2z.missing), (set(), set()))
        self.assertNotIn(old_out, m2z.before)
        # Without a mapped sink row, outlet rows are not matched; age gaps stay unresolved.
        m_no_sink = remap(claims(2, new_out, split_out), score.judge(claims(1, old_out)), {}, {}, {'p': None})
        self.assertEqual((m_no_sink.lost, m_no_sink.missing), ({old_out}, {new_out, split_out}))
        m_gap = remap(claims(3, sink, new_out), b1p, {}, {}, None)
        self.assertEqual((m_gap.lost, m_gap.missing), ({sink, old_out}, {sink, new_out}))

    def test_a_duplicate_native_destination_cannot_copy_a_prefix(self):
        a, b = [('t', 'stream', (face, 'c', 'd')) for face in ('a', 'b')]
        port = Port(Q(1), (), dict(face_id='native'), 1, None, ())
        ports = {a[2]: port, b[2]: port}
        for past, live in [([a], [a, b]), ([a, b], [a])]:
            first, rows = claims(1, *past), claims(2, *live)
            match = remap(rows, score.judge(first), supports(first, {}, ports),
                          supports(rows, {}, ports), None)
            self.assertEqual((match.lost, match.missing), (set(past), set(live)))

    def test_a_changed_native_direction_or_support_cannot_inherit_by_name(self):
        route = 'same', 'c', 'p'
        key = 't', 'stream', route
        first, rows = claims(1, key), claims(2, key)
        port = Port(Q(1), (), dict(face_id='native'), 1, 'out', (('w', 1),))
        faces = {'w': (side(-1), ()), 'new': (side(-1, 7), ())}
        old = supports(first, faces, {route: port})
        for changed in (port._replace(sign=-1), port._replace(patches=(('new', 1),)), port._replace(patches=()),
                        port._replace(patches=(('w', 1), ('new', 1)))):
            current = supports(rows, faces, {route: changed})
            match = remap(rows, score.judge(first), old, current, None)
            self.assertEqual((match.lost, match.missing), ({key}, {key}))

    def test_turning_wall_and_stream_keep_history_but_duplicate_spans_do_not(self):
        def interval(age, names):
            walls = [('t', 'wall', name) for name in names]
            stream = 't', 'stream', ('route', 'c', 'p')
            rows = claims(age, *walls, stream)
            # The first vertex lies on the swept Y edge, which moves between intervals.
            faces = {name: ([(x, y, 150) for x in (5, 6) for y in (-age*x, -150)], [('c', 1), ('p', -1)])
                     for name in names}
            port = Port(Q(1), (), dict(face_id='native'), 1, 'out', tuple((name, 1) for name in names))
            return rows, supports(rows, faces, {stream[2]: port})

        first, old = interval(1, ['old'])
        rows, current = interval(2, ['new'])
        match = remap(rows, score.judge(first), old, current, None)
        self.assertEqual(set(match.before), set(rows))
        rows, current = interval(2, ['new', 'duplicate'])
        match = remap(rows, score.judge(first), old, current, None)
        self.assertEqual((match.lost, match.missing), (set(first), set(rows)))

    def test_changed_z_span_or_fixed_y_end_breaks_wall_and_stream_history(self):
        wall = 't', 'wall', 'w'
        stream = 't', 'stream', ('route', 'c', 'p')
        first, rows = claims(1, wall, stream), claims(2, wall, stream)
        before = score.judge(first)
        port = Port(Q(1), (), dict(face_id='native'), 1, 'out', (('w', 1),))

        def support(claim, corners):
            return supports(claim, {'w': (corners, [('c', 1), ('p', -1)])}, {stream[2]: port})

        def end(y):
            return [(x, y, z) for x in (5, 6) for z in (0, 150)]

        for old, new in ((side(-1), [(x, y, -z) for x, y, z in side(-1)]), (end(-150), end(150))):
            with self.subTest(corners=new):
                match = remap(rows, before, support(first, old), support(rows, new), None)
                self.assertEqual((match.lost, match.missing), (set(first), set(rows)))

    def test_a_renamed_basal_cut_and_an_ended_wall_route(self):
        basal = 't', 'stream', ('b', 'finite-stock:base', 'p')
        out = 't', 'stream', ('o', 'c', 'p')
        back = 't', 'stream', ('i', 'p', 'c')

        def step(age, keys, cut='u', native='n'):
            rows = claims(age, *keys)
            ports = {basal[2]: Port(Q(1), (), None, None, None, ((cut, -1),)),
                     out[2]: Port(Q(1), (), dict(face_id=native), 1, 'w', (('w', 1),)),
                     back[2]: Port(Q(1), (), dict(face_id='n'), -1, 'w', (('w', -1),))}
            return rows, supports(rows, {'w': (side(-1), [('c', 1), ('p', -1)])}, ports)

        first, old = step(1, (basal, out, back))
        before = score.judge(first)
        for keys, how, lost, missing in (
                ((basal, back), dict(cut='v'), set(), set()),
                ((basal,), {}, {out, back}, set()),
                ((basal, out, back), dict(native='m'), {out}, {out})):
            with self.subTest(keys=keys, **how):
                rows, now = step(2, keys, **how)
                match = remap(rows, before, old, now, None)
                self.assertEqual((match.lost, match.missing), (lost, missing))
                self.assertIs(match.before[basal], before[basal])

    def test_multiple_basal_cuts_cannot_carry_a_prefix(self):
        route = 'cut', 'finite-stock:base', 'p'
        key = 't', 'stream', route
        first, rows = claims(1, key), claims(2, key)
        port = Port(Q(1), (), None, None, None, (('u', -1), ('v', -1)))
        support = supports(first, {}, {route: port})
        self.assertEqual(remap(rows, score.judge(first), support, support, None).missing, {key})

    def test_cells_keep_the_worst_error_and_no_result_bridges_an_age_gap(self):
        a, b, c = [(None, 'cell', name) for name in 'abc']
        supply = 'ridge', 'supply', 'left'
        first = claims(1, a, b, supply)
        first[b]['terms']['mesh'] = score.Term(None)
        before = score.judge(first)
        rows = claims(2, c, supply)
        match = remap(rows, before, {}, {}, None)
        done = score.judge(rows, match.before)
        self.assertEqual(done[c]['why'], ['nobody bounded mesh since birth'])
        self.assertTrue(done[supply]['passed'])
        gap = remap(claims(3, c, supply), before, {}, {}, None)
        self.assertEqual((gap.before, gap.lost, gap.missing), ({}, set(first), set(rows)))
