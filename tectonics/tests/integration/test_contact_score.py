"""#138. The score of a moving contact's heat: it must hold the exact solution, and it must see a wrong run."""
from fractions import Fraction as Q
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from atlas_tectonics._private.integration.heat import contact_layer as L
from atlas_tectonics._private.integration.heat import contact_score as S
from atlas_tectonics.integration.heat.mimetic_heat import _enc

ROCK = dict(duration_s=94672800000, conductivity=3.3, heat_capacity=3960000)
RING = dict(low=1473, high=1573, inner_m=5711000, outer_m=6371000)
KINDS = ('ridge', 1473, 1573, 1523), ('ridge', 1573, 1473, 1550), ('trench', 1473, 1573, None), ('trench', 1573, 1473, None)


def contact(kind, left=1473, right=1573, new=1523, **fields):
    return L.birth_moving(kind, left, right, new_k=new, opening=None if kind == 'ridge' else (5891000, 6191000, 300000),
                          **RING | fields)


def outputs(name, built, *, trial=None, rocks=None, terms=None, scales=None):
    return S.finish_outputs(name, S.booked_rows(name, built, trial=trial, rocks=rocks), terms, scales)


def names(kind):
    return ('transfer', 'sink')[:1 if kind == 'ridge' else 2]


def run(record, tops):
    heats = []
    for top in tops:
        record, heat = L.move(record, top, **ROCK)
        heats.append((heat['transfer_j'], heat['sink_j']))
    return heats


def least(bounds):
    return min(map(abs, bounds))


class ContactScore(unittest.TestCase):
    def check_exact(self, kind, left, right, new, narrow, count=4):
        record, top = contact(kind, left, right, new), Q(68)
        for age, row in enumerate(S.reference(record, [top]*count), 1):
            for name in names(kind):
                low, high = row[name+'_since_birth_j']
                contrast = Q(left-right if name == 'transfer' else right-left)
                true = [L.HEAT_CAPACITY*contrast*v for v in
                        L.since_birth(kind if name == 'transfer' else name, top, age, L.moments(record))]
                self.assertLessEqual(low, min(true))
                self.assertLessEqual(max(true), high)
                if narrow:
                    self.assertLess(high-low, least((low, high))/2500)

    def test_holds_the_exact_solution(self):
        for case in KINDS:
            with self.subTest(case):
                self.check_exact(*case, True)

    def test_a_poor_reference_still_holds_it(self):
        """Each of these makes another part of the reference's own error the one that counts."""
        slow = dict(_TAU=2.**-10, _BIRTH=[(2.**-7, S._NEAR+S._FAR[:3])])
        for name, count, poor in (('coarse', 4, dict(_LATE=[(333, [80., 3000., 20000.])])),
                                  ('short', 12, dict(_LATE=[(333, [80., 270., 700., 1500., 3000.])])),
                                  ('late start', 1, slow)):
            with mock.patch.multiple(S, **poor):
                for case in KINDS:
                    with self.subTest(name, case=case):
                        self.check_exact(*case, False, count)

    def test_charges_exactly_what_is_wrong(self):
        """Solutions so simple that what they get wrong, and the area of it, can be written down."""
        mesh, D, top, step = S._Mesh(2., 5.), float(L.DIFFUSED), 60., .5
        new, x = .25, mesh.edges
        for ridge in (True, False):
            left, right = (-top/2, top/2) if ridge else (top, 0.)
            layer = S._Layer(ridge, 1., new)

            def wrong(ends, bend=0., later=0.):
                """These values at the edges, a parabola in each element, and a rise with time."""
                w = np.zeros((S.SHARE+1, 4, S.SPACE+1, S.TIME+1))
                w[0, :, 0, 0], w[0, :, 1, 0], w[0, :, 2, 0] = ends[:-1], ends[1:], bend
                w[0, :, :2, 1] = later
                return layer._wrong(w, mesh, top, step)
            kink = lambda contact: top*abs(contact-new) if ridge else 0.
            level = np.full(5, .75)
            for name, found, true in (
                    ('new rock', wrong(level), step*kink(.75)),
                    ('time', wrong(level, later=.1), 2*.1*10+step*kink(.75)),          # the contact's own rise averages out
                    ('motion', wrong(.75+.01*x), step*(.01*5*(abs(left)+abs(right))+2*D*.01+kink(.75)))):
                with self.subTest(name, ridge=ridge):
                    self.assertGreaterEqual(found, true*(1-1e-12))
                    self.assertLess(found, true*1.05+1e-8)         # rounding
            # P2 has curvature 3/h^2, slopes -3/h and 3/h at its ends, and a mean square slope of 3/h^2.
            h, b = mesh.half, 1e-3
            kinks = 3*b*(1/h[0]+1/h[-1]+(1/h[1:]+1/h[:-1]).sum())
            true = step*D*(3*b*(2/h).sum()+kinks)
            self.assertAlmostEqual(wrong(np.full(5, new), bend=b)/true, 1, 2)         # the contact as warm as new rock

    def test_charges_a_jump_between_two_meshes(self):
        old, new = S._Mesh(2., 5.), S._Mesh(5., 9.)
        def level(mesh, left, right):
            w = np.zeros((S.SHARE+1, len(mesh.half), S.SPACE+1))
            w[0, :mesh.mid, :2], w[0, mesh.mid:, :2] = left, right
            return w, np.abs(w)
        # 10 m that both cover, and 4 m on each side where the old one had the plates' own temperatures, 0 and 1.
        jump = 5*.2+5*.1+4*.3+4*.3
        self.assertAlmostEqual(S._joined(level(old, .1, .8), old, level(new, .3, .7), new, 1.), jump, 9)
        layer = S._Layer(False, 1., 0.)
        layer.mesh, layer.w = old, level(old, .1, .8)
        w = np.zeros((S.SHARE+1, 4, S.SPACE+1, S.TIME+1))
        w[..., 0] = level(new, .3, .7)[0]
        with mock.patch.object(layer, '_wrong', return_value=0.):
            layer._take(w, new, 60., .5)
        self.assertGreater(layer.area, .9*jump)     # it also straightens the middle and the far ends

    def test_what_sinks_before_the_start_counts(self):
        layer = S._Layer(False, 1., 0.)
        layer.birth(68.)
        self.assertAlmostEqual(float(sum(layer.sunk[0]))/(68*S._TAU/2), 1, 12)          # at the greatest speed

    def test_an_interval_is_as_uncertain_as_both_its_ends(self):
        first, second = S.reference(contact('ridge'), [Q(68), Q(60)])
        width = lambda bounds: float(bounds[1]-bounds[0])
        both = width(first['transfer_since_birth_j'])+width(second['transfer_since_birth_j'])
        self.assertAlmostEqual(width(second['transfer_reference_j'])/both, 1, 3)
        self.assertGreater(both, 0)

    def test_scores_a_run_whose_speed_changes(self):
        tops = [Q(68), Q(68), Q(59), Q(1), Q(136)]
        for kind in ('ridge', 'trench'):
            record = contact(kind)
            for age, row in enumerate(S.score(record, tops, run(record, tops)), 1):
                for name in names(kind):
                    with self.subTest(kind, age=age, name=name):
                        self.assertLess(0, row[name+'_error_j'])
                        self.assertLess(row[name+'_error_j'], least(row[name+'_reference_j'])/1000)
                        self.assertLess(row[name+'_since_birth_error_j'], least(row[name+'_since_birth_j'])/1000)

    def test_bounds_what_drifting_plates_can_do(self):
        """The layer itself, with plates that jump by 1 K the worst way in every interval, comes just below the bound."""
        tops, n = [Q(1)]*2+[Q(136)]*2, 3
        for kind in ('ridge', 'trench'):
            still = contact(kind, 0, 0, 0, low=-9, high=9)

            def drifting(left, right):
                record, heat = still, None
                for top, one, other in zip(tops, left, right, strict=True):
                    record, heat = L.move(record | dict(T_L=_enc(Q(int(one))), T_R=_enc(Q(int(other)))), top, **ROCK)
                rock = L.HEAT_CAPACITY*tops[n]*L.moments(still)(1)[0]*int(left[n])
                return np.array([float(heat['transfer_j']), float(heat['sink_j']+rock) if kind == 'trench' else 0.])
            none, one = np.zeros(4), np.eye(4)
            effects = [(drifting(one[j], none), drifting(none, one[j])) for j in range(4)]
            found = S.drift(still, tops, [(Q(1), Q(1))]*4)[n]
            left_only = S.drift(still, tops, [(Q(1), Q(0))]*4)[n]
            for i, name in enumerate(names(kind)):
                with self.subTest(kind, name=name):
                    both = sum(abs(effect[i]) for pair in effects for effect in pair)
                    self.assertLess(both, float(found[name+'_j'])*(1+2e-4))         # the layer's own error
                    self.assertLess(float(found[name+'_j']), both*1.02)
                    alone = sum(abs(left[i]) for left, _ in effects)
                    self.assertLess(alone, float(left_only[name+'_j'])*(1+2e-4))
                    self.assertLess(float(left_only[name+'_j']), alone*1.02)

    def test_births_with_the_same_speeds_ahead_share_a_reference(self):
        with mock.patch.object(S, 'reference', wraps=S.reference) as solved:
            S.drift(contact('trench'), [Q(60), Q(68), Q(68), Q(68)], [(Q(1), Q(1))]*4)
        self.assertEqual(solved.call_count, 2)

    def test_a_steady_contact_needs_one_reference(self):
        record, tops = contact('ridge'), [Q(68)]*4
        with mock.patch.object(S, 'reference', wraps=S.reference) as solved:
            rows = S.drift(record, tops, [(Q(1), Q(1))]*4)
        self.assertEqual(solved.call_count, 1)
        fresh, last = (float(L.since_birth('ridge', tops[0], age, L.moments(record))[0]) for age in (1, 4))
        last -= float(L.since_birth('ridge', tops[0], 3, L.moments(record))[0])
        self.assertAlmostEqual(float(rows[3]['transfer_j'])/(2*L.HEAT_CAPACITY*abs(2*fresh-last)), 1, 3)

    def test_sees_a_wrong_run(self):
        def off(kind, name='transfer', tops=(Q(68), Q(59)), change=lambda heats: heats, **fields):
            record = contact(kind)
            row = S.score(record, [Q(68), Q(59)], change(run(record | fields, tops)))[1]
            return row[name+'_error_j']/least(row[name+'_reference_j'])
        for name, found in (
                ('speed', off('trench', tops=(Q(68), Q(68)))),
                ('plate', off('ridge', T_R=_enc(Q(1572)))),
                ('strip', off('trench', opening=None)),
                ('sign', off('trench', change=lambda heats: [heats[0], (-heats[1][0], heats[1][1])])),
                ('sink', off('trench', 'sink', change=lambda heats: [heats[0], (heats[1][0], heats[1][1]*Q(1002, 1000))]))):
            with self.subTest(name):
                self.assertGreater(found, Q(1, 1000))

    def test_equally_warm_plates_exchange_nothing(self):
        low, high = S.reference(contact('ridge', 1573, 1573), [Q(68)])[0]['transfer_reference_j']
        self.assertLess(low, 0)
        self.assertLess(0, high)


def pairs(row):
    return {key: _enc(Q(value)) for key, value in row.items()}


class Joined(unittest.TestCase):
    """Every cause counts once, and nothing passes on what nobody bounded."""
    KEY = 'trench', 'tile', 'face'

    def tile(self, age=1, heat=1000, **terms):
        known = dict.fromkeys(S.CAUSES['tile'], S.Term(Q(0))) | terms
        return {self.KEY: dict(age=age, heat_j=Q(heat), scale_j=None, terms=known)}

    def judge(self, before=None, **case):
        return S.judge(self.tile(**case), before)[self.KEY]

    def test_errors_add_up_against_what_is_certain_to_have_flowed(self):
        for error, passed in ((Q(1000, 1001), True), (1, False)):               # the scale is 1000 less the error itself
            row = self.judge(field=S.Term(Q(error)/2), background=S.Term(Q(error)/2))
            self.assertEqual((row['passed'], row['error_j']), (passed, (error, error)))
            self.assertEqual(row['scale_j'], (1000-error, 1000-error))
        self.assertEqual(self.judge(field=S.Term(Q(1)))['why'], ['0.1% off in the interval, over the limit'])

    def test_what_is_missing_or_only_estimated_never_passes(self):
        for term, word in ((S.Term(None), 'nobody bounded field'), (S.Term(Q(0), bound=False), 'field is only an estimate')):
            row = self.judge(field=term)
            self.assertEqual((row['passed'], row['why']), (False, [word]))
            later = self.judge(before={self.KEY: row}, age=2)                   # and later intervals don't forget it
            self.assertEqual((later['passed'], later['why']),
                             (False, [word+' since birth', 'nobody knows what certainly flowed since birth']))
        claims = self.tile()
        del claims[self.KEY]['terms']['field']
        self.assertEqual(S.judge(claims)[self.KEY]['why'], ['nobody bounded field'])
        self.assertEqual(self.judge(age=2)['why'], ['the intervals before are missing'])
        lost = {self.KEY: dict(self.tile()[self.KEY], heat_j=None)}
        lost = S.judge(lost)
        self.assertEqual(lost[self.KEY]['why'], ['its heat is missing'])
        # An error known since birth makes up for one that wasn't, but not for what flowed then.
        for before in (lost, S.judge(claims), S.judge(self.tile(field=S.Term(Q(0), bound=False)))):
            row = self.judge(before=before, age=2, field=S.Term(Q(0), Q(0)))
            self.assertEqual(row['why'], ['nobody knows what certainly flowed since birth'])

    def test_a_result_that_must_be_zero_has_no_room(self):
        self.assertTrue(self.judge(heat=0)['passed'])
        self.assertEqual(self.judge(heat=0, field=S.Term(Q(1, 10**9)))['why'][0], 'nothing certain flows in the interval')

    def test_since_birth_adds_intervals_up_unless_a_cause_knows_better(self):
        first = self.judge(field=S.Term(Q(1, 2)), background=S.Term(Q(1, 4)))
        both = self.judge(before={self.KEY: first}, age=2, heat=3000, field=S.Term(Q(1, 2)),
                          background=S.Term(Q(1, 4), Q(1, 4)))
        self.assertEqual(both['error_j'], (Q(3, 4), Q(5, 4)))                   # the background is one offset, not two
        self.assertEqual(both['scale_j'], (3000-Q(3, 4), 4000-Q(3, 2)))
        self.assertTrue(both['passed'])
        late = self.judge(before={self.KEY: first}, age=2, heat=10, field=S.Term(Q(5)))     # too much since birth too
        self.assertEqual([w.split(' off ')[1] for w in late['why']],
                         ['in the interval, over the limit', 'since birth, over the limit'])

    def test_no_face_of_the_collar_has_more_room(self):
        rows = {('trench', kind, 'f'): dict(
            age=1, heat_j=Q(1000), scale_j=None, terms=dict.fromkeys(S.CAUSES[kind], S.Term(Q(0))) | {'field': S.Term(Q(2))})
                for kind in ('wall', 'tile')}
        self.assertFalse(any(row['passed'] for row in S.judge(rows).values()))

    def built(self, opening=True, **fields):
        layer = L.move(contact('trench') if opening else contact('ridge'), Q(68), **ROCK)[0]
        found = pairs(dict(dict(transfer_j=-5000, transfer_error_j=1, sink_j=700, sink_error_j=2, sink_gap_j=3,
                                left_out_j=4, crossing_left_out_j=6), **fields))
        if opening:
            found['crossing_left_out_j'] = [_enc(Q(6)), _enc(Q(8))]          # now, and since birth
        return dict(post_record=dict(age=1, layers=dict(one=dict(layer=layer)), contacts=[('a', 1), ('b', -1)]),
                    group_fields=dict(contacts=dict(one=found), **pairs(dict(past_j=5, rounding_j=6, short_j=1)),
                                      unpaid=pairs({'x': -7, 'y': 7}), K=pairs(dict(out=-9)), k=pairs(dict(cell=9)),
                                      changed=pairs(dict(cell=-8)), capacity_j_k=pairs(dict(cell=10, rest=20)),
                                      left_out_cells_j=pairs(dict(cell=2))))

    TRIAL = SimpleNamespace(
        booked=dict(W=dict(w=Q(30), v=Q(-40)), dX=dict(a=Q(-100), b=Q(50)), dS={('a', 'x', 'sink'): Q(20)},
                    I=dict(t=Q(9)), dI=dict(t=Q(-2))),
        streams=SimpleNamespace(m=dict(route=Q(0)), ports=dict(route=SimpleNamespace(volume_m3=Q(2))),
                                charge_j=dict(route=Q(11))),
        carried=SimpleNamespace(bound={}), outside=SimpleNamespace(error_j=dict(w=12.), guessed={'w'}))

    def test_takes_each_booked_heat_and_charge_to_what_it_can_change(self):
        found = outputs('one', self.built(stream_gap_j=11), trial=self.TRIAL, rocks=dict(out=Q(3)),
                          terms={('one', 'sink', None): dict(solution=S.Term(Q(1, 2)))})
        heats = {key[1:]: row['heat_j'] for key, row in found.items()}
        self.assertEqual(heats, {('crossing', None): 5150, ('sink', None): 720, ('tile', 't'): 7,
                                 ('wall', 'w'): 30, ('wall', 'v'): 40, ('walls', None): 70,
                                 ('stream', 'route'): 0, ('outlet', 'out'): None})
        known = {key[1:]: {cause: term.interval_j for cause, term in row['terms'].items()} for key, row in found.items()}
        near = {'outside': 12, 'streams': 11}
        self.assertEqual(known['crossing', None], {'solution': 1, 'left out': 6, 'past range': 0} | near)
        self.assertEqual([found['one', key, None]['terms']['left out'] for key in ('crossing', 'sink')],
                         [(6, 8, False), (4, 4, False)])         # estimates; a sink's is all since birth
        self.assertEqual(known['sink', None], {'solution': Q(1, 2), 'left out': 4, 'past range': 0, 'volume': 3,
                                               'unpaid': 14, 'mixing': 7} | near)               # the better solution, once
        self.assertEqual([found['one', 'wall', face]['terms']['outside'].bound for face in 'wv'], [False, True])
        self.assertEqual([known['wall', 'w'], known['wall', 'v'], known['walls', None], known['tile', 't']],
                         [{'outside': 12}, {'outside': 0}, {'outside': 12}, {}])
        self.assertFalse(found['one', 'walls', None]['terms']['outside'].bound)
        sure = SimpleNamespace(**vars(self.TRIAL) | dict(outside=SimpleNamespace(error_j=dict(w=12.), guessed=set())))
        rows = outputs('one', self.built(stream_gap_j=11), trial=sure, rocks=dict(out=Q(3)))
        for key in ('wall', 'w'), ('walls', None), ('crossing', None):
            self.assertTrue(rows['one', *key]['terms']['outside'].bound)
        sure = SimpleNamespace(**vars(self.TRIAL) | dict(outside=SimpleNamespace(error_j=dict(w=12., v=None), guessed=set())))
        rows = S.judge(outputs('one', self.built(stream_gap_j=11), trial=sure, rocks=dict(out=Q(3))))
        for key in ('wall', 'v'), ('walls', None), ('crossing', None):
            self.assertIn('nobody bounded outside', rows['one', *key]['why'])
        self.assertNotIn('nobody bounded outside', rows['one', 'wall', 'w']['why'])
        self.assertEqual((known['stream', 'route'], known['outlet', 'out']), ({'contents': 11}, {'sink payment': 9}))
        for certain in True, False:
            trial = SimpleNamespace(**vars(self.TRIAL) | dict(carried=SimpleNamespace(bound=dict(route=certain))))
            rows = outputs('one', self.built(stream_gap_j=11), trial=trial, rocks=dict(out=Q(3)))
            self.assertEqual([rows['one', *key]['terms'][cause].bound for key, cause in (
                (('stream', 'route'), 'contents'), (('crossing', None), 'streams'))], [certain]*2)
        self.assertEqual([found['one', *key]['scale_j'] for key in (('stream', 'route'), ('outlet', 'out'))],
                         [L.HEAT_CAPACITY*rock*100 for rock in (2, 3)])
        done = S.judge(found)
        self.assertEqual([done['one', *key]['scale_j'][1] for key in (('stream', 'route'), ('crossing', None))],
                         [L.HEAT_CAPACITY*200, None])                           # rock is certain, what crossed isn't yet
        why = done['one', 'crossing', None]['why']
        self.assertEqual({w for w in why if 'over' not in w}, {
            'nobody bounded background', 'nobody bounded field', 'nobody bounded timing',
            'outside is only an estimate', 'left out is only an estimate'})
        self.assertLessEqual({'nobody bounded path', 'nobody bounded field'}, set(done['one', 'stream', 'route']['why']))
        for key, cause in (('snik', 'solution'), ('sink', 'solutoin')):
            with self.assertRaises(L.Refused):
                outputs('one', self.built(), terms={('one', key, None): {cause: S.Term(Q(0))}})

    def test_a_wall_may_say_what_certainly_flowed_through_it(self):
        """The contrast's and the heating's heat may cancel. Then the net heat says nothing about how much flowed."""
        trial = SimpleNamespace(**vars(self.TRIAL) | dict(outside=SimpleNamespace(error_j={}, guessed=set())))
        error = lambda more: {cause: S.Term(Q(0)) for cause in S.CAUSES['wall']} | dict(field=S.Term(Q(more)))
        terms = {('one', 'wall', 'w'): error(1), ('one', 'wall', 'v'): error(Q(1, 50))}
        def judged(scales, before=None, **more):
            built = self.built()
            for part in (built['post_record'], built['post_record']['layers']['one']['layer']):
                part['age'] = 1 if before is None else 2
            rows = S.judge(outputs('one', built, trial=trial, terms=terms | more, scales=scales), before)
            return {key[1:]: row for key, row in rows.items() if key[1] in ('wall', 'walls')}
        net, sure = judged(None), judged(dict(w=Q(2000)))
        self.assertEqual([net[key]['scale_j'][0] for key in (('wall', 'w'), ('wall', 'v'), ('walls', None))], [29, 40-Q(1, 50), 69-Q(1, 50)])
        self.assertEqual([sure[key]['scale_j'][0] for key in (('wall', 'w'), ('wall', 'v'), ('walls', None))], [2000, 40-Q(1, 50), 2040-Q(1, 50)])
        self.assertEqual([net[key]['passed'] for key in net], [False, True, False])
        self.assertTrue(all(row['passed'] for row in sure.values()))
        self.assertEqual({key: row['heat_j'] for key, row in sure.items()}, {key: row['heat_j'] for key, row in net.items()})
        # From one interval to the next both add up, whatever the sign.
        after = judged(dict(w=Q(500)), {('one', *key): row for key, row in sure.items()})
        self.assertEqual([after[key]['scale_j'] for key in (('wall', 'w'), ('walls', None))], [(500, 2500), (540-Q(1, 50), 2580-Q(1, 25))])
        self.assertEqual([after['wall', 'w']['why'], after['wall', 'w']['error_j']], [['0.2% off in the interval, over the limit'], (1, 2)])

    def test_a_wall_without_a_known_error_gives_the_sum_no_size(self):
        """One wall that nobody bounded: what all of them certainly let through isn't known either."""
        rows = outputs('one', self.built(), trial=self.TRIAL, scales=dict(w=Q(2000), v=Q(3000)))
        self.assertEqual(rows['one', 'walls', None]['scale_j'], 5000)
        guess = {('one', 'wall', 'v'): {cause: S.Term(Q(0), bound=cause != 'field') for cause in S.CAUSES['wall']}}
        for terms in None, guess:
            rest = outputs('one', self.built(), trial=self.TRIAL, terms=terms, scales=dict(w=Q(2000)))
            self.assertIsNone(rest['one', 'walls', None]['scale_j'])
        self.assertFalse(S.judge(rows)['one', 'walls', None]['passed'])

    def test_the_collar_must_have_been_solved(self):
        rows = S.judge(outputs('one', self.built()))
        self.assertIn('its heat is missing', rows['one', 'crossing', None]['why'])
        self.assertIn('nobody bounded streams', rows['one', 'sink', None]['why'])

    def test_a_contact_without_a_collar_needs_nothing_of_it(self):
        found = outputs('one', self.built(False, supply_gap_j=3), trial=self.TRIAL)          # the group's trench has it
        self.assertEqual(found['one', 'crossing', None]['heat_j'], 5000)
        rows = S.judge(found)
        self.assertEqual({key[1:] for key in rows}, {('crossing', None), ('supply', 'left'), ('supply', 'right')})
        self.assertEqual(rows['one', 'crossing', None]['why'][:1],
                         ['nobody bounded background'])
        self.assertEqual(rows['one', 'crossing', None]['terms']['left out'], (6, 6, False))
        self.assertIn('its heat is missing', rows['one', 'supply', 'left']['why'])

    def test_what_nobody_booked_is_not_added_up_twice_and_has_its_own_crossing(self):
        rows = {}
        for age, sunk, cell in ((1, 4, 2), (2, 7, 3)):
            built = self.built(left_out_j=sunk)
            built['group_fields']['contacts']['one']['crossing_left_out_j'] = None      # nobody knows it
            built['group_fields']['left_out_cells_j'] = pairs(dict(cell=cell))
            built['post_record']['age'] = built['post_record']['layers']['one']['layer']['age'] = age
            found = outputs('one', built, trial=self.TRIAL, rocks=dict(out=Q(3))) | S.cells(built, Q(100))
            rows = S.judge(found, rows)
        self.assertEqual(rows['one', 'sink', None]['terms']['left out'], (7, 7, False))
        self.assertEqual(rows[None, 'cell', 'cell']['terms']['left out'], (3, 3, False))
        self.assertEqual(rows['one', 'crossing', None]['terms']['left out'], (None, None, False))
        self.assertIn('nobody bounded left out', rows['one', 'crossing', None]['why'])
        rows = {}
        for age, pair in ((1, (6, 6)), (2, (7, 11))):           # now, and since birth
            built['group_fields']['contacts']['one']['crossing_left_out_j'] = [_enc(Q(v)) for v in pair]
            built['post_record']['age'] = built['post_record']['layers']['one']['layer']['age'] = age
            rows = S.judge(outputs('one', built, trial=self.TRIAL, rocks=dict(out=Q(3))), rows)
        self.assertEqual(rows['one', 'crossing', None]['terms']['left out'], (7, 11, False))
        self.assertFalse(rows['one', 'crossing', None]['passed'])
        for key in ('crossing_left_out_j', 'left_out_j'):
            del built['group_fields']['contacts']['one'][key]
        found = outputs('one', built, trial=self.TRIAL, rocks=dict(out=Q(3)))
        self.assertEqual([found['one', kind, None]['terms']['left out'] for kind in ('crossing', 'sink')], [(None, None, False)]*2)

    def test_an_opened_ridge_has_no_crossing_bound_from_the_sink_diagnostic(self):
        built = self.built(False, left_out_j=17)
        built['post_record']['layers']['one']['layer']['opening'] = [_enc(v) for v in (5853500, 6191000, 300000)]
        built['group_fields']['contacts']['one']['crossing_left_out_j'] = None
        row = outputs('one', built, trial=self.TRIAL)['one', 'crossing', None]
        self.assertEqual(row['terms']['left out'], S.Term(None, None, bound=False))

    def test_a_cell_is_held_to_its_temperature_now(self):
        built = self.built()
        found = S.cells(built, Q(100), origin_rounding_k=Q(1, 5))[None, 'cell', 'cell']
        self.assertEqual({cause: term.interval_j for cause, term in found['terms'].items()},
                         {'scaling': 8, 'sink payment': 9, 'past range': 0, 'mixing': 7, 'left out': 2, 'origins': 2})
        self.assertEqual((found['terms']['origins'].since_birth_j, found['terms']['left out'].bound), (2, False))
        self.assertEqual(S.cells(built, Q(100))[None, 'cell', 'cell']['terms']['left out'], (2, 2, False))  # known since birth
        rest = S.cells(built, Q(100))[None, 'cell', 'rest']['terms']            # nothing was taken from this one
        self.assertEqual((rest['scaling'].interval_j, rest['sink payment'].interval_j, rest['left out'].interval_j,
                          'origins' in rest), (0, 0, 0, False))
        del built['group_fields']['left_out_cells_j']                           # then nobody knows
        self.assertEqual(S.cells(built, Q(100))[None, 'cell', 'cell']['terms']['left out'], (None, None, False))
        self.assertEqual([S.cells(built, Q(k))[None, 'cell', 'cell']['scale_j'] for k in (100, 5000)], [1000, 10000])

    def test_capacity_gap_uniform_charge_asymmetry_and_binary64_rounding(self):
        # Two-cell uniform charge: cell 'a' has C_st < C_ex; both 'a' and 'b' receive gap = 5/4 K.
        gap = S.capacity_gap({'a': Q(10), 'b': Q(10)}, {'a': 8.0, 'b': 10.0}, Q(5))
        self.assertEqual(gap, Q(5, 4))

        # C_st > C_ex asymmetry: |C_ex/C_st - 1| * 4 = 0.8 K undercharges exact |40/8 - 40/10| = 1 K.
        asym = S.capacity_gap({'a': Q(8)}, {'a': 10.0}, Q(4))
        self.assertEqual(asym, Q(1))

        # Non-dyadic binary64 rounding stays strictly positive; judge accumulates.
        nd_gap = S.capacity_gap({'a': Q(1, 10)}, {'a': 0.1}, Q(100))
        self.assertEqual(nd_gap, abs(Q(1, 10) - Q(0.1)) / min(Q(1, 10), Q(0.1)) * Q(100))
        self.assertGreater(nd_gap, Q(0))
        done = lambda age, g: dict(age=age, heat_j=None, scale_j=Q(1000), capacity_j_k=Q(10),
                                   terms=dict.fromkeys(S.CAUSES['cell'], S.Term(Q(0))) | {'capacity': S.Term(10*g)})
        j1 = S.judge({(None, 'cell', 'a'): done(1, nd_gap)})
        j2 = S.judge({(None, 'cell', 'a'): done(2, nd_gap)}, j1)
        self.assertEqual(j2[None, 'cell', 'a']['terms']['capacity'], S.Term(10*nd_gap, 20*nd_gap, True))

    def test_a_cell_starts_as_far_out_as_the_worst_one_ended(self):
        done = lambda size, age, **terms: dict(age=age, heat_j=None, scale_j=Q(100*size), capacity_j_k=Q(size),
                                               terms=dict.fromkeys(S.CAUSES['cell'], S.Term(Q(0))) | terms)
        first = S.judge({(None, 'cell', 'big'): done(10, 1, shares=S.Term(Q(1, 5)), origins=S.Term(Q(1, 2), Q(1, 2))),
                         (None, 'cell', 'small'): done(2, 1, shares=S.Term(Q(1, 10)))})
        self.assertTrue(all(row['passed'] for row in first.values()))
        new = done(4, 2, shares=S.Term(Q(1, 10)), origins=S.Term(Q(1, 50), Q(1, 50)))
        row = S.judge({(None, 'cell', 'new'): new}, first, prior_unscored_mesh_k=Q(1, 100))[None, 'cell', 'new']
        self.assertEqual(row['error_j'], (Q(3, 25), Q(1, 5)+Q(1, 10)+Q(1, 50)+Q(4, 100)))
        self.assertEqual((row['scale_j'], row['passed']), ((400, 400), True))
        first[None, 'cell', 'small']['terms']['mesh'] = S.Term(None)
        row = S.judge({(None, 'cell', 'new'): done(4, 2)}, first, prior_unscored_mesh_k=Q(0))[None, 'cell', 'new']
        self.assertEqual(row['why'], ['nobody bounded mesh since birth'])


class Interval2FirstOutlets(unittest.TestCase):
    """Outlets track the worst E/V ratio per trench sink across intervals without zero-payment rows."""

    @staticmethod
    def _sink(age):
        return dict(age=age, heat_j=Q(1000), scale_j=Q(1000),
                    terms=dict.fromkeys(S.CAUSES['sink'], S.Term(Q(0))))

    @staticmethod
    def _out(age, pay, scale=Q(1000), bound=True):
        return dict(age=age, heat_j=None, scale_j=scale,
                    terms={'sink payment': S.Term(None if pay is None else Q(pay), bound=bound)})

    def test_zero_payers_in_i1_then_new_face_and_parentless_cell_in_i2_passes(self):
        from atlas_tectonics._private.integration.heat import contact_remap

        sink = 't', 'sink', None
        pay = 't', 'outlet', ('new_face', 'orphan', 'finite-stock:slab')
        j1 = S.judge({sink: self._sink(1)})
        self.assertEqual(j1[sink]['outlet_worst'], (Q(0), True))
        r2 = {sink: self._sink(2), pay: self._out(2, Q(1, 2), Q(1000))}
        m2 = contact_remap.remap(r2, j1, {}, contact_remap.supports(r2, {}, {}), None)
        self.assertEqual((m2.lost, m2.missing), (set(), set()))
        j2 = S.judge(r2, m2.before)
        self.assertTrue(j2[pay]['passed'])
        self.assertEqual(j2[pay]['terms']['sink payment'], S.Term(Q(1, 2), Q(1, 2), True))
        self.assertEqual(j2[pay]['scale_j'], (Q(1000), Q(1000)))
        self.assertEqual(j2[sink]['outlet_worst'], (Q(1, 2000), True))

    def test_worst_ratio_persists_across_zero_payer_interval_and_bounds_splits(self):
        from atlas_tectonics._private.integration.heat import contact_remap

        sink = 't', 'sink', None
        a = 't', 'outlet', ('f1', 'c1', 'finite-stock:slab')
        b = 't', 'outlet', ('f2', 'c2', 'finite-stock:slab')
        # Multiple/split outlets take max(E/V): 2/1000 = 0.002 > 0.001 fails.
        j1 = S.judge({sink: self._sink(1), a: self._out(1, Q(1, 2), Q(1000)), b: self._out(1, Q(2), Q(1000))})
        self.assertEqual(j1[sink]['outlet_worst'], (Q(1, 500), True))
        self.assertFalse(j1[b]['passed'])
        # Interval 2 has zero payers; worst ratio persists AND fails the sink row.
        r2 = {sink: self._sink(2)}
        m2 = contact_remap.remap(r2, j1, {}, {}, None)
        j2 = S.judge(r2, m2.before)
        self.assertEqual(j2[sink]['outlet_worst'], (Q(1, 500), True))
        self.assertFalse(j2[sink]['passed'])
        self.assertIn('0.2% off since birth, over the limit', j2[sink]['why'])
        # Interval 3 has a tiny payer; it still fails since birth from I1's 0.002 ratio.
        r3 = {sink: self._sink(3), b: self._out(3, Q(0), Q(1000))}
        m3 = contact_remap.remap(r3, j2, {}, {}, None)
        j3 = S.judge(r3, m3.before)
        self.assertEqual(j3[sink]['outlet_worst'], (Q(1, 500), True))
        self.assertFalse(j3[b]['passed'])
        self.assertIn('0.2% off since birth, over the limit', j3[b]['why'])

    def test_unknown_scale_in_i1_keeps_i2_unresolved_and_roundtrips_json(self):
        import json
        from atlas_tectonics._private.integration.coupling.s8_layer import _plain_json
        from atlas_tectonics._private.integration.heat import contact_prefix, contact_remap
        from atlas_tectonics.integration.resources import canonical_json

        sink = 't', 'sink', None
        a = 't', 'outlet', ('f1', 'c1', 'finite-stock:slab')
        j1 = S.judge({sink: self._sink(1), a: self._out(1, Q(1), None)})
        self.assertEqual(j1[sink]['outlet_worst'], (None, True))
        before1, old1 = contact_prefix.decode(json.loads(canonical_json(_plain_json(
            contact_prefix.encode(j1, {})))))
        self.assertEqual(before1[sink]['outlet_worst'], (None, True))
        r2 = {sink: self._sink(2), a: self._out(2, Q(0), Q(1000))}
        m2 = contact_remap.remap(r2, before1, old1, {}, None)
        j2 = S.judge(r2, m2.before)
        self.assertFalse(j2[a]['passed'])
        self.assertIn('nobody bounded sink payment since birth', j2[a]['why'])
        self.assertEqual(j2[sink]['outlet_worst'], (None, True))
        # Zero-payer I2 after unknown-scale I1 also fails the sink row.
        r2z = {sink: self._sink(2)}
        m2z = contact_remap.remap(r2z, before1, old1, {}, None)
        j2z = S.judge(r2z, m2z.before)
        self.assertFalse(j2z[sink]['passed'])
        self.assertIn('nobody bounded sink payment since birth', j2z[sink]['why'])

    def test_zero_payer_sink_reports_unbounded_and_zero_scale_and_legacy_saves(self):
        sink = 't', 'sink', None
        a = 't', 'outlet', ('f1', 'c1', 'finite-stock:slab')
        # Unbounded zero in I1 fails a zero-payer I2 sink.
        j_est = S.judge({sink: self._sink(1), a: self._out(1, Q(0), Q(1000), bound=False)})
        self.assertEqual(j_est[sink]['outlet_worst'], (Q(0), False))
        j_est2 = S.judge({sink: self._sink(2)}, j_est)
        self.assertFalse(j_est2[sink]['passed'])
        self.assertIn('sink payment is only an estimate since birth', j_est2[sink]['why'])
        # Positive payment against zero scale fails cleanly on both outlet and zero-payer I2 sink.
        j_zero = S.judge({sink: self._sink(1), a: self._out(1, Q(1), Q(0))})
        self.assertFalse(j_zero[a]['passed'])
        self.assertIn('nothing certain flows in the interval', j_zero[a]['why'])
        self.assertEqual(j_zero[sink]['outlet_worst'], (None, True))
        j_zero2 = S.judge({sink: self._sink(2)}, j_zero)
        self.assertFalse(j_zero2[sink]['passed'])
        self.assertIn('nobody bounded sink payment since birth', j_zero2[sink]['why'])
        # Older save without outlet_worst stays unresolved (no fallback to standalone outlet rows).
        j_miss = S.judge({sink: self._sink(2), a: self._out(2, Q(0), Q(1000))})
        self.assertEqual(j_miss[a]['why'], ['the intervals before are missing'])
        old_sink = {sink: {k: v for k, v in S.judge({sink: self._sink(1)})[sink].items() if k != 'outlet_worst'}}
        j_legacy = S.judge({sink: self._sink(2), a: self._out(2, Q(0), Q(1000))},
                           old_sink | {a: self._out(1, Q(1, 2), Q(1000))})
        self.assertFalse(j_legacy[a]['passed'])
        self.assertEqual(j_legacy[a]['why'], ['the intervals before are missing'])
        self.assertEqual(j_legacy[sink]['outlet_worst'], (None, False))
        j_legacy_z = S.judge({sink: self._sink(2)}, old_sink)
        self.assertFalse(j_legacy_z[sink]['passed'])
        self.assertIn('nobody bounded sink payment since birth', j_legacy_z[sink]['why'])


if __name__ == '__main__':
    unittest.main()
