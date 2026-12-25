"""Small adopted-chain fixtures for the offline report. No solver.
SPDX-License-Identifier: AGPL-3.0-only
"""
from contextlib import closing
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import numpy as np

from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.codecs import compact_restart_store
from atlas_tectonics._private.codecs.compact_restart_store import CompactRestartStore
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.codecs.heat_ledger_tables import CompactHeatSnapshot
from atlas_tectonics._private.codecs.interval_catalog import CatalogEntry
from atlas_tectonics._private.integration import reopen_fresh_restart as reader, width_gate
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


def _fixture(path, scope, *, intervals=1, seal=CompactRestartStore.seal_and_promote, extra_mass=0, **overrides):
    with CompactRestartStore.create_migration(path, scope=scope, workflow_id='1'*64, **_IDS) as store:
        root = CollarWorkflow._key('root', store.workflow_id)
        def head(key, i, refs):
            return dict(key=key, sequence=i, workflow_id=store.workflow_id, funding_id='f',
                        state=dict(result_id='c'+str(i)), exterior_state=dict(
                            state_id='s'+str(i), funding_id='f', record_blobs=refs))
        blob = np.frombuffer(canonical_json(_state(0)), dtype=np.uint8)
        meta = head(root, 0, dict(state=dict(array='spatial-record:state', bytes=blob.nbytes,
                                            sha256=sha256(blob).hexdigest())))
        meta.update(geometry_family='differential-plate-component-partition-v1', exterior_owner={'finite_stocks': {}})
        store.put(root, {'spatial-record:state': blob, 'component_mass_kg': np.array([[4.], [7.]]),
                         'enthalpy_j': np.array([10.])}, meta)
        seal(store, root)
        parent = root
        for i in range(1, intervals+1):
            store.start_next_interval(**_IDS)
            key = CollarWorkflow._key('successor', parent)
            _successor(store, head, parent, key, i, extra_mass, overrides)
            seal(store, key)
            parent = key


def _successor(store, head, parent, key, i, extra_mass, overrides):
    scope, budget = store.scope, store.scope.run_budget
    ledger = dict(exact_source_energy_j=enc(4), exact_outward_boundary_energy_j=enc(3))
    with closing(CompactHeatSnapshot.from_components(ledger, {'x': np.array([1.])}, scope=scope)) as snap:
        receipt = snapshot_store.save(store.candidate, snap, bindings={})
        heat_id = snap.result_id
    policy, transport, exchange = _measure(budget)
    rows = dict(state=dict(_state(i), measure_policy=policy), exchange=exchange, transport=transport,
                heat=dict(checkpoint=receipt))
    refs = records.publish_records(store.candidate, rows, budget=budget, source_producer={})
    meta = head(key, i, dict(state=refs.pop('state')))
    meta['exterior_state'].update(parent_state_id=f's{i-1}', collar_state_id=f'c{i}')
    meta.update(parent_key=parent, advance=dict(source_audit_id='a'), exterior_advance=dict(
        parent_state_id=f's{i-1}', parent_collar_state_id=f'c{i-1}', state_id=f's{i}', source_audit_id='a',
        global_transport_id='t', joined_heat_id=heat_id, record_blobs=refs))
    meta['exterior_advance'].update(overrides)
    store.put(key, {'component_mass_kg': np.array([[4.+i+extra_mass], [7.-i]]), 'enthalpy_j': np.array([10.+2*i]),
                    'source-audit:enthalpy_before_sources_j': np.array([10.]),
                    'source-audit:enthalpy_after_sources_j': np.array([12.]),
                    'source-audit:requested_source_energy_j': np.array([2.5])}, meta)


class RetainedBalanceTests(unittest.TestCase):
    def setUp(self):
        self.budget = WorkBudget(512 << 20)

    def _pending(self, path, results, *, legacy=False):
        guard = NS(phase=lambda _: None, check=lambda: False)
        root = CollarWorkflow._key('root', '1'*64)
        def seal(writer, key):
            sealed = writer.seal_pending(key, record_head=lambda _: None)
            entry = CatalogEntry.from_wire(sealed['entry'])
            pins = dict(expected_sha256=entry.file_sha256, expected_logical_seal=entry.logical_seal,
                        head=entry.head, expected_catalog_digest=sealed['expected_catalog_digest'], **_IDS)
            runner = dict(workflow_id=writer.workflow_id, head=entry.head.to_wire(), **_IDS,
                          widths=width_gate.WidthTable(entry.interval).wire())
            producer = dict(root={'root_key': root}, entry=sealed['entry'], sealed=sealed, runner=runner,
                            interval=entry.interval)
            if results:
                saved = results[-1]['retained_balance']
                producer.update(parent_key=saved['endpoint']['key'], parent_balance=None if legacy else saved,
                                parent_widths=results[-1]['widths'])
            result = {}
            results.append(result)
            reads = []
            read = CompactRestartStore._read_arrays
            def counted(store, invocation, arrays, budget):
                reads.append(invocation)
                return read(store, invocation, arrays, budget)
            reader_budget = WorkBudget(512 << 20)
            with (closing(create_retained_scope(reader_budget, process_epoch='reader')) as scope,
                  patch.object(CompactRestartStore, '_read_arrays', counted)):
                reader._records_only(compact_restart_store, catalog=path, scope=scope, producer=producer,
                    mode='interval' if entry.interval else 'root', record=result, save=lambda: None,
                    checks={}, guard=guard)
                self.assertEqual(reads, [producer['parent_key'], key] if legacy and entry.interval else [key])
            self.assertEqual(reader_budget.reserved_bytes, 0)
            writer.store_set.adopt_and_promote(**pins)
            writer._pending_candidate.close()
        return seal

    def test_incremental_matches_adopted_report_and_reuses_parent(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy), tempfile.TemporaryDirectory() as tmp:
                path, results = Path(tmp)/'catalog.json', []
                with closing(create_retained_scope(self.budget, process_epoch='write')) as scope:
                    _fixture(path, scope, intervals=2, seal=self._pending(path, results, legacy=legacy))
                with closing(create_retained_scope(self.budget, process_epoch='read')) as scope:
                    with report.report_catalog(path, scope=scope) as offline:
                        balances = [r['retained_balance'] for r in results]
                        self.assertEqual([b['interval_balance'] for b in balances[1:]], offline['intervals'])
                        self.assertEqual(balances[-1]['accounted']['total_mass_kg'], enc(20))
                        self.assertEqual(balances[-1]['accounted']['enthalpy_j'], enc(Q(105, 4)))
                        canonical_json(balances)
                self.assertEqual(self.budget.reserved_bytes, 0)

    def test_nonclosing_pending_mass_keeps_residual_and_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, results = Path(tmp)/'catalog.json', []
            with closing(create_retained_scope(self.budget, process_epoch='write')) as scope:
                with self.assertRaisesRegex(reader.ReaderRefused, 'did not close'):
                    _fixture(path, scope, seal=self._pending(path, results), extra_mass=1)
            row = results[-1]['retained_balance']['interval_balance']
            self.assertEqual(row['conservation']['accounted_residual']['component_mass_kg:0'], enc(1))
            self.assertFalse(row['conservation']['accounted_closed'])

    def test_outside_scope_is_inherited_without_opening_data(self):
        store = NS(store_set=NS(pending_entry=NS(interval=0)))
        saved = report.pending_balance(store, {}, root={'geometry_family': 'common-rigid'})
        self.assertEqual(saved, {'status': 'not_applicable'})
        store.store_set.pending_entry = NS(interval=1)
        self.assertEqual(report.pending_balance(store, {'parent_balance': saved}), saved)

    def test_saved_parent_totals_need_the_producer_or_adoption_pin(self):
        F = reader.F
        with tempfile.TemporaryDirectory() as tmp:
            verdict = dict(schema=F.VERDICT_SCHEMA, widths={}, retained_balance={'accounted': _values(1)})
            pin = sha256(F.canonical(verdict)).hexdigest()
            receipt = dict(reused_initial_cache=dict(verdict_sha256=pin))
            path = F.verdict_path(tmp, 0)
            path.write_bytes(F.canonical(verdict))
            self.assertEqual(reader._parent_evidence(tmp, receipt, None)[1], verdict['retained_balance'])
            self.assertIsNone(reader._parent_evidence(tmp, {}, None)[1])
            verdict['retained_balance']['accounted'] = _values(2)
            path.write_bytes(F.canonical(verdict))
            with self.assertRaisesRegex(F.FreshRefused, 'recorded SHA-256'):
                reader._parent_evidence(tmp, receipt, None)
            gate = dict(parent_verdict=verdict, parent_adopted=dict(verdict_sha256=pin),
                        lineage=dict(records=[dict(verdict_sha256=sha256(F.canonical(verdict)).hexdigest())]))
            with self.assertRaisesRegex(reader.ReaderRefused, 'differs from its adoption'):
                reader._parent_evidence(tmp, {}, gate)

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


class InventorySectionExactTests(unittest.TestCase):
    def test_exterior_carrysum_exact_parity_and_types(self):
        from atlas_tectonics.integration.coupling import regional_inventory as inv
        from atlas_tectonics.integration.coupling.regional_workflow import _inventory_sections

        budget = WorkBudget(64 << 20)
        arrays = dict(component_mass_kg=np.array([[1.], [2.]]), enthalpy_j=np.array([3.]))
        record = dict(projection_accounts=_values())
        wide = (1 << 2048) + 123
        cells = [
            dict(exact={'component_mass_kg:0': ['-6', '4'], 'component_mass_kg:1': ['0', '7'],
                        'enthalpy_j': ['0x10', '-0x2']}),
            dict(exact={'component_mass_kg:0': ['5', '-3'], 'component_mass_kg:1': ['-0x10', '0x3'],
                        'enthalpy_j': ['1', str(wide)]}),
            dict(exact={'component_mass_kg:0': ['0'], 'component_mass_kg:1': ['16', '3'],
                        'enthalpy_j': ['-1', str(wide)]}),
        ]
        # Distinct wide odd denominators exercise multiple CarrySum levels.
        for k in range(1, 9):
            den = str((1 << 192) + 2*k + 1)
            cells.append(dict(exact={'component_mass_kg:0': [str(k), den],
                                     'component_mass_kg:1': [str(-k), den],
                                     'enthalpy_j': ['1', str((1 << 64) + 2*k + 1)]}))
        for balance in (False, True):
            for sample in ([], cells):
                with patch.object(inv, '_MPQ', None):
                    ref = _inventory_sections(arrays, record, sample, budget, balance=balance)['exterior']
                got = _inventory_sections(arrays, record, sample, budget, balance=balance)['exterior']
                self.assertEqual(set(got), set(ref))
                for name, value in got.items():
                    self.assertIs(type(value), Q)
                    self.assertIs(type(value.numerator), int)
                    self.assertIs(type(value.denominator), int)
                    self.assertEqual((value.numerator, value.denominator),
                                     (ref[name].numerator, ref[name].denominator))
                if not sample:
                    self.assertTrue(all((v.numerator, v.denominator) == (0, 1) for v in got.values()))
        # Confirm exact cancellation on the wide pair terms and positive denominator canonicalisation.
        sample = cells[:3]
        got = _inventory_sections(arrays, record, sample, budget)['exterior']
        self.assertEqual((got['enthalpy_j'].numerator, got['enthalpy_j'].denominator), (-8, 1))
        self.assertEqual((got['component_mass_kg:0'].numerator, got['component_mass_kg:0'].denominator), (-19, 6))
        self.assertEqual((got['component_mass_kg:1'].numerator, got['component_mass_kg:1'].denominator), (0, 1))
