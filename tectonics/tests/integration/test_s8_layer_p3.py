"""Focused P3 v1 (g = 0) tests for S8 thin-front disposition and transport separation."""
from contextlib import nullcontext
import copy
from fractions import Fraction as Q
import math
from types import MappingProxyType, SimpleNamespace
import sys
import unittest
from unittest import mock
import weakref

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.coupling.spatial_ale import _stock_physical_key
from atlas_tectonics.integration.coupling.spatial_reservoir import PreparedFiniteStocks
from atlas_tectonics.integration.coupling.spatial_transport import PreparedSpatialTransport
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q
from atlas_tectonics.integration.resources import canonical_json as _json


def _s8():
    from atlas_tectonics._private.integration.coupling import s8_layer
    return s8_layer


def _pair_dict(
    pair_id='p0',
    *,
    face_id='face-contact',
    row_L='L0',
    row_R='R0',
    age=1,
    birth_time_s=Q(0),
    h_by_cell=None,
    provenance=None,
    contact=None,
    cells_L=None,
    cells_R=None,
    **extra,
):
    rec = dict(
        row_L=row_L,
        row_R=row_R,
        birth_time_s=_enc(birth_time_s),
        age=age,
        h_by_cell={k: _enc(v) for k, v in (h_by_cell or {}).items()},
        provenance={'face_id': face_id} if provenance is None else copy.deepcopy(provenance),
        contact=[face_id, 1] if contact is None else contact,
    )
    if cells_L is not None:
        rec['cells_L'] = [[c, _enc(e), nf, s] for c, e, nf, s in cells_L]
    if cells_R is not None:
        rec['cells_R'] = [[c, _enc(e), nf, s] for c, e, nf, s in cells_R]
    rec.update(extra)
    return pair_id, rec


def _state_dict(pairs, *, sources=None, retired=None, **extra):
    out = dict(
        sources={} if sources is None else dict(sources),
        active=dict(pairs),
        retired={} if retired is None else dict(retired),
    )
    out.update(extra)
    return out


def _graph(cell_vols, transfers):
    return dict(
        cells=[
            dict(cell_id=cid, kind='collar', index=idx,
                 start_volume_m3=_enc(Q(vs)), end_volume_m3=_enc(Q(ve)))
            for idx, (cid, vs, ve) in enumerate(cell_vols)
        ],
        transfers=[
            dict(face_id=fid, donor=d, receiver=r, volume_m3=_enc(Q(v)))
            for fid, d, r, v in transfers
        ],
    )


def _post(rec, h_by_cell, **extra):
    out = copy.deepcopy(rec)
    out['h_by_cell'] = dict(h_by_cell)
    out.update(extra)
    return out


def _with_stocks(geom, *rows):
    return dict(geom, selected_finite_inventory_volumes=[
        dict(cell_id=f'finite-stock:{sid}', stock_id=sid, stock_kind=kind,
             **({} if vol is None else {'start_volume_m3': _enc(vol)}))
        for sid, kind, vol in rows
    ])


class TestP3DispositionAndContracts(unittest.TestCase):
    def test_foldback_sibling_keeps_face_closed_and_non_mutating(self):
        s8 = _s8()
        h_a, h_b, m_b = Q(1000), Q(2000), Q(700)
        _, pair_a = _pair_dict('pair-a', face_id='face-shared', row_L='A0', row_R='A1', h_by_cell={'A1': h_a})
        _, pair_b = _pair_dict('pair-b', face_id='face-shared', row_L='B0', row_R='B1', h_by_cell={'B1': h_b})
        state = _state_dict([('pair-a', pair_a), ('pair-b', pair_b)], sources={'s0': {'flat': True}})
        geom = _graph(
            [('A0', 10, 10), ('A1', 10, 9), ('A2', 10, 11),
             ('B0', 10, 10), ('B1', 10, 9), ('B2', 10, 11)],
            [('fa', 'A1', 'A2', 1), ('fb', 'B1', 'B2', 1)],
        )
        proved = {
            'pair-a': dict(post_record=_post(pair_a, {'A1': Q(500), 'A2': Q(500)}),
                           transfer_anomaly_j={('fa', 'A1', 'A2'): Q(500)}),
            'pair-b': dict(post_record=_post(pair_b, {'B1': h_b - m_b, 'B2': m_b}),
                           transfer_anomaly_j={('fb', 'B1', 'B2'): m_b}),
        }
        triggers = {'pair-a': ['collar_in_reach']}
        before = copy.deepcopy((state, geom, proved, triggers))

        plan = s8.prepare_transport_disposition(
            state, geom, method='implicit-upwind', parent_state_id='st-0',
            proved_transfers_by_pair=proved, triggers_by_pair=triggers,
        )
        self.assertEqual((state, geom, proved, triggers), before)
        self.assertEqual(plan.active_pairs, ('pair-b',))
        self.assertEqual(plan.closed_faces, ('face-shared',))
        self.assertEqual(len(plan.retired_pairs), 1)
        self.assertEqual(plan.retired_pairs[0]['pair_id'], 'pair-a')
        self.assertEqual(plan.retired_pairs[0]['status'], 'UNRESOLVED')
        self.assertEqual(plan.retired_pairs[0]['row_L'], 'A0')
        self.assertEqual(plan.retired_pairs[0]['row_R'], 'A1')
        self.assertEqual(_q(plan.retired_pairs[0]['birth_time_s']), Q(0))
        self.assertEqual(plan.cell_anomaly_j, {'B1': h_b})
        self.assertEqual(plan.transfer_anomaly_j, {('fb', 'B1', 'B2'): m_b})
        self.assertNotIn('prior_h_by_sink', plan.post_transport_state)
        self.assertIn('pair-a', plan.post_transport_state['retired'])
        self.assertNotIn('pair-a', plan.post_transport_state['active'])
        self.assertIn('pair-b', plan.post_transport_state['active'])

        plan_all_off = s8.prepare_transport_disposition(
            state, geom, method='implicit-upwind', parent_state_id='st-0',
            proved_transfers_by_pair=proved,
            triggers_by_pair={'pair-a': ['collar_in_reach'], 'pair-b': ['basal_in_reach']},
        )
        self.assertEqual(plan_all_off.active_pairs, ())
        self.assertEqual(plan_all_off.closed_faces, ())
        self.assertEqual(plan_all_off.cell_anomaly_j, {})
        self.assertEqual(plan_all_off.transfer_anomaly_j, {})

    def test_post_record_roundtrip_preserves_complete_pair_layout(self):
        s8 = _s8()
        _, initial_rec = _pair_dict(
            'p0', face_id='f0', row_L='L0', row_R='A',
            h_by_cell={'A': Q(100)},
            cells_L=(('L0', Q(10), None, 1),),
            cells_R=(('A', Q(10), None, 1),),
            cell_shares={'A': _enc(Q(1))},
            elements=[['custom', 1]],
            extra_meta={'tag': 'before'},
        )
        state = _state_dict([('p0', initial_rec)], prior_h_by_sink={'legacy': _enc(Q(999))})
        geom = _graph([('L0', 10, 10), ('A', 10, 9), ('B', 10, 11)], [('fAB', 'A', 'B', 1)])
        post_rec = copy.deepcopy(initial_rec)
        post_rec['h_by_cell'] = {'A': Q(60), 'B': Q(40)}
        post_rec['contact'] = ['f1', -1]
        post_rec['cells_R'] = [['B', _enc(Q(25)), None, -1]]
        post_rec['cell_shares'] = {'A': _enc(Q(3, 5)), 'B': _enc(Q(2, 5))}
        post_rec['elements'] = [['custom', 2]]
        post_rec['extra_meta'] = {'tag': 'after'}

        plan = s8.prepare_transport_disposition(
            state, geom,
            proved_transfers_by_pair={'p0': dict(
                post_record=post_rec,
                transfer_anomaly_j={('fAB', 'A', 'B'): Q(40)},
            )},
        )
        self.assertEqual(plan.active_pairs, ('p0',))
        # Updated post_record contact face is closed for this step; legacy prior_h_by_sink is dropped.
        self.assertEqual(plan.closed_faces, ('f1',))
        self.assertNotIn('prior_h_by_sink', plan.post_transport_state)
        saved = plan.post_transport_state['active']['p0']
        self.assertEqual(saved['contact'], ['f1', -1])
        self.assertEqual(saved['cells_R'], [['B', _enc(Q(25)), None, -1]])
        self.assertEqual(saved['cell_shares'], {'A': _enc(Q(3, 5)), 'B': _enc(Q(2, 5))})
        self.assertEqual(saved['elements'], [['custom', 2]])
        self.assertEqual(saved['extra_meta'], {'tag': 'after'})
        self.assertEqual(_q(saved['h_by_cell']['A']), Q(60))
        self.assertEqual(_q(saved['h_by_cell']['B']), Q(40))
        # Original caller dict is untouched.
        self.assertEqual(initial_rec['extra_meta'], {'tag': 'before'})
        self.assertIs(type(post_rec['h_by_cell']['A']), Q)

        # Conservation failure on post_record folds back cleanly.
        bad_cons = copy.deepcopy(post_rec)
        bad_cons['h_by_cell'] = {'A': Q(60), 'B': Q(41)}
        p_cons = s8.prepare_transport_disposition(
            state, geom,
            proved_transfers_by_pair={'p0': dict(
                post_record=bad_cons,
                transfer_anomaly_j={('fAB', 'A', 'B'): Q(40)},
            )},
        )
        self.assertEqual(p_cons.active_pairs, ())
        self.assertEqual(p_cons.retired_pairs[0]['reason'], 'conservation_mismatch')

        # Proof omitting post_record (post_h_by_cell shortcut removed) folds back cleanly.
        p_no_rec = s8.prepare_transport_disposition(
            state, geom,
            proved_transfers_by_pair={'p0': dict(
                post_h_by_cell={'A': Q(60), 'B': Q(40)},
                transfer_anomaly_j={('fAB', 'A', 'B'): Q(40)},
            )},
        )
        self.assertEqual(p_no_rec.active_pairs, ())
        self.assertEqual(p_no_rec.retired_pairs[0]['reason'], 'invalid_proved_transfers')

        # Untouched active pair also preserves custom fields verbatim without reach checks.
        iso_geom = _graph([('L0', 10, 10), ('A', 10, 10)], [])
        p_keep = s8.prepare_transport_disposition(_state_dict([('p0', initial_rec)]), iso_geom)
        self.assertEqual(p_keep.active_pairs, ('p0',))
        self.assertEqual(p_keep.post_transport_state['active']['p0']['cell_shares'], {'A': _enc(Q(1))})
        self.assertEqual(p_keep.post_transport_state['active']['p0']['extra_meta'], {'tag': 'before'})

    def test_missing_contact_and_missing_graph_cell_retire_cleanly(self):
        s8 = _s8()
        geom = _graph([('L0', 10, 10), ('A', 10, 10)], [])
        for label, pair_kw, expected in (
            ('missing_contact', dict(h_by_cell={'A': Q(10)}, contact=None), 'missing_contact'),
            ('missing_h_nonzero', dict(h_by_cell={'GONE': Q(10)}), 'missing_graph_cell'),
            ('missing_h_zero', dict(h_by_cell={'GONE': Q(0)}), 'missing_graph_cell'),
            ('missing_cells_L', dict(h_by_cell={'A': Q(0)}, cells_L=(('GONE', Q(1), None, 1),)), 'missing_graph_cell'),
            ('missing_cells_R', dict(h_by_cell={'A': Q(5)}, cells_R=(('GONE', Q(1), None, 1),)), 'missing_graph_cell'),
            ('missing_cell_shares', dict(h_by_cell={'A': Q(5)}, cell_shares={'GONE': _enc(Q(1))}), 'missing_graph_cell'),
        ):
            _, rec = _pair_dict('p-bad', **pair_kw)
            if label == 'missing_contact':
                rec.pop('contact')
            with self.subTest(label=label):
                plan = s8.prepare_transport_disposition(_state_dict([('p-bad', rec)]), geom)
                self.assertEqual(plan.active_pairs, ())
                self.assertEqual(plan.closed_faces, ())
                self.assertEqual(plan.cell_anomaly_j, {})
                self.assertEqual(plan.retired_pairs[0]['reason'], expected)
                self.assertEqual(plan.retired_pairs[0]['status'], 'UNRESOLVED')

    def test_proved_transfer_validation_ridge_supply_and_stock_kind_authority(self):
        s8 = _s8()
        _, rec = _pair_dict('p0', h_by_cell={'A': Q(100)}, cells_L=(('L0', Q(1), None, 1),),
                            cells_R=(('A', Q(1), None, 1),))
        state = _state_dict([('p0', rec)])
        geom = _graph([('L0', 10, 10), ('A', 10, 9), ('B', 10, 11)], [('fAB', 'A', 'B', 1)])

        # Without proved_transfers_by_pair, any touching graph transfer folds back.
        unproved = s8.prepare_transport_disposition(state, geom)
        self.assertEqual(unproved.active_pairs, ())
        self.assertEqual(unproved.retired_pairs[0]['reason'], 'unproved_graph_transfer')

        # Valid proved transfer commits and conserves H_0 - H_1 == div M.
        ok = s8.prepare_transport_disposition(
            state, geom,
            proved_transfers_by_pair={'p0': dict(
                post_record=_post(rec, {'A': Q(60), 'B': Q(40)}),
                transfer_anomaly_j={('fAB', 'A', 'B'): Q(40)},
            )},
        )
        self.assertEqual(ok.active_pairs, ('p0',))
        self.assertEqual(ok.transfer_anomaly_j, {('fAB', 'A', 'B'): Q(40)})
        self.assertEqual(_q(ok.post_transport_state['active']['p0']['h_by_cell']['A']), Q(60))
        self.assertEqual(_q(ok.post_transport_state['active']['p0']['h_by_cell']['B']), Q(40))

        # Zero-M finite-stock ridge donor is accepted; nonzero-M folds back.
        ridge_geom = _graph([('L0', 10, 10), ('A', 10, 11), ('finite-stock:ridge', 1, 0)],
                            [('fS', 'finite-stock:ridge', 'A', 1)])
        ridge_ok = s8.prepare_transport_disposition(
            state, ridge_geom,
            proved_transfers_by_pair={'p0': dict(
                post_record=_post(rec, {'A': Q(100)}),
                transfer_anomaly_j={('fS', 'finite-stock:ridge', 'A'): Q(0)},
            )},
        )
        self.assertEqual(ridge_ok.active_pairs, ('p0',))
        self.assertEqual(ridge_ok.transfer_anomaly_j, {('fS', 'finite-stock:ridge', 'A'): Q(0)})

        # Bare stock_id donor declared in selected_finite_inventory_volumes follows the same zero-M rule.
        bare_geom = _with_stocks(
            _graph([('L0', 10, 10), ('A', 10, 11), ('ridge', 1, 0)], [('fS', 'ridge', 'A', 1)]),
            ('ridge', 'reservoir', None),
        )
        bare_ok = s8.prepare_transport_disposition(
            state, bare_geom,
            proved_transfers_by_pair={'p0': dict(
                post_record=_post(rec, {'A': Q(100)}),
                transfer_anomaly_j={('fS', 'ridge', 'A'): Q(0)},
            )},
        )
        self.assertEqual(bare_ok.active_pairs, ('p0',))

        # Zero-M transfers into a reservoir stock or downstream cell neither reject nor cascade.
        zm_geom = _with_stocks(
            _graph([('L0', 10, 10), ('A', 10, 9), ('B', 10, 10), ('C', 10, 11), ('finite-stock:res', 1, 1)],
                   [('fAR', 'A', 'finite-stock:res', 1), ('fRC', 'finite-stock:res', 'C', 1),
                    ('fAB', 'A', 'B', 1), ('fBC', 'B', 'C', 1)]),
            ('res', 'reservoir', None),
        )
        zm_ok = s8.prepare_transport_disposition(
            state, zm_geom,
            proved_transfers_by_pair={'p0': dict(
                post_record=_post(rec, {'A': Q(100)}),
                transfer_anomaly_j={('fAR', 'A', 'finite-stock:res'): Q(0), ('fAB', 'A', 'B'): Q(0)},
            )},
        )
        self.assertEqual(zm_ok.active_pairs, ('p0',))

        dup_geom = _graph([('L0', 10, 10), ('A', 10, 8), ('B', 10, 12)],
                          [('fAB', 'A', 'B', 1), ('fAB', 'A', 'B', 1)])
        hop_geom = _graph([('L0', 10, 10), ('A', 10, 9), ('B', 10, 10), ('C', 10, 11)],
                          [('fAB', 'A', 'B', 1), ('fBC', 'B', 'C', 1)])
        sink_geom = _graph([('L0', 10, 10), ('A', 10, 9), ('finite-stock:res', 0, 1)],
                           [('fR', 'A', 'finite-stock:res', 1)])
        for label, g, proved, expected in (
            ('conservation_mismatch', geom,
             dict(post_record=_post(rec, {'A': Q(60), 'B': Q(41)}), transfer_anomaly_j={('fAB', 'A', 'B'): Q(40)}),
             'conservation_mismatch'),
            ('phantom_transfer', geom,
             dict(post_record=_post(rec, {'A': Q(60), 'B': Q(40)}),
                  transfer_anomaly_j={('f-phantom', 'A', 'B'): Q(40)}),
             'phantom_transfer'),
            ('duplicate_transfer_key', dup_geom,
             dict(post_record=_post(rec, {'A': Q(60), 'B': Q(40)}), transfer_anomaly_j={('fAB', 'A', 'B'): Q(40)}),
             'duplicate_transfer_key'),
            ('downstream_hop_on_receiver', hop_geom,
             dict(post_record=_post(rec, {'A': Q(60), 'B': Q(40)}), transfer_anomaly_j={('fAB', 'A', 'B'): Q(40)}),
             'unproved_graph_transfer'),
            ('finite_stock_donor_nonzero', ridge_geom,
             dict(post_record=_post(rec, {'A': Q(110)}), transfer_anomaly_j={('fS', 'finite-stock:ridge', 'A'): Q(10)}),
             'finite_stock_donor'),
            ('bare_stock_donor_nonzero', bare_geom,
             dict(post_record=_post(rec, {'A': Q(105)}), transfer_anomaly_j={('fS', 'ridge', 'A'): Q(5)}),
             'finite_stock_donor'),
            ('unclassified_finite_stock', sink_geom,
             dict(post_record=_post(rec, {'A': Q(60)}), transfer_anomaly_j={('fR', 'A', 'finite-stock:res'): Q(40)}),
             'unclassified_finite_stock'),
            ('entry_stock_kinds_ignored', sink_geom,
             dict(post_record=_post(rec, {'A': Q(60)}), transfer_anomaly_j={('fR', 'A', 'finite-stock:res'): Q(40)},
                  stock_kinds={'res': 'sink'}),
             'unclassified_finite_stock'),
            ('reservoir_receiver', _with_stocks(sink_geom, ('res', 'reservoir', None)),
             dict(post_record=_post(rec, {'A': Q(60)}), transfer_anomaly_j={('fR', 'A', 'finite-stock:res'): Q(40)}),
             'unsupported_stock_kind:reservoir'),
            ('non_dict_post_record', geom,
             dict(post_record=[], transfer_anomaly_j={}),
             'invalid_proved_transfers'),
        ):
            with self.subTest(label=label):
                plan = s8.prepare_transport_disposition(
                    state, g, proved_transfers_by_pair={'p0': proved},
                )
                self.assertEqual(plan.active_pairs, ())
                self.assertEqual(plan.closed_faces, ())
                self.assertEqual(plan.retired_pairs[0]['reason'], expected)

        # Geometry-declared stock_kind='sink' succeeds without any per-entry override.
        same_sink = s8.prepare_transport_disposition(
            state, _with_stocks(sink_geom, ('res', 'sink', None)),
            proved_transfers_by_pair={'p0': dict(
                post_record=_post(rec, {'A': Q(60)}),
                transfer_anomaly_j={('fR', 'A', 'finite-stock:res'): Q(40)},
            )},
        )
        self.assertEqual(same_sink.active_pairs, ('p0',))

    def test_disposition_id_binds_cell_and_transfer_anomalies(self):
        s8 = _s8()
        _, rec = _pair_dict('p0', h_by_cell={'A': Q(100)}, cells_L=(('L0', Q(1), None, 1),),
                            cells_R=(('A', Q(1), None, 1),))
        state = _state_dict([('p0', rec)])
        geom = _graph([('L0', 10, 10), ('A', 10, 9), ('B', 10, 11)], [('fAB', 'A', 'B', 1)])
        p1 = s8.prepare_transport_disposition(
            state, geom,
            proved_transfers_by_pair={'p0': dict(post_record=_post(rec, {'A': Q(60), 'B': Q(40)}),
                                                 transfer_anomaly_j={('fAB', 'A', 'B'): Q(40)})},
        )
        d_base = s8._make_disposition_id(
            parent_state_id='s0', method='implicit-upwind', field_name='enthalpy_j',
            active_pairs=p1.active_pairs, retired_pairs=p1.retired_pairs, closed_faces=p1.closed_faces,
            cell_anomaly_j={'A': Q(100)}, transfer_anomaly_j={('fAB', 'A', 'B'): Q(40)},
            post_transport_state=p1.post_transport_state,
        )
        d_cell = s8._make_disposition_id(
            parent_state_id='s0', method='implicit-upwind', field_name='enthalpy_j',
            active_pairs=p1.active_pairs, retired_pairs=p1.retired_pairs, closed_faces=p1.closed_faces,
            cell_anomaly_j={'A': Q(99)}, transfer_anomaly_j={('fAB', 'A', 'B'): Q(40)},
            post_transport_state=p1.post_transport_state,
        )
        d_tr = s8._make_disposition_id(
            parent_state_id='s0', method='implicit-upwind', field_name='enthalpy_j',
            active_pairs=p1.active_pairs, retired_pairs=p1.retired_pairs, closed_faces=p1.closed_faces,
            cell_anomaly_j={'A': Q(100)}, transfer_anomaly_j={('fAB', 'A', 'B'): Q(39)},
            post_transport_state=p1.post_transport_state,
        )
        self.assertNotEqual(d_base, d_cell)
        self.assertNotEqual(d_base, d_tr)

    def test_finite_exchanges_sink_export_and_legacy_prior_h_ignored(self):
        s8 = _s8()
        _, rec = _pair_dict('p0', h_by_cell={'A': Q(100)}, cells_L=(('L0', Q(1), None, 1),),
                            cells_R=(('A', Q(1), None, 1),))
        state = _state_dict([('p0', rec)], prior_h_by_sink={'trench': _enc(Q(15))})
        unaug = _graph([('L0', 10, 10), ('A', 10, 9)], [])
        exch_export = [dict(stock_id='trench', physical_cell_id='A', direction='export',
                            face_id='f-tr', volume_m3=_enc(Q(1)))]

        # Unproved export folds back and legacy prior_h_by_sink is neither merged nor persisted.
        plan = s8.prepare_transport_disposition(state, unaug, finite_exchanges=exch_export)
        self.assertEqual(plan.active_pairs, ())
        self.assertEqual(plan.retired_pairs[0]['reason'], 'unproved_graph_transfer')
        self.assertEqual(plan.cell_anomaly_j, {})
        self.assertNotIn('prior_h_by_sink', plan.post_transport_state)

        # selected_finite_inventory_volumes supplies stock_kind and start_volume_m3 with zero caller kwargs.
        meta_graph = dict(unaug, selected_finite_inventory_volumes=[
            dict(cell_id='finite-stock:trench', stock_id='trench', stock_kind='sink', start_volume_m3=_enc(Q(0))),
        ])
        proved_sink = s8.prepare_transport_disposition(
            state, meta_graph, finite_exchanges=exch_export,
            proved_transfers_by_pair={'p0': dict(
                post_record=_post(rec, {'A': Q(60)}),
                transfer_anomaly_j={('f-tr', 'A', 'finite-stock:trench'): Q(40)},
            )},
        )
        self.assertEqual(proved_sink.active_pairs, ('p0',))
        self.assertEqual(proved_sink.cell_anomaly_j, {'A': Q(100)})
        self.assertEqual(proved_sink.transfer_anomaly_j, {('f-tr', 'A', 'finite-stock:trench'): Q(40)})
        self.assertNotIn('prior_h_by_sink', proved_sink.post_transport_state)

        p_imp = s8.prepare_transport_disposition(
            state, unaug,
            finite_exchanges=[dict(stock_id='src', physical_cell_id='A', direction='supply',
                                   face_id='f-in', volume_m3=_enc(Q(1)))],
        )
        self.assertEqual(p_imp.active_pairs, ())
        self.assertEqual(p_imp.retired_pairs[0]['reason'], 'unproved_graph_transfer')

        # Tombstone-only state skips transfer indexing completely.
        tomb_state = _state_dict([], retired={'p-old': dict(pair_id='p-old', reason='missing_contact')})
        with mock.patch.object(s8, '_index_transfers', side_effect=AssertionError('must not index')):
            tomb_plan = s8.prepare_transport_disposition(tomb_state, unaug, finite_exchanges=exch_export)
        self.assertEqual(tomb_plan.active_pairs, ())
        self.assertEqual(len(tomb_plan.retired_pairs), 1)
        self.assertNotIn('prior_h_by_sink', tomb_plan.post_transport_state)

        # Unproved path skips transfer and stock volume Fraction parsing and proof tables.
        raw_vol_geom = dict(
            cells=[dict(cell_id='L0'), dict(cell_id='A')],
            transfers=[dict(face_id='f-tr', donor='A', receiver='B', volume_m3='unparsed-vol')],
            selected_finite_inventory_volumes=[
                dict(stock_id='trench', stock_kind='sink', start_volume_m3='unparsed-vol'),
            ],
        )
        raw_exch = [dict(stock_id='trench', physical_cell_id='A', direction='export',
                         face_id='f-fx', volume_m3='unparsed-vol')]
        g_cells, g_kinds, g_vols, g_inc, g_valid, g_dup = s8._index_transfers(
            raw_vol_geom, raw_exch, need_proofs=False)
        self.assertEqual(g_cells, {'L0', 'A', 'finite-stock:trench'})
        self.assertEqual((g_kinds, g_vols, g_valid, g_dup), ({}, {}, {}, set()))
        self.assertIn('A', g_inc)
        unparsed_plan = s8.prepare_transport_disposition(state, raw_vol_geom, finite_exchanges=raw_exch)
        self.assertEqual(unparsed_plan.active_pairs, ())
        self.assertEqual(unparsed_plan.retired_pairs[0]['reason'], 'unproved_graph_transfer')

    def test_regional_workflow_gating_lifetime_and_finite_exchanges(self):
        from atlas_tectonics.integration.coupling import regional_workflow as rw
        s8 = _s8()
        state_rec = _state_dict(
            [_pair_dict('p0', h_by_cell={'R0': Q(10)},
                        cells_L=(('L0', Q(1), None, 1),), cells_R=(('R0', Q(1), None, 1),))],
            prior_h_by_sink={'trench': _enc(Q(12))},
        )
        geom = _graph([('L0', 4, 4), ('R0', 4, 3)], [])
        exch = [dict(stock_id='trench', physical_cell_id='R0', direction='export',
                     face_id='f-tr', volume_m3=_enc(Q(1)))]

        class _OwnedRecord:
            def __init__(self, data):
                self._data = data

            def get(self, key, default=None):
                return self._data.get(key, default)

        def run(layer_mode, logical_data, finite_exchanges=None):
            calls = []
            holder = {'state_ref': None, 'graph_ref': None}
            wf = object.__new__(rw.CollarWorkflow)
            wf._head = {'key': 'h0', 'sequence': 0}
            wf._state = SimpleNamespace(result_id='c0')
            wf._exterior_state = SimpleNamespace(state_id='ext0', _record=logical_data)
            wf._store = object()
            defn = {'method': 'implicit-upwind'}
            if layer_mode:
                defn['s8-layer-v1'] = True

            def make_record(_state):
                obj = _OwnedRecord(logical_data)
                holder['state_ref'] = weakref.ref(obj)
                return obj

            def access_graph(_g, scope=None):
                obj = _OwnedRecord(geom)
                holder['graph_ref'] = weakref.ref(obj)
                return nullcontext(obj)

            def fake_transport(ext_state, src, g, **kwargs):
                s_alive = holder['state_ref'] is not None and holder['state_ref']() is not None
                g_alive = holder['graph_ref'] is not None and holder['graph_ref']() is not None
                calls.append(('transport', set(kwargs), kwargs.get('layer_plan'), s_alive, g_alive))
                return SimpleNamespace(result='tr', finite_proposal=None)

            wf._exterior_owner = SimpleNamespace(
                _definition=defn, _heat_label='other', transport=fake_transport,
                heat=lambda *a, **kw: 'heat', finish=lambda *a, **kw: 'ext1',
            )
            wf._collar = SimpleNamespace(
                _check_source_flow_stage=lambda s: None,
                transport_from_spatial=lambda *a, **kw: 'ctr',
                heat_from_spatial=lambda *a, **kw: 'ch',
                endpoint_from_transport=lambda *a, **kw: 'res',
            )
            wf._refresh = lambda: None
            wf._is_spatial = lambda: True
            wf._validate_differential_solution = lambda *a, **kw: geom
            wf._publish = lambda *a, **kw: 'published'
            real_prep = s8.prepare_transport_disposition

            def spy_prep(*args, **kwargs):
                s_alive = holder['state_ref'] is not None and holder['state_ref']() is not None
                g_alive = holder['graph_ref'] is not None and holder['graph_ref']() is not None
                calls.append(('disposition', kwargs.get('finite_exchanges'), None, s_alive, g_alive))
                return real_prep(*args, **kwargs)

            with (
                mock.patch.object(rw._COMPACT_SPATIAL, 'logical_record', side_effect=make_record),
                mock.patch.object(rw._LIVE_SPATIAL, 'shared_read', lambda g: nullcontext()),
                mock.patch.object(rw._LIVE_SPATIAL, 'shared_bytes', lambda g: nullcontext()),
                mock.patch.object(rw._LIVE_SPATIAL, 'record_access', access_graph),
                mock.patch.object(rw._LIVE_SPATIAL, 'release_bounds', lambda b: None),
                mock.patch.object(s8, 'prepare_transport_disposition', spy_prep),
            ):
                out = wf.advance_spatial('src', 'bnds', 'mesh',
                                         differential_interval='iv',
                                         differential_partition='part',
                                         differential_solution='sol',
                                         finite_exchanges=finite_exchanges)
            self.assertEqual(out, 'published')
            return calls

        off_calls = run(False, {s8.STATE_KEY: state_rec})
        self.assertEqual([c[0] for c in off_calls], ['transport'])
        self.assertNotIn('layer_plan', off_calls[0][1])

        empty_calls = run(True, {})
        self.assertEqual([c[0] for c in empty_calls], ['transport'])
        self.assertNotIn('layer_plan', empty_calls[0][1])
        self.assertFalse(empty_calls[0][3])
        self.assertFalse(empty_calls[0][4])

        on_calls = run(True, {s8.STATE_KEY: state_rec})
        self.assertEqual([c[0] for c in on_calls], ['disposition', 'transport'])
        # Both _state_record and _graph_record stay alive across disposition and are released before transport.
        self.assertTrue(on_calls[0][3] and on_calls[0][4])
        self.assertFalse(on_calls[1][3] or on_calls[1][4])
        self.assertEqual(on_calls[1][2].active_pairs, ('p0',))

        fx_calls = run(True, {s8.STATE_KEY: state_rec}, finite_exchanges=exch)
        self.assertEqual(fx_calls[0][1], exch)
        self.assertTrue(fx_calls[0][3] and fx_calls[0][4])
        self.assertFalse(fx_calls[1][3] or fx_calls[1][4])
        self.assertEqual(fx_calls[1][2].active_pairs, ())
        self.assertEqual(fx_calls[1][2].retired_pairs[0]['reason'], 'unproved_graph_transfer')
        self.assertEqual(fx_calls[1][2].cell_anomaly_j, {})
        self.assertNotIn('prior_h_by_sink', fx_calls[1][2].post_transport_state)

        tombstone_rec = _state_dict([], retired={
            'p-old': dict(pair_id='p-old', generation=1, reason='missing_contact', status='UNRESOLVED',
                          row_L='L0', row_R='R0', birth_time_s=_enc(Q(0)), provenance={}),
        })
        tomb_calls = run(True, {s8.STATE_KEY: tombstone_rec})
        self.assertEqual([c[0] for c in tomb_calls], ['disposition', 'transport'])
        self.assertTrue(tomb_calls[0][3] and tomb_calls[0][4])
        self.assertFalse(tomb_calls[1][3] or tomb_calls[1][4])
        self.assertEqual(tomb_calls[1][2].active_pairs, ())
        self.assertEqual(len(tomb_calls[1][2].retired_pairs), 1)

    def test_layer_plan_width_scales_linearly(self):
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        s8 = _s8()
        bad_types = (set, frozenset, MappingProxyType)

        def _assert_walkable(value):
            kind = type(value)
            self.assertNotIn(kind, bad_types)
            if kind is dict:
                for k, v in value.items():
                    _assert_walkable(k)
                    _assert_walkable(v)
            elif kind in (list, tuple):
                for item in value:
                    _assert_walkable(item)
            elif kind not in (str, int, bool, type(None), Q):
                self.assertTrue(hasattr(value, 'numerator') and hasattr(value, 'denominator'),
                                f'unexpected non-walked type in LayerTransportPlan: {kind}')

        def _build(n_active, n_retired):
            pairs, cells, transfers, proved = [], [], [], {}
            for i in range(n_active):
                l_id, r_id, dst_id, fid = f'L{i}', f'R{i}', f'D{i}', f'f{i}'
                pid, rec = _pair_dict(f'p{i}', face_id=f'fc{i}', row_L=l_id, row_R=r_id,
                                      h_by_cell={r_id: Q(1000 + i)})
                pairs.append((pid, rec))
                cells.extend([(l_id, 10, 10), (r_id, 10, 9), (dst_id, 10, 11)])
                transfers.append((fid, r_id, dst_id, 1))
                proved[pid] = dict(post_record=_post(rec, {r_id: Q(600 + i), dst_id: Q(400)}),
                                   transfer_anomaly_j={(fid, r_id, dst_id): Q(400)})
            retired = {
                f'old{j}': dict(pair_id=f'old{j}', generation=1, reason='missing_contact',
                                status='UNRESOLVED', row_L=f'OL{j}', row_R=f'OR{j}',
                                birth_time_s=_enc(Q(0)), provenance={'face_id': f'of{j}'})
                for j in range(n_retired)
            }
            return s8.prepare_transport_disposition(
                _state_dict(pairs, retired=retired), _graph(cells, transfers),
                proved_transfers_by_pair=proved,
            )

        small = _build(1, 0)
        large = _build(16, 4)
        for plan in (small, large):
            payload = (plan.post_transport_state, plan.cell_anomaly_j,
                       plan.transfer_anomaly_j, plan.active_pairs, plan.closed_faces)
            _assert_walkable(payload)
        w_small = _width((small.post_transport_state, small.cell_anomaly_j,
                          small.transfer_anomaly_j, small.active_pairs, small.closed_faces))
        w_large = _width((large.post_transport_state, large.cell_anomaly_j,
                          large.transfer_anomaly_j, large.active_pairs, large.closed_faces))
        self.assertGreater(w_small, 64)
        self.assertGreater(w_large, 12 * w_small)
        self.assertEqual(
            w_large,
            64 + sum(_width(part) for part in (
                large.post_transport_state, large.cell_anomaly_j,
                large.transfer_anomaly_j, large.active_pairs, large.closed_faces,
            )),
        )

    def test_regional_workflow_unresolved_retry_and_guard(self):
        from atlas_tectonics._private.integration.heat import contact_history, joined_consumer as JOINED
        from atlas_tectonics.integration.coupling import regional_workflow as rw
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        from atlas_tectonics.integration.resources import CancelledError
        s8 = _s8()
        state_rec = _state_dict([
            _pair_dict('p1', face_id='f1', row_L='L1', row_R='R1', h_by_cell={'R1': Q(10)},
                       cells_L=(('L1', Q(1), None, 1),), cells_R=(('R1', Q(1), None, 1),)),
            _pair_dict('p2', face_id='f2', row_L='L2', row_R='R2', h_by_cell={'R2': Q(20)},
                       cells_L=(('L2', Q(1), None, 1),), cells_R=(('R2', Q(1), None, 1),)),
        ])
        state_snapshot = copy.deepcopy(state_rec)
        geom = _graph([('L1', 4, 4), ('R1', 4, 4), ('L2', 4, 4), ('R2', 4, 4)], [])

        class _OwnedRecord:
            def __init__(self, data):
                self._data = data

            def get(self, key, default=None):
                return self._data.get(key, default)

        def run_case(outcomes, *, layer_mode=True, private_heat=True,
                     budget=None, meter_failure=False, graph=None,
                     finite_exchanges=None, method='implicit-upwind',
                     cancel_on_fail=False):
            active_geom = geom if graph is None else graph
            events, plans, state_refs, graph_refs, step_refs = [], [], [], [], []
            idx = {'n': 0}
            cancel_flag = {'on': False}
            seen_meter = []
            ext_state = SimpleNamespace(state_id='ext0')
            wf = object.__new__(rw.CollarWorkflow)
            wf._head = {'key': 'h0', 'sequence': 0}
            wf._state = SimpleNamespace(result_id='c0')
            wf._exterior_state = ext_state
            wf._store = object()
            defn = {'method': method, **({'s8-layer-v1': True} if layer_mode else {})}

            class _Step:
                def __init__(self, lease=None):
                    self.result = 'tr'
                    self.finite_proposal = None
                    if lease is not None:
                        lease.__enter__()
                        self._release_lease = weakref.finalize(self, lease.__exit__, None, None, None)

            def make_record(_state):
                obj = _OwnedRecord({s8.STATE_KEY: state_rec})
                state_refs.append(weakref.ref(obj))
                return obj

            def access_graph(_g, scope=None):
                obj = _OwnedRecord(active_geom)
                graph_refs.append(weakref.ref(obj))
                return nullcontext(obj)

            def fake_transport(es, src, g, **kwargs):
                self.assertIs(es, ext_state)
                self.assertTrue(all(ref() is None for ref in state_refs))
                self.assertTrue(all(ref() is None for ref in graph_refs))
                lp = kwargs.get('layer_plan')
                if budget is not None:
                    self.assertTrue(all(ref() is None for ref in step_refs))
                    reasons = {p: r for _, e in outcomes[:idx['n']] for p, r in e.reasons.items()}
                    plan_bytes = _width((lp.post_transport_state, lp.cell_anomaly_j, lp.transfer_anomaly_j,
                                         lp.active_pairs, lp.closed_faces))
                    self.assertEqual(budget.reserved_bytes, 1024 + plan_bytes + (_width(reasons) if reasons else 0))
                if lp is not None:
                    # A test-owned live plan would keep its reservation across the next attempt.
                    plans.append(lp if budget is None else lp.active_pairs)
                events.append(('transport', None if lp is None else lp.active_pairs))
                if outcomes[idx['n']][0] == 'transport':
                    idx['n'] += 1
                    raise outcomes[idx['n']-1][1]
                before_step = budget.reserved_bytes if budget is not None else None
                st = _Step(budget.reserve(2048, category='step-result') if budget is not None else None)
                st.before_step = before_step
                st.layer_plan = lp
                step_refs.append(weakref.ref(st))
                return st

            def fake_heat(step_arg, *a, **kw):
                stage, err = outcomes[idx['n']]
                events.append(('heat', idx['n']))
                if stage == 'heat':
                    idx['n'] += 1
                    if cancel_on_fail:
                        cancel_flag['on'] = True
                    if meter_failure:
                        from atlas_shared.execution import process_meter
                        from atlas_shared.execution.budgets import _workspace
                        from atlas_tectonics._private.integration.heat import meter_policy
                        baseline = budget.reserved_bytes
                        self.assertEqual(baseline, step_arg.before_step + 2048)
                        meter = process_meter.open(budget, meter_policy.HEAT, name='s8-retry-test')
                        try:
                            with _workspace(budget, 4096, 'heat-trial-scratch'):
                                if meter is not None:
                                    self.assertEqual(meter.side.reserved_bytes, 4096)
                                else:
                                    self.assertEqual(budget.reserved_bytes, baseline + 4096)
                                raise err
                        except BaseException:
                            if meter is not None:
                                meter.fail()
                                side = meter.side.reserved_bytes
                            else:
                                side = budget.reserved_bytes - baseline
                            seen_meter.append(dict(baseline=baseline, side=side, meter=meter))
                            raise
                    raise err
                return 'heat'

            def fake_finish(*a, **kw):
                events.append(('finish', idx['n']))
                idx['n'] += 1
                return 'ext1'

            owner_fields = dict(
                _definition=defn,
                _heat_label=('PRIVATE uniform-k composed physical-face heat; original transported caloric stocks'
                             if private_heat else 'other'),
                transport=fake_transport, heat=fake_heat, finish=fake_finish,
            )
            if budget is not None:
                owner_fields['_budget'] = budget
            wf._exterior_owner = SimpleNamespace(**owner_fields)
            wf._collar = SimpleNamespace(
                _check_source_flow_stage=lambda s: None,
                transport_from_spatial=lambda *a, **kw: 'ctr',
                heat_from_spatial=lambda *a, **kw: 'ch',
                endpoint_from_transport=lambda *a, **kw: 'res',
            )
            wf._refresh = lambda: None
            wf._is_spatial = lambda: True
            wf._validate_differential_solution = lambda *a, **kw: active_geom
            wf._publish = lambda *a, **kw: 'published'
            wf._r3_write_mark = lambda: events.append(('r3_mark', idx['n'])) or {'mark': idx['n']}
            wf._r3_after_heat_checkpoint = lambda m: events.append(('r3_after', m['mark']))

            with (
                mock.patch.object(rw._COMPACT_SPATIAL, 'logical_record', side_effect=make_record),
                mock.patch.object(rw._LIVE_SPATIAL, 'shared_read', lambda g: nullcontext()),
                mock.patch.object(rw._LIVE_SPATIAL, 'shared_bytes', lambda g: nullcontext()),
                mock.patch.object(rw._LIVE_SPATIAL, 'record_access', access_graph),
                mock.patch.object(rw._LIVE_SPATIAL, 'release_bounds', lambda b: None),
                mock.patch.object(JOINED.I, '_target_text', lambda *a: None),
                mock.patch.object(JOINED.I, '_target_provenance', lambda *a: None),
            ):
                out = wf.advance_spatial('src', 'bnds', 'mesh',
                                         differential_interval='iv',
                                         differential_partition='part',
                                         differential_solution='sol',
                                         finite_exchanges=finite_exchanges,
                                         cancel=(lambda: cancel_flag['on']) if cancel_on_fail else None)
            return out, events, plans, wf._exterior_state, step_refs, seen_meter

        # Single-pass Unresolved from heat() folds p1, keeps p2, changes disposition_id and binding hash.
        out1, ev1, plans1, ext1, _, _ = run_case([
            ('heat', contact_history.Unresolved({'p1': ('receiving temperature budget',)})),
            (None, None),
        ])
        self.assertEqual(out1, 'published')
        self.assertIs(ext1.state_id, 'ext0')
        self.assertEqual(state_rec, state_snapshot)
        self.assertEqual([p.active_pairs for p in plans1], [('p1', 'p2'), ('p2',)])
        self.assertNotEqual(plans1[0].disposition_id, plans1[1].disposition_id)
        self.assertNotEqual(_json(plans1[0].binding_record()), _json(plans1[1].binding_record()))
        self.assertEqual(
            {r['pair_id']: r['reason'] for r in plans1[1].retired_pairs},
            {'p1': 'receiving temperature budget'},
        )
        self.assertEqual([e[0] for e in ev1],
                         ['transport', 'r3_mark', 'heat',
                          'transport', 'r3_mark', 'heat', 'r3_after', 'finish'])

        # Cascading two-retry fold-back preserves multi-reason attribution in tombstones.
        out2, ev2, plans2, _, _, _ = run_case([
            ('heat', contact_history.Unresolved({'p1': ('contact heat budget', 'receiving temperature budget at R1')})),
            ('heat', contact_history.Unresolved({'p2': ('receiving temperature budget at R2',)})),
            (None, None),
        ])
        self.assertEqual(out2, 'published')
        self.assertEqual([p.active_pairs for p in plans2], [('p1', 'p2'), ('p2',), ()])
        self.assertEqual(
            {r['pair_id']: r['reason'] for r in plans2[2].retired_pairs},
            {'p1': 'contact heat budget; receiving temperature budget at R1',
             'p2': 'receiving temperature budget at R2'},
        )
        self.assertEqual([e for e in ev2 if e[0] in ('r3_mark', 'r3_after')],
                         [('r3_mark', 0), ('r3_mark', 1), ('r3_mark', 2), ('r3_after', 2)])

        # Infinite-loop guards: unknown pair, already-retired pair, and empty reason tuple re-raise immediately.
        with self.assertRaises(contact_history.Unresolved):
            run_case([('heat', contact_history.Unresolved({'unknown': ('bad',)}))])
        with self.assertRaises(contact_history.Unresolved):
            run_case([('heat', contact_history.Unresolved({'p1': ()}))])
        seen_plans = []
        real_prep = s8.prepare_transport_disposition

        def spy(*a, **kw):
            plan = real_prep(*a, **kw)
            seen_plans.append(plan.active_pairs)
            return plan

        with mock.patch.object(s8, 'prepare_transport_disposition', spy), \
                self.assertRaises(contact_history.Unresolved):
            run_case([
                ('heat', contact_history.Unresolved({'p1': ('first',)})),
                ('heat', contact_history.Unresolved({'p1': ('again',)})),
            ])
        self.assertEqual(seen_plans, [('p1', 'p2'), ('p2',)])

        # Real-booking refusal-and-retry releases preserved workspaces, settles process meter, drops step,
        # books live _s8_triggers across retry, and scales disposition scratch with graph size.
        real_budget = WorkBudget(16 << 30)
        triggers_1 = {'p1': ('contact heat budget',)}
        triggers_2 = {'p2': ('receiving temperature budget at R2',)}
        w_state = _width(state_rec)
        w_trig = _width(triggers_1)
        with real_budget.reserve(1024, category='outer-retained'):
            self.assertEqual(real_budget.reserved_bytes, 1024)
            _, early, retried, _, _, _ = run_case([
                ('transport', contact_history.Unresolved(triggers_1)),
                (None, None),
            ], budget=real_budget)
            self.assertEqual(retried, [('p1', 'p2'), ('p2',)])
            self.assertEqual([e for e in early if e[0] == 'heat'], [('heat', 1)])
            self.assertEqual(real_budget.reserved_bytes, 1024)
            prep_reserved = []

            def spy_budget(*a, **kw):
                prep_reserved.append(real_budget.reserved_bytes)
                return real_prep(*a, **kw)

            with mock.patch.object(s8, 'prepare_transport_disposition', spy_budget):
                out_meter, ev_meter, plans_meter, _, step_refs, seen_meter = run_case([
                    ('heat', contact_history.Unresolved(triggers_1)),
                    ('heat', contact_history.Unresolved(triggers_2)),
                    (None, None),
                ], budget=real_budget, meter_failure=True)
            self.assertEqual(prep_reserved, [
                1024 + 4096 + 2 * w_state + 512 * 4,
                1024 + w_trig + 4096 + 2 * w_state + 512 * 4,
                1024 + _width(triggers_1 | triggers_2) + 4096 + 2 * w_state + 512 * 4,
            ])
            self.assertEqual(out_meter, 'published')
            self.assertEqual(plans_meter, [('p1', 'p2'), ('p2',), ()])
            self.assertEqual([row['side'] for row in seen_meter], [4096, 4096])
            for row in seen_meter:
                if row['meter'] is not None:
                    self.assertTrue(row['meter'].closed)
            self.assertTrue(all(ref() is None for ref in step_refs))
            self.assertEqual(real_budget.reserved_bytes, 1024)
            self.assertEqual([e[0] for e in ev_meter],
                             ['transport', 'r3_mark', 'heat'] * 3 + ['r3_after', 'finish'])

            large_geom = _with_stocks(_graph(
                [('L1', 4, 4), ('R1', 4, 4), ('L2', 4, 4), ('R2', 4, 4)]
                + [(f'X{i}', 4, 4) for i in range(16)],
                [(f'fx{i}', f'X{i}', f'X{i + 1}', 1) for i in range(8)],
            ), ('inactive', 'sink', Q(1)))
            large_exch = [
                dict(stock_id=f's{i}', physical_cell_id=f'X{i}', direction='export',
                     face_id=f'fe{i}', volume_m3=_enc(Q(1)))
                for i in range(2)
            ]
            large_reserved, plm_reserved = [], []

            def spy_large(*a, **kw):
                large_reserved.append(real_budget.reserved_bytes)
                return real_prep(*a, **kw)

            def spy_plm(*a, **kw):
                plm_reserved.append(real_budget.reserved_bytes)
                return real_prep(*a, **kw)

            with mock.patch.object(s8, 'prepare_transport_disposition', spy_large):
                run_case([(None, None)], budget=real_budget, graph=large_geom, finite_exchanges=large_exch)
            self.assertEqual(large_reserved, [1024 + 4096 + 2 * w_state + 512 * 31])
            self.assertEqual(large_reserved[0] - prep_reserved[0], 512 * (31 - 4))
            with mock.patch.object(s8, 'prepare_transport_disposition', spy_plm):
                run_case([(None, None)], budget=real_budget, graph=large_geom,
                         finite_exchanges=large_exch, method='conservative-plm')
            self.assertEqual(plm_reserved, [1024 + 4096 + 2 * w_state])

            # Cancel firing after Unresolved raises cleanly with _s8_trigger_lease released.
            with self.assertRaises(CancelledError):
                run_case([('heat', contact_history.Unresolved(triggers_1))],
                         budget=real_budget, cancel_on_fail=True)
            self.assertEqual(real_budget.reserved_bytes, 1024)
        self.assertEqual(real_budget.reserved_bytes, 0)

        # Non-S8 path never imports contact_history.
        with mock.patch.dict(sys.modules, {'atlas_tectonics._private.integration.heat.contact_history': None}):
            out_off, _, plans_off, _, _, _ = run_case([(None, None)], layer_mode=False, private_heat=False)
        self.assertEqual(out_off, 'published')
        self.assertEqual(plans_off, [])


class TestP3TransportSeparation(unittest.TestCase):
    def test_exact_recombination_and_trench_sink(self):
        s8 = _s8()
        budget = WorkBudget(64 << 20)
        h_parent_0, m_expected = Q(12000), Q(4500)
        _, cut_rec = _pair_dict('p-cut', h_by_cell={'L0': h_parent_0},
                                cells_L=(('L0', Q(1), None, 1),), cells_R=(('R0', Q(1), None, 1),))
        state = _state_dict([('p-cut', cut_rec)])
        geom = _graph(
            [('L0', 10, 9), ('L1', 10, 11), ('R0', 10, 9), ('R1', 10, 11)],
            [('f-near', 'L0', 'L1', 1), ('f-far', 'R0', 'R1', 1)],
        )
        plan = s8.prepare_transport_disposition(
            state, geom, parent_state_id='s0',
            proved_transfers_by_pair={'p-cut': dict(
                post_record=_post(cut_rec, {'L0': h_parent_0 - m_expected, 'L1': m_expected}),
                transfer_anomaly_j={('f-near', 'L0', 'L1'): m_expected, ('f-far', 'R0', 'R1'): Q(0)},
            )},
        )
        base_bg = Q(10**10)
        old_bg = [base_bg * 10, base_bg * 12, base_bg * 11, base_bg * 13]
        old_combined = [old_bg[0] + h_parent_0, old_bg[1], old_bg[2], old_bg[3]]
        bound = Q(1, 10**6) * base_bg
        with PreparedSpatialTransport(geom, budget=budget) as op:
            res_bg = op.advance({'enthalpy_j': old_bg}, state_id='s0', source_stage_id='flow',
                                max_projection_errors={'enthalpy_j': bound}, nonnegative_fields=())
            res = op.advance({'enthalpy_j': old_combined}, state_id='s0', source_stage_id='flow',
                             max_projection_errors={'enthalpy_j': bound}, nonnegative_fields=(),
                             layer_anomaly=plan)
        rec_bg, rec = res_bg.record(), res.record()
        arr = res.arrays()
        h_end = [h_parent_0 - m_expected, m_expected, Q(0), Q(0)]
        self.assertEqual(
            list(map(_q, rec['exact_stocks']['enthalpy_j'])),
            [b + h for b, h in zip(map(_q, rec_bg['exact_stocks']['enthalpy_j']), h_end, strict=True)],
        )
        self.assertEqual(
            list(map(_q, rec['exact_face_transfers']['enthalpy_j'])),
            [b + m for b, m in zip(map(_q, rec_bg['exact_face_transfers']['enthalpy_j']), [m_expected, Q(0)], strict=True)],
        )
        self.assertEqual(rec['exact_projection_accounts']['enthalpy_j'], rec_bg['exact_projection_accounts']['enthalpy_j'])
        for i, q_new in enumerate(map(_q, rec['exact_stocks']['enthalpy_j'])):
            self.assertEqual(arr['stock:enthalpy_j'][i], float(q_new))
            self.assertEqual(arr['density:enthalpy_j'][i], float(q_new / _q(geom['cells'][i]['end_volume_m3'])))
        self.assertIn('s8_layer_binding', rec)

        base_graph = dict(
            cells=[dict(cell_id='A', kind='collar', index=0, start_volume_m3=_enc(Q(2)), end_volume_m3=_enc(Q(1)))],
            transfers=[],
        )
        inv = [dict(stock_id='trench', kind='sink',
                    lineage=dict(kind='finite-basal-reservoir', reservoir=dict(side='trench')),
                    volume_m3=_enc(Q(0)), exact=dict(enthalpy_j=_enc(Q(0))))]
        exch = [dict(stock_id='trench', physical_cell_id='A', direction='export', face_id='f-trench',
                     volume_m3=_enc(Q(1)), physical_certificate_id='trench-cert')]
        with PreparedFiniteStocks('init', inv, field_names=('enthalpy_j',), nonnegative_fields=(),
                                  budget=budget) as owner:
            fstate = owner.initial()
            bg_a = Q(2 * 10**11)
            h0, m_dep = Q(5000), Q(2000)
            proposal = owner.prepare(fstate, base_graph, {'enthalpy_j': [bg_a + h0]}, exch,
                                     source_stage_id='flow', transport_parent_id='init')
            aug, old = proposal._transport_inputs()
            _, trench_rec = _pair_dict('p-trench', h_by_cell={'A': h0},
                                       cells_L=(('A', Q(1), None, 1),), cells_R=(('A', Q(1), None, 1),))
            splan = s8.prepare_transport_disposition(
                _state_dict([('p-trench', trench_rec)]),
                _with_stocks(aug, ('trench', 'sink', Q(0))),
                proved_transfers_by_pair={'p-trench': dict(
                    post_record=_post(trench_rec, {'A': h0 - m_dep}),
                    transfer_anomaly_j={('f-trench', 'A', 'finite-stock:trench'): m_dep},
                )},
            )
            self.assertNotIn('prior_h_by_sink', splan.post_transport_state)
            self.assertEqual(splan.transfer_anomaly_j, {('f-trench', 'A', 'finite-stock:trench'): m_dep})
            keys = {'finite-stock:trench': _stock_physical_key(inv[0]['lineage'])}
            with PreparedSpatialTransport(aug, budget=budget, stock_keys=keys) as op:
                res_sbg = op.advance({'enthalpy_j': [bg_a, Q(0)]}, state_id='s0', source_stage_id='flow',
                                     max_projection_errors={'enthalpy_j': Q(10**6)}, nonnegative_fields=())
                res_s = op.advance(old, state_id='s0', source_stage_id='flow',
                                   max_projection_errors={'enthalpy_j': Q(10**6)}, nonnegative_fields=(),
                                   layer_anomaly=splan)
            at_sink = res_s.record()['cell_ids'].index('finite-stock:trench')
            at_bg = res_sbg.record()['cell_ids'].index('finite-stock:trench')
            self.assertEqual(_q(res_s.record()['exact_stocks']['enthalpy_j'][at_sink]),
                             _q(res_sbg.record()['exact_stocks']['enthalpy_j'][at_bg]) + m_dep)

    def test_ridge_source_donor_split_and_refusals(self):
        s8 = _s8()
        budget = WorkBudget(64 << 20)
        heat_cap = Q(3300 * 1200)
        t_bg, t_src = Q(1473), Q(1523)
        v_start, v_sup, v_a0 = Q(10), Q(1), Q(5)
        m_sup = (t_src - t_bg) * heat_cap * v_sup
        base_graph = dict(
            cells=[dict(cell_id='A', kind='collar', index=0,
                        start_volume_m3=_enc(v_a0), end_volume_m3=_enc(v_a0 + v_sup))],
            transfers=[],
        )
        inv = [dict(stock_id='ridge', kind='source',
                    lineage=dict(kind='finite-basal-reservoir', reservoir=dict(side='ridge')),
                    volume_m3=_enc(v_start), exact=dict(enthalpy_j=_enc(heat_cap * t_src * v_start)))]
        exch = [dict(stock_id='ridge', physical_cell_id='A', direction='supply', face_id='f-ridge',
                     volume_m3=_enc(v_sup), physical_certificate_id='ridge-cert')]
        _, ridge_rec = _pair_dict('p-ridge', h_by_cell={'A': Q(0)},
                                  cells_L=(('A', Q(1), None, 1),), cells_R=(('A', Q(1), None, 1),))
        state = _state_dict([('p-ridge', ridge_rec)])
        proved = {'p-ridge': dict(
            post_record=_post(ridge_rec, {'A': m_sup}),
            transfer_anomaly_j={('f-ridge', 'finite-stock:ridge', 'A'): m_sup},
        )}
        with PreparedFiniteStocks('init', inv, field_names=('enthalpy_j',), nonnegative_fields=(),
                                  budget=budget) as owner:
            fstate = owner.initial()
            proposal = owner.prepare(fstate, base_graph, {'enthalpy_j': [heat_cap * t_bg * v_a0]}, exch,
                                     source_stage_id='flow', transport_parent_id='init')
            aug, old = proposal._transport_inputs()
            # selected_finite_inventory_volumes in geometry matches aug with zero caller kwargs.
            meta_stocks = [dict(cell_id='finite-stock:ridge', stock_id='ridge', stock_kind='source',
                                start_volume_m3=_enc(v_start))]
            meta_base = dict(base_graph, selected_finite_inventory_volumes=meta_stocks)
            meta_aug = dict(aug, selected_finite_inventory_volumes=meta_stocks)
            plan_meta = s8.prepare_transport_disposition(
                state, meta_base, finite_exchanges=exch, proved_transfers_by_pair=proved,
            )
            plan_aug = s8.prepare_transport_disposition(
                state, meta_aug, proved_transfers_by_pair=proved,
            )
            self.assertEqual(plan_meta.active_pairs, ('p-ridge',))
            self.assertEqual(plan_meta.cell_anomaly_j, {'A': Q(0), 'finite-stock:ridge': (t_src - t_bg) * heat_cap * v_start})
            self.assertEqual(plan_aug.cell_anomaly_j, plan_meta.cell_anomaly_j)
            self.assertNotIn('finite-stock:ridge', plan_meta.post_transport_state['active']['p-ridge']['h_by_cell'])

            # Exhausting supply (vol_sum == v_start) succeeds cleanly.
            plan_exhaust = s8.prepare_transport_disposition(
                state, _with_stocks(base_graph, ('ridge', 'source', v_sup)),
                finite_exchanges=exch, proved_transfers_by_pair=proved,
            )
            self.assertEqual(plan_exhaust.active_pairs, ('p-ridge',))
            self.assertEqual(plan_exhaust.cell_anomaly_j['finite-stock:ridge'], m_sup)

            # Explicit donor: Q(0) in h_by_cell with folded_src == [] preserves c_H * V_start.
            _, donor_zero_rec = _pair_dict(
                'p-ridge', h_by_cell={'A': Q(0), 'finite-stock:ridge': Q(0)},
                cells_L=(('A', Q(1), None, 1),), cells_R=(('A', Q(1), None, 1),),
            )
            plan_donor_zero = s8.prepare_transport_disposition(
                _state_dict([('p-ridge', donor_zero_rec)]), meta_base, finite_exchanges=exch,
                proved_transfers_by_pair={'p-ridge': dict(
                    post_record=_post(donor_zero_rec, {'A': m_sup, 'finite-stock:ridge': Q(0)}),
                    transfer_anomaly_j={('f-ridge', 'finite-stock:ridge', 'A'): m_sup},
                )},
            )
            self.assertEqual(plan_donor_zero.active_pairs, ('p-ridge',))
            self.assertEqual(plan_donor_zero.cell_anomaly_j['finite-stock:ridge'], (t_src - t_bg) * heat_cap * v_start)

            keys = {'finite-stock:ridge': _stock_physical_key(inv[0]['lineage'])}
            with PreparedSpatialTransport(aug, budget=budget, stock_keys=keys) as op:
                res = op.advance(old, state_id='s0', source_stage_id='flow',
                                 max_projection_errors={'enthalpy_j': Q(10**6)}, nonnegative_fields=(),
                                 layer_anomaly=plan_meta)
            rec = res.record()
            at_a = rec['cell_ids'].index('A')
            at_src = rec['cell_ids'].index('finite-stock:ridge')
            # Receiving background stays 1473 K; F_total is 1523 K; remaining source stock stays exact 1523 K.
            e_a = _q(rec['exact_stocks']['enthalpy_j'][at_a])
            self.assertEqual(e_a - m_sup, heat_cap * t_bg * (v_a0 + v_sup))
            self.assertEqual(_q(rec['exact_face_transfers']['enthalpy_j'][0]), heat_cap * t_src * v_sup)
            self.assertEqual(_q(rec['exact_stocks']['enthalpy_j'][at_src]), heat_cap * t_src * (v_start - v_sup))

            # Negative controls: missing start_volume_m3, reservoir donor, non-uniform c_H,
            # too-small V_start, persisted source H, and sibling fold-back leaving second outflow unproved.
            _, persisted_rec = _pair_dict('p-ridge', h_by_cell={'A': Q(0), 'finite-stock:ridge': Q(1)},
                                          cells_L=(('A', Q(1), None, 1),), cells_R=(('A', Q(1), None, 1),))
            _, nonunif_rec = _pair_dict('p-ridge', h_by_cell={'A': Q(0), 'B': Q(0)},
                                        cells_L=(('A', Q(1), None, 1),), cells_R=(('B', Q(1), None, 1),))
            for label, st_in, g_in, fx_in, prov_in in (
                ('missing_start_vol', state, _with_stocks(base_graph, ('ridge', 'source', None)), exch, proved),
                ('small_start_vol', state, _with_stocks(base_graph, ('ridge', 'source', Q(1, 2))), exch, proved),
                ('reservoir_donor', state, _with_stocks(base_graph, ('ridge', 'reservoir', v_start)), exch, proved),
                ('persisted_source_h', _state_dict([('p-ridge', persisted_rec)]), meta_base, exch, proved),
                ('nonuniform_conc', _state_dict([('p-ridge', nonunif_rec)]),
                 _with_stocks(
                     _graph([('A', 5, 6), ('B', 5, 6), ('finite-stock:ridge', 10, 8)],
                            [('f1', 'finite-stock:ridge', 'A', 1), ('f2', 'finite-stock:ridge', 'B', 1)]),
                     ('ridge', 'source', v_start),
                 ),
                 None,
                 {'p-ridge': dict(post_record=_post(nonunif_rec, {'A': m_sup, 'B': Q(0)}),
                                  transfer_anomaly_j={('f1', 'finite-stock:ridge', 'A'): m_sup,
                                                      ('f2', 'finite-stock:ridge', 'B'): Q(0)})}),
            ):
                with self.subTest(label=label):
                    bad = s8.prepare_transport_disposition(
                        st_in, g_in, finite_exchanges=fx_in, proved_transfers_by_pair=prov_in,
                    )
                    self.assertEqual(bad.active_pairs, ())
                    self.assertEqual(bad.retired_pairs[0]['reason'], 'finite_stock_donor')

            # Two-source sole pair: source 1 valid, source 2 fails -> emits empty cell/transfer anomalies.
            _, two_src_rec = _pair_dict('p-two', h_by_cell={'A': Q(0), 'B': Q(0)},
                                        cells_L=(('A', Q(1), None, 1),), cells_R=(('B', Q(1), None, 1),))
            for fail_label, s2_geom, s2_proved in (
                ('missing_v_start',
                 _with_stocks(
                     _graph([('A', 5, 6), ('B', 5, 6), ('finite-stock:s1', 10, 9), ('finite-stock:s2', 10, 9)],
                            [('f1', 'finite-stock:s1', 'A', 1), ('f2', 'finite-stock:s2', 'B', 1)]),
                     ('s1', 'source', Q(10)), ('s2', 'source', None),
                 ),
                 {'p-two': dict(post_record=_post(two_src_rec, {'A': m_sup, 'B': m_sup}),
                                transfer_anomaly_j={('f1', 'finite-stock:s1', 'A'): m_sup,
                                                    ('f2', 'finite-stock:s2', 'B'): m_sup})}),
                ('unproved_external_arc',
                 _with_stocks(
                     _graph([('A', 5, 6), ('B', 5, 6), ('finite-stock:s1', 10, 9), ('finite-stock:s2', 10, 8),
                             ('X', 5, 6)],
                            [('f1', 'finite-stock:s1', 'A', 1), ('f2', 'finite-stock:s2', 'B', 1),
                             ('f3', 'finite-stock:s2', 'X', 1)]),
                     ('s1', 'source', Q(10)), ('s2', 'source', Q(10)),
                 ),
                 {'p-two': dict(post_record=_post(two_src_rec, {'A': m_sup, 'B': m_sup}),
                                transfer_anomaly_j={('f1', 'finite-stock:s1', 'A'): m_sup,
                                                    ('f2', 'finite-stock:s2', 'B'): m_sup})}),
            ):
                with self.subTest(two_source=fail_label):
                    # Note: s2 cell still carries start_volume_m3=10 in cells[], proving only
                    # selected_finite_inventory_volumes is consulted.
                    bad_two = s8.prepare_transport_disposition(
                        _state_dict([('p-two', two_src_rec)]), s2_geom,
                        proved_transfers_by_pair=s2_proved,
                    )
                    self.assertEqual(bad_two.active_pairs, ())
                    self.assertEqual(bad_two.cell_anomaly_j, {})
                    self.assertEqual(bad_two.transfer_anomaly_j, {})
                    self.assertEqual(bad_two.retired_pairs[0]['reason'], 'finite_stock_donor')

            # Fixed-point fold-back: retiring p-b leaves f2 unproved, so p-a must fold back too.
            _, pa_rec = _pair_dict('p-a', h_by_cell={'A': Q(0)}, cells_L=(('A', Q(1), None, 1),))
            _, pb_rec = _pair_dict('p-b', h_by_cell={'B': Q(0)}, cells_L=(('B', Q(1), None, 1),))
            two_state = _state_dict([('p-a', pa_rec), ('p-b', pb_rec)])
            two_geom = _with_stocks(
                _graph([('A', 5, 6), ('B', 5, 6), ('finite-stock:ridge', 10, 8)],
                       [('f1', 'finite-stock:ridge', 'A', 1), ('f2', 'finite-stock:ridge', 'B', 1)]),
                ('ridge', 'source', Q(10)),
            )
            two_plan = s8.prepare_transport_disposition(
                two_state, two_geom,
                triggers_by_pair={'p-b': ['collar_in_reach']},
                proved_transfers_by_pair={
                    'p-a': dict(post_record=_post(pa_rec, {'A': m_sup}),
                                transfer_anomaly_j={('f1', 'finite-stock:ridge', 'A'): m_sup}),
                    'p-b': dict(post_record=_post(pb_rec, {'B': m_sup}),
                                transfer_anomaly_j={('f2', 'finite-stock:ridge', 'B'): m_sup}),
                },
            )
            self.assertEqual(two_plan.active_pairs, ())
            self.assertEqual(two_plan.cell_anomaly_j, {})
            self.assertEqual({r['pair_id']: r['reason'] for r in two_plan.retired_pairs},
                             {'p-a': 'finite_stock_donor', 'p-b': 'collar_in_reach'})

    def test_refined_backward_error_denominator_and_fallback(self):
        from atlas_tectonics.integration.coupling import spatial_transport as st
        s8 = _s8()
        q = Q(1, 10**14)
        vols = [('c0', Q(1), Q(1) - q), ('c1', q, 2 * q), ('c2', Q(1), Q(1))]
        geom = _graph(vols, [('f01', 'c0', 'c1', q)])
        h0, m0 = Q(10**12), Q(5 * 10**11)
        _, ref_rec = _pair_dict('p-ref', h_by_cell={'c0': h0},
                                cells_L=(('c2', Q(1), None, 1),), cells_R=(('c0', Q(1), None, 1),))
        plan = s8.prepare_transport_disposition(
            _state_dict([('p-ref', ref_rec)]),
            geom,
            proved_transfers_by_pair={'p-ref': dict(
                post_record=_post(ref_rec, {'c0': h0 - m0, 'c1': m0}),
                transfer_anomaly_j={('f01', 'c0', 'c1'): m0},
            )},
        )
        old_bg = [Q(10**14), Q(10**3), Q(10**12)]
        old_comb = [old_bg[0] + h0, old_bg[1], old_bg[2]]
        bound = Q(10**6)
        budget = WorkBudget(64 << 20)
        with PreparedSpatialTransport(geom, budget=budget) as op:
            res_ref = op.advance({'enthalpy_j': old_comb}, state_id='s', source_stage_id='f',
                                 max_projection_errors={'enthalpy_j': bound}, nonnegative_fields=(),
                                 layer_anomaly=plan)
            rec_ref = res_ref.record()
            self.assertGreaterEqual(rec_ref['field_errors']['enthalpy_j'].get('componentwise_refinements', 0), 1)
            r_vals = list(map(_q, rec_ref['exact_projection_accounts']['enthalpy_j']))
            n_vals = list(map(_q, rec_ref['exact_stocks']['enthalpy_j']))
            m_vals = list(map(_q, rec_ref['exact_face_transfers']['enthalpy_j']))
            expected_den = [abs(old_comb[i]) + abs(n_vals[i]) for i in range(3)]
            expected_den[0] += abs(m_vals[0])
            expected_den[1] += abs(m_vals[0])
            expected_be = max(abs(r_vals[i]) / expected_den[i] for i in range(3))
            self.assertAlmostEqual(
                rec_ref['field_errors']['enthalpy_j']['componentwise_backward_error'],
                float(expected_be),
                places=12,
            )
            with mock.patch.object(st, 'MAX_REFINEMENTS', 0):
                res_single = op.advance({'enthalpy_j': old_comb}, state_id='s', source_stage_id='f',
                                        max_projection_errors={'enthalpy_j': bound}, nonnegative_fields=(),
                                        layer_anomaly=plan)
            real_tree_sum = st.tree_sum
            triggered = {'once': False}

            def fail_first_refined(length, getter, zero, check=None):
                out = real_tree_sum(length, getter, zero, check)
                if not triggered['once']:
                    triggered['once'] = True
                    return bound * 10
                return out

            with mock.patch.object(st, 'tree_sum', side_effect=fail_first_refined):
                res_fb = op.advance({'enthalpy_j': old_comb}, state_id='s', source_stage_id='f',
                                    max_projection_errors={'enthalpy_j': bound}, nonnegative_fields=(),
                                    layer_anomaly=plan)
        self.assertTrue(triggered['once'])
        self.assertEqual(res_fb.record()['exact_stocks'], res_single.record()['exact_stocks'])
        self.assertEqual(res_fb.record()['exact_face_transfers'], res_single.record()['exact_face_transfers'])

    def test_zero_volume_transit_stranded_and_positivity(self):
        s8 = _s8()
        geom = _graph([('A', 2, 1), ('B', 0, 0), ('C', 1, 2)],
                      [('fAB', 'A', 'B', 1), ('fBC', 'B', 'C', 1)])
        h_a, m_cut = Q(5000), Q(2000)
        _, tr_rec = _pair_dict('p-tr', h_by_cell={'A': h_a},
                               cells_L=(('C', Q(1), None, 1),), cells_R=(('A', Q(1), None, 1),))
        plan = s8.prepare_transport_disposition(
            _state_dict([('p-tr', tr_rec)]),
            geom,
            proved_transfers_by_pair={'p-tr': dict(
                post_record=_post(tr_rec, {'A': h_a - m_cut, 'C': m_cut}),
                transfer_anomaly_j={('fAB', 'A', 'B'): m_cut, ('fBC', 'B', 'C'): m_cut},
            )},
        )
        old_comb = [Q(2 * 10**11) + h_a, Q(0), Q(3 * 10**11)]
        budget = WorkBudget(64 << 20)
        with PreparedSpatialTransport(geom, budget=budget) as op:
            res = op.advance({'enthalpy_j': old_comb}, state_id='s0', source_stage_id='flow',
                             max_projection_errors={'enthalpy_j': Q(10**6)}, nonnegative_fields=(),
                             layer_anomaly=plan)
        self.assertEqual(_q(res.record()['exact_stocks']['enthalpy_j'][1]), Q(0))
        self.assertTrue(math.isfinite(float(res.arrays()['density:enthalpy_j'][1])))

        _, bs_rec = _pair_dict('p-bs', h_by_cell={'A': h_a, 'B': Q(1)},
                               cells_L=(('C', Q(1), None, 1),), cells_R=(('A', Q(1), None, 1),))
        bad_plan = s8.prepare_transport_disposition(
            _state_dict([('p-bs', bs_rec)]),
            geom,
            proved_transfers_by_pair={'p-bs': dict(
                post_record=_post(bs_rec, {'A': h_a - m_cut, 'B': Q(1), 'C': m_cut}),
                transfer_anomaly_j={('fAB', 'A', 'B'): m_cut, ('fBC', 'B', 'C'): m_cut},
            )},
        )
        with PreparedSpatialTransport(geom, budget=budget) as op:
            with self.assertRaisesRegex(TectonicsError, 'stranded'):
                op.advance({'enthalpy_j': old_comb}, state_id='s0', source_stage_id='flow',
                           max_projection_errors={'enthalpy_j': Q(10**6)}, nonnegative_fields=(),
                           layer_anomaly=bad_plan)

        g_iso = _graph([('A', 1, 1), ('Z', 0, 0), ('B', 1, 1)], [])
        for h_a_i, e_a, h_z, e_z in (
            (Q(0), Q(0), Q(0), Q(0)),
            (Q(10), Q(10), Q(0), Q(0)),
            (Q(20), Q(10), Q(0), Q(0)),
            (Q(10), Q(10) + Q(1, 2**1100), Q(0), Q(0)),
            (Q(0), Q(100), Q(1), Q(0)),
        ):
            h_map = {'A': h_a_i, **({'Z': h_z} if h_z else {})}
            p_i = s8.prepare_transport_disposition(
                _state_dict([_pair_dict('p', h_by_cell=h_map,
                                        cells_L=(('B', Q(1), None, 1),), cells_R=(('A', Q(1), None, 1),))]),
                g_iso,
            )
            with PreparedSpatialTransport(g_iso, budget=budget) as op:
                with self.assertRaises(TectonicsError):
                    op.advance({'enthalpy_j': [e_a, e_z, Q(100)]}, state_id='s', source_stage_id='f',
                               max_projection_errors={'enthalpy_j': Q(10)}, nonnegative_fields=(),
                               layer_anomaly=p_i)

    def test_plm_v2_skips_indexing_refuses_active_plan_and_allows_zero_anomaly(self):
        s8 = _s8()
        geom = _graph([('A', 1, 1), ('B', 1, 1)], [('f', 'A', 'B', Q(1, 2))])
        _, plm_rec = _pair_dict('p', h_by_cell={'A': Q(10)},
                                cells_L=(('B', Q(1), None, 1),), cells_R=(('A', Q(1), None, 1),))
        state = _state_dict([('p', plm_rec)], prior_h_by_sink={'trench': _enc(Q(7))})
        active_plan = s8.prepare_transport_disposition(
            state, geom, method='implicit-upwind',
            proved_transfers_by_pair={'p': dict(post_record=_post(plm_rec, {'A': Q(10)}),
                                                transfer_anomaly_j={('f', 'A', 'B'): Q(0)})},
        )
        for method in ('conservative-plm', 'conservative-plm-gl3'):
            with self.subTest(method=method):
                with mock.patch.object(s8, '_index_transfers', side_effect=AssertionError('must not index')):
                    folded = s8.prepare_transport_disposition(state, geom, method=method)
                self.assertEqual(folded.active_pairs, ())
                self.assertEqual(folded.closed_faces, ())
                self.assertEqual(folded.cell_anomaly_j, {})
                self.assertEqual(folded.transfer_anomaly_j, {})
                self.assertNotIn('prior_h_by_sink', folded.post_transport_state)
                self.assertEqual(folded.retired_pairs[0]['reason'], 'plm_v2_excluded')
                with PreparedSpatialTransport(geom, budget=WorkBudget(64 << 20), method=method) as op:
                    with self.assertRaisesRegex(TectonicsError, 'PLM'):
                        op.advance({'enthalpy_j': [Q(100), Q(100)]}, state_id='s', source_stage_id='f',
                                   max_projection_errors={'enthalpy_j': Q(10)}, nonnegative_fields=(),
                                   layer_anomaly=active_plan)
                    res_base = op.advance({'enthalpy_j': [Q(100), Q(100)]}, state_id='s', source_stage_id='f',
                                          max_projection_errors={'enthalpy_j': Q(10)}, nonnegative_fields=())
                    res_zero = op.advance({'enthalpy_j': [Q(100), Q(100)]}, state_id='s', source_stage_id='f',
                                          max_projection_errors={'enthalpy_j': Q(10)}, nonnegative_fields=(),
                                          layer_anomaly=folded)
                    self.assertEqual(res_zero.record()['exact_stocks'], res_base.record()['exact_stocks'])

    def test_layer_anomaly_none_parity_including_isolated_zero_volume(self):
        geom = _graph([('A', 3, 2), ('B', 2, 3)], [('fAB', 'A', 'B', 1)])
        stocks = {'enthalpy_j': [Q(300), Q(500)]}
        with PreparedSpatialTransport(geom, budget=WorkBudget(64 << 20)) as op:
            r_omit = op.advance(stocks, state_id='s', source_stage_id='f',
                                max_projection_errors={'enthalpy_j': Q(1, 10**6)}, nonnegative_fields=())
            r_none = op.advance(stocks, state_id='s', source_stage_id='f',
                                max_projection_errors={'enthalpy_j': Q(1, 10**6)}, nonnegative_fields=(),
                                layer_anomaly=None)
        self.assertNotIn('s8_layer_binding', r_omit.record())
        self.assertEqual(_json(r_omit.record()), _json(r_none.record()))
        for key in r_omit.arrays():
            np.testing.assert_array_equal(r_omit.arrays()[key], r_none.arrays()[key])

        s8 = _s8()
        g_zero = _graph([('A', 1, 1), ('Z', 0, 0), ('B', 1, 1)], [])
        z_stocks = {'enthalpy_j': [Q(100), Q(0), Q(200)]}
        z_plan = s8.prepare_transport_disposition(_state_dict([]), g_zero)
        with PreparedSpatialTransport(g_zero, budget=WorkBudget(64 << 20)) as op:
            with self.assertRaises(ZeroDivisionError):
                op.advance(z_stocks, state_id='s', source_stage_id='f',
                           max_projection_errors={'enthalpy_j': Q(10)}, nonnegative_fields=())
            r_z = op.advance(z_stocks, state_id='s', source_stage_id='f',
                             max_projection_errors={'enthalpy_j': Q(10)}, nonnegative_fields=(),
                             layer_anomaly=z_plan)
            self.assertEqual(_q(r_z.record()['exact_stocks']['enthalpy_j'][1]), Q(0))


class TestMovingGroupAndReservoirDisposition(unittest.TestCase):
    def test_transport_refuses_only_the_group_that_overdraws_the_endpoint(self):
        from atlas_tectonics._private.integration.heat.contact_history import Unresolved
        s8 = _s8()
        geom = _graph([('A', 2, 1), ('B', 1, 2), ('C', 1, 1)], [('f', 'A', 'B', 1)])
        def moving(name, start):
            return dict(members=[name], age=1, contacts=[[name, 1]], birth_time_s=_enc(Q(0)),
                        h_by_cell={start: _enc(Q(0))}, provenance={})
        first, other = moving('left', 'A'), moving('right', 'C')
        layers = _state_dict([('g', first), ('other', other)])
        budget = WorkBudget(64 << 20)
        with PreparedSpatialTransport(geom, budget=budget) as op:
            for amount in (Q(2), 1-Q(1, 2**1076)):
                plan = s8.prepare_transport_disposition(layers, geom, proved_transfers_by_pair={
                    'g': dict(post_record=_post(first, {'A': -amount, 'B': amount}),
                              transfer_anomaly_j={('f', 'A', 'B'): amount}, group_fields={'k': {}}),
                    'other': dict(post_record=other, transfer_anomaly_j={}, group_fields={'k': {}}),
                })
                self.assertEqual(plan.active_pairs, ('g', 'other'))
                with self.assertRaises(Unresolved) as refused:
                    op.advance({'enthalpy_j': [Q(2), Q(1), Q(1)]}, state_id='s', source_stage_id='f',
                               max_projection_errors={'enthalpy_j': Q(1)}, nonnegative_fields=(), layer_anomaly=plan)
                self.assertEqual(set(refused.exception.reasons), {'g'})
                self.assertEqual('represented' in str(refused.exception), amount < 1)

        # A debit upstream can empty a receiver's rounded background even if it has no end share.
        tiny = Q(1, 2**1075)
        flow = _graph([('A', 1, 1-tiny), ('B', 0, tiny), ('C', 1, 1)], [('f', 'A', 'B', tiny)])
        first['h_by_cell']['A'] = _enc(Q(1))
        plan = s8.prepare_transport_disposition(layers, flow, proved_transfers_by_pair={
            'g': dict(post_record=first, transfer_anomaly_j={('f', 'A', 'B'): Q(0)}, group_fields={'k': {}}),
            'other': dict(post_record=other, transfer_anomaly_j={}, group_fields={'k': {}}),
        })
        with PreparedSpatialTransport(flow, budget=budget) as op, self.assertRaises(Unresolved) as refused:
            op.advance({'enthalpy_j': [Q(2), Q(0), Q(1)]}, state_id='s', source_stage_id='f',
                       max_projection_errors={'enthalpy_j': Q(1)}, nonnegative_fields=(), layer_anomaly=plan)
        self.assertEqual(set(refused.exception.reasons), {'g'})

    def test_moving_group_record_multi_face_wall_transfer_and_group_fields_binding(self):
        s8 = _s8()
        grp_rec = dict(
            kind='collar-moving-v2',
            members=['trench-0-2', 'collar-inner'],
            contacts=[['face-trench', 1], ['face-inner', -1]],
            closed_faces=['face-wall-x'],
            birth_time_s=_enc(Q(0)),
            age=2,
            h_by_cell={'OUT': _enc(Q(1000)), 'COL': _enc(Q(400))},
            provenance={'group': 'g-trench-collar'},
        )
        state = _state_dict([('grp-0', grp_rec)])
        geom = _graph(
            [('OUT', 10, 9), ('COL', 10, 11), ('SINK', 10, 10)],
            [('face-wall-x', 'OUT', 'COL', 1)],
        )
        post_grp = copy.deepcopy(grp_rec)
        # Wall-carried layer heat m = 250 booked once: -250 at OUT, +250 at COL.
        post_grp['h_by_cell'] = {'OUT': Q(750), 'COL': Q(650)}
        gfields = dict(
            Hmid={'OUT': Q(760), 'COL': Q(650)},
            k={'OUT': Q(10)},
            K={('f-sink', 'OUT', 'SINK'): Q(10), ('f|sink', 'OUT', 'SINK'): Q(1), ('f', 'sink|OUT', 'SINK'): Q(2)},
            Rpre={'OUT': Q(-10), 'COL': Q(30)},
            W={'face-wall-x': Q(50)},
            dX={'face-trench': Q(-5)},
            dI={'face-inner': Q(2)},
            X={'face-trench': Q(100)},
            I={'face-inner': Q(20)},
            closed_faces=['face-wall-z'],
        )
        proved = {'grp-0': dict(
            post_record=post_grp,
            transfer_anomaly_j={('face-wall-x', 'OUT', 'COL'): Q(250)},
            group_fields=gfields,
        )}
        plan = s8.prepare_transport_disposition(state, geom, parent_state_id='st-1', proved_transfers_by_pair=proved)
        self.assertEqual(plan.active_pairs, ('grp-0',))
        self.assertEqual(plan.closed_faces, ('face-inner', 'face-trench', 'face-wall-x', 'face-wall-z'))
        self.assertEqual(plan.transfer_anomaly_j, {('face-wall-x', 'OUT', 'COL'): Q(250)})
        self.assertIn('grp-0', plan.group_fields)
        self.assertEqual(plan.post_transport_state['groups'], plan.group_fields)
        # Tuple keys containing '|' do not collide under canonical JSON encoding.
        self.assertEqual(len(plan.group_fields['grp-0']['K']), 3)
        self.assertEqual(_q(plan.group_fields['grp-0']['Rpre']['OUT']), Q(-10))
        self.assertNotIn('group_fields', plan.binding_record())
        # Plain JSON types in post_transport_state['groups'] allow _width measurement.
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        self.assertGreater(_width(plan.post_transport_state), 0)

        # Mutating any group field changes disposition_id.
        proved_alt = copy.deepcopy(proved)
        proved_alt['grp-0']['group_fields']['Rpre']['OUT'] = Q(-11)
        plan_alt = s8.prepare_transport_disposition(
            state, geom, parent_state_id='st-1', proved_transfers_by_pair=proved_alt)
        self.assertNotEqual(plan.disposition_id, plan_alt.disposition_id)

        # Member ID trigger retires the group cleanly.
        folded = s8.prepare_transport_disposition(
            state, geom, parent_state_id='st-1', proved_transfers_by_pair=proved,
            triggers_by_pair={'collar-inner': ['collar_limit']},
        )
        self.assertEqual(folded.active_pairs, ())
        self.assertEqual(folded.retired_pairs[0]['pair_id'], 'grp-0')
        self.assertEqual(folded.retired_pairs[0]['members'], ['trench-0-2', 'collar-inner'])
        self.assertEqual(folded.retired_pairs[0]['reason'], 'collar_limit')

    def test_transitive_moving_group_foldback_preserves_independent_records(self):
        s8 = _s8()
        _, m1 = _pair_dict('m1', face_id='f-tr', h_by_cell={'C0': Q(100), 'SHARED': Q(50)}, kind='collar-moving-v2')
        _, m2 = _pair_dict('m2', face_id='f-ri', h_by_cell={'SHARED': Q(20), 'C1': Q(30)}, kind='collar-moving-v2')
        _, m_other = _pair_dict('m3', face_id='f-iso', h_by_cell={'ISO': Q(10)}, kind='collar-moving-v2')
        _, stat = _pair_dict('s0', face_id='f-tr', h_by_cell={'S0': Q(15)})
        state = _state_dict([('m1', m1), ('m2', m2), ('m3', m_other), ('s0', stat)])
        geom = _graph([('C0', 10, 10), ('SHARED', 10, 10), ('C1', 10, 10), ('ISO', 10, 10), ('S0', 10, 10)], [])
        plan = s8.prepare_transport_disposition(state, geom, triggers_by_pair={'m1': ['velocity_miss']})
        self.assertEqual(plan.active_pairs, ('m3', 's0'))
        retired = {r['pair_id']: r['reason'] for r in plan.retired_pairs}
        self.assertEqual(retired['m1'], 'velocity_miss')
        self.assertEqual(retired['m2'], 'group_foldback:m1')
        self.assertNotIn('m3', retired)
        self.assertNotIn('s0', retired)

        # Two contacts that first meet at end of interval (empty start shares, shared end cell) fold jointly.
        _, f1 = _pair_dict('f1', face_id='f-tr', h_by_cell={}, kind='collar-moving-v2')
        _, f2 = _pair_dict('f2', face_id='f-ri', h_by_cell={}, kind='collar-moving-v2')
        g_meet = _graph([('MEET', 10, 10)], [])
        proved_meet = {
            'f1': dict(post_record=_post(f1, {'MEET': Q(0)}), transfer_anomaly_j={}),
            'f2': dict(post_record=_post(f2, {'MEET': Q(0)}), transfer_anomaly_j={}),
        }
        plan_meet = s8.prepare_transport_disposition(
            _state_dict([('f1', f1), ('f2', f2)]), g_meet,
            proved_transfers_by_pair=proved_meet, triggers_by_pair={'f1': ['trench_miss']},
        )
        self.assertEqual(plan_meet.active_pairs, ())
        meet_ret = {r['pair_id']: r['reason'] for r in plan_meet.retired_pairs}
        self.assertEqual(meet_ret, {'f1': 'trench_miss', 'f2': 'group_foldback:f1'})

    def test_carved_basal_reservoir_post_incoming_mixing_and_refusals(self):
        s8 = _s8()
        rnode = 'finite-stock:collar-base'
        _, rec = _pair_dict(
            'g0', face_id='f-col', h_by_cell={'C_IN': Q(300), 'C_OUT': Q(0), rnode: Q(200)},
            kind='collar-moving-v2',
        )
        state = _state_dict([('g0', rec)])
        # V = 4, I = 6 -> V+I = 10; H = 200, A = 300 -> c = 500/10 = 50; O = 4 -> m_out = 200, V' = 6 -> H' = 300.
        geom = _with_stocks(
            _graph([('C_IN', 10, 4), ('C_OUT', 10, 14)], []),
            ('collar-base', 'reservoir', Q(4)),
        )
        exchanges = [
            dict(face_id='f-in', physical_cell_id='C_IN', stock_id='collar-base', direction='export', volume_m3=_enc(Q(6))),
            dict(face_id='f-out', physical_cell_id='C_OUT', stock_id='collar-base', direction='supply', volume_m3=_enc(Q(4))),
        ]
        post_ok = _post(rec, {'C_IN': Q(0), 'C_OUT': Q(200), rnode: Q(300)})
        proved_ok = {'g0': dict(
            post_record=post_ok,
            carved_reservoirs=['collar-base'],
            transfer_anomaly_j={
                ('f-in', 'C_IN', rnode): Q(300),
                ('f-out', rnode, 'C_OUT'): Q(200),
            },
        )}
        plan = s8.prepare_transport_disposition(
            state, geom, proved_transfers_by_pair=proved_ok, finite_exchanges=exchanges)
        self.assertEqual(plan.active_pairs, ('g0',))
        self.assertEqual(_q(plan.post_transport_state['active']['g0']['h_by_cell'][rnode]), Q(300))

        # Wrong outgoing concentration folds with reservoir_stock_mismatch.
        proved_bad_c = copy.deepcopy(proved_ok)
        proved_bad_c['g0']['transfer_anomaly_j'][('f-out', rnode, 'C_OUT')] = Q(199)
        proved_bad_c['g0']['post_record']['h_by_cell'] = {'C_IN': Q(0), 'C_OUT': Q(199), rnode: Q(301)}
        bad = s8.prepare_transport_disposition(
            state, geom, proved_transfers_by_pair=proved_bad_c, finite_exchanges=exchanges)
        self.assertEqual(bad.active_pairs, ())
        self.assertEqual(bad.retired_pairs[0]['reason'], 'reservoir_stock_mismatch')

        # Un-named reservoir (omitting carved_reservoirs) still fails with existing stock-kind refusal.
        proved_unnamed = copy.deepcopy(proved_ok)
        proved_unnamed['g0'].pop('carved_reservoirs')
        unnamed = s8.prepare_transport_disposition(
            state, geom, proved_transfers_by_pair=proved_unnamed, finite_exchanges=exchanges)
        self.assertEqual(unnamed.active_pairs, ())
        self.assertIn(unnamed.retired_pairs[0]['reason'], ('finite_stock_donor', 'unsupported_stock_kind:reservoir'))

        # V + I == 0 with nonzero H folds cleanly.
        geom_empty = _with_stocks(_graph([('C_IN', 10, 10), ('C_OUT', 10, 10)], []), ('collar-base', 'reservoir', Q(0)))
        proved_empty_bad = {'g0': dict(
            post_record=_post(rec, {'C_IN': Q(300), 'C_OUT': Q(0), rnode: Q(200)}),
            carved_reservoirs=['collar-base'],
            transfer_anomaly_j={},
        )}
        empty_bad = s8.prepare_transport_disposition(
            state, geom_empty, proved_transfers_by_pair=proved_empty_bad)
        self.assertEqual(empty_bad.active_pairs, ())
        self.assertEqual(empty_bad.retired_pairs[0]['reason'], 'reservoir_stock_mismatch')

        # V == 0 with nonzero start H and positive inflow I > 0 must also fold (prevents stranded start anomaly).
        geom_zero_start_inflow = _with_stocks(
            _graph([('C_IN', 10, 4), ('C_OUT', 10, 10)], []), ('collar-base', 'reservoir', Q(0)))
        exch_in_only = [
            dict(face_id='f-in', physical_cell_id='C_IN', stock_id='collar-base', direction='export', volume_m3=_enc(Q(6))),
        ]
        proved_zero_start = {'g0': dict(
            post_record=_post(rec, {'C_IN': Q(0), 'C_OUT': Q(0), rnode: Q(500)}),
            carved_reservoirs=['collar-base'],
            transfer_anomaly_j={('f-in', 'C_IN', rnode): Q(300)},
        )}
        zero_start_bad = s8.prepare_transport_disposition(
            state, geom_zero_start_inflow, proved_transfers_by_pair=proved_zero_start, finite_exchanges=exch_in_only)
        self.assertEqual(zero_start_bad.active_pairs, ())
        self.assertEqual(zero_start_bad.retired_pairs[0]['reason'], 'reservoir_stock_mismatch')

    def test_identity_start_cells_renaming_for_exterior_collar_and_rwall(self):
        s8 = _s8()
        grp_rec = dict(
            kind='collar-moving-v2',
            members=['trench-0-2', 'collar-inner'],
            contacts=[['f-tr', 1]],
            birth_time_s=_enc(Q(0)),
            age=1,
            h_by_cell={'EXT_OLD': _enc(Q(100)), 'COL_KEEP': _enc(Q(50))},
            provenance={'group': 'g0'},
        )
        state = _state_dict([('g0', grp_rec)], Rwall={'EXT_OLD': _enc(Q(-7)), 'COL_KEEP': _enc(Q(3))})
        geom = dict(
            cells=[
                dict(cell_id='EXT_NEW', kind='exterior', index=0, start_volume_m3=_enc(Q(10)), end_volume_m3=_enc(Q(10))),
                dict(cell_id='COL_KEEP', kind='collar', index=1, start_volume_m3=_enc(Q(10)), end_volume_m3=_enc(Q(10))),
            ],
            transfers=[],
            identity_start_cells=[dict(parent_cell_id='EXT_OLD', cell_id='EXT_NEW')],
        )
        plan = s8.prepare_transport_disposition(state, geom, parent_state_id='st-0')
        self.assertEqual(plan.active_pairs, ('g0',))
        self.assertEqual(plan.cell_anomaly_j, {'COL_KEEP': Q(50), 'EXT_NEW': Q(100)})
        # Start-valued Rwall is not copied into post_transport_state (only Rpre in group_fields travels in plan).
        self.assertNotIn('Rwall', plan.post_transport_state)
        self.assertEqual(s8.start_cell_map(geom), {'EXT_OLD': 'EXT_NEW', 'COL_KEEP': 'COL_KEEP'})

        # Split parent_cell_id (ambiguous 1-to-2) folds cleanly with unrenamed_start_cell.
        geom_split = copy.deepcopy(geom)
        geom_split['cells'].append(
            dict(cell_id='EXT_NEW_2', kind='exterior', index=2, start_volume_m3=_enc(Q(5)), end_volume_m3=_enc(Q(5))))
        geom_split['identity_start_cells'].append(dict(parent_cell_id='EXT_OLD', cell_id='EXT_NEW_2'))
        folded_split = s8.prepare_transport_disposition(state, geom_split, parent_state_id='st-0')
        self.assertEqual(folded_split.active_pairs, ())
        self.assertEqual(folded_split.retired_pairs[0]['reason'], 'unrenamed_start_cell')
        self.assertNotIn('Rwall', folded_split.post_transport_state)

        # Rename failure on A sharing mappable EXT_OLD -> EXT_NEW with moving sibling B folds B jointly.
        _, mov_a = _pair_dict('mov-a', face_id='f-a', h_by_cell={'ORPHAN': Q(10), 'EXT_OLD': Q(5)}, kind='collar-moving-v2')
        _, mov_b = _pair_dict('mov-b', face_id='f-b', h_by_cell={'EXT_OLD': Q(20)}, kind='collar-moving-v2')
        folded_sib = s8.prepare_transport_disposition(
            _state_dict([('mov-a', mov_a), ('mov-b', mov_b)]), geom, parent_state_id='st-0')
        self.assertEqual(folded_sib.active_pairs, ())
        sib_ret = {r['pair_id']: r['reason'] for r in folded_sib.retired_pairs}
        self.assertEqual(sib_ret, {'mov-a': 'unrenamed_start_cell', 'mov-b': 'group_foldback:mov-a'})

    def test_regional_workflow_borrows_source_flow_stage_and_retries_member_id(self):
        from atlas_tectonics._private.integration.heat import contact_build
        from atlas_tectonics._private.integration.heat.contact_history import Unresolved
        from atlas_tectonics.integration.coupling import regional_workflow as rw

        grp_rec = dict(
            kind='collar-moving-v2',
            members=['trench-0-2', 'collar-inner'],
            contacts=[['face-trench', 1], ['face-inner', -1]],
            birth_time_s=_enc(Q(0)),
            age=1,
            h_by_cell={'A': _enc(Q(100))},
            provenance={'group': 'grp-0'},
        )
        raw_state = {'s8-layer-v1': _state_dict([('grp-0', grp_rec)])}
        graph_rec = _graph([('A', 10, 10)], [])
        seen_calls, seen_plans = [], []

        def producer(layer_state, geometry, *, mesh, source_flow_stage, cell_map,
                     transfer_index, triggers_by_pair, lease, cancel, material, state, walls=None, partition=None, exchanges=()):
            self.assertIs(state, raw_state)
            seen_calls.append((mesh, source_flow_stage, cell_map, triggers_by_pair))
            return {'grp-0': dict(
                post_record=_post(grp_rec, {'A': Q(100)}, layers={}),
                transfer_anomaly_j={},
                group_fields={'Rpre': {'A': Q(5)}},
            )}, {}, dict(origin_rounding_k=_enc(Q(1, 2**61)), retained_origins={'A': _enc(Q(1000))},
                         next_origin_rounding_k=_enc(Q(1, 2**60)))

        wf = object.__new__(rw.CollarWorkflow)
        wf._head = {'key': 'h0', 'sequence': 0}
        wf._state = SimpleNamespace(result_id='c0')
        wf._exterior_state = SimpleNamespace(state_id='st-parent')
        wf._store = object()

        def fake_transport(ext_state, sfs, graph, **kwargs):
            seen_plans.append(kwargs.get('layer_plan'))
            return SimpleNamespace(result='tr-res', finite_proposal=None)

        heat_calls = [0]

        def fake_heat(step, mesh, **kwargs):
            heat_calls[0] += 1
            if heat_calls[0] == 1:
                raise Unresolved({'collar-inner': ['range_miss']})
            return 'heat-ok'

        wf._exterior_owner = SimpleNamespace(
            _definition={'method': 'implicit-upwind', 's8-layer-v1': True},
            _heat_label='other',
            _budget=WorkBudget(64 << 20),
            transport=fake_transport,
            heat=fake_heat,
            finish=lambda *a, **kw: 'ext1',
        )
        wf._collar = SimpleNamespace(
            _native=SimpleNamespace(_material=object()),
            _check_source_flow_stage=lambda s: None,
            transport_from_spatial=lambda *a, **kw: 'col-tr',
            heat_from_spatial=lambda *a, **kw: 'col-heat',
            endpoint_from_transport=lambda *a, **kw: 'endpoint-ok',
        )
        wf._refresh = lambda: None
        wf._is_spatial = lambda: True
        wf._validate_differential_solution = lambda *a, **kw: graph_rec
        wf._publish = lambda *a, **kw: 'published'
        sentinel_stage = SimpleNamespace(source_stage='q2-mechanics-sentinel')
        with (
            mock.patch.object(contact_build, 'produce', producer),
            mock.patch.object(rw._COMPACT_SPATIAL, 'logical_record', lambda _s: raw_state),
            mock.patch.object(rw._LIVE_SPATIAL, 'shared_read', lambda _g: nullcontext()),
            mock.patch.object(rw._LIVE_SPATIAL, 'shared_bytes', lambda _g: nullcontext()),
            mock.patch.object(rw._LIVE_SPATIAL, 'record_access', lambda _g, scope=None: nullcontext(graph_rec)),
            mock.patch.object(rw._LIVE_SPATIAL, 'release_bounds', lambda _b: None),
        ):
            out = wf.advance_spatial(
                sentinel_stage, 'bnds', 'mesh-obj',
                differential_interval='iv',
                differential_partition='part',
                differential_solution='sol',
            )

        self.assertEqual(out, 'published')
        self.assertEqual(heat_calls[0], 2)
        # On retry after heat Unresolved on member 'collar-inner', grp-0 is already triggered so producer is not re-run.
        self.assertEqual([(c[0], c[1]) for c in seen_calls], [('mesh-obj', sentinel_stage)])
        self.assertEqual(seen_plans[0].active_pairs, ('grp-0',))
        self.assertEqual(seen_plans[0].post_transport_state['origin_rounding_k'], _enc(Q(1, 2**61)))
        self.assertNotIn('retained_origins', seen_plans[1].post_transport_state)
        self.assertEqual(seen_plans[1].active_pairs, ())
        self.assertEqual(seen_plans[1].retired_pairs[0]['reason'], 'range_miss')
        # source_flow_stage is borrowed for prep only, never stored in the plan.
        self.assertNotIn('q2-mechanics-sentinel', _json(seen_plans[0].post_transport_state).decode('utf-8'))
        self.assertNotIn('q2-mechanics-sentinel', _json(seen_plans[0].binding_record()).decode('utf-8'))

    def test_producer_refusal_folds_only_affected_group_and_preserves_disjoint_group(self):
        from atlas_tectonics._private.integration.heat import contact_build
        from atlas_tectonics._private.integration.heat.contact_history import Unresolved
        from atlas_tectonics.integration.coupling import regional_workflow as rw

        grp_a = dict(
            kind='collar-moving-v2', members=['m-a'], contacts=[['f-a', 1]],
            birth_time_s=_enc(Q(0)), age=1, h_by_cell={'A_OLD': _enc(Q(50))}, provenance={'group': 'A'},
        )
        grp_b = dict(
            kind='collar-moving-v2', members=['m-b'], contacts=[['f-b', 1]],
            birth_time_s=_enc(Q(0)), age=1, h_by_cell={'B_OLD': _enc(Q(100))}, provenance={'group': 'B'},
        )
        raw_state = {'s8-layer-v1': _state_dict([('grp-a', grp_a), ('grp-b', grp_b)])}
        graph_rec = dict(
            cells=[
                dict(cell_id='A_NEW', kind='exterior', index=0, start_volume_m3=_enc(Q(10)), end_volume_m3=_enc(Q(10))),
                dict(cell_id='B_NEW', kind='exterior', index=1, start_volume_m3=_enc(Q(10)), end_volume_m3=_enc(Q(9))),
                dict(cell_id='B_DST', kind='exterior', index=2, start_volume_m3=_enc(Q(10)), end_volume_m3=_enc(Q(11))),
            ],
            transfers=[dict(face_id='f-b-move', donor='B_NEW', receiver='B_DST', volume_m3=_enc(Q(1)))],
            identity_start_cells=[
                dict(parent_cell_id='A_OLD', cell_id='A_NEW'),
                dict(parent_cell_id='B_OLD', cell_id='B_NEW'),
            ],
        )
        seen_maps, seen_plans = [], []

        def producer(layer_state, geometry, *, mesh, source_flow_stage, cell_map,
                     transfer_index, triggers_by_pair, lease, cancel, material, state, walls=None, partition=None, exchanges=()):
            seen_maps.append(cell_map)
            return {'grp-b': dict(
                post_record=_post(grp_b, {'B_NEW': Q(70), 'B_DST': Q(30)}, layers={}),
                transfer_anomaly_j={('f-b-move', 'B_NEW', 'B_DST'): Q(30)},
                group_fields={'Rpre': {'B_NEW': Q(0)}},
            )}, {'grp-a': ['a_failed']}, None

        wf = object.__new__(rw.CollarWorkflow)
        wf._head = {'key': 'h0', 'sequence': 0}
        wf._state = SimpleNamespace(result_id='c0')
        wf._exterior_state = SimpleNamespace(state_id='st-parent')
        wf._store = object()
        wf._exterior_owner = SimpleNamespace(
            _definition={'method': 'implicit-upwind', 's8-layer-v1': True},
            _heat_label='other',
            _budget=WorkBudget(64 << 20),
            transport=lambda *a, **kw: (seen_plans.append(kw.get('layer_plan')),
                                        SimpleNamespace(result='tr', finite_proposal=None))[1],
            heat=lambda *a, **kw: 'heat-ok',
            finish=lambda *a, **kw: 'ext1',
        )
        wf._collar = SimpleNamespace(
            _native=SimpleNamespace(_material=object()),
            _check_source_flow_stage=lambda s: None,
            transport_from_spatial=lambda *a, **kw: 'col-tr',
            heat_from_spatial=lambda *a, **kw: 'col-heat',
            endpoint_from_transport=lambda *a, **kw: 'endpoint-ok',
        )
        wf._refresh = lambda: None
        wf._is_spatial = lambda: True
        wf._validate_differential_solution = lambda *a, **kw: graph_rec
        wf._publish = lambda *a, **kw: 'published'
        with (
            mock.patch.object(contact_build, 'produce', producer),
            mock.patch.object(rw._COMPACT_SPATIAL, 'logical_record', lambda _s: raw_state),
            mock.patch.object(rw._LIVE_SPATIAL, 'shared_read', lambda _g: nullcontext()),
            mock.patch.object(rw._LIVE_SPATIAL, 'shared_bytes', lambda _g: nullcontext()),
            mock.patch.object(rw._LIVE_SPATIAL, 'record_access', lambda _g, scope=None: nullcontext(graph_rec)),
            mock.patch.object(rw._LIVE_SPATIAL, 'release_bounds', lambda _b: None),
        ):
            out = wf.advance_spatial(
                SimpleNamespace(), 'bnds', 'mesh-obj',
                differential_interval='iv', differential_partition='part', differential_solution='sol',
            )
        self.assertEqual(out, 'published')
        self.assertEqual(seen_maps, [{'A_OLD': 'A_NEW', 'B_OLD': 'B_NEW'}])
        self.assertEqual(seen_plans[0].active_pairs, ('grp-b',))
        self.assertEqual(seen_plans[0].retired_pairs[0]['pair_id'], 'grp-a')
        self.assertEqual(seen_plans[0].retired_pairs[0]['reason'], 'a_failed')
        self.assertEqual(seen_plans[0].transfer_anomaly_j, {('f-b-move', 'B_NEW', 'B_DST'): Q(30)})

        # Unknown Unresolved id from producer is rethrown rather than swallowed.
        with (
            mock.patch.object(contact_build, 'produce', side_effect=Unresolved({'unknown-id': ['bogus']})),
            mock.patch.object(rw._COMPACT_SPATIAL, 'logical_record', lambda _s: raw_state),
            mock.patch.object(rw._LIVE_SPATIAL, 'shared_read', lambda _g: nullcontext()),
            mock.patch.object(rw._LIVE_SPATIAL, 'shared_bytes', lambda _g: nullcontext()),
            mock.patch.object(rw._LIVE_SPATIAL, 'record_access', lambda _g, scope=None: nullcontext(graph_rec)),
            mock.patch.object(rw._LIVE_SPATIAL, 'release_bounds', lambda _b: None),
            self.assertRaises(Unresolved),
        ):
            wf.advance_spatial(
                SimpleNamespace(), 'bnds', 'mesh-obj',
                differential_interval='iv', differential_partition='part', differential_solution='sol',
            )


if __name__ == '__main__':
    unittest.main()
