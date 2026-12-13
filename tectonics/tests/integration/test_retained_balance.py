"""Small adopted-chain fixtures for the offline report. No solver.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import closing
from fractions import Fraction as Q
from pathlib import Path
import tempfile
import unittest

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.codecs.compact_restart_store import CompactRestartStore
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.codecs.heat_ledger_tables import CompactHeatSnapshot
from atlas_tectonics._private.integration import retained_balance as report
from atlas_tectonics._private.integration.geometry import spatial_records_patch as records
from atlas_tectonics._private.integration.heat import snapshot_store
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.coupling.regional_inventory import _encoded as enc
from atlas_tectonics.integration.coupling.regional_workflow import CollarWorkflow
from atlas_tectonics.integration.geometry.dual_measures import B_NAME, transport_audit
from atlas_tectonics.integration.resources import canonical_json

_IDS = dict(producer_identity='2'*64, runtime_identity='3'*64)
_NAMES = ('component_mass_kg:0', 'component_mass_kg:1', 'enthalpy_j')


def _values(a=0, b=0, e=0):
    return dict(zip(_NAMES, map(enc, (a, b, e)), strict=True))


def _state(i):
    stock = dict(stock_id='source', kind='source', exact=_values(3-i, 1, 5-i),
                 lineage=dict(admission_projection=_values(e=Q(1, 4))))
    finite = dict(owner_id='finite', stocks=[stock], projection_accounts={'source': _values(e=Q(i, 4))})
    return dict(state_id='s'+str(i), finite_stock_state=finite, cells=[dict(exact=_values(3, 2+i, 5+i))],
                projection_accounts=_values(e=Q(3*i, 4)))


def _measure(budget):
    graph = dict(cells=[dict(cell_id='x', start_volume_m3=enc(1), end_volume_m3=enc(1))])
    policy = {name: enc(1) for name in ('max_relative_material_error', 'max_l1_material_error_m3',
                                       'max_relative_rebase', 'max_l1_rebase_m3')}
    stocks = {B_NAME: [enc(1)]}
    transport = dict(result_id='t', geometry_id='g', exact_input_stocks=stocks, exact_stocks=stocks,
                     exact_projection_accounts={B_NAME: [enc(0)]})
    audit = transport_audit(graph, transport, {'x': Q(1)}, policy, budget=budget)
    return policy, transport, dict(dual_measure_audit=audit, finite_proposal=dict(graph=graph))


def _fixture(path, scope, **overrides):
    budget = scope.run_budget
    with CompactRestartStore.create_migration(path, scope=scope, workflow_id='1'*64, **_IDS) as store:
        root = CollarWorkflow._key('root', store.workflow_id)
        def head(key, i, refs):
            return dict(key=key, sequence=i, workflow_id=store.workflow_id, funding_id='f',
                        state=dict(result_id='c'+str(i)), exterior_state=dict(
                            state_id='s'+str(i), funding_id='f', record_blobs=refs))
        blob = np.frombuffer(canonical_json(_state(0)), dtype=np.uint8)
        meta = head(root, 0, dict(state=dict(array='spatial-record:state', bytes=blob.nbytes)))
        store.put(root, {'spatial-record:state': blob, 'component_mass_kg': np.array([[4.], [7.]]),
                         'enthalpy_j': np.array([10.])}, meta)
        store.seal_and_promote(root)
        store.start_next_interval(**_IDS)
        key = CollarWorkflow._key('successor', root)
        ledger = dict(exact_source_energy_j=enc(4), exact_outward_boundary_energy_j=enc(3))
        with closing(CompactHeatSnapshot.from_components(ledger, {'x': np.array([1.])}, scope=scope)) as snap:
            receipt = snapshot_store.save(store.candidate, snap, bindings={})
            heat_id = snap.result_id
        policy, transport, exchange = _measure(budget)
        rows = dict(state=dict(_state(1), measure_policy=policy), exchange=exchange, transport=transport,
                    heat=dict(checkpoint=receipt))
        refs = records.publish_records(store.candidate, rows, budget=budget, source_producer={})
        meta = head(key, 1, dict(state=refs.pop('state')))
        meta['exterior_state'].update(parent_state_id='s0', collar_state_id='c1')
        meta.update(parent_key=root, advance=dict(source_audit_id='a'), exterior_advance=dict(
            parent_state_id='s0', parent_collar_state_id='c0', state_id='s1', source_audit_id='a',
            global_transport_id='t', joined_heat_id=heat_id, record_blobs=refs))
        meta['exterior_advance'].update(overrides)
        store.put(key, {'component_mass_kg': np.array([[5.], [6.]]), 'enthalpy_j': np.array([12.]),
                        'source-audit:enthalpy_before_sources_j': np.array([10.]),
                        'source-audit:enthalpy_after_sources_j': np.array([12.]),
                        'source-audit:requested_source_energy_j': np.array([2.5])}, meta)
        store.seal_and_promote(key)


class RetainedBalanceTests(unittest.TestCase):
    def setUp(self):
        self.budget = WorkBudget(512 << 20)

    def test_adopted_root_and_compact_successor(self):
        # Mass (10,10) both times. Physical heat 20 -> 22, projection +1.
        # Issued source 2 (requested 2.5), joined 4, outward 3, so net +3.
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory)/'catalog.json')
            with closing(create_retained_scope(self.budget, process_epoch='write')) as scope:
                _fixture(path, scope)
            with closing(create_retained_scope(self.budget, process_epoch='read')) as scope:
                with report.report_catalog(path, scope=scope, recompute=True) as result:
                    canonical_json(result)
                    self.assertEqual(result['r0_comparison'], 'UNRESOLVED')
                    row, = result['intervals']
                    self.assertTrue(row['material_m3']['recomputed_equal'])
                    balance = row['conservation']
                    self.assertTrue(balance['accounted_closed'])
                    self.assertEqual(balance['physical_residual']['enthalpy_j'], enc(-1))
                    self.assertEqual(balance['heat_j']['issued_minus_requested'], enc(Q(-1, 2)))
        self.assertEqual(self.budget.reserved_bytes, 0)

    def test_sealed_successor_with_mismatched_bindings(self):
        for field, message in (('parent_state_id', 'retained parent'), ('joined_heat_id', 'heat source'),
                               ('global_transport_id', 'another transport')):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                path = str(Path(directory)/'catalog.json')
                with closing(create_retained_scope(self.budget, process_epoch='write')) as scope:
                    _fixture(path, scope, **{field: '0'*64})
                with closing(create_retained_scope(self.budget, process_epoch='read')) as scope:
                    with self.assertRaisesRegex(ValueError, message), report.report_catalog(path, scope=scope):
                        self.fail('accepted mismatched '+field)

    def test_cross_component_transfer_and_reversed_outward(self):
        fields = dict(component_mass_kg=np.array([[4.], [7.]]), enthalpy_j=np.array([10.]))
        state = _state(0)
        def inventory():
            return report._inventory(fields, state, state['cells'], self.budget, None)
        parent = inventory()
        state['cells'][0]['exact'] = _values(2, 3, 5)
        change = report._balance(parent, inventory(), dict(net=0))
        self.assertEqual(change['accounted_residual']['total_mass_kg'], enc(0))
        self.assertFalse(change['accounted_closed'])
        source = {'source-audit:'+k: np.array([0.]) for k in report._SOURCES}
        energy = report._net_heat(source, dict(exact_source_energy_j=enc(3), exact_outward_boundary_energy_j=enc(-3)))
        self.assertEqual(report._balance(parent, parent, energy)['accounted_residual']['enthalpy_j'], enc(-6))
        state['finite_stock_state']['projection_accounts']['extra'] = _values()
        with self.assertRaisesRegex(ValueError, 'incomplete finite stock'):
            inventory()
        del state['finite_stock_state']['projection_accounts']['extra']
        del state['projection_accounts']['enthalpy_j']
        with self.assertRaises(KeyError):
            inventory()
        del state['finite_stock_state']
        with self.assertRaises(KeyError):
            inventory()

    def test_stored_l1_and_zero_geometry(self):
        policy, transport, exchange = _measure(self.budget)
        exchange['dual_measure_audit']['end_l1_m3'] = enc(2)
        row = report._audit(exchange, policy, 't', budget=self.budget)
        self.assertFalse(row['contraction'])
        self.assertFalse(row['within_l1_limits'])
        self.assertIsNone(row['recomputed_equal'])
        self.assertFalse(report._audit(exchange, policy, 't', budget=self.budget,
                                       transport=transport)['recomputed_equal'])
        exchange['finite_proposal']['graph']['cells'][0]['end_volume_m3'] = enc(0)
        with self.assertRaisesRegex(TectonicsError, 'local allowance'):
            report._audit(exchange, policy, 't', budget=self.budget, transport=transport)
