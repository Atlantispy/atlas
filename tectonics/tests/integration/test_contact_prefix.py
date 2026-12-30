"""The next accepted interval sees the same scores and supports after a JSON restart."""
from fractions import Fraction as Q
import copy
import json
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from atlas_tectonics._private.integration.coupling.s8_layer import _plain_json
from atlas_tectonics._private.integration.heat import contact_build, contact_left_out, contact_prefix, contact_remap, contact_score
from atlas_tectonics._private.integration.heat.contact_layer import DURATION
from atlas_tectonics._private.integration.heat.contact_streams import Port
from atlas_tectonics.integration.heat.mimetic_heat import _enc
from atlas_tectonics.integration.resources import canonical_json
from tests.integration.test_contact_reach import collar
from tests.integration.test_contact_score import pairs


def interval(age, plate, face, owners, x):
    wall = 'trench', 'wall', face
    stream = 'trench', 'stream', ('rock', 'collar', plate)
    cell = None, 'cell', plate
    rows = {key: dict(age=age, heat_j=Q(15, 7), scale_j=None,
                      terms=dict.fromkeys(contact_score.CAUSES[key[1]], contact_score.Term(Q(0))))
            for key in (wall, stream, cell)}
    rows[cell].update(heat_j=None, capacity_j_k=Q(2*age, 3), scale_j=Q(10))
    corners = [(x, y, z) for y in (-150, -age) for z in (0, np.float64(0.1))]
    port = Port(Q(1), (), dict(face_id='native'), 1, None, (('b', 1), ('a', -1)))
    supports = contact_remap.supports(rows, {face: (corners, owners)}, {stream[2]: port})
    return rows, supports


class ContactPrefix(unittest.TestCase):
    def test_changed_owners_keep_exact_history_and_unresolved_causes(self):
        x = Q(1) + Q(1, 2**80)
        rows, old = interval(1, 'p', 'w', [('p', -1), ('collar', 1)], x)
        wall, stream, cell = rows
        rows[wall]['terms']['outside'] = contact_score.Term(Q(1, 3000), bound=False)
        rows[cell]['terms']['mesh'] = contact_score.Term(None)
        rows[stream]['terms']['path'] = contact_score.Term(Q(1, 7000))
        judged = contact_score.judge(rows)
        payload = canonical_json(_plain_json(contact_prefix.encode(judged, old)))
        before, restored = contact_prefix.decode(json.loads(payload))
        self.assertEqual((before, restored), (judged, old))

        current, support = interval(2, 'r', 'new', [('collar', 1), ('r', -1)], x)
        names = {'p': 'r', 'collar': 'collar'}
        match = contact_remap.remap(current, before, restored, support, names)
        new_wall, new_stream, new_cell = current
        self.assertEqual((match.lost, match.missing, match.sign[new_wall]), (set(), set(), -1))
        done = contact_score.judge(current, match.before)
        self.assertEqual(done[new_stream]['terms']['path'].since_birth_j, Q(1, 7000))
        self.assertFalse(done[new_wall]['terms']['outside'].bound)
        self.assertEqual(done[new_cell]['why'], ['nobody bounded mesh since birth'])

        # This distinct span would coincide if a rational coordinate passed through float.
        _, changed = interval(2, 'r', 'new', [('collar', 1), ('r', -1)], Q(1))
        gap = contact_remap.remap(current, before, restored, changed, names)
        self.assertEqual((gap.lost, gap.missing), ({wall}, {new_wall}))

    def test_signed_heat_since_birth_turns_with_its_face_and_stays_unknown_without_a_save(self):
        key, booked = ('trench', 'wall', 'w'), {'W': {'w': Q(2)}}
        for saved, want in ((dict(signed_j=(Q(1, 3),)), {'W': {'w': Q(5, 3)}}), ({}, None)):
            match = SimpleNamespace(before={key: saved}, sign={key: -1})
            self.assertEqual(contact_prefix._carry('trench', 'wall', ('W',), booked, {key: dict(age=2)}, match), want)

    def test_the_gap_in_capacity_charges_every_cell_by_its_size(self):
        rows = {(None, 'cell', name): dict(terms={}, capacity_j_k=Q(size)) for name, size in (('a', 2), ('b', 3))}
        with patch.object(contact_score, 'judge', return_value={}) as judge:
            contact_prefix.assess(dict(rows=rows, before={}, supports={}), {key: {} for key in rows}, Q(5, 4), {})
        self.assertEqual([row['terms'] for row in judge.call_args.args[0].values()],
                         [{'capacity': contact_score.Term(Q(n, 4))} for n in (10, 15)])

    def test_post_heat_terms_join_copies_and_a_passed_prefix_survives_json(self):
        Term, zero = contact_score.Term, contact_score.Term(Q(0))
        a, b, total, tile = (('trench', kind, face) for kind, face in (('wall', 'a'), ('wall', 'b'), ('walls', None), ('tile', 't')))
        rows = {key: dict(age=1, heat_j=Q(100), scale_j=Q(100), terms=dict.fromkeys(
            [cause for cause in contact_score.CAUSES[key[1]] if cause != 'background'], zero)) for key in (a, b, total, tile)}
        pending = dict(rows=rows, before={}, supports={})
        untouched = copy.deepcopy(pending)
        certain = {key: {'background': Term(Q(n, 1000))} for n, key in enumerate((a, b, tile), 1)}
        prefix, reason = contact_prefix.assess(pending, {}, Q(0), certain)
        self.assertIsNone(reason)
        before, _ = contact_prefix.decode(json.loads(canonical_json(_plain_json(prefix))))
        self.assertEqual([before[key]['terms']['background'].interval_j for key in (a, b, tile, total)],
                         [Q(n, 1000) for n in (1, 2, 3, 3)])
        self.assertTrue(before[total]['passed'])

        for terms, want in ((dict(certain, **{}) | {b: {'background': Term(Q(0), bound=False)}}, Term(Q(1, 1000), bound=False)),
                            ({a: certain[a], tile: certain[tile]}, None)):
            with patch.object(contact_score, 'judge', return_value={}) as judge:
                contact_prefix.assess(pending, {}, Q(0), terms)
            self.assertEqual(judge.call_args.args[0][total]['terms'].get('background'), want)
        self.assertEqual(pending, untouched)

    def test_sink_outlet_worst_roundtrips_json(self):
        sink = 'trench', 'sink', None
        for ratio, bound in ((Q(0), True), (Q(3, 5000), True), (None, False)):
            with self.subTest(ratio=ratio, bound=bound):
                row = dict(age=1, heat_j=Q(100), scale_j=Q(100),
                           terms=dict.fromkeys(contact_score.CAUSES['sink'], contact_score.Term(Q(0))))
                judged = contact_score.judge({sink: row})
                judged[sink]['outlet_worst'] = (ratio, bound)
                payload = canonical_json(_plain_json(contact_prefix.encode(judged, {})))
                before, _ = contact_prefix.decode(json.loads(payload))
                self.assertEqual(before[sink]['outlet_worst'], (ratio, bound))


def network(degrees=99, age=1):
    """A ridge and a trench ``degrees`` apart on plate 0, and a join of plates 1 and 2, which move alike."""
    coded = lambda values: [_enc(Q(v)) for v in values]

    def row(angle, fastest_m):
        # High up on one side of the equator: only the parts across the axis may count.
        at = math.cos(math.radians(angle)), math.sin(math.radians(angle)), 2.
        return dict(axis=coded((0, 0, 3)), birth_ray=coded(at), top_history=coded([fastest_m]*age),
                    layer=dict(age=age, ring=coded((5711000, 6371000)), fastest_m=_enc(Q(fastest_m))))

    contacts = dict(ridge=row(10, 34), trench=row(10+degrees, 68))
    group = dict(equal_joins=[['two', 'one']], **({'shares_certified': True} if age == 2 else {}))
    rates = dict(zero=coded((0, 0, 0)), one=coded((0, 0, 1)), two=coded((0, 0, 1)))
    return dict(active=dict(g=group), retired={}), group, contacts, rates


class LeftOut(unittest.TestCase):
    """Synthetic bookings large enough to isolate the handoff of the actual bounds through prepare and judge."""
    CROSS = 'trench', 'crossing', None
    SINK = 'trench', 'sink', None
    RIDGE = 'ridge', 'crossing', None
    A, TINY = Q(5, 10**6), Q(1, 10**22)

    def prepare(self, age=1, previous=(), *, dz=150000, top=6191000, fault=None):
        layers, group, contacts, _ = network(age=age)
        coded = lambda *values: [_enc(v) for v in values]
        turns = (-self.A, -self.TINY)[:age]
        travels = [6371000*(self.A-w) for w in turns]
        stages = [collar(v) for v in ((2., 4., -1.), (-3., -2., 1.))[:age]]
        for stage in stages:
            stage.step[2] = dz
        segments = []
        for w in turns:
            right = coded(0, 0, w/DURATION)
            rates = dict(zero=coded(0, 0, self.A/DURATION), one=right, two=right)
            segments.append(dict(plate_angular_velocity_rad_s=rates))
        for name, row in contacts.items():
            opened = name == 'trench'
            row.update(plates=['zero', 'two'] if opened else ['one', 'zero'], birth_ray=coded(1 if opened else -1, 0, 0),
                       top_history=coded(*travels))
            row['layer'].update(kind=name, T_L=_enc(1473), T_R=_enc(1573), fastest_m=_enc(max(travels)),
                                opening=coded(5853500, top, 2*dz) if opened else None)
        if fault == 'uncertified':
            group.pop('equal_joins')
        certification = contact_build.shares_certification(layers, group, contacts, rates)
        self.assertEqual(certification, (True, fault != 'uncertified'))
        if fault == 'short':
            segments.pop()
        if fault == 'tilted':
            segments[0]['plate_angular_velocity_rad_s']['zero'][0] = _enc(Q(1, 10**30))
        cell = 'a' if age == 1 else 'b'
        volume = dict(cell_id=cell, end_volume_bounds_m3=coded(0, 10**15))
        if fault == 'volume':
            del volume['end_volume_bounds_m3']
        graph = dict(cells=[volume], trajectory=dict(segments=segments))
        outside = SimpleNamespace(record=dict(contacts['trench']['layer'], age=age-1), turns=(0., *np.cumsum(list(map(float, turns)))),
                                  error_j={}, guessed=set(), interior=stages[-1], since=age-1, stages=stages, plates=None, plates_list=[None]*age)
        rock = SimpleNamespace(sheet=SimpleNamespace(stages=stages), top=float(travels[-1]), turned=lambda t: t*float(turns[0]), faces={})
        stream = 'rock', 'stock', cell
        port = Port(Q(1), (), None, None, None, (('cut', 1),))
        zero = contact_score.Term(Q(0))
        trial = SimpleNamespace(opening='trench', interior=stages[-1], outside=outside, prior_travel=float(travels[0]), rock=rock,
                                limits=SimpleNamespace(rock=(Q(1473), Q(1573)), stock_k=Q(0)), collar={cell: 0},
                                booked=dict(W={}, I={}, dX={}, dS={}, dI={}), near=(), outside_patches=(),
                                streams=SimpleNamespace(ports={stream: port}, m={stream: Q(0)}, charge_j={stream: Q(0)}),
                                carried=SimpleNamespace(bound={}), stream_terms={stream: dict(path=zero, field=zero)})
        heat = 10**36
        trench = pairs(dict(transfer_j=heat, sink_j=heat, transfer_error_j=1, sink_error_j=2, sink_gap_j=0, left_out_j=4))
        trench['crossing_left_out_j'] = coded(6, 8)
        ridge = pairs(dict(transfer_j=heat, transfer_error_j=3, sink_j=0, crossing_left_out_j=5, supply_gap_j=0))
        ridge['supply_j'] = coded(1, 1)
        if fault == 'opened ridge':
            contacts['ridge']['layer']['opening'] = contacts['trench']['layer']['opening']
            ridge.update(crossing_left_out_j=None, left_out_j=_enc(17))
        fields = dict(contacts=dict(trench=trench, ridge=ridge), capacity_j_k={cell: _enc(heat)}, birth_temperature_k={cell: _enc(1473)},
                      past_j=_enc(0), short_j=_enc(0), rounding_j=_enc(0), unpaid={}, K={}, k={}, changed={}, Hfinal={}, Rpre={}, DP={})
        built = dict(post_record=dict(layers=contacts, contacts=[], age=age), group_fields=fields)
        untouched = copy.deepcopy(built)
        extra = {key: dict(background=zero) for key in (self.CROSS, self.SINK, self.RIDGE, (None, 'cell', cell))}
        with patch.object(contact_left_out, 'terms', wraps=contact_left_out.terms) as asked:
            pending = contact_prefix.prepare(built, trial, {}, {'a': 'b', 'stock': 'stock'}, terms=extra, cell_contrast_k=Q(100),
                                             origin_rounding_k=Q(0), share_inputs={}, certification=certification, plate_births={},
                                             budget=None, graph=graph, previous=previous)
        self.assertEqual(asked.call_count, int(certification[1]))
        self.assertEqual(built, untouched)
        return pending

    def test_one_pass_keeps_the_field_and_the_bound_across_restart(self):
        previous = ()
        for age, cell in ((1, 'a'), (2, 'b')):
            with patch.object(contact_left_out._Up, 'tan', autospec=True, side_effect=contact_left_out._Up.tan) as tangent:
                pending = self.prepare(age, previous)
            if age == 2:
                self.assertEqual(float(-self.A)-float(self.TINY), float(-self.A))
                self.assertIn(-self.A-self.TINY, [call.args[1] for call in tangent.call_args_list])
                self.assertIn(('trench', 'stream', ('rock', 'stock', 'b')), pending['before'])
            self.assertEqual((pending['lost'], pending['missing']), (0, 0))
            rows = pending['rows']
            for key in (self.CROSS, self.SINK, self.RIDGE):
                terms = rows[key]['terms']
                self.assertEqual(set(terms), set(contact_score.CAUSES[key[1]]))
                self.assertTrue(terms['left out'].bound)
                self.assertGreater(terms['left out'].interval_j, 0)
                if key != self.RIDGE:
                    self.assertGreater(terms['field'].interval_j, 0)
            mesh = {(None, 'cell', cell): dict(mesh=contact_score.Term(Q(0)))}
            if age == 2:
                self.assertIn('mesh is only an estimate since birth', contact_prefix.assess(pending, mesh, Q(0), {})[1])
                pending['prior_unscored_mesh_k'] = Q(0)
            prefix, why = contact_prefix.assess(pending, mesh, Q(0), {})
            self.assertIsNone(why)
            previous = json.loads(canonical_json(_plain_json(prefix)))
            judged, _ = contact_prefix.decode(previous)
            for key in (self.CROSS, self.SINK, self.RIDGE):
                self.assertEqual(judged[key]['terms']['left out'], rows[key]['terms']['left out'])
        self.assertGreater(judged[self.CROSS]['terms']['left out'].since_birth_j, judged[self.CROSS]['terms']['left out'].interval_j)

    def test_refusal_leaves_each_uncovered_diagnostic_alone(self):
        unsupported = self.prepare(fault='opened ridge')['rows']
        self.assertEqual(unsupported[self.RIDGE]['terms']['left out'], (None, None, False))
        estimates = {self.CROSS: (6, 8, False), self.SINK: (4, 4, False), self.RIDGE: (5, 5, False)}
        for fault in ('uncertified', 'short', 'tilted', 'volume'):
            with self.subTest(fault=fault):
                rows = self.prepare(2, fault=fault)['rows']
                self.assertEqual({key: rows[key]['terms']['left out'] for key in estimates}, estimates)
                self.assertFalse(rows[None, 'cell', 'b']['terms']['left out'].bound)
        # slant == dz excludes the sheet alone. top == base invalidates both opening strips.
        for geometry, sink in ((dict(dz=18750), True), (dict(top=5891000), False)):
            with self.subTest(**geometry):
                rows = self.prepare(**geometry)['rows']
                self.assertEqual(rows[self.CROSS]['terms']['left out'], estimates[self.CROSS])
                self.assertTrue(rows[self.RIDGE]['terms']['left out'].bound)
                self.assertEqual(rows[self.SINK]['terms']['left out'].bound, sink)
                if not sink:
                    self.assertEqual(rows[self.SINK]['terms']['left out'], estimates[self.SINK])


class SharesCertification(unittest.TestCase):
    def changed(self, change, **request):
        world = network(**request)
        change(*world)
        return contact_build.shares_certification(*world)

    def test_two_contacts_with_all_other_joins_at_rest_are_certified(self):
        for age in (1, 2):
            for degrees in (90.01, 99, 180, 269.99):
                with self.subTest(age=age, degrees=degrees):
                    self.assertEqual(self.changed(lambda *_: None, age=age, degrees=degrees), (True, True))
        self.assertEqual(self.changed(lambda layers, group, *_: group.update(equal_joins=[])), (True, True))

    def test_each_missing_condition_leaves_an_estimate(self):
        cases = dict(
            another_motion=lambda _, __, ___, rates: rates.update(two=[*rates['two'][:2], _enc(1+Q(1, 2**80))]),
            old_save=lambda _, group, *__: group.pop('equal_joins'),
            old_contact=lambda _, __, contacts, ___: contacts['trench'].pop('birth_ray'),
            along_the_axis=lambda _, __, contacts, ___: contacts['ridge'].update(birth_ray=contacts['ridge']['axis']),
            retired=lambda layers, *_: layers['retired'].update(x={}),
            another_group=lambda layers, *_: layers['active'].update(x={}),
            one_contact=lambda _, __, contacts, ___: contacts.pop('ridge'))
        for name, change in cases.items():
            with self.subTest(name):
                self.assertEqual(self.changed(change), (True, False))
        # A sector over 270 degrees, and one that the contacts' own turn could take there.
        for degrees in (60, 89.99, 90.0001, 269.9999, 300):
            with self.subTest(degrees=degrees):
                self.assertEqual(self.changed(lambda *_: None, degrees=degrees), (True, False))

    def test_the_second_interval_needs_the_first(self):
        self.assertEqual(self.changed(lambda _, group, *__: group.pop('shares_certified'), age=2), (True, False))
        self.assertEqual(self.changed(lambda _, __, ___, rates: rates.update(two=rates['zero']), age=2), (True, False))

    def test_the_estimate_itself_needs_these(self):
        cases = dict(
            no_history=lambda _, __, contacts, ___: contacts['ridge'].pop('top_history'),
            another_shell=lambda _, __, contacts, ___: contacts['ridge']['layer'].update(ring=[_enc(Q(5700000)), _enc(Q(6371000))]),
            another_axis=lambda _, __, contacts, ___: contacts['ridge'].update(axis=[_enc(Q(v)) for v in (0, 1, 3)]),
            no_axis=lambda _, __, contacts, ___: contacts['ridge'].update(axis=None))
        for name, change in cases.items():
            with self.subTest(name):
                self.assertEqual(self.changed(change), (False, False))
        self.assertEqual(self.changed(lambda *_: None, age=3), (False, False))
