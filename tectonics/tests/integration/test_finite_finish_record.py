"""The finished finite-stock record without the issue/decode round trip (wave 5-6 unit T-2).

`finish_record` must give exactly the record the issued successor state gives: same fields, and a state_id equal to
the hash of the bytes the issue step writes. Fixture: the one-cell analytical case of
tools/e4_collar_finite_adoption.py.
"""
from concurrent.futures import CancelledError
from contextlib import ExitStack
from fractions import Fraction
import gc
import unittest
from unittest import mock

from threadpoolctl import threadpool_limits

from atlas_tectonics.integration.coupling.spatial_reservoir import PreparedFiniteStocks
from atlas_tectonics.integration.coupling.spatial_transport import PreparedSpatialTransport
from atlas_tectonics.integration.heat.mimetic_heat import _enc
from atlas_shared.execution.budgets import WorkBudget, _drop_preserved_workspaces

NAMES = ('component_mass_kg:0', 'component_mass_kg:1', 'enthalpy_j', 'tracer:damage', 'tracer:accumulated_strain_ii')
NONNEGATIVE = tuple(name for name in NAMES if name != 'enthalpy_j')


class FinishRecordTests(unittest.TestCase):
    def test_finish_record_equals_the_issued_successor_record(self):
        graph = dict(cells=[dict(cell_id='physical', kind='exterior', start_volume_m3=_enc(1), end_volume_m3=_enc(2))],
                     transfers=[], source='independently declared analytical one-cell fixture',
                     physical_measure_receipts=[{'source_sha256': 'a' * 64}])
        stock = dict(stock_id='ridge', kind='source', lineage=dict(source='declared analytical stock:ridge'),
                     volume_m3=_enc(1), exact=dict(zip(NAMES, map(_enc, (3, 1, -2, 0, 0)), strict=True)))
        donor = {name: (amount,) for name, amount in
                 zip(NAMES, (Fraction(3, 2), Fraction(1, 2), Fraction(3), Fraction(0), Fraction(0)), strict=True)}
        exchange = dict(stock_id='ridge', physical_cell_id='physical', direction='supply', face_id='ridge:wall',
                        volume_m3=_enc(1), physical_certificate_id='analytic unit wall')
        budget = WorkBudget(64 << 20)
        with PreparedFiniteStocks('finish registry', [stock], field_names=NAMES, nonnegative_fields=NONNEGATIVE,
                                  budget=budget) as owner:
            proposal = owner.prepare(owner.initial(), graph, donor, [exchange], source_stage_id='source',
                                     transport_parent_id='spatial-parent')
            augmented, stocks = proposal._transport_inputs()
            with threadpool_limits(1), PreparedSpatialTransport(augmented, budget=budget) as operator:
                result = operator.advance(stocks, state_id='spatial-parent', source_stage_id='source',
                                          max_projection_errors=dict.fromkeys(NAMES, Fraction(1, 10**11)),
                                          nonnegative_fields=NONNEGATIVE)
            record = owner.finish_record(proposal, result)
            issued = owner._state({k: v for k, v in record.items() if k != 'state_id'}).record()
            self.assertEqual(record, issued)
            self.assertEqual(record['intervals'], 1)
            self.assertEqual(record['parent_state_id'], owner.initial().state_id)

    def test_partial_decode_fallback_borrowed_result_and_compact_parity(self):
        from atlas_tectonics._private.codecs.compact_restart_patch import member_span
        from atlas_tectonics._private.codecs.content_cache import create_retained_scope
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL

        graph = dict(cells=[dict(cell_id='physical', kind='exterior', start_volume_m3=_enc(1), end_volume_m3=_enc(2))],
                     transfers=[], source='independently declared analytical one-cell fixture',
                     physical_measure_receipts=[{'source_sha256': 'a' * 64}])
        stocks_spec = [
            dict(stock_id='ridge', kind='source', lineage=dict(source='declared analytical stock:ridge'),
                 volume_m3=_enc(1), exact=dict(zip(NAMES, map(_enc, (3, 1, -2, 0, 0)), strict=True))),
            dict(stock_id='idle', kind='source', lineage=dict(source='declared analytical stock:idle'),
                 volume_m3=_enc(0), exact=dict(zip(NAMES, map(_enc, (0, 0, 0, 0, 0)), strict=True))),
        ]
        donor = {name: (amount,) for name, amount in
                 zip(NAMES, (Fraction(3, 2), Fraction(1, 2), Fraction(3), Fraction(0), Fraction(0)), strict=True)}
        exchange = dict(stock_id='ridge', physical_cell_id='physical', direction='supply', face_id='ridge:wall',
                        volume_m3=_enc(1), physical_certificate_id='analytic unit wall')
        budget = WorkBudget(64 << 20)
        with PreparedFiniteStocks('finish registry', stocks_spec, field_names=NAMES, nonnegative_fields=NONNEGATIVE,
                                  budget=budget) as owner:
            proposal = owner.prepare(owner.initial(), graph, donor, [exchange], source_stage_id='source',
                                     transport_parent_id='spatial-parent')
            span = proposal._graph_span
            self.assertIsNotNone(span)
            self.assertEqual(member_span(proposal._encoded, 'graph'), span)
            augmented, stocks = proposal._transport_inputs()
            with threadpool_limits(1), PreparedSpatialTransport(augmented, budget=budget) as operator:
                result = operator.advance(stocks, state_id='spatial-parent', source_stage_id='source',
                                          max_projection_errors=dict.fromkeys(NAMES, Fraction(1, 10**11)),
                                          nonnegative_fields=NONNEGATIVE)
            partial = owner.finish_record(proposal, result)
            from atlas_tectonics.integration.coupling import spatial_ale as ale
            issued = ale._issue(ale.SpatialALEGraph, graph, budget)
            with ExitStack() as inputs:
                joined, _, _ = owner._prepare_joined(owner.initial(), graph, donor, [exchange],
                    source_stage_id='source', transport_parent_id='spatial-parent', inputs=inputs, base_graph=issued)
                chunks = joined._chunks
                self.assertEqual(chunks.own_bytes, sum(len(p) for p in chunks.parts() if type(p) is bytes))
                self.assertEqual(joined._encoded, proposal._encoded)
                self.assertEqual(joined, proposal)
                self.assertEqual(owner.finish_record(joined, result), partial)
            with LIVE_SPATIAL.transport_access(result) as borrowed_r:
                borrowed = owner.finish_record(proposal, result, _result_record=borrowed_r)
                self.assertIn('cell_ids', borrowed_r)
            object.__setattr__(proposal, '_graph_span', None)
            fallback = owner.finish_record(proposal, result)
            self.assertEqual(partial, fallback)
            self.assertEqual(borrowed, fallback)

        # Compact proposal + CompactTransportSnapshot parity and clean borrow release.
        compact_budget = WorkBudget(64 << 20)
        scope = create_retained_scope(compact_budget, process_epoch='finish-r5b-test')
        try:
            with PreparedFiniteStocks('finish registry', stocks_spec, field_names=NAMES, nonnegative_fields=NONNEGATIVE,
                                      budget=compact_budget) as owner:
                with LIVE_SPATIAL.construction(scope, budget=compact_budget):
                    c_proposal = owner.prepare(owner.initial(), graph, donor, [exchange], source_stage_id='source',
                                               transport_parent_id='spatial-parent')
                    c_aug, c_stocks = c_proposal._transport_inputs()
                    with threadpool_limits(1), PreparedSpatialTransport(c_aug, budget=compact_budget) as operator:
                        c_result = operator.advance(c_stocks, state_id='spatial-parent', source_stage_id='source',
                                                    max_projection_errors=dict.fromkeys(NAMES, Fraction(1, 10**11)),
                                                    nonnegative_fields=NONNEGATIVE)
                c_direct = owner.finish_record(c_proposal, c_result)
                with LIVE_SPATIAL.transport_access(c_result) as borrowed_cr:
                    c_borrowed = owner.finish_record(c_proposal, c_result, _result_record=borrowed_cr)
                    self.assertIn('cell_ids', borrowed_cr)
                self.assertEqual(c_direct, fallback)
                self.assertEqual(c_borrowed, fallback)
                del c_proposal, c_result, c_aug, c_stocks
        finally:
            scope.close()
        self.assertEqual(compact_budget.reserved_bytes, 0)

    def test_failed_finish_record_releases_reservations(self):
        from atlas_tectonics._private.codecs.content_cache import create_retained_scope
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL

        graph = dict(cells=[dict(cell_id='physical', kind='exterior', start_volume_m3=_enc(1), end_volume_m3=_enc(2))],
                     transfers=[], source='independently declared analytical one-cell fixture',
                     physical_measure_receipts=[{'source_sha256': 'a' * 64}])
        stock = dict(stock_id='ridge', kind='source', lineage=dict(source='declared analytical stock:ridge'),
                     volume_m3=_enc(1), exact=dict(zip(NAMES, map(_enc, (3, 1, -2, 0, 0)), strict=True)))
        donor = {name: (amount,) for name, amount in
                 zip(NAMES, (Fraction(3, 2), Fraction(1, 2), Fraction(3), Fraction(0), Fraction(0)), strict=True)}
        exchange = dict(stock_id='ridge', physical_cell_id='physical', direction='supply', face_id='ridge:wall',
                        volume_m3=_enc(1), physical_certificate_id='analytic unit wall')
        for compact in (False, True):
            with self.subTest(compact=compact):
                budget = WorkBudget(64 << 20)
                scope = create_retained_scope(budget, process_epoch=f'finish-fail-{compact}') if compact else None
                try:
                    with PreparedFiniteStocks('finish registry', [stock], field_names=NAMES,
                                              nonnegative_fields=NONNEGATIVE, budget=budget) as owner:
                        ctx = LIVE_SPATIAL.construction(scope, budget=budget) if compact else ExitStack()
                        with ctx:
                            proposal = owner.prepare(owner.initial(), graph, donor, [exchange],
                                                     source_stage_id='source', transport_parent_id='spatial-parent')
                            augmented, stocks = proposal._transport_inputs()
                            with threadpool_limits(1), PreparedSpatialTransport(augmented, budget=budget) as operator:
                                result = operator.advance(stocks, state_id='spatial-parent', source_stage_id='source',
                                                          max_projection_errors=dict.fromkeys(NAMES, Fraction(1, 10**11)),
                                                          nonnegative_fields=NONNEGATIVE)
                        with mock.patch.object(owner, '_finished_record', side_effect=CancelledError('stopped')):
                            with self.assertRaises(CancelledError) as caught:
                                owner.finish_record(proposal, result)
                        exc = caught.exception
                        del proposal, result, augmented, stocks
                finally:
                    if scope is not None:
                        scope.close()
                _drop_preserved_workspaces(exc)
                del exc, caught
                gc.collect()
                self.assertEqual(budget.reserved_bytes, 0)

    def test_failed_spatial_owner_finish_releases_reservations(self):
        from types import SimpleNamespace
        import numpy as np
        from atlas_tectonics._private.codecs.content_cache import create_retained_scope
        from atlas_tectonics._private.integration.geometry import exchange_record_patch as ER
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
        from atlas_tectonics.integration.coupling import spatial_ale as ale
        from atlas_tectonics.integration.coupling import spatial_owner as SO

        graph = dict(cells=[dict(cell_id='physical', kind='exterior', source_key=['p0', 0],
                                 start_volume_m3=_enc(1), end_volume_m3=_enc(2))],
                     transfers=[], source='independently declared analytical one-cell fixture',
                     physical_measure_receipts=[{'source_sha256': 'a' * 64}],
                     end_time_s=_enc(1), end_support_id='sup-1', trajectory_id='traj-1',
                     trajectory={'segments': []}, grid_id='grid-1')
        stock = dict(stock_id='ridge', kind='source', lineage=dict(source='declared analytical stock:ridge'),
                     volume_m3=_enc(1), exact=dict(zip(NAMES, map(_enc, (3, 1, -2, 0, 0)), strict=True)))
        donor = {name: (amount,) for name, amount in
                 zip(NAMES, (Fraction(3, 2), Fraction(1, 2), Fraction(3), Fraction(0), Fraction(0)), strict=True)}
        exchange = dict(stock_id='ridge', physical_cell_id='physical', direction='supply', face_id='ridge:wall',
                        volume_m3=_enc(1), physical_certificate_id='analytic unit wall')
        metric = {'cells': [{'logical_cell_id': 'physical'}]}
        mesh = SimpleNamespace(geometry_id='mesh-1')
        heat = SimpleNamespace(
            result_id='h-1',
            descriptor=lambda: {'exact_cell_storage_residual_j': [_enc(0)]},
            plan_descriptor=lambda: {},
            array=lambda _k: np.array([1.0], dtype=np.float64),
        )
        collar = SimpleNamespace(
            state=SimpleNamespace(result_id='col-1', fields=SimpleNamespace(array=lambda _k: np.array([0.0])))
        )
        for compact in (False, True):
            with self.subTest(compact=compact):
                budget = WorkBudget(64 << 20)
                scope = create_retained_scope(budget, process_epoch=f'so-finish-fail-{compact}') if compact else None
                try:
                    with PreparedFiniteStocks('finish registry', [stock], field_names=NAMES,
                                              nonnegative_fields=NONNEGATIVE, budget=budget) as finite:
                        ctx = LIVE_SPATIAL.construction(scope, budget=budget) if compact else ExitStack()
                        with ctx:
                            proposal = finite.prepare(finite.initial(), graph, donor, [exchange],
                                                      source_stage_id='source', transport_parent_id='spatial-parent')
                            augmented, stocks = proposal._transport_inputs()
                            with threadpool_limits(1), PreparedSpatialTransport(augmented, budget=budget) as operator:
                                result = operator.advance(stocks, state_id='spatial-parent', source_stage_id='source',
                                                          max_projection_errors=dict.fromkeys(NAMES, Fraction(1, 10**11)),
                                                          nonnegative_fields=NONNEGATIVE)
                            issued_graph = ale._issue(ale.SpatialALEGraph, graph, budget)
                        owner = object.__new__(SO.PreparedSpatialOwner)
                        owner.owner_id, owner._names, owner._budget = 'owner-1', NAMES, budget
                        owner._funding, owner._finite = SimpleNamespace(funding_id='f-1'), finite
                        owner._measure_policy, owner._heat_label = {'schema': 'v1'}, 'hybrid-mimetic'
                        if compact:
                            owner._record_scope = scope
                        owner._bound = lambda _s: dict(intervals=0, projection_accounts={k: _enc(0) for k in NAMES})
                        owner._issue = lambda rec: SimpleNamespace(state_id='st-1', record=rec)
                        step = SimpleNamespace(
                            parent=SimpleNamespace(state_id='p-0'),
                            graph=issued_graph,
                            result=result,
                            source=SimpleNamespace(
                                result_id='src-1',
                                source_stage=SimpleNamespace(source_audit=SimpleNamespace(result_id='a-1')),
                            ),
                            finite_proposal=proposal,
                            measure_audit=b'{}',
                        )
                        base = budget.reserved_bytes
                        stop = (mock.patch.object(SO._EXCHANGE_RECORD, 'build_advance',
                                                  side_effect=CancelledError('stopped'))
                                if compact else
                                mock.patch.object(ER, 'json',
                                                  SimpleNamespace(loads=mock.Mock(side_effect=CancelledError('stopped')))))
                        with mock.patch.object(LIVE_SPATIAL, 'mesh_input', lambda _m: metric), \
                             mock.patch.object(LIVE_SPATIAL, 'mesh_value', lambda _m, _met: {'mesh': 'm'}), \
                             stop:
                            with self.assertRaises(CancelledError) as caught:
                                owner.finish(step, mesh, heat, collar)
                        exc = caught.exception
                        held = budget.reserved_bytes
                        self.assertGreater(held, base)
                        _drop_preserved_workspaces(exc)
                        del exc, caught
                        gc.collect()
                        self.assertEqual(budget.reserved_bytes, base)
                        del step, issued_graph, proposal, result, augmented, stocks
                finally:
                    if scope is not None:
                        scope.close()
                gc.collect()
                self.assertEqual(budget.reserved_bytes, 0)

    def test_failed_spatial_owner_transport_releases_reservations(self):
        from types import SimpleNamespace
        from atlas_tectonics.integration.coupling import spatial_ale as ale
        from atlas_tectonics.integration.coupling import spatial_owner as SO

        graph = dict(cells=[dict(cell_id='physical', kind='exterior', source_key=['p0', 0],
                                 start_volume_m3=_enc(1), end_volume_m3=_enc(2))],
                     transfers=[], source='independently declared analytical one-cell fixture',
                     physical_measure_receipts=[{'source_sha256': 'a' * 64}])
        stock = dict(stock_id='ridge', kind='source', lineage=dict(source='declared analytical stock:ridge'),
                     volume_m3=_enc(1), exact=dict(zip(NAMES, map(_enc, (3, 1, -2, 0, 0)), strict=True)))
        exchange = dict(stock_id='ridge', physical_cell_id='physical', direction='supply', face_id='ridge:wall',
                        volume_m3=_enc(1), physical_certificate_id='analytic unit wall')
        budget = WorkBudget(64 << 20)
        with PreparedFiniteStocks('finish registry', [stock], field_names=NAMES,
                                  nonnegative_fields=NONNEGATIVE, budget=budget) as finite:
            issued_graph = ale._issue(ale.SpatialALEGraph, graph, budget)
            owner = object.__new__(SO.PreparedSpatialOwner)
            owner.owner_id, owner._names, owner._budget = 'owner-1', NAMES, budget
            owner._component_count, owner._finite = 2, finite
            owner._definition = {'method': 'implicit-upwind'}
            owner._errors = dict.fromkeys(NAMES, Fraction(1, 10**11))
            owner._nonnegative = NONNEGATIVE
            owner._bound = lambda _s: dict(cells=[], finite_stock_state=finite.initial().record())
            state = SimpleNamespace(state_id='p-0')
            source = SimpleNamespace(result_id='src-1',
                                     inventory=SimpleNamespace(array_names=(), array=lambda _k: None))
            base = budget.reserved_bytes
            with mock.patch.object(SO.PreparedSpatialTransport, 'advance',
                                   side_effect=CancelledError('stopped')):
                with self.assertRaises(CancelledError) as caught:
                    owner.transport(state, source, issued_graph, finite_exchanges=[exchange])
            exc = caught.exception
            held = budget.reserved_bytes
            self.assertGreater(held, base)
            _drop_preserved_workspaces(exc)
            del exc, caught
            gc.collect()
            self.assertEqual(budget.reserved_bytes, base)
            del issued_graph
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_restore_proposal_chunks_matches_raw_and_falls_back_on_mismatch(self):
        from atlas_tectonics.integration.coupling import spatial_ale as ale
        from atlas_tectonics.integration.coupling import spatial_reservoir as SR

        graph = dict(cells=[dict(cell_id='physical', kind='exterior', source_key=['p0', 0],
                                 start_volume_m3=_enc(1), end_volume_m3=_enc(2))],
                     transfers=[], source='independently declared analytical one-cell fixture',
                     physical_measure_receipts=[{'source_sha256': 'a' * 64, 'pad': 'x' * 4096}])
        stock = dict(stock_id='ridge', kind='source', lineage=dict(source='declared analytical stock:ridge'),
                     volume_m3=_enc(1), exact=dict(zip(NAMES, map(_enc, (3, 1, -2, 0, 0)), strict=True)))
        exchange = dict(stock_id='ridge', physical_cell_id='physical', direction='supply', face_id='ridge:wall',
                        volume_m3=_enc(1), physical_certificate_id='analytic unit wall')
        donor = dict(zip(NAMES, ([2], [1], [1], [0], [0]), strict=True))
        budget = WorkBudget(64 << 20)
        with PreparedFiniteStocks('chunk restore registry', [stock], field_names=NAMES,
                                  nonnegative_fields=NONNEGATIVE, budget=budget) as finite:
            issued_graph = ale._issue(ale.SpatialALEGraph, graph, budget)
            proposal = finite._prepare_live(finite.initial(), graph, donor, [exchange],
                                            source_stage_id='source', transport_parent_id='spatial-parent',
                                            base_graph=issued_graph)
            self.assertIsNotNone(proposal._chunks)
            raw = proposal._encoded
            restored = SR._restore_proposal_chunks(
                memoryview(raw), proposal._graph_span, proposal._parent_span, proposal._delta_spans, issued_graph)
            self.assertIsNotNone(restored)
            self.assertEqual(restored.join(), raw)
            self.assertEqual(restored.outer_bytes(), proposal._chunks.outer_bytes())
            self.assertEqual(restored.parent_bytes, proposal._chunks.parent_bytes)
            self.assertEqual(restored.delta, proposal._chunks.delta)
            self.assertLess(restored.own_bytes, len(raw))
            # Corrupted span falls back cleanly to None (caller retains _raw).
            bad_span = (proposal._graph_span[0] + 1, proposal._graph_span[1])
            self.assertIsNone(SR._restore_proposal_chunks(
                memoryview(raw), bad_span, proposal._parent_span, proposal._delta_spans, issued_graph))
            del restored, proposal, issued_graph
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)


if __name__ == '__main__':
    unittest.main()
