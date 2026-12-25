"""#91 Slice 3: the final trace and exact closure are a save game (PreparedDifferentialIteration.saved_certify)."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from atlas_shared.execution import byte_frames
from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_tectonics.integration import endpoint_checkpoints as EC
from atlas_tectonics.integration.coupling import spatial_ale as A
from atlas_tectonics.integration.geometry import differential_coupling as DC
from atlas_tectonics.integration.geometry import differential_trace as T
if __package__ == 'integration':
    from fixtures.differential_fixtures import SEEDED, assert_seeded_run
else:
    from ..fixtures.differential_fixtures import SEEDED, assert_seeded_run
SURFACES = {'face-a': (1, 'top')}
SETTINGS = ['64', '1/10', '1/100', [10, 0, 3], 10000, 10000]


@unittest.skipUnless(SEEDED, 'the query store needs PYTHONHASHSEED=0 from interpreter start; run by the test below')
class SavedSolution(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.directory, self.budget = held.name, WorkBudget(64 << 20)
        self.iteration = NS(iteration_id='i'*64, _spatial_state=NS(state_id='s'*64), _finite=NS(state_id='f'*64),
                            _budget=self.budget)
        self.proposal = NS(proposal_id='p'*64)
        self.bounds = NS(bounds_id='b'*64, _physical_surfaces=SURFACES)
        self.calls = 0

    def _certify(self):
        self.calls += 1
        graph = A._issue(A.SpatialALEGraph, {'schema': 'closed', 'cells': [1, 2]}, self.budget,
                         physical_surfaces=SURFACES)
        audit = T._hold_audit(b'{"audit":1}', self.budget)
        return DC._issue(DC.DifferentialIntervalSolution, {'schema': 'solution', 'graph_id': graph.geometry_id},
                         self.budget, proposal=self.proposal, trace_audit=audit, bounds=self.bounds, graph=graph)

    def _run(self, saves):
        return DC.PreparedDifferentialIteration.saved_certify(
            self.iteration, saves, self.proposal, self.bounds, SETTINGS, self._certify)

    def _saves(self, build='a'):
        # A real open: the key's runtime digest is taken there, from the runtime and not the build.
        context = NS(identity=build*64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
        if getattr(self, 'open', None) is not None:   # one open per folder: a restart follows a closed run
            self.open.__exit__(None, None, None)
        self.open = EC.EndpointCheckpoints(self.directory, context=context, budget=self.budget)
        self.open.__enter__()
        return self.open

    def tearDown(self):
        if getattr(self, 'open', None) is not None:
            self.open.__exit__(None, None, None)

    def _index(self):
        (path,) = Path(self.directory).glob('*.solution-index*')
        return path

    def test_restart_reads_the_saved_solution(self):
        first = self._saves()
        made = self._run(first)
        self.assertEqual((self.calls, first.solution['status']), (1, 'saved'))
        again = self._saves()
        restored = self._run(again)
        self.assertEqual((self.calls, again.solution['status']), (1, 'restored'))
        self.assertEqual(restored.solution_id, made.solution_id)
        self.assertEqual(restored.trace_audit.audit_id, made.trace_audit.audit_id)
        self.assertEqual((restored.graph.geometry_id, restored.graph.record()), (made.graph.geometry_id, made.graph.record()))
        self.assertEqual(restored.graph._physical_surfaces, SURFACES)
        self.assertIs(restored.proposal, self.proposal)        # this process's live proposal and bounds
        self.assertIs(restored.bounds, self.bounds)

    def test_another_build_resumes(self):
        made = self._run(self._saves('a'))
        restored = self._run(self._saves('b'))         # a package change: the save is kept, not redone
        self.assertEqual((self.calls, restored.solution_id), (1, made.solution_id))

    def test_a_bad_index_stops_without_certifying(self):
        self._run(self._saves())
        path = self._index()
        good = json.loads(byte_frames.read(path, limit=EC.MAX_ENCLOSURE_INDEX))
        for label, change in (('negative size', dict(graph_bytes=-5)), ('another schema', dict(schema='x')),
                              ('another request', dict(binding='{}')), ('a missing record', dict(audit=None))):
            with self.subTest(label):
                path.unlink()
                byte_frames.write(path, json.dumps({**good, **change}).encode(), digest=False)
                with self.assertRaises(EC.CheckpointRefused):
                    self._run(self._saves())
        path.unlink()
        byte_frames.write(path, json.dumps(good).encode(), digest=False)
        with self.assertRaises(MemoryLimitError):
            DC.PreparedDifferentialIteration.saved_certify(
                NS(**{**vars(self.iteration), '_budget': WorkBudget(70000)}), self._saves(), self.proposal,
                self.bounds, SETTINGS, self._certify)
        self.assertEqual(self.calls, 1)

    def test_a_graph_left_by_a_stopped_save_is_not_counted_twice(self):
        first = self._saves()
        self._run(first)
        self._index().unlink()                          # stopped between the graph and the index
        (graph,) = Path(self.directory).glob('*.solution-graph*')
        stamp, again = graph.stat().st_mtime_ns, self._saves()
        entries = again._entries
        again.max_entries = entries+1                   # room for the owed index only
        again_id = self._run(again).solution_id
        # Only the index is written and counted; the graph frame stays as the stopped save left it.
        self.assertEqual((self.calls, again.solution['status'], again._entries - entries), (2, 'saved', 1))
        self.assertEqual(graph.stat().st_mtime_ns, stamp)
        self.assertEqual(self._run(self._saves()).solution_id, again_id)

    def test_another_proposal_is_unfinished_work(self):
        from fractions import Fraction
        from unittest.mock import patch

        from atlas_shared.execution.world_spec import validate_world_spec
        from atlas_tectonics._private.integration.heat.runtime_radial_fixture import differential_fixture_for_world
        from atlas_tectonics.integration.coupling.radial_pressure import RadialDatum
        from atlas_tectonics.regional import radial_hydrostatic as lift
        if __package__ == 'integration':
            from fixtures.seeded_world_fixtures import world
        else:
            from ..fixtures.seeded_world_fixtures import world

        # Freeze the exterior and geometry. Only the real source stage and its audit
        # can change the proposal on this same parent. Fresh plans prevent in-process reuse.
        datum = RadialDatum(100., 1., 1., 70., 1.1, 0., 'zero surface load, radial support')
        geometry = NS(geometry_id='current', interval_id='next', partition_id='fixed')
        trace = NS(_endpoint='current', _interval=geometry, trace_id='a'*64,
                   descriptor=lambda: {'component_partition': {'partition_id': 'fixed'}})
        force = NS(result_id='fixed', array=lambda name: [(0., 0., 0.)]*3)
        driver = NS(_lift=NS(_trace=trace), driving_id=T.json_sha256(dict(trace_id=trace.trace_id)), coupling=lambda: None,
                    reconstruct=lambda *a, **kw: NS(exchange=force))
        pressure = NS(descriptor=lambda: {'reservoir_native_side': 'z0'}, array=lambda name: 0.)

        def propose(decode):
            budget = WorkBudget(128 << 20)
            with differential_fixture_for_world(validate_world_spec(world()), budget=budget,
                                                pressure_space='q1-p0') as case:
                collar = case['collar']
                iteration = NS(**vars(self.iteration), _attempts=0, _max_attempts=1, _last_interval_id=None,
                               _current=geometry, _parent_partition=geometry, _pressure=pressure,
                               _network=case['source'][0].network, _collar=collar, _state=case['state'],
                               _gravity=DC.radial_gravity_field(collar, datum, budget=budget),
                               _duration=.001, _body=0., _heat=0., _heat_source='none',
                               _end_step=1, _supplies=case['supplies'], _sinks=case['sinks'],
                               _orientation_leaves=1, _prior=None, _funding=case['funding'],
                               _sphere=case['source'][0], _max_components=1, _runtime_transfer=None,
                               _endpoint_checkpoints=None, _partition_parallel=None)
                with patch.object(lift, 'Fraction', decode), \
                     patch.object(DC, 'measure_native_faces', return_value=NS(measure_id='fixed')), \
                     patch.object(DC.G, 'prepare_differential_interval', return_value=geometry), \
                     patch.object(DC.G, 'prepare_interval_partition', return_value=geometry):
                    proposal = DC.PreparedDifferentialIteration.propose(iteration, driver)
                stage = proposal.source_flow_stage
                mechanics = stage.source_stage.initial_mechanics
                hydro = mechanics.descriptor()['request']['hydrostatic_lift']
                self.assertEqual(hydro['schema'], 'atlas.analytic-radial-hydrostatic-lift.v2')
                return proposal, (hydro['lift_id'], mechanics.result_id, stage.result_id, proposal.proposal_id)

        # Keep the schema fixed to isolate the decimal parsing change.
        self.proposal, before = propose(lambda n, d: Fraction(int(str(n), 16), int(str(d), 16)))
        self._run(self._saves())
        old_parent = self.proposal.record()['parent_state_id']
        self.proposal, after = propose(Fraction)
        self.assertEqual(self.proposal.record()['parent_state_id'], old_parent)
        for old, new in zip(before, after, strict=True):
            self.assertNotEqual(old, new)
        saves = self._saves()
        self._run(saves)
        self.assertEqual((self.calls, saves.solution['status']), (2, 'saved'))

        # A new trace digest feeds the lift and hence the driving identity.
        # Change only that upstream input on the same parent and decoder.
        trace.trace_id = 'c'*64
        driver.driving_id = T.json_sha256(dict(trace_id=trace.trace_id))
        self.proposal, changed = propose(Fraction)
        self.assertNotEqual(after[-1], changed[-1])
        saves = self._saves()

        def recompute():
            self.assertEqual(saves.solution['status'], 'miss')
            return self._certify()

        DC.PreparedDifferentialIteration.saved_certify(
            self.iteration, saves, self.proposal, self.bounds, SETTINGS, recompute)
        self.assertEqual((self.calls, saves.solution['status']), (3, 'saved'))

    def test_no_store_certifies(self):
        self._run(None)
        self._run(None)
        self.assertEqual(self.calls, 2)

    def test_graph_backing_evicts_and_reloads_without_sha256(self):
        import os
        from unittest import mock
        from atlas_tectonics._private.integration import fresh_interval_driver as FID
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as live

        # Safe no-op without backing.
        unbacked = A._issue(A.SpatialALEGraph, {'schema': 'closed', 'cells': [3, 4]}, self.budget)
        unbacked_raw = unbacked._json
        live.release_graph(unbacked)
        self.assertEqual(unbacked._json, unbacked_raw)
        del unbacked

        first = self._saves()
        made = self._run(first)
        raw = made.graph._json
        expected_id = made.graph.geometry_id
        expected_lease = 8192 + 4 * len(raw)
        self.assertIsNotNone(made.graph._backing)
        self.assertIsNotNone(made.graph._retained_lease)

        before_evict = self.budget.reserved_bytes
        with mock.patch.object(live, 'sha256', side_effect=AssertionError('sha256 must not run')):
            live.release_graph(made.graph)
            self.assertIsNone(made.graph._json)
            self.assertEqual(before_evict - self.budget.reserved_bytes, expected_lease)
            self.assertEqual(made.graph.geometry_id, expected_id)
            self.assertEqual(live.holder_bytes(made.graph), len(raw))
            with live.bytes_payload(made.graph, budget=self.budget) as reloaded:
                self.assertEqual(reloaded, raw)
            # Optional closed-graph capture reloads an evicted graph cleanly.
            record = {}
            with mock.patch.dict(os.environ, {FID.CLOSED_GRAPH_INTERVAL_ENV: '2'}):
                FID.hold_closed_graph(made)
                FID.retain_closed_graph(self.directory, record, 2, self.budget)
            self.assertTrue(record['closed_graph_capture']['written'])
            self.assertEqual(record['closed_graph_capture']['graph_bytes'], len(raw))
            # live_collar_patch.heat_inputs reads evicted graph bytes via cells_only, not graph.record().
            from atlas_tectonics._private.integration import live_collar_patch as LC
            self.assertFalse(live.has_bytes(NS(_json=object(), _backing=('x', 1, None))))
            stage = NS(spatial_graph=made.graph,
                       spatial_result=NS(_snapshot=NS(_metadata=b'{}'), _budget=self.budget,
                                         record=lambda: {'cells': []}))
            mesh = NS(is_compact=False, record=lambda: {'cells': []})
            before_heat = self.budget.reserved_bytes
            with mock.patch.object(live, 'cells_only', wraps=live.cells_only) as cells_only, \
                    mock.patch.object(A.SpatialALEGraph, 'record',
                                      side_effect=AssertionError('graph.record must not run')):
                with LC.heat_inputs(stage, mesh) as (geometry, transport, thermal):
                    self.assertEqual(geometry, {'cells': [1, 2]})
                    self.assertEqual(transport, {'cells': []})
                    self.assertEqual(thermal, {'cells': []})
            self.assertEqual(cells_only.call_count, 1)
            self.assertEqual(self.budget.reserved_bytes, before_heat)
            # shared_bytes reads an evicted frame once across heat_inputs and bytes_payload, dropping scratch early.
            with mock.patch.object(byte_frames, 'read', wraps=byte_frames.read) as read_frame:
                with live.shared_bytes(made.graph):
                    self.assertEqual(self.budget.reserved_bytes, before_heat + 4096 + len(raw))
                    with LC.heat_inputs(stage, mesh) as (geometry, transport, thermal):
                        self.assertEqual(geometry, {'cells': [1, 2]})
                        self.assertEqual(transport, {'cells': []})
                        self.assertEqual(thermal, {'cells': []})
                    with live.bytes_payload(made.graph) as shared_raw:
                        self.assertEqual(shared_raw, raw)
            self.assertEqual(read_frame.call_count, 1)
            self.assertEqual(self.budget.reserved_bytes, before_heat)

        # Restored graph from solution_before also evicts with zero sha256 calls.
        again = self._saves()
        restored = self._run(again)
        self.assertIsNotNone(restored.graph._backing)
        self.assertIsNotNone(restored.graph._retained_lease)
        before_restored = self.budget.reserved_bytes
        with mock.patch.object(live, 'sha256', side_effect=AssertionError('sha256 must not run')):
            live.release_graph(restored.graph)
            self.assertIsNone(restored.graph._json)
            self.assertEqual(before_restored - self.budget.reserved_bytes, expected_lease)
            self.assertEqual(restored.graph.geometry_id, expected_id)
            with live.bytes_payload(restored.graph, budget=self.budget) as reloaded:
                self.assertEqual(reloaded, raw)

        # Safe no-op when the backing store is inactive.
        fresh_store = self._saves()
        extra = A._restore(A.SpatialALEGraph, raw, self.budget, content_id=expected_id)
        (graph_path,) = Path(self.directory).glob('*.solution-graph*')
        live.bind_graph_frame(extra, fresh_store, graph_path, len(raw))
        fresh_store.__exit__(None, None, None)
        self.open = None
        self.assertFalse(fresh_store._active)
        live.release_graph(extra)
        self.assertEqual(extra._json, raw)

        del stage, cells_only, read_frame, made, restored, extra
        import gc
        gc.collect()
        self.assertEqual(self.budget.reserved_bytes, 0)

    def test_an_unreadable_save_stops(self):
        # Written whole, so an index without its graph is not a miss to redo: the interval stops.
        self._run(self._saves())
        for path in Path(self.directory).glob('*.solution-graph*'):
            path.unlink()
        with self.assertRaises(FileNotFoundError):
            self._run(self._saves())
        self.assertEqual(self.calls, 1)


class Wiring(unittest.TestCase):
    def test_both_joined_controls_certify_through_the_save(self):
        from atlas_tectonics._private.integration.heat import fresh_joined_control, prepared_joined_control
        from .heat_control_calls import control_calls
        for module in (fresh_joined_control, prepared_joined_control):
            calls = control_calls(module._advance_current_interval)
            self.assertIn(['endpoint_checkpoints'], [args[:1] for name, args, _ in calls
                                                    if name == 'iteration.saved_certify'])

    @unittest.skipIf(SEEDED, 'already seeded')
    def test_seeded_run(self):
        assert_seeded_run(self, f'{__name__}.SavedSolution', 8)


if __name__ == '__main__':
    unittest.main()
