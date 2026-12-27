"""A committed moving group supplies both stock histories to the next interval."""
from fractions import Fraction as Q
import unittest

from atlas_tectonics._private.integration.coupling import s8_layer
from atlas_tectonics._private.integration.heat import contact_build, contact_history, contact_origins, contact_streams
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q

if __package__:
    from . import test_contact_build as cb
    from .test_contact_origins import _cell
else:
    import test_contact_build as cb
    from test_contact_origins import _cell


class StockHistory(unittest.TestCase):
    def test_committed_origin_and_signed_anomaly_feed_the_next_supply(self):
        graph, exchanges, home, faces = cb.world('trench')
        node = 'finite-stock:basal:b'
        graph['cells'].append(_cell('box', 5, 5, 'collar'))
        graph['native_directed_volumes'] = dict(faces=[dict(face_id='base', side='z0', upper=0)])
        exchanges[-1]['physical_cell_id'] = 'box'
        exchanges.append(dict(exchanges[-1], face_id='back', direction='export'))
        stocks = graph['selected_finite_inventory_volumes']
        stocks[-1].update(start_volume_m3=_enc(5), end_volume_m3=_enc(5),
                          stock_lineage=dict(kind='finite-basal-reservoir', physical_cell_id='block'))
        # The far slabs replace the volume swallowed by the trench.
        lost = {f'L{i}f': v for i, v in enumerate(cb.SWEPT)}
        stocks[-2]['end_volume_m3'] = _enc(_q(stocks[-2]['start_volume_m3'])+sum(cb.SWEPT))
        for row in graph['cells']:
            row['start_volume_m3'] = _enc(_q(row['end_volume_m3'])+lost.get(row['cell_id'], 0))
        trench = contact_build.born(
            cb.boundary('trench', 'left'), dict(L=1000, R=1100), cb.RING,
            new_k=1050, opening=(5900000, 6000000, 100000))
        record = dict(group_id='g', members=['trench'], layers={'trench': trench}, age=0, h_by_cell={},
                      birth_time_s=_enc(0), provenance={}, contacts=[['contact0', 1]])
        state = dict(sources={}, active={'g': record}, retired={})
        index = s8_layer._index_transfers(graph, exchanges)
        plates = contact_origins.plate_birth_map(state['active'])
        origins = contact_origins.step_origins(graph, index, home, None, plate_births=plates,
                                               initial_births={'box': Q(1066), node: Q(1030)})
        streams = contact_streams.extract(graph, index, home, faces, {}, {'box': 0}, Q(100))
        back = 'back', 'box', node
        incoming = {back: Q(-10)}
        basal = contact_streams.aggregate_basal(streams, index, record, {'trench': incoming}, incoming_error_j={})
        walls = dict(m=incoming, basal=basal, I={}, inner_j={'box': Q(5)}, share_bounds_k={'box': (1000, 1100)})
        proof = contact_build.build(record, graph, index, home, faces, None, Q(1000), walls,
                                    births=origins.birth_temperature_k, **cb.ROCK)
        plan = s8_layer.prepare_transport_disposition(
            state, graph, transfer_index=index, proved_transfers_by_pair={'g': proof}, origin_state=origins.history(Q(0)))
        self.assertEqual(plan.active_pairs, ('g',), plan.retired_pairs)

        # Synthetic heat endpoints keep the mixed background fixed across the split.
        fields = plan.group_fields['g']
        capacity = {r['cell_id']: cb.HEAT_CAPACITY*_q(r['end_volume_m3']) for r in graph['cells']}

        def endpoint(field):
            shares = contact_history._nonzero_q(fields[field])
            return [float(cap*origins.birth_temperature_k.get(cell, 0)+shares.get(cell, 0))
                    for cell, cap in capacity.items()]

        values = dict(enthalpy_j=endpoint('Hmid'), capacity_j_k=list(map(float, capacity.values())))
        _, _, finish = contact_history.prepare(plan.post_transport_state, list(capacity), values,
                                               cb.DURATION, cb.CONDUCTIVITY, cb.HEAT_CAPACITY)
        committed = contact_history.committed(finish(endpoint('Hfinal')), plan.disposition_id, 'heat')
        successor = committed['active']['g']
        self.assertEqual(_q(successor['h_by_cell'][node]), -5)

        # Only the isolated box and its reservoir participate in this return.
        base = dict(graph, cells=graph['cells'][-1:], selected_finite_inventory_volumes=stocks[-1:], transfers=[])
        next_index = s8_layer._index_transfers(base, exchanges[-2:])
        next_origins = contact_origins.step_origins(base, next_index, {}, None, plate_births={},
                                                    prior_origins=committed['retained_origins'])
        next_streams = contact_streams.extract(base, next_index, {}, {}, {}, {'box': 0}, Q(100))
        returned = contact_streams.aggregate_basal(next_streams, next_index, successor, {'trench': {back: Q(0)}},
                                                   incoming_error_j={})
        # The two equal volumes reduce their temperature difference by three each time.
        self.assertEqual(next_origins.stock_outlet_k[node], 1046)
        self.assertEqual(returned.outlet_j['base', node, 'box'], Q(-5, 2))
