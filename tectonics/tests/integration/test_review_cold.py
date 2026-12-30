"""Cold-cell limits, attribution of cooling to contact groups and fallback ordering."""
from fractions import Fraction as Q
from types import SimpleNamespace
import unittest
from unittest import mock

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.integration.coupling import s8_layer
from atlas_tectonics._private.integration.heat import contact_build, contact_walls
from atlas_tectonics._private.integration.heat.contact_history import Unresolved
from atlas_tectonics.integration.coupling import spatial_transport as st
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from tests.integration import test_contact_build as cb, test_s8_layer_p3 as p3


def moving(name, **start):
    return dict(members=[name], age=1, contacts=[[name, 1]], birth_time_s=_enc(Q(0)), provenance={},
                h_by_cell={cell: _enc(Q(v)) for cell, v in start.items()})


class Groups(unittest.TestCase):
    setUp, produce = cb.Produce.setUp, cb.Produce.produce

    def test_a_group_is_refused_when_another_groups_payment_cools_it_too_far(self):
        rooms = [dict(headroom=(Q(300), Q(0)), post_record={}), dict(headroom=(Q(500), Q(400)), post_record={})]
        with mock.patch.object(contact_build, 'build', side_effect=rooms):
            proved, refused = self.produce({'a': cb.group('ridge'), 'b': cb.group('ridge')})
        self.assertEqual((set(proved), set(refused)), ({'a'}, {'b'}))

    def test_a_trench_beside_the_collar_needs_the_collars_solution(self):
        row = cb.group('trench')
        row['layers']['trench']['layer']['opening'] = [_enc(Q(v)) for v in (5891000, 6191000, 300000)]
        with mock.patch.object(contact_build, 'build') as build:
            self.assertEqual(self.produce({'g': row}), ({}, {'g': ['missing collar solution']}))
        build.assert_not_called()


class Room(unittest.TestCase):
    def test_the_cell_that_needs_most_counts_wherever_it_stands(self):
        for out in (dict(a=Q(40), b=Q(10)), dict(b=Q(10), a=Q(40))):
            size = dict.fromkeys(out, Q(1))
            self.assertEqual(contact_walls.check_ordinary(Q(50), size, {}, {}, out, {}), (50, 40))


class Blame(unittest.TestCase):
    def refuse(self, plan, *where, background=False):
        with self.assertRaises(Unresolved) as error:
            plan.refuse_endpoint(*where, background, 'why')
        return set(error.exception.reasons)

    def test_only_groups_that_take_heat_there_are_blamed(self):
        plan = lambda fields, **heat: SimpleNamespace(group_fields=fields, cell_anomaly_j={}, post_transport_state=dict(
            active={key: dict(h_by_cell={'x': _enc(Q(v))}) for key, v in heat.items()}))
        refuse = lambda plan, *a: s8_layer.LayerTransportPlan.refuse_endpoint(plan, *a, False, 'why')
        with self.assertRaises(Unresolved) as error:
            refuse(plan(dict(cold={}, warm={}), cold=-1, warm=5), 0, ['x'], [])
        self.assertEqual(set(error.exception.reasons), {'cold'})
        with self.assertRaises(Unresolved) as error:
            refuse(plan(dict(one=dict(stock_nodes=['finite-stock:s']), two={}), one=0, two=0), 0, ['finite-stock:s'], [])
        self.assertEqual(set(error.exception.reasons), {'one'})

    def test_new_rocks_whole_source_is_a_debit(self):
        graph = p3._with_stocks(p3._graph([('A', 5, 6)], [('f', 'finite-stock:r', 'A', 1)]), ('r', 'source', 10))
        rec = moving('ridge', A=0)
        plan = s8_layer.prepare_transport_disposition(p3._state_dict([('g', rec)]), graph, proved_transfers_by_pair={
            'g': dict(post_record=p3._post(rec, {'A': Q(50)}), group_fields={'k': {}},
                      transfer_anomaly_j={('f', 'finite-stock:r', 'A'): Q(50)})})
        self.assertEqual(plan.active_pairs, ('g',))
        self.assertEqual(self.refuse(plan, 1, ['A', 'finite-stock:r'], [], background=True), {'g'})


class Fallback(unittest.TestCase):
    def test_the_single_solve_is_tried_before_a_group_is_blamed(self):
        tiny, heat, moved = Q(1, 10**14), Q(10**12), Q(5*10**11)
        graph = p3._graph([('c0', 1, 1-tiny), ('c1', tiny, 2*tiny), ('c2', 1, 1)], [('f', 'c0', 'c1', tiny)])
        rec = moving('one', c0=heat)
        plan = s8_layer.prepare_transport_disposition(p3._state_dict([('g', rec)]), graph, proved_transfers_by_pair={
            'g': dict(post_record=p3._post(rec, {'c0': heat-moved, 'c1': moved}), group_fields={'k': {}},
                      transfer_anomaly_j={('f', 'c0', 'c1'): moved})})
        self.assertEqual(plan.active_pairs, ('g',))
        with st.PreparedSpatialTransport(graph, budget=WorkBudget(64 << 20)) as op:
            solve = lambda: op.advance({'enthalpy_j': [Q(10**14)+heat, Q(10**3), Q(10**12)]}, state_id='s', source_stage_id='f',
                                       max_projection_errors={'enthalpy_j': Q(10**6)}, nonnegative_fields=(),
                                       layer_anomaly=plan).record()
            refined = solve()
            self.assertGreater(refined['field_errors']['enthalpy_j'].get('componentwise_refinements', 0), 0)
            with mock.patch.object(st, 'MAX_REFINEMENTS', 0):
                single = solve()
            lost, project, seen = _q(refined['exact_stocks']['enthalpy_j'][1])-moved, st._project, []

            def once(value):
                if not seen and value == lost:
                    seen.append(value)
                    return 0.
                return project(value)
            with mock.patch.object(st, '_project', once):
                found = solve()
        self.assertTrue(seen)
        self.assertEqual(found['exact_stocks'], single['exact_stocks'])


if __name__ == '__main__':
    unittest.main()
