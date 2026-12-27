"""Directional rock accounting at the collar and the finite base."""
from fractions import Fraction as Q
import unittest

from atlas_tectonics._private.integration.coupling.s8_layer import _index_transfers
from atlas_tectonics._private.integration.heat.contact_layer import HEAT_CAPACITY, Refused
from atlas_tectonics._private.integration.heat.contact_streams import aggregate_basal, extract, mix_basal


class ContactStreams(unittest.TestCase):
    def test_counterflow_and_interior_keep_graph_direction(self):
        wall = dict(face_id='wall', side='x0', upper=0, lower=None)
        inside = dict(face_id='tile', side=None, lower=0, upper=4)
        graph = dict(native_directed_volumes=dict(faces=[wall, inside]), transfers=[
            dict(face_id='arrive', donor='p', receiver='c', volume_m3=Q(1, 3)),
            dict(face_id='leave', donor='c', receiver='p', volume_m3=Q(1, 3)),
            dict(face_id='inner', donor='d', receiver='c', volume_m3=2),
            dict(face_id='other', donor='p', receiver='q', volume_m3=3)],
            selected_face_representatives=[
                dict(face_id='arrive', donor='p', receiver='in'),
                dict(face_id='leave', donor='out', receiver='p'),
                dict(partition_total=True, donor='in', receiver='out', native_face_id='wall')])
        faces = {'a': (None, [('c', -1), ('p', 1)]), 'b': (None, [('p', 1), ('c', -1)]),
                 't': (None, [('d', -1), ('c', 1)])}
        streams = extract(graph, _index_transfers(graph, []), {'p': 'L'}, faces, {}, {'c': 0, 'd': 4}, Q(100))
        come, go, inner = ('arrive', 'p', 'c'), ('leave', 'c', 'p'), ('inner', 'd', 'c')
        self.assertEqual(streams.m, {come: 0, go: 0, inner: 0})
        self.assertEqual(streams.charge_j[come]+streams.charge_j[go], HEAT_CAPACITY*Q(200, 3))
        a, b, t = (streams.ports[k] for k in (come, go, inner))
        self.assertEqual((a.sign, a.port, a.donor, b.sign, b.port), (1, 'in', ('plate', 'L'), -1, 'out'))
        self.assertEqual(a.patches, (('a', -1), ('b', 1)))
        self.assertEqual((t.native, t.sign, t.patches), (inside, -1, (('t', 1),)))

    def test_four_basal_tiles_and_exterior_cut(self):
        collar = {f'c{i}': i for i in range(0, 8, 2)}
        stocks, native, exchanges = [], [], []
        for cell, i in collar.items():
            native.append(dict(face_id=f'b{i}', side='z0', upper=i, lower=None))
            stocks.append(dict(stock_id=f's{i}', stock_kind='reservoir',
                               stock_lineage=dict(kind='finite-basal-reservoir', physical_cell_id=f'block{i}')))
            for direction in ('supply', 'export'):
                exchanges.append(dict(face_id=direction+cell, direction=direction, physical_cell_id=cell,
                                      stock_id=f's{i}', volume_m3=i+1))
        exchanges.append(dict(face_id='cut', direction='supply', physical_cell_id='p', stock_id='s0', volume_m3=6))
        graph = dict(native_directed_volumes=dict(faces=native), selected_finite_inventory_volumes=stocks)
        streams = extract(graph, _index_transfers(graph, exchanges), {'p': 'R'}, {},
                          {('p', 'finite-stock:s0'): 'side'}, collar, Q(100))
        self.assertEqual(len(streams.m), 9)
        for cell, i in collar.items():
            stock = f'finite-stock:s{i}'
            supply, export = ('supply'+cell, stock, cell), ('export'+cell, cell, stock)
            a, b = streams.ports[supply], streams.ports[export]
            self.assertEqual((a.native['face_id'], a.donor, a.sign, b.sign), (f'b{i}', ('reservoir', f'block{i}'), 1, -1))
            self.assertEqual(streams.charge_j[export], HEAT_CAPACITY*100*(i+1))
            self.assertEqual(streams.m[supply], Q(0))
        cut = streams.ports['cut', 'finite-stock:s0', 'p']
        self.assertEqual((cut.native, cut.patches), (None, (('side', -1),)))

    def test_basal_mixes_both_inlets_before_either_outlet(self):
        node, idle, empty = ('finite-stock:'+name for name in ('base', 'idle', 'empty'))
        stocks = [dict(stock_id=name, stock_kind='reservoir', start_volume_m3=volume,
                       stock_lineage=dict(kind='finite-basal-reservoir', physical_cell_id=name))
                  for name, volume in [('base', 4), ('idle', 2), ('empty', 0)]]
        graph = dict(selected_finite_inventory_volumes=stocks,
                     native_directed_volumes=dict(faces=[dict(face_id='base', side='z0', upper=0)]))
        exchanges = [dict(face_id=f, direction=d, physical_cell_id=cell, stock_id='base', volume_m3=v)
                     for f, d, cell, v in [('a', 'supply', 'c', 1), ('b', 'export', 'p', 4),
                                           ('d', 'supply', 'p', 3), ('e', 'export', 'c', 2)]]
        index = _index_transfers(graph, exchanges)
        streams = extract(graph, index, {'p': 'R'}, {}, {}, {'c': 0}, Q(100))
        a, d = ('a', node, 'c'), ('d', node, 'p')
        b, e = ('b', 'p', node), ('e', 'c', node)
        held = {node: Q(20), idle: Q(-8), empty: Q(0)}
        charges = dict(held_error_j={node: Q(3), idle: Q(1)}, incoming_error_j={b: Q(2), e: Q(1)})
        result = mix_basal(streams, index, held, {b: Q(-52), e: Q(7)}, mixing_error_j={a: Q(9)}, **charges)
        # -25 J in 10 m3, with 6 J total absolute uncertainty despite opposing signs.
        self.assertEqual(result.outlet_j, {a: Q(-5, 2), d: Q(-15, 2)})
        self.assertEqual(result.retained_j, {node: Q(-15), idle: Q(-8)})
        self.assertEqual(result.outlet_error_j, {a: Q(3, 5), d: Q(9, 5)})
        self.assertEqual(result.retained_error_j, {node: Q(18, 5), idle: Q(1)})
        self.assertEqual(result.mixing_error_j, {a: Q(9), d: None, node: None, idle: 0})
        with self.assertRaisesRegex(Refused, 'missing basal anomaly'):
            mix_basal(streams, index, {node: Q(20)}, {b: Q(-52), e: Q(7)}, **charges)
        with self.assertRaisesRegex(Refused, 'missing incoming'):
            mix_basal(streams, index, held, {b: Q(-52)}, **charges)

    def test_initially_empty_base_drains_with_uncertain_input(self):
        stock = dict(stock_id='base', stock_kind='reservoir', start_volume_m3=0,
                     stock_lineage=dict(kind='finite-basal-reservoir', physical_cell_id='block'))
        graph = dict(selected_finite_inventory_volumes=[stock],
                     native_directed_volumes=dict(faces=[dict(face_id='base', side='z0', upper=0)]))
        exchanges = [dict(face_id=d, direction=d, physical_cell_id='c', stock_id='base', volume_m3=3)
                     for d in ('supply', 'export')]
        index = _index_transfers(graph, exchanges)
        streams = extract(graph, index, {}, {}, {}, {'c': 0}, Q(100))
        node = 'finite-stock:base'
        inputs = dict(incoming_j={('export', 'c', node): Q(-11)}, held_error_j={}, incoming_error_j={})
        result = mix_basal(streams, index, {}, **inputs)
        self.assertEqual(result.outlet_j, {('supply', node, 'c'): Q(-11)})
        self.assertIsNone(result.outlet_error_j['supply', node, 'c'])
        self.assertEqual(result.retained_j, {node: Q(0)})
        self.assertEqual(result.retained_error_j, {node: Q(0)})
        with self.assertRaisesRegex(Refused, 'empty stock'):
            mix_basal(streams, index, {node: Q(5)}, **inputs)

    def test_cancelling_lineages_survive_the_accepted_interval(self):
        stock = dict(stock_id='base', stock_kind='reservoir', start_volume_m3=2,
                     stock_lineage=dict(kind='finite-basal-reservoir', physical_cell_id='block'))
        graph = dict(selected_finite_inventory_volumes=[stock],
                     native_directed_volumes=dict(faces=[dict(face_id='base', side='z0', upper=0)]))
        exchanges = [dict(face_id=d, direction=d, physical_cell_id='c', stock_id='base', volume_m3=2)
                     for d in ('supply', 'export')]
        index = _index_transfers(graph, exchanges)
        streams = extract(graph, index, {}, {}, {}, {'c': 0}, Q(100))
        node = 'finite-stock:base'
        sent, received = ('supply', node, 'c'), ('export', 'c', node)
        errors = {'left': {received: Q(2)}, 'right': {received: Q(4)}}
        timing = {'left': {node: Q(6), sent: Q(1)}, 'right': {sent: Q(2)}}
        first = aggregate_basal(streams, index, dict(age=0), {'left': {received: Q(8)}, 'right': {received: Q(-8)}},
                                incoming_error_j=errors, mixing_error_j=timing)
        self.assertEqual((first.outlet_j, first.retained_j), ({sent: 0}, {node: 0}))
        self.assertEqual((first.outlet_error_j, first.mixing_error_j), ({sent: 3}, {sent: 3, node: None}))
        group = dict(age=1, basal_by_lineage=first.basal_by_lineage)
        incoming = {'left': {received: Q(0)}, 'right': {received: Q(-4)}}
        second = aggregate_basal(streams, index, group, incoming, incoming_error_j=errors, mixing_error_j=timing)
        self.assertEqual((second.outlet_j, second.retained_j), ({sent: -2}, {node: -2}))
        self.assertEqual(second.by_lineage['left'].outlet_j[sent], 2)
        self.assertEqual(second.outlet_error_j[sent], Q(9, 2))
        self.assertEqual(second.by_lineage['left'].mixing_error_j[sent], 4)
        self.assertIsNone(second.mixing_error_j[sent])
        with self.assertRaisesRegex(Refused, 'missing basal anomaly lineage'):
            aggregate_basal(streams, index, dict(age=1), incoming, incoming_error_j=errors)
        with self.assertRaisesRegex(Refused, 'missing basal anomaly lineage'):
            aggregate_basal(streams, index, group, {'left': incoming['left'], 'new': incoming['right']},
                            incoming_error_j=errors)

        idle_index = _index_transfers(graph, [])
        idle = extract(graph, idle_index, {}, {}, {}, {'c': 0}, Q(100))
        kept = aggregate_basal(idle, idle_index, group, {'left': {}, 'right': {}}, incoming_error_j={})
        self.assertEqual(kept.by_lineage['left'].mixing_error_j[node], 6)
        self.assertIsNone(kept.by_lineage['right'].mixing_error_j[node])
        self.assertEqual(kept.basal_by_lineage, first.basal_by_lineage)
