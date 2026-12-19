"""Shared-instant endpoint reuse through persisted frames and the ALE router."""
from concurrent.futures import CancelledError
from copy import deepcopy
from fractions import Fraction as Q
import gc
import os
from pathlib import Path
import sys
import traceback
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from atlas_shared.execution.budgets import WorkBudget, MemoryLimitError, _drop_preserved_workspaces
from atlas_tectonics.integration import endpoint_checkpoints as EC
from atlas_tectonics.integration.geometry import differential_ale as ALE
from atlas_tectonics.integration.geometry import differential_geometry as D
from atlas_tectonics.integration.parallel import profile as PF
from . import test_pose_rounding_width as fixture
from .test_pose_rounding_width import _ident, _qenc


def _rows(budget):
    funding, _, support = fixture.PoseRoundingWidthTests._octant(None, budget)
    old = support.record()
    rate = D._store_vec((0, 0, Q(1, 64)))
    old.update(start_time_s=_qenc(0), end_time_s=_qenc(1), duration_s=_qenc(1),
               interval_id=_ident('old'), current_geometry_id=None,
               constraints={key: dict(kind='rotated-normal', normal=D._store_vec(direction),
                                      angular_velocity_rad_s=rate)
                            for key, direction in [('x', (1, 0, 0)), ('y', (0, 1, 0))]})
    old['components'][0]['constraints'] = [['x', 1], ['y', 1]]
    old['components'][0]['partition_path'] = ['owner-fan', 0, 'source-cone', 0]
    new = deepcopy(old)
    new.update(start_time_s=_qenc(1), end_time_s=_qenc(2), interval_id=_ident('new'),
               constraints={key: dict(kind='snapshot-rotated', constraint=value,
                    snapshot_offset_s=_qenc(1), angular_velocity_rad_s=rate)
                    for key, value in old['constraints'].items()})
    new['components'][0].update(parent_cell_id=_ident('ext0'), logical_cell_id=_ident('ext1'))
    return funding, old, new


def _automatic(budget):
    policy = ALE.S.InterfaceParallelPolicy(mode='auto', minimum_seconds=120., workers=2,
        lookahead=16, minimum_samples=5, benefit_ratio=1., use_exact=False, batch_seconds=20.)
    record = PF.current_binding(budget, code='a'*64, family='endpoint-volume')
    parent = NS(policy=policy, budget=budget, store=PF.open_store(None)[0], code='a'*64,
                admitted=True, observer=NS(instrumented=False, session=None),
                decision=dict(binding=dict(record, timing_changed=False), notes=[]))
    return ALE.E.AutomaticEndpoints(parent, Q(2))


def _bounds(funding, row, budget, saves=None, controller=None, leaves=128):
    """One support. No flow, wall or material solve in this endpoint fixture."""
    support = D._issue(D.DifferentialSupport, row, budget)
    p = dict(parent_partition_id=_ident('parent'), component_keys=[], source={}, native_contacts=[],
             start_support_id=None, end_support_id=None, trajectory=[], trajectory_id=_ident('trajectory'),
             prior_trajectory_id=None, grid_lines=[[_qenc(0), _qenc(1)]]*3, grid_id=row['grid_id'],
             grid_origin_m=row['voxel']['origin_m'], grid_basis=[D._store_vec(v) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1))],
             support_ids=[support.support_id], identity_start_cells=[],
             start_time_s=row['start_time_s'], end_time_s=row['end_time_s'])
    partition = NS(record=lambda: p, supports=(support,),
                   partition_id=_ident('parent' if row['interval_id'] == _ident('old') else 'child'))
    native = NS(record=lambda: dict(faces=[]), validate_source=lambda *_: None,
                measure_id=_ident('m'), projection_id=_ident('p'), directed_id=_ident('d'))
    owner = NS(owner_id=_ident('owner'), _checked_registry_id=lambda: _ident('registry'))
    finite = NS(record=lambda: dict(stocks=[]), state_id=_ident('state'), _owner=owner)
    stage = NS(parent_state_id=_ident('initial'), result_id=_ident('result'), flow=NS(flow_id=_ident('flow')))
    interval = NS(interval_id=row['interval_id'], record=lambda: dict(boundary_paths=[]))
    with ALE.RoutingArena(budget) as arena, patch.object(ALE, '_route_exterior_surfaces', return_value=[]):
        return ALE._enclose(partition, interval, funding, NS(plan_id=_ident('plan'), cell_geometries=list),
            stage, native_measures=native, native_projection=native, native_directed_volumes=native,
            finite_stock_state=finite, max_volume_error_m3=Q(2), max_stream_error_m3=Q(2),
            max_leaves=leaves, budget=budget, arena=arena, _component_parallel=controller,
            _endpoint_checkpoints=saves)


def _closed(record, budget):
    volume = {_ident('ext1'): Q(1, 3)}
    return D._close_dual_differential_record(record, volume, volume,
        dict(stocks=[], state_id=_ident('state'), owner_id=_ident('owner')), budget,
        {_ident('ext1'): (-Q(1), Q(1))})


@unittest.skipUnless(os.environ.get('PYTHONHASHSEED') == '0' and not sys.flags.hash_randomization,
                     'the endpoint store requires a seeded interpreter')
class EndpointCarry(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = directory.name
        self.budget = WorkBudget(256 << 20, max_predicate_work_units=1 << 32)
        self.funding, self.old, self.new = _rows(self.budget)
        with self.store() as writer:
            _bounds(self.funding, self.old, self.budget, writer)

    def store(self):
        context = NS(identity='a'*64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
        return EC.EndpointCheckpoints(self.root, context=context, budget=self.budget)

    def test_reopened_router(self):
        budget = self.budget
        ordinary = _bounds(self.funding, self.new, budget)
        original = ALE.ComponentVolumeQueries.measure
        calls = []

        def count(queries, key, **kwargs):
            calls.append(kwargs['endpoint'])
            return original(queries, key, **kwargs)

        for controller in (None, _automatic(budget)):
            calls.clear()
            with self.store() as reader, patch.object(ALE.ComponentVolumeQueries, 'measure', count):
                actual = _bounds(self.funding, self.new, budget, reader, controller)
                stats = reader.family_stats('end-carry')['reason_stats']
                self.assertEqual(stats['start_carry']['hits'], 1)
            self.assertEqual(calls, ['end'])
            self.assertEqual(actual.bounds_id, ordinary.bounds_id)
            self.assertEqual(actual.record(), ordinary.record())
            self.assertEqual(_closed(actual.record(), budget), _closed(ordinary.record(), budget))
            if controller is not None:
                self.assertEqual(controller.read, [1, 1])
                self.assertEqual(controller.checkpoint_hits, 1)  # only the saved END
                self.assertFalse(any('lookahead error' in str(n) for n in controller.notes))
        support = D._issue(D.DifferentialSupport, self.new, budget)
        part = self.new['components'][0]
        with self.store() as reader, ALE.ComponentVolumeQueries(support, budget=budget) as query:
            carry = EC.EndCarry(reader, budget, _ident('parent'), _qenc(1), Q(2), 128)
            got = carry.take(support, part)
            want = query.measure(part['logical_cell_id'], endpoint='start', max_width_m3=Q(2),
                                 max_leaves=128, positive_witness=True)
            self.assertGreater(want.record()['work_units'], 0)
            self.assertEqual(got.record(), dict(want.record(), work_units=0))
            self.assertEqual(got.measure_id, want.measure_id)

    def test_read_ahead(self):
        support = D._issue(D.DifferentialSupport, self.new, self.budget)
        controller = _automatic(self.budget)
        with self.store() as reader:
            carry = EC.EndCarry(reader, self.budget, _ident('parent'), _qenc(1), Q(2), 128)
            with carry.capacity:
                controller.prepare([support], skip_start=carry.skip_start)
                controller._read_ahead()
                self.assertEqual(controller.left, 1)
                self.assertEqual(next(controller.jobs)[3], 'end')
                with patch.object(carry.log, 'get', side_effect=AssertionError('duplicate read')):
                    self.assertIsNotNone(carry.take(support, self.new['components'][0]))
                self.assertFalse(carry.pending)
                controller.close()

    def test_chart(self):
        region = dict(kind='inherited', source_key=self.new['source_key'], radial_layer=self.new['radial_layer'],
                      parent_cells={'0,0,0': _ident('ext0')}, source_constraint_chart=dict(
                          constraints=self.new['constraints'], literals=[['x', 1]]))
        with self.store() as reader:
            carry = EC.EndCarry(reader, self.budget, _ident('parent'), _qenc(1))
            self.assertTrue(carry.chart(region, Q(1)))
            grid = [[_qenc(-2), _qenc(2)]]*3
            collar = NS(cell_geometries=lambda: [D.V.CartesianCell((-2,)*3, (2,)*3, budget=self.budget)])
            args = ({'chart': region}, dict(radius_m=_qenc(2)), Q(1), grid, collar, self.budget)
            expected, prefixes = D._growth_drop_empty_charts(*args)
            with patch.object(D, '_growth_chart_empty', side_effect=AssertionError('redundant proof')):
                actual, kept = D._growth_drop_empty_charts(*args, carry=carry)
            self.assertEqual(actual, expected)
            self.assertEqual([p.value for p in kept], [p.value for p in prefixes])
            self.assertFalse(carry.chart(dict(region, source_constraint_chart=None), Q(1)))
            self.assertFalse(carry.chart(dict(region, source_key=['other']), Q(1)))
            layer = dict(region['radial_layer'], top_depth_m=_qenc(Q(9, 8)))
            self.assertFalse(carry.chart(dict(region, radial_layer=layer), Q(1)))
            self.assertFalse(carry.chart(region, Q(2)))
            region['source_constraint_chart']['literals'][0][1] = -1
            self.assertFalse(carry.chart(region, Q(1)))

    def test_nested_chart_round_trip(self):
        old = deepcopy(self.old)
        zero = D._store_vec((0, 0, 0))
        ray = dict(direction=D._store_vec((1, Q(1, 2), 0)), angular_velocity_rad_s=zero,
                   prior_rotations=[dict(angular_velocity_rad_s=zero, duration_s=_qenc(Q(1, 3)))])
        old['constraints'].update(
            fixed=dict(kind='fixed-plane', normal=D._store_vec((1, 0, 0)), offset=_qenc(0)),
            edge=dict(kind='moving-ray-edge', rays=[ray, dict(ray, direction=D._store_vec((0, 1, 0)))]),
            nested=self.new['constraints']['x'])
        part = old['components'][0]
        part.update(logical_cell_id=_ident('nested'), constraints=[['fixed', 1], ['edge', 1], ['nested', 1]])
        region = dict(kind='inherited', source_key=old['source_key'], radial_layer=old['radial_layer'],
                      parent_cells={'0,0,0': part['logical_cell_id']}, source_constraint_chart=dict(
                          constraints={k: dict(kind='snapshot-rotated', constraint=v, snapshot_offset_s=_qenc(1),
                                               angular_velocity_rad_s=zero) for k, v in old['constraints'].items()},
                          literals=part['constraints']))
        with self.store() as writer:
            _bounds(self.funding, old, self.budget, writer)
        with self.store() as reader:
            carry = EC.EndCarry(reader, self.budget, _ident('parent'), _qenc(1))
            self.assertTrue(carry.chart(region, Q(1)))
            child = dict(self.new, constraints=region['source_constraint_chart']['constraints'],
                         components=[dict(part, parent_cell_id=part['logical_cell_id'], logical_cell_id=_ident('ray'))])
            support = D._issue(D.DifferentialSupport, child, self.budget)
            start = EC.EndCarry(reader, self.budget, _ident('parent'), _qenc(1), Q(2), 128)
            carried = start.take(support, child['components'][0])
            with ALE.ComponentVolumeQueries(support, budget=self.budget) as query:
                fresh = query.measure(_ident('ray'), endpoint='start', max_width_m3=Q(2),
                                      max_leaves=128, positive_witness=True)
            self.assertEqual(carried.record(), dict(fresh.record(), work_units=0))
            ray['prior_rotations'] = [dict(ray['prior_rotations'][0], duration_s=_qenc(Q(1, 4)))]
            self.assertFalse(carry.chart(region, Q(1)))
            changed = D._issue(D.DifferentialSupport, child, self.budget)
            self.assertIsNone(start.take(changed, child['components'][0]))

    def test_partition_to_assembly(self):
        budget = self.budget
        support = D._issue(D.DifferentialSupport, self.old, budget)
        old = dict(scope='interval', endpoint_network_id='net', trajectory_id='path', funding_id='f',
                   source={}, collar_plan_id='plan', start_time_s=_qenc(0), end_time_s=_qenc(1),
                   grid_lines=[[_qenc(-2), _qenc(2)]]*3)
        parent = NS(partition_id=_ident('parent'), supports=(support,), record=lambda: old,
                    _resource=budget, _json=EC.canonical_json(old))
        interval = NS(record=lambda: dict(parent_network_id='net', prior_trajectory_id='path',
                      start_time_s=_qenc(1), boundary_paths=[], radius_m=_qenc(2),
                      plate_angular_velocity_rad_s={'plate:A': self.new['constraints']['x']['angular_velocity_rad_s']}))
        funding = NS(funding_id='f', descriptor=lambda: dict(source={}))
        collar = NS(plan_id='plan', cell_geometries=lambda: [D.V.CartesianCell((-2,)*3, (2,)*3, budget=budget)])
        finite = NS(state_id='s', _owner=NS(owner_id='o'), record=lambda: dict(stocks=[], registry_id='r'))

        def prepare(store):
            with patch.object(D, '_assemble_partition') as assemble:
                D.prepare_interval_partition(parent, interval, funding, None, collar, finite_stock_state=finite,
                    max_components=8, budget=budget, endpoint_checkpoints=store)
                args, kwargs = assemble.call_args
                self.assertIs(kwargs['endpoint_checkpoints'], store)
                return args[5], [p.value for p in kwargs['_carried_prefixes']]

        expected = prepare(None)
        with self.store() as reader, patch.object(D, '_growth_chart_empty', side_effect=AssertionError):
            self.assertEqual(prepare(reader), expected)
            self.assertEqual(reader.family_stats('end-carry')['reason_stats']['chart_carry']['hits'], 1)

    def test_zero_and_optional_save(self):
        from atlas_tectonics._private.integration import run_prepared_restart as run
        row = deepcopy(self.old)
        row['constraints']['x'] = dict(kind='fixed-plane', normal=D._store_vec((1, 0, 0)), offset=_qenc(0))
        part = row['components'][0]
        part.update(logical_cell_id=_ident('zero'), constraints=[['x', -1]])
        record = {}
        context = NS(identity='a'*64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
        with run.completed_queries(EC.EndpointCheckpoints, self.root, declared='files', arguments={},
                execution=context, budget=self.budget, cancel=None, limits=dict(max_store_bytes=1 << 24,
                max_entries=256), record=record, save=lambda: None) as writer:
            _bounds(self.funding, row, self.budget, writer)
        stats = record['completed_queries']['families']['end-carry']
        self.assertEqual(stats['written'], 1)
        self.assertGreater(stats['written_bytes'], 0)
        with self.store() as reader:
            carry = EC.EndCarry(reader, self.budget, _ident('parent'), _qenc(1), Q(2), 128)
            child = deepcopy(self.new)
            child['components'][0].update(parent_cell_id=part['logical_cell_id'], constraints=part['constraints'])
            child['constraints']['x'].update(constraint=row['constraints']['x'],
                                              angular_velocity_rad_s=D._store_vec((0, 0, 0)))
            support = D._issue(D.DifferentialSupport, child, self.budget)
            with ALE.ComponentVolumeQueries(support, budget=self.budget) as query:
                want = query.measure(child['components'][0]['logical_cell_id'], endpoint='start', max_width_m3=Q(2),
                                     max_leaves=128, positive_witness=True).record()
            self.assertEqual((want['lower_m3'], want['upper_m3']), (_qenc(0),)*2)
            self.assertEqual(carry.take(support, child['components'][0]).record(), dict(want, work_units=0))
            other = EC.EndCarry(reader, self.budget, _ident('parent'), _qenc(1), Q(3), 128)
            self.assertIsNone(other.take(support, child['components'][0]))
            stats = reader.family_stats('end-carry')['reason_stats']
            self.assertEqual(stats['start_carry'], dict(hits=1, misses_by_reason=dict(limits_or_ledger_mismatch=1)))
            # An empty cell still says nothing about whether its chart is empty.
            region = dict(kind='inherited', source_key=child['source_key'], radial_layer=child['radial_layer'],
                          parent_cells={'0,0,0': part['logical_cell_id']}, source_constraint_chart=dict(
                              constraints=child['constraints'], literals=[['x', -1]]))
            self.assertFalse(carry.chart(region, Q(1)))
        ordinary = _bounds(self.funding, child, self.budget)
        original, calls = ALE.ComponentVolumeQueries.measure, []

        def count(queries, key, **kwargs):
            calls.append(kwargs['endpoint'])
            return original(queries, key, **kwargs)

        for controller in (None, _automatic(self.budget)):
            calls.clear()
            with self.store() as reader, patch.object(ALE.ComponentVolumeQueries, 'measure', count):
                actual = _bounds(self.funding, child, self.budget, reader, controller)
                self.assertEqual(reader.family_stats('end-carry')['reason_stats']['start_carry']['hits'], 1)
            self.assertEqual(calls, ['end'])
            self.assertEqual(actual.record(), ordinary.record())
        with self.store() as reader:
            tiny = WorkBudget(128)
            limited = EC.EndCarry(reader, tiny, _ident('parent'), _qenc(1))
            with patch.object(limited.log, 'put', side_effect=AssertionError):
                limited.save(_ident('parent'), row, part, {})
                with patch.object(EC, '_allow_optional_budget_skip', return_value=False):
                    with self.assertRaises(MemoryLimitError):
                        limited.save(_ident('parent'), row, part, {})
            self.assertEqual(tiny.reserved_bytes, 0)

    def test_summary_shares_fields(self):
        first = self.new['components'][0]
        parts = [first, dict(first, logical_cell_id=_ident('second'))]
        support = D._issue(D.DifferentialSupport, dict(self.new, components=parts), self.budget)
        with self.store() as reader:
            carry = EC.EndCarry(reader, self.budget, _ident('parent'), _qenc(1), Q(2), 128)
            with (carry.capacity, patch.object(EC.EndCarry, 'support_fields', wraps=EC.EndCarry.support_fields) as fields,
                  patch.object(EC, '_carry_constraint', wraps=EC._carry_constraint) as constraint):
                summary = ALE.E._summary(parts, skip_start=carry.skip_start, support=support)
                self.assertEqual([entry[1] for entry in summary], [False, False])
                fields.assert_called_once_with(support)
                # Look-ahead is outside any support scope: two cells, two constraints each.
                self.assertEqual(constraint.call_count, 4)
                self.assertGreater(reader.family_stats('end-carry')['reason_stats']['lookup_seconds'], 0)
                # Inside the scope of the support being measured, its takes share them and look-ahead still does not.
                constraint.reset_mock()
                row, entry = support.record(), self.budget.reserved_bytes
                with carry.support_scope():
                    for part in parts:
                        self.assertIsNotNone(carry._lookup(support, part, row, True)[0])
                    self.assertEqual(constraint.call_count, 2)
                    self.assertGreater(self.budget.reserved_bytes, entry)
                    carry._lookup(support, parts[0], row)
                    self.assertEqual(constraint.call_count, 4)
                self.assertEqual((carry._scope, self.budget.reserved_bytes), (None, entry))
                for part in parts:
                    self.assertIsNotNone(carry.take(support, part))

    def test_save_shares_a_support_and_skips_unreadable_frames(self):
        import json
        first = self.old['components'][0]
        parts = [first, dict(first, logical_cell_id=_ident('second'), constraints=[['y', 1], ['x', -1]])]
        good = dict(met=True, endpoint='end', lower_m3=_qenc(1), upper_m3=_qenc(2))
        with self.store() as store:
            carry = EC.EndCarry(store, self.budget, _ident('parent'), _qenc(1))
            frames = []
            entry = self.budget.reserved_bytes
            with (patch.object(carry.log, 'put', side_effect=lambda key, payload, **_: frames.append(payload)),
                  patch.object(EC, '_carry_constraint', wraps=EC._carry_constraint) as constraint):
                with carry.support_scope():
                    for part in parts:
                        carry.save(_ident('parent'), self.old, part, dict(good, logical_cell_id=part['logical_cell_id']))
                    self.assertEqual(constraint.call_count, 2)
                    # What the scope keeps is charged while it lives.
                    self.assertGreater(self.budget.reserved_bytes, entry)
                # Nothing derived, and no charge, outlives the support; the next scope starts empty.
                self.assertEqual((carry._scope, self.budget.reserved_bytes), (None, entry))
                # A failure inside a later save leaves a traceback that reaches the memo; it is emptied all the same.
                try:
                    with carry.support_scope():
                        carry.save(_ident('parent'), self.old, first, dict(good, logical_cell_id=first['logical_cell_id']))
                        held = carry._scope[0]
                        seen, texts, fixed, _ = held[False, str(self.old['duration_s'])][1]
                        self.assertTrue(seen and texts and fixed and self.budget.reserved_bytes > entry)
                        with patch.object(EC, 'canonical_json', side_effect=ZeroDivisionError):
                            carry.save(_ident('parent'), self.old, parts[1], dict(good, logical_cell_id=parts[1]['logical_cell_id']))
                except ZeroDivisionError as error:
                    failed = error
                frames_kept = [frame.f_code.co_name for frame, _ in traceback.walk_tb(failed.__traceback__)]
                self.assertIn('save', frames_kept)
                self.assertEqual((held, seen, texts, fixed), ({}, {}, {}, {}))
                # Only the failed save's own workspace stays charged, by the shared rule, until the error is dropped.
                self.assertEqual(self.budget.reserved_bytes-entry,
                                 D._restore_scratch(self.old['constraints'], good, parts[1]))
                _drop_preserved_workspaces(failed)
                self.assertEqual((carry._scope, self.budget.reserved_bytes, constraint.call_count, len(frames)),
                                 (None, entry, 4, 3))
                # Outside a scope nothing is shared.
                carry.save(_ident('parent'), self.old, first, dict(good, logical_cell_id=first['logical_cell_id']))
                self.assertEqual((constraint.call_count, len(frames)), (6, 4))
                for change in (dict(met=False), dict(endpoint='start'), dict(logical_cell_id=_ident('other')),
                               dict(lower_m3=_qenc(0)), dict(lower_m3=_qenc(-1))):
                    carry.save(_ident('parent'), self.old, first, {**good, 'logical_cell_id': first['logical_cell_id'], **change})
                self.assertEqual(len(frames), 4)
                # An exact zero is still a proof.
                carry.save(_ident('parent'), self.old, first, dict(good, logical_cell_id=first['logical_cell_id'],
                                                                   lower_m3=_qenc(0), upper_m3=_qenc(0)))
                self.assertEqual(len(frames), 5)
            for part, frame in zip(parts, frames, strict=False):
                fields, _ = EC._start_carry_eligibility(self.old, part, Q(1), start=False)
                saved = json.loads(frame)
                self.assertEqual((saved['cell_literal_tokens'], saved['radial_layer_token'], saved['box'],
                                  saved['eligibility_digest']),
                                 (*fields[:3], EC.json_sha256([EC.END_CARRY_SCHEMA, fields, carry.limits])))
            self.assertEqual(frames[0], frames[2])
            self.assertEqual(frames[0], frames[3])
            self.assertGreater(store.family_stats('end-carry')['reason_stats']['save_seconds'], 0)
            # The workspace is sized from the support's constraint width measured once.
            from atlas_tectonics.integration.coupling.regional_inventory import _width
            with carry.support_scope():
                with patch.object(EC.G, '_restore_scratch', wraps=EC.G._restore_scratch):
                    for side in (False, True, False):
                        self.assertEqual(carry._support_memo(side, self.old, self.old['duration_s'])[2],
                                         _width(self.old['constraints']))
                self.assertEqual([key for key in carry._scope[0] if key is not None],
                                 [(False, str(self.old['duration_s'])), (True, str(self.old['duration_s']))])
            self.assertEqual(D._restore_scratch(first, widest=_width(self.old['constraints'])),
                             D._restore_scratch(self.old['constraints'], first))

    def test_misses(self):
        with self.store() as store:
            _bounds(self.funding, self.old, self.budget, store, leaves=129)
            self.assertEqual(store.family_stats('end-carry')['written'], 0)
            class StartRequested(Exception):
                pass

            for reason, change in [
                ('rotation_or_proof_mismatch', lambda r: r['constraints']['x'].update(
                    constraint=dict(kind='fixed-plane', normal=D._store_vec((1, 0, 0)), offset=_qenc(0)))),
                ('rotation_or_proof_mismatch', lambda r: r['constraints']['x'].update(
                    angular_velocity_rad_s=D._store_vec((1, 0, 0)))),
                ('rotation_or_proof_mismatch', lambda r: r['constraints']['x'].update(
                    angular_velocity_rad_s=D._store_vec((0, 0, Q(1, 32))))),
                ('non_snapshot_or_offset_mismatch', lambda r: r['constraints']['x'].update(snapshot_offset_s=_qenc(2))),
                ('grid_or_box_mismatch', lambda r: r.update(grid_id=_ident('different'))),
                ('literal_order_or_added_mismatch', lambda r: r['components'][0]['constraints'].reverse()),
                ('literal_order_or_added_mismatch', lambda r: r['components'][0]['constraints'].append(['x', 1])),
                ('literal_order_or_added_mismatch', lambda r: r['components'][0]['constraints'][0].__setitem__(1, -1)),
                ('limits_or_ledger_mismatch', lambda r: None),
            ]:
                row = deepcopy(self.new)
                change(row)
                leaves = 129 if reason == 'limits_or_ledger_mismatch' else 128
                stats = store.family_stats('end-carry').get('reason_stats', {})
                before = stats.get('start_carry', {}).get('misses_by_reason', {}).get(reason, 0)
                with patch.object(ALE.ComponentVolumeQueries, 'measure', side_effect=StartRequested) as measured:
                    with self.assertRaises(StartRequested):
                        _bounds(self.funding, row, self.budget, store, leaves=leaves)
                    self.assertEqual(measured.call_args.kwargs['endpoint'], 'start')
                stats = store.family_stats('end-carry')['reason_stats']
                self.assertEqual(stats['start_carry']['misses_by_reason'][reason], before+1)

    def test_unmatched_router_computes_start(self):
        with self.store() as store:
            original = ALE.ComponentVolumeQueries.measure
            with patch.object(ALE.ComponentVolumeQueries, 'measure', autospec=True, side_effect=original) as measured:
                _bounds(self.funding, self.new, self.budget, store, leaves=129)
                self.assertEqual([c.kwargs['endpoint'] for c in measured.call_args_list], ['start', 'end'])

    def test_strip_effort_matches_the_copying_form(self):
        from atlas_tectonics._validation import strip_effort, without_effort
        listed = D.DifferentialMeasure._EFFORT[1]
        row = dict(met=True, work_units=3, leaves=2, segments=[dict(leaves=1, kept=[1]), dict(kept=2)],
                   moving_interface_moments=dict(attempt_leaves=4, kept=1))
        want, mine = without_effort(row, listed), deepcopy(row)
        strip_effort(mine, listed)
        self.assertEqual(mine, want)
        self.assertEqual(row['segments'][0]['leaves'], 1)

    def test_wall_row_returned_directly_matches_the_issued_measure(self):
        row = deepcopy(self.old)
        del row['current_geometry_id']                       # an interval support, as the enclosure routes
        support = D._issue(D.DifferentialSupport, row, self.budget)
        ask = dict(max_width_m3=Q(2), max_leaves=128, budget=self.budget)
        for axis, end in ((0, 0), (2, 1)):
            issued = D.enclose_component_wall(support, _ident('ext0'), axis, end, **ask)
            ident, direct = D.enclose_component_wall(support, _ident('ext0'), axis, end, _return_record=True, **ask)
            self.assertEqual(ident, D._effort_id(issued))
            self.assertEqual(direct, issued.record())
            self.assertIsNot(direct['start_time_s'], D._support_kept(support)[0]['start_time_s'])

    def test_kept_walls_of_one_box_share_its_id_and_face_rows(self):
        row = deepcopy(self.old)
        del row['current_geometry_id']
        support = D._issue(D.DifferentialSupport, row, self.budget)
        ask = dict(max_width_m3=Q(2), max_leaves=128, budget=self.budget, _return_record=True)
        plain = D.enclose_component_wall(support, _ident('ext0'), 0, 0, **ask)
        owner = D._WallBoxOwner(self.budget, keep_faces=True)
        grid = D.V.CartesianCell.from_record(row['voxel'], budget=self.budget)
        elsewhere = D.V.CartesianCell((2, 2, 2), (3, 3, 3), grid.origin_m, grid.basis, budget=self.budget)

        def wall(box, axis=0, end=0):
            owner._grid_box = box
            got = D.enclose_component_wall(support, _ident('ext0'), axis, end, _box_owner=owner, **ask)
            owner._remember_wall(axis, end, got[1])
            return got
        first = wall(grid)
        with patch.object(D.V.CartesianCell, 'cell_id', property(lambda cell: self.fail('the box id is hashed once'))):
            again = wall(grid)
        other = wall(grid, 2, 1)
        apart = wall(elsewhere)
        self.assertIsNone(owner._slot_box)                    # not the wall's box: nothing kept, and the slot starts again
        back = wall(grid)
        owner.close()
        self.assertEqual((first, again, apart, back), (plain,)*4)
        self.assertIs(again[1]['face'], first[1]['face'])
        self.assertIsNot(apart[1]['face'], first[1]['face'])
        self.assertIsNot(back[1]['face'], first[1]['face'])
        self.assertEqual(other, D.enclose_component_wall(support, _ident('ext0'), 2, 1, **ask))
        failure = ALE._missing_neighbour_error('a', 'b', (Q(0), Q(1)), 'face', dict(physical_certificate_id=first[0]),
                                               {}, {}, {first[0]: first[1]}).physical_stream_failure['measure']
        self.assertEqual(failure, first[1])
        for path in ((), ('origin_m',), ('coordinate_bounds_m',), ('coordinate_bounds_m', 0), ('coordinate_bounds_m', 0, 0)):
            mine, held = failure['face'], first[1]['face']
            for key in path:
                mine, held = mine[key], held[key]
            self.assertIsNot(mine, held)

    def test_refusals(self):
        with self.store() as store:
            support = D._issue(D.DifferentialSupport, self.new, self.budget)
            part = self.new['components'][0]
            tiny = WorkBudget(128)
            carry = EC.EndCarry(store, tiny, _ident('parent'), _qenc(1), Q(2), 128)
            with self.assertRaises(MemoryLimitError):
                carry.take(support, part)
            self.assertEqual(tiny.reserved_bytes, 0)
            with patch.object(store, '_routine_poll', lambda: True), self.assertRaises(CancelledError):
                carry.take(support, part)
        path = next(Path(self.root).glob('*.end-carry.log'))
        with path.open('r+b') as stream:
            stream.seek(EC.SP.FRAME.size+10)
            original = stream.read(1)
            stream.seek(-1, 1)
            stream.write(bytes([original[0] ^ 1]))
        gc.collect()
        before = self.budget.reserved_bytes
        with self.assertRaises(EC.CheckpointRefused), self.store() as store:
            EC.EndCarry(store, self.budget, _ident('parent'), _qenc(1))
        gc.collect()
        self.assertEqual(self.budget.reserved_bytes, before)
