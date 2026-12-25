"""Shared-instant endpoint reuse through persisted frames and the ALE router."""
from concurrent.futures import CancelledError
from copy import deepcopy
from fractions import Fraction as Q
import gc
import json
from pathlib import Path
import traceback
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from atlas_shared.execution.budgets import WorkBudget, MemoryLimitError, _drop_preserved_workspaces
from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
from atlas_tectonics.integration import endpoint_checkpoints as EC
from atlas_tectonics.integration.coupling import spatial_ale as SA
from atlas_tectonics.integration.coupling.spatial_owner import PreparedSpatialOwner
from atlas_tectonics.integration.geometry import differential_ale as ALE
from atlas_tectonics.integration.geometry import differential_geometry as D
from atlas_tectonics.integration.parallel import profile as PF
if __package__ == 'integration':
    from fixtures.differential_fixtures import ident as _ident, octant, qenc as _qenc
    from fixtures.seeded_run import seeded
else:
    from ..fixtures.differential_fixtures import ident as _ident, octant, qenc as _qenc
    from ..fixtures.seeded_run import seeded


def _rows(budget):
    funding, _, support = octant(budget)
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


def _automatic(budget, endpoints=('start', 'end'), *, keep_workers=False):
    policy = ALE.S.InterfaceParallelPolicy(mode='auto', minimum_seconds=120., workers=2,
        lookahead=16, minimum_samples=5, benefit_ratio=1., use_exact=False, batch_seconds=20., keep_workers=keep_workers)
    record = PF.current_binding(budget, code='a'*64, family='endpoint-volume')
    parent = NS(policy=policy, budget=budget, store=PF.open_store(None)[0], code='a'*64,
                admitted=True, observer=NS(instrumented=False, session=None),
                decision=dict(binding=dict(record, timing_changed=False), notes=[]))
    return ALE.E.AutomaticEndpoints(parent, Q(2), endpoints=endpoints)


def _bounds(funding, row, budget, saves=None, controller=None, leaves=128, *, parent_pid=None, partition_id=None):
    """One support. No flow, wall or material solve in this endpoint fixture."""
    support = D._issue(D.DifferentialSupport, row, budget)
    parent = _ident('parent') if parent_pid is None else parent_pid
    pid = _ident('parent' if row['interval_id'] == _ident('old') else 'child') if partition_id is None else partition_id
    p = dict(parent_partition_id=parent, component_keys=[], source={}, native_contacts=[],
             start_support_id=None, end_support_id=None, trajectory=[], trajectory_id=_ident('trajectory'),
             prior_trajectory_id=None, grid_lines=[[_qenc(0), _qenc(1)]]*3, grid_id=row['grid_id'],
             grid_origin_m=row['voxel']['origin_m'], grid_basis=[D._store_vec(v) for v in ((1, 0, 0), (0, 1, 0), (0, 0, 1))],
             support_ids=[support.support_id], identity_start_cells=[],
             start_time_s=row['start_time_s'], end_time_s=row['end_time_s'])
    partition = NS(record=lambda: p, supports=(support,), partition_id=pid)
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


def _snap_depth(constraint):
    depth = 0
    while type(constraint) is dict and constraint.get('kind') == 'snapshot-rotated':
        depth += 1
        constraint = constraint['constraint']
    return depth


def _close_graph(bounds, budget):
    """The owner's closure over one carried cell and no finite stock."""
    stock = NS(record=lambda: dict(stocks=[], state_id=_ident('state'), owner_id=_ident('owner')), _encoded=b'')
    carried = dict(cell_id=_ident('ext0'), volume_m3=_qenc(Q(1, 3)), geometry_volume_error_m3=[_qenc(-1), _qenc(1)],
                   exact=dict(material_quadrature_m3=_qenc(Q(1, 3))))
    owner = NS(_bound=lambda _: dict(cells=[carried], finite_stock_state=None),
               _finite=NS(restore=lambda _: stock), _budget=budget)
    return PreparedSpatialOwner.close_graph(owner, None, None, bounds)


def _closed(record, budget):
    volume = {_ident('ext1'): Q(1, 3)}
    return D._close_dual_differential_record(record, volume, volume,
        dict(stocks=[], state_id=_ident('state'), owner_id=_ident('owner')), budget,
        {_ident('ext1'): (-Q(1), Q(1))})


@seeded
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

    def test_carried_volume_error_and_minimum_are_short(self):
        record = _bounds(self.funding, self.new, self.budget).record()
        record['identity_start_cells'] = [dict(parent_cell_id=_ident('ext0'), cell_id=_ident('ext1'))]
        witnesses = [D.W._decode(r['positive_witness_m3']) for r in record['physical_measure_receipts'].values()
                     if 'positive_witness_m3' in r]
        self.assertTrue(any(witnesses))
        for q in witnesses:
            self.assertLessEqual((q.numerator >> (q.numerator & -q.numerator).bit_length()-1).bit_length()
                                 if q else 0, 1+D.W.OWN_GAP_BITS)
        rounded, outward = [], D.W._outward_own
        with patch.object(D.W, '_outward_own', side_effect=lambda pair: rounded.append(outward(pair)) or rounded[-1]):
            closed = _closed(record, self.budget)
        row = next(r for r in closed['cells']+closed['inactive_zero_measure_cells'] if r['cell_id'] == _ident('ext1'))
        start = D.W._decode(row['start_volume_m3'])
        low, high = map(D.W._decode, row['start_volume_bounds_m3'])
        error = tuple(map(D.W._decode, row['geometry_volume_error_m3']))
        self.assertTrue(0 <= Q(1, 3)-start < (high-low)/2**D.W.OWN_GAP_BITS)
        self.assertEqual(start.denominator & (start.denominator-1), 0)
        self.assertIn(error, rounded)

    def test_closure_leaves_the_receipts_undecoded_and_keeps_its_refusal(self):
        budget = self.budget
        record = _bounds(self.funding, self.new, budget).record()
        record['identity_start_cells'] = [dict(parent_cell_id=_ident('ext0'), cell_id=_ident('ext1'))]
        receipts = record['physical_measure_receipts']
        self.assertTrue(receipts)
        bounds = SA._issue(SA.SpatialALEBounds, record, budget)
        gc.collect()  # the bounds copied above can outlive their last use
        start = budget.reserved_bytes
        with LIVE_SPATIAL.record_access(bounds):
            whole = _close_graph(bounds, budget)
        span = LIVE_SPATIAL.ReceiptSpan
        with patch.object(span, 'materialize', side_effect=AssertionError('receipts decoded')):
            borrowed = _close_graph(bounds, budget)
        self.assertEqual(borrowed._json, whole._json)
        del whole, borrowed
        self.assertEqual(budget.reserved_bytes, start)
        cell = next(row for row in record['cells'] if row['cell_id'] == _ident('ext1'))
        cell['end_volume_bounds_m3'] = [_qenc(5), _qenc(6)]    # no face can bring this in
        bounds = SA._issue(SA.SpatialALEBounds, record, budget)
        with self.assertRaises(SA.GCLInfeasible) as caught:
            _close_graph(bounds, budget)
        failure = json.loads(json.dumps(caught.exception.circulation_failure, allow_nan=False))
        self.assertEqual(failure['bounds']['physical_measure_receipts'], receipts)
        cut = failure['cut_cell_ids']
        with patch.object(span, 'materialize', side_effect=MemoryLimitError('denied')), \
                self.assertRaises(SA.GCLInfeasible) as denied:
            _close_graph(bounds, budget)
        self.assertEqual(list(denied.exception.cut_cell_ids), cut)
        self.assertFalse(hasattr(denied.exception, 'circulation_failure'))
        self.assertIn('circulation replay omitted', denied.exception.__notes__[-1])

    def test_a_measure_leaves_no_decoded_history_for_the_next(self):
        original, held = ALE.ComponentVolumeQueries.measure, []

        def decode(queries, key, **kwargs):
            held.append((len(D._history_rows), len(D.W._history_digests)))
            D._history(D._history_record((((Q(1, 7), Q(2, 9), Q(3, 11)), Q(1)),)))     # as a measure's own rows are read
            return original(queries, key, **kwargs)

        with patch.object(ALE.ComponentVolumeQueries, 'measure', decode):
            _bounds(self.funding, self.new, self.budget)
        self.assertEqual(held[1:], [(0, 0)])
        self.assertEqual((D._history_rows, D.W._history_digests), ({}, {}))

    def test_packed_receipts_write_the_record_canonical_json_would(self):
        rows = {_ident(str(n)): dict(n=n, text=str(n)*400) for n in range(40)}
        with patch.object(LIVE_SPATIAL.PackedReceipts, 'GROUP', 4096):
            packed = LIVE_SPATIAL.PackedReceipts(lambda size: None)
            for ident, row in rows.items():
                packed[ident] = row
            self.assertGreater(len(packed._groups), 4)
            self.assertEqual([packed.get(ident) for ident in rows], list(rows.values()))
            self.assertIsNone(packed.get('absent'))
            record = dict(cells=[1], physical_measure_receipts=packed, schema='s')
            with LIVE_SPATIAL.encoded_record(record, self.budget) as encoded:
                self.assertEqual(encoded, D.canonical_json(dict(record, physical_measure_receipts=rows)))
            record['physical_measure_receipts'] = LIVE_SPATIAL.PackedReceipts(lambda size: None)
            with LIVE_SPATIAL.encoded_record(record, self.budget) as encoded:
                self.assertEqual(encoded, D.canonical_json(dict(record, physical_measure_receipts={})))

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
            collar = NS(box_geometry=lambda: D.V.CartesianCell((-2,)*3, (2,)*3, budget=self.budget))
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

    def test_measures_saved_with_the_whole_cuts_still_serve(self):
        part, put = self.old['components'][0], EC._FamilyLog.put

        def as_before(log, request, payload, **kwargs):
            if log.family == 'end-carry':
                data = json.loads(payload)
                del data['cell_literal_digests']
                data['cell_literal_tokens'] = EC._start_carry_eligibility(self.old, part, Q(1), start=False)[0][0]
                payload = D.canonical_json(data)
            return put(log, request, payload, **kwargs)

        for path in Path(self.root).glob('*.end-carry.cache'):
            path.unlink()
        with patch.object(EC._FamilyLog, 'put', as_before), self.store() as writer:
            _bounds(self.funding, self.old, self.budget, writer)
            self.assertEqual(writer.family_stats('end-carry')['written'], 1)
        self.test_chart()
        self.test_reopened_router()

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
        collar = NS(plan_id='plan', box_geometry=lambda: D.V.CartesianCell((-2,)*3, (2,)*3, budget=budget))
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

    def test_empty_chart_is_decided_alike_with_any_saved_measures(self):
        """Two boxes empty of a chart, a collar box and an excluded box; every measure saved, one, or none."""
        budget, rate, proof = self.budget, D._store_vec((0, 0, Q(1, 64))), D._component_volume_certificate
        lines = (-2, 0, Q(1, 2), 2)
        excluded = D.V.CartesianCell((Q(1, 2),)*3, (2,)*3, budget=budget).record()
        funding = NS(funding_id='f', descriptor=lambda: dict(source={}, excluded_static_cells=[excluded]))
        collar = NS(plan_id='plan', box_geometry=lambda: D.V.CartesianCell((-2,)*3, (0,)*3, budget=budget))
        finite = NS(state_id='s', _owner=NS(owner_id='o'), record=lambda: dict(stocks=[], registry_id='r'))

        def cut(normal, merges):
            plane = dict(kind='rotated-normal', normal=D._store_vec(normal), angular_velocity_rad_s=rate)
            for _ in range(2*merges):
                plane = dict(kind='snapshot-rotated', snapshot_offset_s=_qenc(Q(1, 2)), angular_velocity_rad_s=rate,
                             constraint=plane)
            return plane

        def outcome(normals, *, merges=False, change=None, static=False):
            old = dict(scope='initial-current' if static else 'interval', network_id='net', endpoint_network_id='net',
                       trajectory_id='path', funding_id='f', source={}, collar_plan_id='plan',
                       start_time_s=_qenc(0), end_time_s=_qenc(1), grid_lines=[list(map(_qenc, lines))]*3)
            interval = NS(record=lambda: dict(parent_network_id='net', start_time_s=_qenc(1), boundary_paths=[],
                prior_trajectory_id=D.W._hash([]) if static else 'path', radius_m=_qenc(2),
                plate_angular_velocity_rad_s={'plate:A': rate}))
            supports, saved = [], []
            # The last chart is always positive, so the inventory is never empty.
            for at, chart, cuts in (((1, 1, 1), 'a', normals), ((1, 1, 2), 'a', normals), ((1, 1, 1), 'b', [(1, 0, 0)])):
                row = deepcopy(self.old)
                row.update(source_chart_id=chart, voxel_index=list(at), voxel=D.V.CartesianCell(
                               tuple(lines[i] for i in at), tuple(lines[i+1] for i in at), budget=budget).record(),
                           constraints={'c%d' % i: cut(v, merges) for i, v in enumerate(cuts)})
                part = row['components'][0]
                part.update(logical_cell_id=_ident(chart+str(at)), constraints=[['c%d' % i, 1] for i in range(len(cuts))])
                supports.append(D._issue(D.DifferentialSupport, row, budget))
                if chart == 'a':
                    with ALE.ComponentVolumeQueries(supports[-1], budget=budget) as query:
                        measure = query.measure(part['logical_cell_id'], endpoint='end', max_width_m3=Q(2),
                                                max_leaves=128, positive_witness=True).record()
                    self.assertEqual((measure['upper_m3'], measure['leaves']), (_qenc(0), 1))
                    saved.append((row, part, dict(measure, **(change or {}))))
            results, boxes = [], []
            for keep in (saved, saved[1:], []):
                parent = NS(partition_id=_ident('p%d%d' % (id(saved), len(keep))), supports=tuple(supports),
                            record=lambda: old, _resource=budget, _json=EC.canonical_json(old))
                tested = []

                def certificate(layer, cell, literals, *args, **kwargs):
                    if len(literals) == len(normals):
                        tested.append(tuple(map(lines.index, cell.lower_m)))
                    return proof(layer, cell, literals, *args, **kwargs)
                with self.store() as store:
                    carry = EC.EndCarry(store, budget, parent.partition_id, _qenc(1), Q(2), 128)
                    for row in keep:
                        carry.save(parent.partition_id, *row)
                with self.store() as store, patch.object(D, '_assemble_partition') as assemble, \
                        patch.object(D, '_component_volume_certificate', certificate):
                    D.prepare_interval_partition(parent, interval, funding, None, collar, finite_stock_state=finite,
                        max_components=8, budget=budget, endpoint_checkpoints=store)
                    args, kwargs = assemble.call_args
                    results.append(([{k: v for k, v in region.items() if k != 'parent_chart'} for region in args[5]],
                                    [p.value for p in kwargs['_carried_prefixes']]))
                boxes.append(tested)
            self.assertEqual(results, results[:1]*3)
            return len(results[0][0]) == 2, boxes

        one, two, held, out = (1, 1, 1), (1, 1, 2), (0, 0, 0), (2, 2, 2)
        # The collar box holds some of this chart, and only that box and the unsaved parents are tested.
        self.assertEqual(outcome([(-1, 0, 0), (0, -1, 0), (0, 0, -1)]), (True, [[held], [one, held], [one, two, held]]))
        # No other box is tested: the parent partition proved it empty.
        empty = [(-1, 0, 0), (0, 1, 0), (0, 0, 1)]
        self.assertEqual(outcome(empty), (False, [[held, out], [one, held, out], [one, two, held, out]]))
        # A zero found only by splitting, or before a cut was merged, is not the proof this test makes.
        every = [[one, two, held, out]]*3
        self.assertEqual(outcome(empty, change=dict(leaves=2)), (False, every))
        self.assertEqual(outcome(empty, merges=True), (False, every))
        # An initial-state parent proves nothing about its other boxes, so all of them are still tested.
        kept, boxes = outcome(empty, static=True)
        self.assertTrue(kept)
        self.assertNotIn(boxes[0][-1], every[0])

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
                  patch.object(D, 'ROTATION_TABLE_CAP_BYTES', None),     # the support's own sharing, alone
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
                  patch.object(D, 'ROTATION_TABLE_CAP_BYTES', None),     # the support's own sharing, alone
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
                self.assertNotIn(fields[0][0], frame.decode())          # each cut is named, its text not repeated
                self.assertEqual((saved['cell_literal_digests'], saved['radial_layer_token'], saved['box'],
                                  saved['eligibility_digest']),
                                 (EC._literal_digests(fields[0]), *fields[1:3], EC.json_sha256([EC.END_CARRY_SCHEMA, fields, carry.limits])))
            self.assertEqual(frames[0], frames[2])
            self.assertEqual(frames[0], frames[3])
            self.assertGreater(store.family_stats('end-carry')['reason_stats']['save_seconds'], 0)
            # The workspace is sized from the support's constraint width measured once.
            from atlas_tectonics.integration.coupling.regional_inventory import _width
            with carry.support_scope():
                for side in (False, True, False):
                    self.assertEqual(carry._support_memo(side, self.old, self.old['duration_s'])[2],
                                     _width(self.old['constraints']))
                self.assertEqual([key for key in carry._scope[0] if key is not None],
                                 [(False, str(self.old['duration_s'])), (True, str(self.old['duration_s']))])
            self.assertEqual(D._restore_scratch(first, widest=_width(self.old['constraints'])),
                             D._restore_scratch(self.old['constraints'], first))

    def test_later_supports_reuse_constraints_and_book_the_same(self):
        from atlas_tectonics.integration.coupling.regional_inventory import _width
        self.addCleanup(D._ROTATION_TABLE.clear)
        first = self.old['components'][0]
        parts = [first, dict(first, constraints=[['x', -1], ['y', 1]]), dict(first, constraints=[['y', -1]])]
        # This one passes the first check and is refused for its rotation.
        turned = deepcopy(self.new)
        turned['constraints']['x']['angular_velocity_rad_s'] = D._store_vec((0, Q(1, 64), 0))

        def support():
            """Every answer, and every charge in order, for one support on both sides."""
            answers, charges = [], []
            lease = NS(add=lambda count, category: charges.append(count))
            for row, start, seconds in ((self.old, False, 1), (self.old, False, 2), (self.new, True, 1),
                                        (turned, True, 1), (self.old, True, 1)):
                carry, before = NS(_scope=({}, lease)), len(charges)
                for part in parts:
                    duration, memo, _ = EC.EndCarry._support_memo(carry, start, row, _qenc(seconds))
                    answers.append(EC._start_carry_eligibility(row, part, duration, start=start, memo=memo))
                self.assertEqual(sorted(charges[before:]), sorted(
                    [1024]+[128+_width(entry) for entries in memo[:3] for entry in entries.values()]))
            return answers, charges

        with patch.object(D, 'ROTATION_TABLE_CAP_BYTES', None):
            plain = support()
        self.assertEqual([reason for _, reason in plain[0]],
                         [None]*9+['rotation_or_proof_mismatch']*2+[None]+['non_snapshot_or_offset_mismatch']*3)
        D._ROTATION_TABLE.clear()
        with patch.object(EC, '_carry_constraint', wraps=EC._carry_constraint) as constraint:
            self.assertEqual(support(), plain)
            # x and y at each duration and on the other side, and the turned x; the refusal ahead of the table keeps nothing.
            self.assertEqual((constraint.call_count, len(D._ROTATION_TABLE.tables['end_carry'])), (7, 7))
            self.assertEqual(support(), plain)
            self.assertEqual(constraint.call_count, 7)
            # A kept constraint is still charged to the support that asks, and refused when it does not fit.
            tiny = WorkBudget(1100)
            with self.store() as reader:
                carry = EC.EndCarry(reader, tiny, _ident('parent'), _qenc(1))
                with self.assertRaises(MemoryLimitError), carry.support_scope():
                    duration, memo, _ = carry._support_memo(False, self.old, _qenc(1))
                    EC._start_carry_eligibility(self.old, first, duration, start=False, memo=memo)
            self.assertEqual((constraint.call_count, tiny.reserved_bytes), (7, 0))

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

    def test_parent_wall_reuse_respects_budget_and_streams_on_decline(self):
        row = deepcopy(self.old)
        del row['current_geometry_id']
        support = D._issue(D.DifferentialSupport, row, self.budget)
        other = D._issue(D.DifferentialSupport, dict(row, interval_id=_ident('another')), self.budget)
        owner = D._WallBoxOwner(self.budget, keep_faces=True)
        self.addCleanup(owner.close)

        def wall(source, budget):
            return D.enclose_component_wall(source, _ident('ext0'), 0, 0, max_width_m3=Q(2),
                max_leaves=128, budget=budget, _box_owner=owner, _return_record=True)

        first = wall(support, self.budget)
        self.assertEqual(owner.row_width, ALE._width(first[1]))
        reserve = self.budget.try_reserve

        def tight(count, *, category):
            return reserve(self.budget.max_bytes+1 if category == 'differential-effort-encoding' else count,
                           category=category)

        with patch.object(WorkBudget, 'try_reserve', side_effect=tight), \
                patch.object(D, '_record_hash', wraps=D._record_hash) as streaming, \
                patch.object(D.V.CartesianCell, 'from_record', side_effect=AssertionError('repeat decode')):
            self.assertEqual(wall(support, self.budget), first)
            streaming.assert_called_once()
        with patch.object(D.V.CartesianCell, 'from_record', wraps=D.V.CartesianCell.from_record) as decode:
            self.assertEqual(wall(support, WorkBudget(256 << 20)), first)
            decode.assert_called_once()
        self.assertEqual(wall(other, self.budget)[1]['interval_id'], _ident('another'))
        owner.close()
        self.assertIsNone(owner._prepared)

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
        path = next(Path(self.root).glob('*.end-carry.cache'))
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

    def test_multi_interval_collapsed_end_carry_chart_and_start_hits(self):
        rate = D._store_vec((0, 0, Q(1, 64)))
        zero = D._store_vec((0, 0, 0))
        ray_a = dict(direction=D._store_vec((1, Q(1, 2), 0)), angular_velocity_rad_s=rate,
                     prior_rotations=[dict(angular_velocity_rad_s=zero, duration_s=_qenc(Q(1, 3)))])
        ray_b = dict(direction=D._store_vec((0, 1, 0)), angular_velocity_rad_s=rate)
        row0 = deepcopy(self.old)
        row0['constraints'].update(
            mre=dict(kind='moving-ray-edge', rays=[ray_a, ray_b]),
            birth=dict(kind='snapshot-rotated', snapshot_offset_s=_qenc(0),
                       angular_velocity_rad_s=rate,
                       constraint=dict(kind='moving-ray-edge', rays=[ray_a, ray_b])),
        )
        row0['components'][0]['constraints'] = [['x', 1], ['y', 1], ['mre', 1], ['birth', 1]]

        parent_row = deepcopy(row0)
        with self.store() as writer:
            _bounds(self.funding, parent_row, self.budget, writer,
                    parent_pid=_ident('parent_init'), partition_id=_ident('iv0'))
        for step_index in range(1, 6):
            dt = Q(1)
            carried = {name: dict(kind='snapshot-rotated',
                                  constraint=D._collapse_snapshot_rotated(value),
                                  snapshot_offset_s=_qenc(dt),
                                  angular_velocity_rad_s=rate)
                       for name, value in parent_row['constraints'].items()}
            self.assertLessEqual(_snap_depth(carried['x']), 2)
            self.assertLessEqual(_snap_depth(carried['y']), 2)
            self.assertLessEqual(_snap_depth(carried['mre']), 3)
            self.assertLessEqual(_snap_depth(carried['birth']), 3)
            self.assertEqual(D.W._decode(carried['x']['snapshot_offset_s']), dt)
            region = dict(kind='inherited', source_key=parent_row['source_key'],
                          radial_layer=parent_row['radial_layer'],
                          parent_cells={'0,0,0': parent_row['components'][0]['logical_cell_id']},
                          source_constraint_chart=dict(constraints=carried,
                                                       literals=parent_row['components'][0]['constraints']))
            child_row = deepcopy(parent_row)
            child_row.update(start_time_s=_qenc(step_index), end_time_s=_qenc(step_index+1),
                             interval_id=_ident(f'iv{step_index}'), constraints=carried)
            child_row['components'][0].update(parent_cell_id=parent_row['components'][0]['logical_cell_id'],
                                              logical_cell_id=_ident(f'ext{step_index}'))
            with self.store() as reader:
                carry = EC.EndCarry(reader, self.budget, _ident(f'iv{step_index-1}'), _qenc(step_index), Q(2), 128)
                self.assertTrue(carry.chart(region, dt))
            with self.store() as reader:
                ordinary = _bounds(self.funding, child_row, self.budget,
                                   parent_pid=_ident(f'iv{step_index-1}'), partition_id=_ident(f'iv{step_index}'))
                actual = _bounds(self.funding, child_row, self.budget, reader,
                                 parent_pid=_ident(f'iv{step_index-1}'), partition_id=_ident(f'iv{step_index}'))
                stats = reader.family_stats('end-carry')['reason_stats']
                self.assertEqual(stats['start_carry'], dict(hits=1, misses_by_reason={}))
                c_lo, c_hi = (D.W._decode(v) for v in actual.record()['cells'][0]['start_volume_bounds_m3'])
                o_lo, o_hi = (D.W._decode(v) for v in ordinary.record()['cells'][0]['start_volume_bounds_m3'])
                self.assertLessEqual(c_lo, o_hi)
                self.assertLessEqual(o_lo, c_hi)
            parent_row = child_row

    def test_uncollapsed_save_matches_collapsed_chart_and_take(self):
        rate = D._store_vec((0, 0, Q(1, 64)))
        rn = deepcopy(self.old['constraints']['x'])
        uncollapsed_rn = dict(kind='snapshot-rotated', snapshot_offset_s=_qenc(Q(1, 2)),
                              angular_velocity_rad_s=rate,
                              constraint=dict(kind='snapshot-rotated', snapshot_offset_s=_qenc(Q(1, 3)),
                                              angular_velocity_rad_s=rate, constraint=rn))
        ray_a = dict(direction=D._store_vec((1, 0, 0)), angular_velocity_rad_s=rate)
        ray_b = dict(direction=D._store_vec((0, 1, 0)), angular_velocity_rad_s=rate)
        mre = dict(kind='moving-ray-edge', rays=[ray_a, ray_b])
        uncollapsed_mre = dict(kind='snapshot-rotated', snapshot_offset_s=_qenc(Q(1, 2)),
                               angular_velocity_rad_s=rate,
                               constraint=dict(kind='snapshot-rotated', snapshot_offset_s=_qenc(Q(1, 3)),
                                               angular_velocity_rad_s=rate,
                                               constraint=dict(kind='snapshot-rotated', snapshot_offset_s=_qenc(Q(1, 4)),
                                                               angular_velocity_rad_s=rate, constraint=mre)))
        parent_row = deepcopy(self.old)
        parent_row.update(start_time_s=_qenc(1), end_time_s=_qenc(2), duration_s=_qenc(1),
                          constraints={'x': uncollapsed_rn, 'mre': uncollapsed_mre})
        part = parent_row['components'][0]
        part.update(logical_cell_id=_ident('uncollapsed_end'), constraints=[['x', 1], ['mre', 1]])
        parent_support = D._issue(D.DifferentialSupport, parent_row, self.budget)
        with ALE.ComponentVolumeQueries(parent_support, budget=self.budget) as query:
            good = query.measure(part['logical_cell_id'], endpoint='end', max_width_m3=Q(2),
                                 max_leaves=128, positive_witness=True).record()
        with self.store() as store:
            carry = EC.EndCarry(store, self.budget, _ident('parent_u'), _qenc(2), Q(2), 128)
            carry.save(_ident('parent_u'), parent_row, part, good)
        collapsed_constraints = {
            k: dict(kind='snapshot-rotated', constraint=D._collapse_snapshot_rotated(v),
                    snapshot_offset_s=_qenc(1), angular_velocity_rad_s=rate)
            for k, v in parent_row['constraints'].items()
        }
        region = dict(kind='inherited', source_key=parent_row['source_key'], radial_layer=parent_row['radial_layer'],
                      parent_cells={'0,0,0': part['logical_cell_id']},
                      source_constraint_chart=dict(constraints=collapsed_constraints, literals=part['constraints']))
        child_row = deepcopy(self.new)
        child_row.update(start_time_s=_qenc(2), end_time_s=_qenc(3), duration_s=_qenc(1),
                         constraints=collapsed_constraints)
        child_row['components'][0].update(parent_cell_id=part['logical_cell_id'],
                                          logical_cell_id=_ident('collapsed_start'),
                                          constraints=part['constraints'])
        child_support = D._issue(D.DifferentialSupport, child_row, self.budget)
        with self.store() as reader:
            carry = EC.EndCarry(reader, self.budget, _ident('parent_u'), _qenc(2), Q(2), 128)
            self.assertTrue(carry.chart(region, Q(1)))
            raw_region = dict(region, source_constraint_chart=dict(
                constraints={k: dict(kind='snapshot-rotated', constraint=v, snapshot_offset_s=_qenc(1),
                                     angular_velocity_rad_s=rate) for k, v in parent_row['constraints'].items()},
                literals=part['constraints']))
            self.assertFalse(carry.chart(raw_region, Q(1)))
            self.assertEqual(reader.family_stats('end-carry')['reason_stats']['chart_carry'],
                             dict(hits=1, misses_by_reason=dict(chart_containment_mismatch=1)))
            got = carry.take(child_support, child_row['components'][0])
            self.assertIsNotNone(got)
            self.assertEqual(got.record()['work_units'], 0)


class SnapshotRotatedCollapse(unittest.TestCase):
    """Algebraic depth bounds and negative controls for multi-interval snapshot-rotated collapse."""

    @staticmethod
    def _snap(inner, dt, omega):
        return dict(kind='snapshot-rotated', constraint=inner,
                    snapshot_offset_s=_qenc(dt), angular_velocity_rad_s=D._store_vec(omega))

    def test_depth_caps_and_non_collapse_boundaries(self):
        w1 = (0, 0, Q(1, 64))
        w_double = (0, 0, Q(1, 32))
        w_ortho = (Q(1, 64), 0, 0)
        rn = dict(kind='rotated-normal', normal=D._store_vec((1, 0, 0)), angular_velocity_rad_s=D._store_vec(w1))
        fp = dict(kind='fixed-plane', normal=D._store_vec((0, 1, 0)), offset=_qenc(Q(1, 5)))
        mre = dict(kind='moving-ray-edge', rays=[
            dict(direction=D._store_vec((1, 0, 0)), angular_velocity_rad_s=D._store_vec(w1)),
            dict(direction=D._store_vec((0, 1, 0)), angular_velocity_rad_s=D._store_vec(w_double)),
        ])
        birth = self._snap(mre, Q(0), w1)

        # Iterative carried wrapping over 6 intervals maintains strict depth caps and outer offset.
        dts = [Q(1, 3), Q(1, 2), Q(2, 5), Q(3, 7), Q(1), Q(3, 4)]
        c_rn, c_fp, c_mre, c_birth = rn, fp, mre, birth
        for dt in dts:
            c_rn = self._snap(D._collapse_snapshot_rotated(c_rn), dt, w1)
            c_fp = self._snap(D._collapse_snapshot_rotated(c_fp), dt, w1)
            c_mre = self._snap(D._collapse_snapshot_rotated(c_mre), dt, w1)
            c_birth = self._snap(D._collapse_snapshot_rotated(c_birth), dt, w1)
            self.assertEqual(D.W._decode(c_rn['snapshot_offset_s']), dt)
            self.assertEqual(D.W._decode(c_fp['snapshot_offset_s']), dt)
            self.assertEqual(D.W._decode(c_mre['snapshot_offset_s']), dt)
            self.assertEqual(D.W._decode(c_birth['snapshot_offset_s']), dt)
            self.assertLessEqual(_snap_depth(c_rn), 2)
            self.assertLessEqual(_snap_depth(c_fp), 3)
            self.assertLessEqual(_snap_depth(c_mre), 3)
            self.assertLessEqual(_snap_depth(c_birth), 3)
        self.assertEqual(_snap_depth(c_rn), 2)
        self.assertEqual(D.W._decode(c_rn['constraint']['snapshot_offset_s']), sum(dts[:-1]))
        self.assertEqual(_snap_depth(c_fp), 3)
        self.assertEqual(D.W._decode(c_fp['constraint']['snapshot_offset_s']), sum(dts[1:-1]))
        self.assertEqual(D.W._decode(c_fp['constraint']['constraint']['snapshot_offset_s']), dts[0])
        self.assertEqual(D.W._decode(c_birth['constraint']['constraint']['snapshot_offset_s']), Q(0))

        # Negative control 1: general 2-layer collapse is forbidden on fixed-plane and moving-ray-edge.
        two_fp = self._snap(self._snap(fp, Q(1), w1), Q(2), w1)
        two_mre = self._snap(self._snap(mre, Q(1), w1), Q(2), w1)
        self.assertIs(D._collapse_snapshot_rotated(two_fp), two_fp)
        self.assertIs(D._collapse_snapshot_rotated(two_mre), two_mre)

        # Negative control 2: unequal parallel and orthogonal omegas must never collapse or sum.
        for bad_rn in (
            self._snap(self._snap(rn, Q(1), w_double), Q(2), w1),
            self._snap(self._snap(self._snap(fp, Q(1), w1), Q(2), w_double), Q(3), w1),
            self._snap(self._snap(rn, Q(1), w_ortho), Q(2), w1),
            self._snap(self._snap(self._snap(mre, Q(1), w1), Q(2), w_ortho), Q(3), w1),
        ):
            self.assertIs(D._collapse_snapshot_rotated(bad_rn), bad_rn)

        # Negative control 3: zero-duration offsets are never dropped or merged.
        for zero_case in (
            self._snap(self._snap(rn, Q(0), w1), Q(1), w1),
            self._snap(self._snap(rn, Q(1), w1), Q(0), w1),
            self._snap(self._snap(self._snap(fp, Q(1), w1), Q(0), w1), Q(2), w1),
            self._snap(self._snap(self._snap(fp, Q(1), w1), Q(2), w1), Q(0), w1),
        ):
            self.assertIs(D._collapse_snapshot_rotated(zero_case), zero_case)

        # Decode guard: depth 0/1/non-rotated depth 2 do 0 decodes; deeper chains decode each offset <= 1x and never re-decode sums.
        orig_decode = D.W._decode
        decoded_ids = []

        def counted_decode(pair):
            decoded_ids.append(id(pair))
            return orig_decode(pair)

        deep_fp = self._snap(self._snap(self._snap(self._snap(fp, Q(1), w1), Q(2), w1), Q(3), w1), Q(4), w1)
        deep_offsets, allowed_ids = [], set()
        cur = deep_fp
        while type(cur) is dict and cur.get('kind') == 'snapshot-rotated':
            deep_offsets.append(id(cur['snapshot_offset_s']))
            allowed_ids.add(id(cur['snapshot_offset_s']))
            allowed_ids.update(id(c) for c in cur['angular_velocity_rad_s'])
            cur = cur['constraint']
        rn_pair = self._snap(self._snap(rn, Q(1), w1), Q(2), w1)
        rn_offsets = {id(rn_pair['snapshot_offset_s']), id(rn_pair['constraint']['snapshot_offset_s'])}
        with patch.object(D.W, '_decode', side_effect=counted_decode):
            for fast in (fp, self._snap(fp, Q(1), w1), two_fp, two_mre):
                self.assertIs(D._collapse_snapshot_rotated(fast), fast)
            self.assertEqual(decoded_ids, [])
            collapsed_rn = D._collapse_snapshot_rotated(rn_pair)
            self.assertEqual([i for i in decoded_ids if i in rn_offsets],
                             [id(rn_pair['snapshot_offset_s']), id(rn_pair['constraint']['snapshot_offset_s'])])
            decoded_ids.clear()
            collapsed_deep = D._collapse_snapshot_rotated(deep_fp)
            seen_offsets = [i for i in decoded_ids if i in set(deep_offsets)]
            self.assertEqual(len(seen_offsets), 4)
            self.assertEqual(len(set(seen_offsets)), 4)
            self.assertTrue(all(i in allowed_ids for i in decoded_ids))
            self.assertNotIn(id(collapsed_deep['snapshot_offset_s']), decoded_ids)
        self.assertEqual(D.W._decode(collapsed_rn['snapshot_offset_s']), Q(3))
        self.assertEqual(D.W._decode(collapsed_deep['snapshot_offset_s']), Q(9))

    def test_collapsed_constraints_preserve_exact_operators_and_carried_regions(self):
        from atlas_tectonics._private.integration.geometry.live_partition_patch import ChartLifetime
        w_a = (0, 0, Q(1, 64))
        w_b = (0, 0, Q(1, 32))
        rn_same = dict(kind='rotated-normal', normal=D._store_vec((1, Q(1, 3), 0)), angular_velocity_rad_s=D._store_vec(w_a))
        fp_zero = dict(kind='fixed-plane', normal=D._store_vec((0, 1, Q(1, 4))), offset=_qenc(0))
        mre_hetero = dict(kind='moving-ray-edge', rays=[
            dict(direction=D._store_vec((1, 0, 0)), angular_velocity_rad_s=D._store_vec(w_a)),
            dict(direction=D._store_vec((0, 0, 1)), angular_velocity_rad_s=D._store_vec(w_a)),
        ])
        mre_deforming = dict(kind='moving-ray-edge', rays=[
            dict(direction=D._store_vec((1, 0, 0)), angular_velocity_rad_s=D._store_vec(w_a)),
            dict(direction=D._store_vec((0, 1, 0)), angular_velocity_rad_s=D._store_vec(w_b)),
        ])
        deep_cases = [
            (self._snap(self._snap(self._snap(rn_same, Q(1, 2), w_a), Q(1, 3), w_a), Q(1, 4), w_a),
             ((w_a, Q(13, 12)), (w_a, None)), None),
            (self._snap(self._snap(self._snap(self._snap(fp_zero, Q(1, 5), w_a), Q(1, 2), w_b), Q(1, 3), w_b), Q(1, 4), w_b),
             ((w_a, Q(1, 2)), (w_b, Q(7, 12)), (w_b, None)), None),
            (self._snap(self._snap(self._snap(self._snap(mre_hetero, Q(0), w_a), Q(1, 3), w_a), Q(1, 2), w_a), Q(1, 4), w_b),
             None, (((1, 0, 0), w_b, ((w_a, Q(0)), (w_a, Q(13, 12)))),
                    ((0, 0, 1), w_b, ((w_a, Q(0)), (w_a, Q(13, 12)))))),
            (self._snap(self._snap(self._snap(mre_deforming, Q(1, 5), w_a), Q(1, 3), w_a), Q(1, 2), w_a),
             None, (((1, 0, 0), w_a, ((w_a, Q(1, 5)), (w_a, Q(5, 6)))),
                    ((0, 1, 0), w_a, ((w_b, Q(1, 5)), (w_a, Q(5, 6)))))),
            (self._snap(self._snap(self._snap(self._snap(self._snap(
                mre_deforming, Q(1, 5), w_a), Q(1, 2), w_b), Q(1, 3), w_b), Q(1, 4), w_a), Q(1, 6), w_a),
             None, (((1, 0, 0), w_a, ((w_a, Q(1, 5)), (w_a, Q(1, 2)), (w_b, Q(7, 12)), (w_a, Q(1, 6)))),
                    ((0, 1, 0), w_a, ((w_b, Q(1, 5)), (w_a, Q(1, 2)), (w_b, Q(7, 12)), (w_a, Q(1, 6)))))),
        ]
        budget = WorkBudget(64 << 20)
        with D.B._Arena(budget) as arena:
            for raw, exp_unwrap, exp_rays in deep_cases:
                snapshot = deepcopy(raw)
                canon = D._collapse_snapshot_rotated(raw)
                self.assertEqual(raw, snapshot)
                self.assertEqual(D._rigid_plane_path(canon), D._rigid_plane_path(raw))
                unwrapped = D._unwrap_rotated_normal(canon)
                if exp_unwrap is None:
                    self.assertIsNone(unwrapped)
                else:
                    self.assertEqual(unwrapped[1], exp_unwrap)
                s_canon, s_raw = D._wp20_rotations(canon), D._wp20_rotations(raw)
                if s_raw is None:
                    self.assertIsNone(s_canon)
                else:
                    self.assertEqual(s_canon[:2], s_raw[:2])
                    self.assertEqual(set(s_canon[2]), set(s_raw[2]))
                p_canon = D._constraint_edge_ray_paths(canon)
                if exp_rays is None:
                    self.assertIsNone(p_canon)
                else:
                    self.assertEqual(tuple((tuple(map(int, d)), w, pr) for d, w, pr in p_canon), exp_rays)
                for instant in (Q(0), Q(1, 2)):
                    n_c, err_c, off_c = D._constraint_pose(canon, instant, instant, 24, arena)
                    n_r, err_r, off_r = D._constraint_pose(raw, instant, instant, 24, arena)
                    self.assertEqual(off_c, off_r)
                    for a, b in zip(n_c, n_r, strict=True):
                        self.assertLessEqual(abs(a - b), err_c + err_r)

        # Exercise _carried_partition_regions directly across consecutive steps using real ChartLifetime.
        budget = WorkBudget(64 << 20)
        _, old, _ = _rows(budget)
        old_support = deepcopy(old)
        old_support['constraints'].update(rn_match=rn_same, fp_homog=fp_zero)
        old_support['components'][0]['constraints'] = [['rn_match', 1], ['fp_homog', 1]]
        support_rows = [old_support]
        for step_idx in range(1, 5):
            parent_support = support_rows[-1]
            parent_obj = NS(
                partition_id=_ident(f'p{step_idx-1}'),
                supports=(D._issue(D.DifferentialSupport, parent_support, budget),),
                _resource=budget,
            )
            step = dict(plate_angular_velocity_rad_s={'plate:A': D._store_vec(w_a)})
            dt_step = Q(1, 2)
            regions = D._carried_partition_regions(parent_obj, step, dt_step, ChartLifetime(parent_obj, None), None)
            self.assertEqual(len(regions), 1)
            chart = next(iter(regions.values()))['source_constraint_chart']
            self.assertEqual(D.W._decode(chart['constraints']['rn_match']['snapshot_offset_s']), dt_step)
            self.assertEqual(D.W._decode(chart['constraints']['fp_homog']['snapshot_offset_s']), dt_step)
            self.assertLessEqual(_snap_depth(chart['constraints']['rn_match']), 2)
            self.assertLessEqual(_snap_depth(chart['constraints']['fp_homog']), 3)
            nxt = deepcopy(parent_support)
            nxt['constraints'] = chart['constraints']
            support_rows.append(nxt)
        self.assertEqual(_snap_depth(support_rows[-1]['constraints']['rn_match']), 2)
        self.assertEqual(_snap_depth(support_rows[-1]['constraints']['fp_homog']), 3)
