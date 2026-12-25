"""#91 Slice A: chunk-as-you-go pressure/trace/partition saves and transport blob save."""
import array
from fractions import Fraction as Q
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from atlas_shared.execution import budgets as R, process_meter as METER, save_points as SP
from atlas_tectonics._fixtures.tests import i04_fixtures as F
from atlas_tectonics._fixtures.tests.i04_differential_modes import ORIGINAL_CONTROL
from atlas_tectonics._private.integration.geometry import runtime_spatial_fixture as SPATIAL
from atlas_tectonics._private.integration.heat import runtime_radial_fixture as RF
from atlas_tectonics._private.integration.runtime_initial_metrics import initial_metrics
from atlas_tectonics.integration import endpoint_checkpoints as EC
from atlas_tectonics.integration.coupling import (
    driving as D,
    pressure_coupling as C,
    pressure_walls as PW,
    regional_driving as RD,
)
from atlas_tectonics.integration.coupling.radial_pressure import RadialDatum
from atlas_tectonics.integration.coupling.spatial_owner import PreparedSpatialOwner
from atlas_tectonics.integration.coupling.spatial_reservoir import PreparedFiniteStocks
from atlas_tectonics.integration.coupling.spatial_transport import PreparedSpatialTransport
from atlas_tectonics.integration.geometry import (
    differential_coupling as DC,
    differential_geometry as G,
    differential_pressure as P,
    differential_trace as T,
    volume as V,
)
from atlas_tectonics.regional.execution3d import PreparedRegionalStokes3D, SIDES
if __package__ == 'integration':
    from fixtures.differential_fixtures import SEEDED, assert_seeded_run
else:
    from ..fixtures.differential_fixtures import SEEDED, assert_seeded_run


class _Stop(Exception):
    pass


def _wall_fixture(budget):
    enc = V._encoded
    I3 = tuple(tuple(Q(int(i == j)) for j in range(3)) for i in range(3))
    A, B = (Q(0), Q(0), Q(1)), (Q(1), Q(0), Q(1))
    A2, B2 = (Q(0), Q(1), Q(1)), (Q(1), Q(1), Q(2))
    B3 = (Q(1), Q(1, 2), Q(1))
    OMEGA = (Q(0), Q(0), Q(1, 10**10))
    vec = lambda v: [enc(Q(x)) for x in v]
    ray = lambda d: dict(direction=vec(d), angular_velocity_rad_s=vec(OMEGA), prior_rotations=[])
    edge = dict(kind='moving-ray-edge', rays=[ray(A), ray(B)])
    fixed = dict(kind='fixed-plane', normal=vec((1, 0, 0)), offset=enc(Q(9)))
    snap = dict(kind='snapshot-rotated', constraint=edge, snapshot_offset_s=enc(Q(1, 2)), angular_velocity_rad_s=vec(OMEGA))
    cells = [
        V.CartesianCell((1, 0, 1), (2, 1, 2), budget=budget),
        V.CartesianCell((1, -1, 2), (2, 1, 3), budget=budget),
        V.CartesianCell((Q(4, 3), 0, 1), (2, Q(1, 2), Q(5, 2)), budget=budget),
    ]
    regions = [
        dict(cell=cells[0], cone=(), radial=(Q(1), Q(5)), density=Q(3, 2), plate_id=None),
        dict(cell=cells[1], cone=(), world_planes=((Q(1), Q(0), Q(0), Q(9)), (Q(0), Q(-1), Q(0), Q(0), Q(1, 1000))),
             _physical_planes=((fixed, Q(1)), (edge, Q(1))), radial=(Q(1), Q(5)), density=Q(2), plate_id='plate:A'),
        dict(cell=cells[1], cone=(), world_planes=((Q(0), Q(0), Q(1), Q(0)),), _physical_planes=((snap, Q(1)),),
             radial=(Q(2), Q(4)), density=Q(5, 2), plate_id='plate:B'),
        dict(cell=cells[2], cone=((Q(1), Q(0), Q(0)), (Q(0), Q(1), Q(0)), (Q(0), Q(0), Q(1))),
             radial=(Q(1), Q(5)), density=Q(1), plate_id='plate:B'),
        dict(cell=cells[2], cone=(), radial=(Q(3, 2), Q(9, 2)), density=Q(7, 4), plate_id='plate:C'),
    ]
    exact = P._KernelPose(I3, Q(0))
    uncertain = P._KernelPose(I3, Q(1, 10**8), history=((OMEGA, Q(1)),))
    tilted = P._KernelPose(I3, Q(1, 10**6), history=(((Q(1), Q(0), Q(0)), Q(1, 3)), (OMEGA, Q(2))))
    walls = (
        ('plate:A', 'plate:B', (A, B), exact, 'c0'),
        ('plate:A', 'plate:B', (A, B), uncertain, 'c1'),
        ('plate:B', 'plate:C', (A2, B2), uncertain, 'c2'),
        ('plate:C', 'plate:A', (B, A2), tilted, 'c3'),
        ('plate:A', 'plate:C', (A, B3), exact, 'c4'),
        ('plate:B', 'plate:A', (B, A), uncertain, 'c5'),
    )
    native_box = V.CartesianCell((1, -1, 1), (2, 1, 3), budget=budget)
    reservoirs = (
        V.CartesianCell((1, 0, 1), (2, 1, 2), budget=budget),
        V.CartesianCell((1, -1, 2), (2, 1, 3), budget=budget),
    )
    profile = ((Q(1), Q(5), Q(1), Q(0)),)
    args = dict(gravity=Q(1), support_radius=Q(1), radius=Q(5), width=Q(64), max_leaves=256, budget=budget)
    return walls, regions, (profile, profile), native_box, reservoirs, args


@unittest.skipUnless(SEEDED, 'checkpoint stores require PYTHONHASHSEED=0 from interpreter start')
class PressureAndTransportSaves(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.directory = Path(held.name)

    def test_bounds_identity_and_backing_lifetime(self):
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as live
        from atlas_tectonics.integration.coupling import spatial_ale as ale

        budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        ctx = SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
        request = {'key': 'bounds-identity'}
        row = dict(cells=[], source_sha256='b' * 64)
        original = ale._issue(ale.SpatialALEBounds, row, budget)
        distinct = ale._issue(ale.SpatialALEBounds, dict(row, source_sha256='c' * 64), budget)
        self.assertEqual(original.bounds_id, distinct.bounds_id)
        lookup = {original: 'original', distinct: 'distinct'}
        live.release_bounds(distinct)
        self.assertIsInstance(distinct._json, bytes)

        def restore(payload, surfaces, known):
            return ale._restore(ale.SpatialALEBounds, payload, budget, physical_surfaces=surfaces, content_id=known)

        with EC.EndpointCheckpoints(self.directory, context=ctx, budget=budget) as saves:
            self.assertIsNone(saves.enclosure_before(request, budget, restore))
            saves.enclosure_after(original, budget)
            live.release_bounds(original)
            self.assertIsNone(original._json)
            self.assertEqual(original.record(), row)
        with EC.EndpointCheckpoints(self.directory, context=ctx, budget=budget) as saves:
            restored = saves.enclosure_before(request, budget, restore)
            self.assertEqual(lookup[restored], 'original')
            self.assertEqual(lookup[distinct], 'distinct')
        live.release_bounds(restored)
        self.assertIsInstance(restored._json, bytes)
        self.assertEqual(original.record(), restored.record())
        del original, distinct, lookup, restored
        self.assertEqual(budget.reserved_bytes, 0)

    def test_coplanar_pressure_save_isolation(self):
        ctx = SimpleNamespace(identity='a'*64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
        budget = R.WorkBudget(128 << 20)
        request = {'id': 'same-wall-and-forcing'}
        for wall, pressure, expected in (
                ('atlas.pressure-wall-save.v1', 'atlas.differential-pressure-save.v1', None),
                (PW.WALL_SAVE_CONTRACT, P.PRESSURE_SAVE_CONTRACT, None),
                (PW.WALL_SAVE_CONTRACT, P.PRESSURE_SAVE_CONTRACT, b'current')):
            with EC.EndpointCheckpoints(self.directory, context=ctx, budget=budget) as saves:
                log = saves.family_log('walls', PW.WALL_SAVE_SCHEMA, wall)
                self.assertEqual(log.get(request, budget), expected)
                blob = saves.blob_before('pressure', P.PRESSURE_SAVE_SCHEMA, pressure,
                                         request, budget, lambda meta, data: bytes(data))
                self.assertEqual(blob, expected)
                if expected is None:
                    payload = b'old' if wall.endswith('.v1') else b'current'
                    self.assertTrue(log.put(request, payload, budget=budget))
                    saves.blob_after('pressure', {}, payload, budget)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_walls_chunk_as_you_go_stop_resume_and_version_agnostic(self):
        budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        walls, regions, profiles, native_box, reservoirs, args = _wall_fixture(budget)
        baseline = list(PW.wall_results(walls, regions, profiles, native_box, reservoirs, args))

        completed = []
        with EC.EndpointCheckpoints(
            self.directory,
            context=SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
            budget=budget,
        ) as saves:
            with self.assertRaises(_Stop):
                for idx, _row in enumerate(PW.wall_results(
                    walls, regions, profiles, native_box, reservoirs, args, endpoint_checkpoints=saves
                )):
                    completed.append(idx)
                    if idx == 2:
                        raise _Stop
            self.assertEqual(completed, [0, 1, 2])
            self.assertGreater(saves.family_stats('walls')['written'], 0)
            self.assertGreater(saves.family_stats('walls')['written_bytes'], 0)
            self.assertGreaterEqual(saves.family_stats('walls')['write_seconds'], 0.0)

        saved_walls = {(walls[i][2], walls[i][3]) for i in (0, 1, 2)}
        orig_wall_set = PW.wall_set

        def guarded_wall_set(rays, profs, selected, box, res, pose, a, **kw):
            if (rays, pose) in saved_walls:
                raise AssertionError('already-completed wall must not recompute on restart')
            return orig_wall_set(rays, profs, selected, box, res, pose, a, **kw)

        with mock.patch.object(PW, 'wall_set', side_effect=guarded_wall_set):
            with EC.EndpointCheckpoints(
                self.directory,
                context=SimpleNamespace(identity='b' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                budget=budget,
            ) as saves2:
                resumed = list(PW.wall_results(
                    walls, regions, profiles, native_box, reservoirs, args, endpoint_checkpoints=saves2
                ))
                stats2 = saves2.family_stats('walls')
        self.assertEqual(resumed, baseline)
        self.assertEqual((stats2['hits'], stats2['misses'], stats2['written']), (3, 3, 3))
        self.assertGreater(stats2['written_bytes'], 0)

        with EC.EndpointCheckpoints(
            self.directory,
            context=SimpleNamespace(identity='c' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
            budget=budget,
        ) as saves3:
            with mock.patch.object(PW, 'wall_set', side_effect=AssertionError('all walls already saved')):
                again = list(PW.wall_results(
                    walls, regions, profiles, native_box, reservoirs, args, endpoint_checkpoints=saves3
                ))
                stats3 = saves3.family_stats('walls')
        self.assertEqual(again, baseline)
        self.assertEqual((stats3['hits'], stats3['misses'], stats3['written']), (6, 0, 0))

        # Parallel scheduling uses dense range when no walls are saved, else charged sparse todo.
        run_dense = PW._Run(
            None, walls, regions, profiles, native_box, reservoirs, args, saved_indices=None,
        )
        try:
            self.assertIs(type(run_dense.todo), range)
            self.assertEqual(run_dense.todo, range(len(walls)))
            self.assertEqual(budget.reserved_bytes, 0)
        finally:
            run_dense.close()
        run_empty = PW._Run(
            None, walls, regions, profiles, native_box, reservoirs, args, saved_indices=frozenset(),
        )
        try:
            self.assertIs(type(run_empty.todo), range)
            self.assertEqual(run_empty.todo, range(len(walls)))
            self.assertEqual(budget.reserved_bytes, 0)
        finally:
            run_empty.close()

        # _wall_inputs_hash uses explicit scalar args allowlist and ignores non-encodable extra keys.
        base_hash = PW._wall_inputs_hash(walls, regions, profiles, native_box, reservoirs, args)
        extra_args = dict(args, policy=object(), cancel=lambda: False)
        self.assertEqual(PW._wall_inputs_hash(walls, regions, profiles, native_box, reservoirs, extra_args), base_hash)

        # Parallel scheduling respects saved_indices, charges compact array('I') sparse todo without
        # allocating frozenset, and clears todo BEFORE releasing the lease in close().
        import builtins
        reserved_before = budget.reserved_bytes
        run_partial = PW._Run(
            (SimpleNamespace(mode='auto'), object(), {}),
            walls, regions, profiles, native_box, reservoirs, args, saved_indices=array.array('I', (0, 1, 2)),
        )
        partial_reserved = 3 * 8 + 256
        self.assertEqual(budget.reserved_bytes - reserved_before, partial_reserved)
        self.assertIs(type(run_partial.todo), array.array)
        self.assertEqual(run_partial.todo.typecode, 'I')
        self.assertEqual(run_partial.todo.itemsize, 4)
        self.assertLessEqual(sys.getsizeof(run_partial.todo), partial_reserved)
        self.assertEqual(list(run_partial.todo), [3, 4, 5])
        self.assertFalse(hasattr(run_partial, 'saved'))
        self.assertEqual(run_partial.report['route'], 'serial')
        observed_before_exit = []
        orig_lease = run_partial._todo_lease

        class _SpyLease:
            def __exit__(self, *exc_info):
                observed_before_exit.append(run_partial.todo)
                return orig_lease.__exit__(*exc_info)

        run_partial._todo_lease = _SpyLease()
        run_partial.close()
        self.assertEqual(observed_before_exit, [()])
        self.assertEqual(budget.reserved_bytes, reserved_before)
        self.assertEqual(run_partial.todo, ())
        run_all = PW._Run(
            (SimpleNamespace(mode='auto'), object(), {}),
            walls, regions, profiles, native_box, reservoirs, args, saved_indices=array.array('I', range(6)),
        )
        self.assertEqual(budget.reserved_bytes - reserved_before, 256)
        self.assertIs(type(run_all.todo), array.array)
        self.assertEqual(run_all.todo.typecode, 'I')
        self.assertLessEqual(sys.getsizeof(run_all.todo), 256)
        self.assertEqual(len(run_all.todo), 0)
        self.assertFalse(hasattr(run_all, 'saved'))
        run_all.close()
        self.assertEqual(budget.reserved_bytes, reserved_before)
        self.assertEqual((run_all.todo, run_all.report['reason']), ((), 'all saved'))

        # 77-wall all-saved and sparse _Run scheduling: zero frozenset allocation and sys.getsizeof(todo) <= reserved.
        walls77 = walls * 12 + walls[:5]
        with mock.patch.object(builtins, 'frozenset', side_effect=AssertionError('must not allocate frozenset')):
            run77_all = PW._Run(
                None, walls77, regions, profiles, native_box, reservoirs, args,
                saved_indices=array.array('I', range(77)),
            )
            try:
                all_reserved = budget.reserved_bytes - reserved_before
                self.assertEqual(all_reserved, 256)
                self.assertLessEqual(sys.getsizeof(run77_all.todo), all_reserved)
                self.assertEqual(len(run77_all.todo), 0)
                self.assertFalse(hasattr(run77_all, 'saved'))
                self.assertEqual(run77_all.report['reason'], 'all saved')
            finally:
                run77_all.close()
            self.assertEqual(budget.reserved_bytes, reserved_before)

            sparse77_saved = array.array('I', range(0, 77, 2))  # 39 saved, 38 todo
            run77_sparse = PW._Run(
                None, walls77, regions, profiles, native_box, reservoirs, args, saved_indices=sparse77_saved,
            )
            try:
                sparse_reserved = budget.reserved_bytes - reserved_before
                self.assertEqual(sparse_reserved, 38 * 8 + 256)
                self.assertLessEqual(sys.getsizeof(run77_sparse.todo), sparse_reserved)
                self.assertEqual(list(run77_sparse.todo), list(range(1, 77, 2)))
                self.assertFalse(hasattr(run77_sparse, 'saved'))
            finally:
                run77_sparse.close()
            self.assertEqual(budget.reserved_bytes, reserved_before)

        # Exception during sparse _Run.__init__ (before self.session exists) does NOT raise AttributeError
        # and releases budget.reserved_bytes back to reserved_before.
        with mock.patch.object(PW.array, 'array', side_effect=RuntimeError('sparse todo allocation failed')):
            with self.assertRaisesRegex(RuntimeError, 'sparse todo allocation failed'):
                PW._Run(
                    (SimpleNamespace(mode='auto'), object(), {}),
                    walls, regions, profiles, native_box, reservoirs, args,
                    saved_indices=array.array('I', (0, 1, 2)),
                )
        self.assertEqual(budget.reserved_bytes, reserved_before)

        # Tight budget refusal before sparse allocation leaves reserved_bytes == 0.
        tiny_wall_budget = R.WorkBudget(128)
        tiny_args = dict(args, budget=tiny_wall_budget)
        with self.assertRaises(R.MemoryLimitError):
            PW._Run(None, walls, regions, profiles, native_box, reservoirs, tiny_args,
                     saved_indices=array.array('I', (0, 1, 2)))
        self.assertEqual(tiny_wall_budget.reserved_bytes, 0)

        # wall_results refusal while building saved_indices on tight budget releases reserved_bytes == 0.
        with EC.EndpointCheckpoints(
            self.directory,
            context=SimpleNamespace(identity='c' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
            budget=budget,
        ) as saves_tight:
            with self.assertRaises(R.MemoryLimitError):
                next(PW.wall_results(
                    walls, regions, profiles, native_box, reservoirs, tiny_args, endpoint_checkpoints=saves_tight,
                ))
        self.assertEqual(tiny_wall_budget.reserved_bytes, 0)
        self.assertEqual(budget.reserved_bytes, reserved_before)

    def test_restored_identities_keep_regions_apart_and_survive_a_refused_booking(self):
        def plane(x):
            return dict(kind='rotated-normal', normal=G._store_vec((Q(x), Q(1), Q(0))),
                        angular_velocity_rad_s=G._store_vec((Q(0), Q(0), Q(1))))

        rows = ((0, plane(1)), (1, plane(2)), (0, plane(1)))
        want = [G._constraint_identity_key('carried:x', constraint) for _, constraint in rows]
        self.assertNotEqual(want[0], want[1])
        for keep, kept in ((G._optional_keep, 2), (lambda *a: False, 0)):
            memo = {}
            with G.B._Arena(R.WorkBudget(1 << 20)) as arena, mock.patch.object(G, '_optional_keep', keep):
                self.assertEqual([G._restored_identity_key('carried:x', constraint, region, memo, arena)
                                  for region, constraint in rows], want)
            self.assertEqual(len(memo), kept)

    def test_psup_trace_pressure_and_transport_chunk_stop_resume_and_parity(self):
        budget = R.WorkBudget(1 << 30, max_predicate_work_units=1 << 30)
        with RF.radial_differential_fixture(budget=budget, pressure_space='q1-p0', material_quadrature=True) as case:
            sphere = case['source'][0]
            native, collar, funding, state = case['native'], case['collar'], case['funding'], case['state']
            current = G.prepare_current_geometry(sphere.network, budget=budget)
            cells = collar.cell_geometries()
            excluded = tuple(V.CartesianCell.from_record(r, budget=budget)
                             for r in funding.descriptor()['excluded_static_cells'])
            base = cells[0]
            radius = Q(sphere.network.sphere.radius_m)
            offset = tuple(sum(base.basis[k][j] * base.origin_m[k] for k in range(3)) for j in range(3))
            lines = tuple(tuple(sorted({-radius - offset[j], -offset[j], radius - offset[j],
                *(q for c in (*cells, *excluded) for q in (c.lower_m[j], c.upper_m[j]))})) for j in range(3))

            # 1. Partition supports (psup) uninterrupted vs partial stop & resume.
            psup_dir = self.directory / 'psup'
            psup_dir.mkdir()
            uninterrupted_part = G.prepare_differential_partition(
                funding, sphere, current, collar, grid_lines=lines, max_components=4096, budget=budget)

            seen_calls = []
            orig_pps = G.partition_physical_support

            def stopping_pps(*a, **kw):
                if len(seen_calls) == EC.HOLD_ENTRIES + 2:
                    raise _Stop
                out = orig_pps(*a, **kw)
                seen_calls.append((a[1], a[3].cell_id, tuple(kw['source_key'])))
                return out

            with self.assertRaises(_Stop):
                with EC.EndpointCheckpoints(
                    psup_dir,
                    context=SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                    budget=budget,
                ) as saves:
                    with mock.patch.object(G, 'partition_physical_support', side_effect=stopping_pps):
                        G.prepare_differential_partition(
                            funding, sphere, current, collar, grid_lines=lines,
                            max_components=4096, budget=budget, endpoint_checkpoints=saves)
            self.assertEqual(len(seen_calls), EC.HOLD_ENTRIES + 2)
            pstats1 = saves.family_stats('psup')
            self.assertEqual(pstats1['written'], EC.HOLD_ENTRIES)
            self.assertEqual(pstats1['unflushed'], 2)

            completed_psup = set(seen_calls[:EC.HOLD_ENTRIES])

            def guarded_pps(*a, **kw):
                key = (a[1], a[3].cell_id, tuple(kw['source_key']))
                if key in completed_psup:
                    raise AssertionError(f'completed psup chunk recomputed: {key}')
                return orig_pps(*a, **kw)

            with EC.EndpointCheckpoints(
                psup_dir,
                context=SimpleNamespace(identity='b' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                budget=budget,
            ) as saves2:
                with mock.patch.object(G, 'partition_physical_support', side_effect=guarded_pps):
                    resumed_part = G.prepare_differential_partition(
                        funding, sphere, current, collar, grid_lines=lines,
                        max_components=4096, budget=budget, endpoint_checkpoints=saves2)
                pstats2 = saves2.family_stats('psup')
            self.assertEqual(resumed_part.partition_id, uninterrupted_part.partition_id)
            self.assertEqual(resumed_part._json, uninterrupted_part._json)
            self.assertEqual(resumed_part._stream_query_counts, uninterrupted_part._stream_query_counts)
            self.assertEqual(pstats2['hits'], EC.HOLD_ENTRIES)
            self.assertGreater(pstats2['misses'], 0)
            self.assertGreater(pstats2['written_bytes'], 0)
            self.assertEqual(pstats2['written'], pstats2['misses'])    # #115: the stage published its held rows

            with EC.EndpointCheckpoints(
                psup_dir,
                context=SimpleNamespace(identity='c' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                budget=budget,
            ) as saves3:
                with mock.patch.object(G, 'partition_physical_support', side_effect=AssertionError('all psup saved')), \
                        mock.patch.object(G, '_cached_plane_identity', side_effect=AssertionError('objects not shared')):
                    resumed_part2 = G.prepare_differential_partition(
                        funding, sphere, current, collar, grid_lines=lines,
                        max_components=4096, budget=budget, endpoint_checkpoints=saves3)
                pstats3 = saves3.family_stats('psup')
            self.assertEqual(resumed_part2.partition_id, uninterrupted_part.partition_id)
            self.assertEqual(resumed_part2._stream_query_counts, uninterrupted_part._stream_query_counts)
            self.assertEqual(pstats3['misses'], 0)
            self.assertGreater(pstats3['hits'], 2)

            # 2. Initial metrics + spatial owner + whole pressure forcing + current & interval trace + transport.
            measure_policy = dict(
                initial_relative_error=Q(1, 10), max_initial_width_m3=Q(32000),
                max_relative_material_error=Q(1), max_l1_material_error_m3=Q(32000),
                max_relative_rebase=Q(1), max_l1_rebase_m3=Q(32000),
            )
            bounds, mesh = initial_metrics(case, uninterrupted_part, physical_volume_error_m3=Q(32000),
                thermal_volume_error_m3=Q(32000), max_leaves=1 << 20, max_witness_refinements=32,
                measure_policy=measure_policy)
            with SPATIAL.initial_spatial_owner(case, uninterrupted_part, bounds, mesh,
                                               created_tracers=('tracer:accumulated_strain_ii',),
                                               measure_policy=measure_policy) as owner:
                spatial_state = owner.initial_state
                datum = RadialDatum(10., 1., 1., 7., 1.1, 0., 'test datum')
                boundary = ORIGINAL_CONTROL.boundary(sphere.network)
                plates = boundary.left_plate_id, boundary.right_plate_id
                layer = V.RadialLayer(10, 0, 3, budget=budget)
                torque_width = Q(1)
                with PreparedRegionalStokes3D(
                    native.cells, native.lengths_m, native._cs.viscosity_pa_s, native._pattern,
                    scales=native._ms, reference_viscosity_pa_s=native._cs.viscosity_pa_s,
                    frame_id=native._frame, vertical_datum=native._datum, material_source=native.plan_id,
                    method='direct', physical_mean_pressure_pa=None, budget=budget,
                    **native._pressure_reference_args,
                ) as prototype:
                    reservoir = P.prescribe_reservoir_pressure(
                        funding, collar, prototype, pressure_at_origin_pa=Q(5), gradient_pa_m=(0, 0, 0),
                        origin_world_m=(0, 0, 0), source='synthetic explicit5Pa finite-compartment boundary pressure',
                        budget=budget)

                    # Whole pressure blob save & restore under different build identity.
                    pressure_dir = self.directory / 'pressure'
                    pressure_dir.mkdir()
                    seen, ordinary_regions = [], P._current_regions
                    outward, rounded = P.W._outward_own, []
                    with mock.patch.object(P, '_current_regions', side_effect=lambda *a: seen.append(
                            (a, ordinary_regions(*a))) or seen[-1][1]), \
                            mock.patch.object(P.W, '_outward_own', lambda pair, *width: rounded.append(
                                (pair, outward(pair, *width))) or rounded[-1][1]):
                        expected_force = P.differential_pressure_forcing(
                            sphere, sphere.network, current, funding, collar, state, spatial_state, prototype,
                            datum, reservoir, supports=uninterrupted_part.supports,
                            exterior_parent_state_id=sphere.state_id, max_torque_width_n_m=torque_width,
                            max_operator_error=Q(1, 10**20), max_leaves=2**15, budget=budget)
                    saved = expected_force.descriptor()
                    decode = P.W._decode
                    ranges = [tuple(map(decode, pair)) for rows in saved['exact_torque_bounds'].values()
                              for row in rows for pair in row]
                    ranges += [(Q(0), decode(q)) for row in saved['exact_total_torque_error_bounds_n_m'] for q in row]
                    ranges = [pair for pair in ranges if pair[0] < pair[1]]
                    self.assertTrue(ranges)
                    # Each is a rounding of a measured range, and holds it.
                    self.assertLessEqual(set(ranges), {tuple(saved) for _, saved in rounded})
                    self.assertTrue(all(low <= a and b <= high for (a, b), (low, high) in rounded))
                    for low, high in ranges:    # every end sits on the range's own short grid
                        grid = P.W._own_step(low, high)/2
                        self.assertEqual([(q/grid).denominator for q in (low, high)], [1, 1])

                    # The indexed route on the same inputs, packed: it poses only the supports the cells name.
                    from atlas_tectonics._private.codecs import mesh_tables, partition_tables
                    from atlas_tectonics._private.integration import live_collar_patch as LC
                    from atlas_tectonics._private.integration.coupling import pressure_indexed_patch as PI
                    from atlas_tectonics._private.integration.geometry import partition_native_patch as PN
                    (region_args, (ordinary, ordinary_densities, _)), = seen
                    body, blobs = region_args[4], {}
                    packed = mesh_tables.pack_mesh(body['thermal_mesh'], support_writer=blobs.__setitem__, budget=budget)
                    mesh_view = mesh_tables.CompactMesh(
                        *packed, support_reader=lambda h, size: blobs[h],
                        expected_geometry_id=body['thermal_mesh']['current_geometry_id'], budget=budget)
                    # Heat adoption's view of the packed cells: the same names, kinds and collar indices as the rows.
                    self.assertEqual(*([(row['logical_cell_id'], row['kind'], row['kind'] == 'collar' and row['index'])
                                        for row in rows] for rows in (LC._Cells(mesh_view), body['thermal_mesh']['cells'])))
                    packed = partition_tables.pack_partition(
                        uninterrupted_part.record(), [s.record() for s in uninterrupted_part.supports],
                        expected_partition_id=uninterrupted_part.partition_id, budget=budget)
                    part_view = partition_tables.CompactPartition(
                        *packed, expected_partition_id=uninterrupted_part.partition_id, budget=budget)
                    with mock.patch.object(G, '_posed_support_data', wraps=G._posed_support_data) as posed:
                        indexed, indexed_densities, _ = PI.current_regions(
                            *region_args[:3], dict(body, thermal_mesh=mesh_view), PN._Supports(part_view), *region_args[6:])
                    self.assertEqual(indexed_densities, ordinary_densities)
                    fields = 'cone', 'world_planes', 'radial', 'density', 'plate_id'
                    self.assertEqual(*([[row.get(name) for name in fields] for row in rows] for rows in (indexed, ordinary)))
                    self.assertLess(0, posed.call_count)
                    self.assertLess(posed.call_count, part_view.support_count)
                    del mesh_view, part_view, packed
                    with EC.EndpointCheckpoints(
                        pressure_dir,
                        context=SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                        budget=budget,
                    ) as psaves1:
                        saved_force = P.differential_pressure_forcing(
                            sphere, sphere.network, current, funding, collar, state, spatial_state, prototype,
                            datum, reservoir, supports=uninterrupted_part.supports,
                            exterior_parent_state_id=sphere.state_id, max_torque_width_n_m=torque_width,
                            max_operator_error=Q(1, 10**20), max_leaves=2**15, budget=budget,
                            endpoint_checkpoints=psaves1)
                        self.assertEqual(psaves1.pressure['status'], 'saved')
                        self.assertGreater(psaves1.blob_cost('pressure').bytes, 0)
                        self.assertGreaterEqual(psaves1.blob_cost('pressure').seconds, 0.0)
                    self.assertEqual(saved_force.forcing_id, expected_force.forcing_id)

                    with EC.EndpointCheckpoints(
                        pressure_dir,
                        context=SimpleNamespace(identity='b' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                        budget=budget,
                    ) as psaves2:
                        with mock.patch.object(P, '_current_regions', side_effect=AssertionError('pressure must restore')), \
                             mock.patch.object(PW, 'wall_results', side_effect=AssertionError('walls must not rerun')), \
                             mock.patch.object(P, '_cut_torque', side_effect=AssertionError('cut_torque must not rerun')):
                            restored_force = P.differential_pressure_forcing(
                                sphere, sphere.network, current, funding, collar, state, spatial_state, prototype,
                                datum, reservoir, supports=uninterrupted_part.supports,
                                exterior_parent_state_id=sphere.state_id, max_torque_width_n_m=torque_width,
                                max_operator_error=Q(1, 10**20), max_leaves=2**15, budget=budget,
                                endpoint_checkpoints=psaves2)
                        self.assertEqual(psaves2.pressure['status'], 'restored')
                    self.assertEqual(restored_force.forcing_id, expected_force.forcing_id)
                    self.assertEqual(restored_force._snapshot._metadata, expected_force._snapshot._metadata)
                    for name in expected_force._snapshot.array_names:
                        self.assertTrue(np.array_equal(restored_force.array(name), expected_force.array(name)), name)

                    # Current-geometry PreparedDifferentialTrace (enclose_current_face + enclose_component_wall).
                    trace_dir = self.directory / 'trace'
                    trace_dir.mkdir()
                    mw = Q(1, 100)
                    with T.PreparedDifferentialTrace(
                        prototype, case['volume_map'], current, layer, network=sphere.network, plate_ids=plates,
                        endpoint='current', open_side='z0', max_moment_width=mw, max_volume_width=0,
                        max_leaves=64, budget=budget, component_partition=uninterrupted_part,
                    ) as base_trace:
                        base_trace_id = base_trace.trace_id
                        base_trace_def = base_trace.descriptor()

                    orig_curr = G.enclose_current_face
                    orig_comp = G.enclose_component_wall
                    curr_done, comp_done = [], []
                    flushed_curr, flushed_comp = set(), set()

                    def _stop_if_held_after_flush():
                        stats = tsaves1.family_stats('trace')
                        if stats is not None and stats['written'] >= EC.HOLD_ENTRIES and stats['unflushed'] >= 2:
                            raise _Stop

                    def rec_curr(*a, **kw):
                        _stop_if_held_after_flush()
                        stats = tsaves1.family_stats('trace')
                        out = orig_curr(*a, **kw)
                        key = (a[1], a[3].cell_id, a[4], a[5])
                        curr_done.append(key)
                        if stats is None or stats['written'] < EC.HOLD_ENTRIES:
                            flushed_curr.add(key)
                        return out

                    def rec_comp(*a, **kw):
                        _stop_if_held_after_flush()
                        stats = tsaves1.family_stats('trace')
                        out = orig_comp(*a, **kw)
                        key = (a[0].support_id, a[1], a[2], a[3])
                        comp_done.append(key)
                        if stats is None or stats['written'] < EC.HOLD_ENTRIES:
                            flushed_comp.add(key)
                        return out

                    with self.assertRaises(_Stop):
                        with EC.EndpointCheckpoints(
                            trace_dir,
                            context=SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                            budget=budget,
                        ) as tsaves1:
                            with mock.patch.object(G, 'enclose_current_face', side_effect=rec_curr), \
                                 mock.patch.object(G, 'enclose_component_wall', side_effect=rec_comp):
                                T.PreparedDifferentialTrace(
                                    prototype, case['volume_map'], current, layer, network=sphere.network,
                                    plate_ids=plates, endpoint='current', open_side='z0', max_moment_width=mw,
                                    max_volume_width=0, max_leaves=64, budget=budget,
                                    component_partition=uninterrupted_part, endpoint_checkpoints=tsaves1)
                    self.assertGreater(len(curr_done), 0)
                    self.assertGreater(len(comp_done), 0)
                    tstats1 = tsaves1.family_stats('trace')
                    self.assertEqual(tstats1['written'], EC.HOLD_ENTRIES)
                    self.assertEqual(tstats1['unflushed'], 2)

                    def guard_curr(*a, **kw):
                        key = (a[1], a[3].cell_id, a[4], a[5])
                        if key in flushed_curr:
                            raise AssertionError(f'completed current face recomputed: {key}')
                        return orig_curr(*a, **kw)

                    def guard_comp(*a, **kw):
                        key = (a[0].support_id, a[1], a[2], a[3])
                        if key in flushed_comp:
                            raise AssertionError(f'completed component wall recomputed: {key}')
                        return orig_comp(*a, **kw)

                    with EC.EndpointCheckpoints(
                        trace_dir,
                        context=SimpleNamespace(identity='b' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                        budget=budget,
                    ) as tsaves2:
                        with mock.patch.object(G, 'enclose_current_face', side_effect=guard_curr), \
                             mock.patch.object(G, 'enclose_component_wall', side_effect=guard_comp):
                            with T.PreparedDifferentialTrace(
                                prototype, case['volume_map'], current, layer, network=sphere.network,
                                plate_ids=plates, endpoint='current', open_side='z0', max_moment_width=mw,
                                max_volume_width=0, max_leaves=64, budget=budget,
                                component_partition=uninterrupted_part, endpoint_checkpoints=tsaves2,
                            ) as resumed_trace:
                                self.assertEqual(resumed_trace.trace_id, base_trace_id)
                                self.assertEqual(resumed_trace.descriptor(), base_trace_def)
                        tstats2 = tsaves2.family_stats('trace')
                    self.assertEqual(tstats2['hits'], EC.HOLD_ENTRIES)
                    self.assertGreater(tstats2['written'], 0)
                    self.assertGreater(tstats2['written_bytes'], 0)
                    self.assertEqual(tstats2['written'], tstats2['misses'])    # #115: published by the stage

                    # Complete current trace and build interval + interval trace (enclose_differential_wall +
                    # enclose_differential_face_at + _cut_torque) + transport save & restore.
                    rates = np.array([[0., 0., 1e-3 if p == plates[0] else 0.] for p in sphere.network.plate_ids])
                    by_plate = {p: tuple(row) for p, row in zip(sphere.network.plate_ids, rates, strict=True)}
                    duration = ORIGINAL_CONTROL.duration(case)
                    motion = DC._motion_from_rates(sphere.network, 1, duration, rates, case['supplies'], case['sinks'])
                    interval = G.prepare_differential_interval(
                        sphere.network, motion, end_time_s=sphere.network.time_s + duration,
                        angular_velocity_by_plate_rad_s=by_plate, max_leaves=64, budget=budget)

                    # Exercise _cut_torque (enclose_differential_face_at) stop & resume.
                    cut_dir = self.directory / 'cut_torque'
                    cut_dir.mkdir()
                    native_box = V.CartesianCell(
                        tuple(min(c.lower_m[j] for c in cells) for j in range(3)),
                        tuple(max(c.upper_m[j] for c in cells) for j in range(3)),
                        cells[0].origin_m, cells[0].basis, budget=budget)
                    base_ext, base_cut_rec = P._cut_torque(
                        interval, 'end', reservoir.descriptor(), native_box, Q(10), Q(1),
                        sphere.network.plate_ids, Q(1), 64, budget)

                    orig_dfa = G.enclose_differential_face_at
                    dfa_done = set()

                    def stop_dfa(*a, **kw):
                        if len(dfa_done) == 2:
                            raise _Stop
                        out = orig_dfa(*a, **kw)
                        dfa_done.add((a[1], a[3].cell_id, a[4], a[5]))
                        return out

                    with self.assertRaises(_Stop):
                        with EC.EndpointCheckpoints(
                            cut_dir,
                            context=SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                            budget=budget,
                        ) as csaves1:
                            with mock.patch.object(G, 'enclose_differential_face_at', side_effect=stop_dfa):
                                P._cut_torque(
                                    interval, 'end', reservoir.descriptor(), native_box, Q(10), Q(1),
                                    sphere.network.plate_ids, Q(1), 64, budget, endpoint_checkpoints=csaves1)
                    self.assertEqual(len(dfa_done), 2)
                    cstats1 = csaves1.family_stats('trace')
                    self.assertEqual(cstats1['written'], 0)
                    self.assertEqual(cstats1['unflushed'], 2)

                    with EC.EndpointCheckpoints(
                        cut_dir,
                        context=SimpleNamespace(identity='b' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                        budget=budget,
                    ) as csaves2:
                        resumed_ext, resumed_cut_rec = P._cut_torque(
                            interval, 'end', reservoir.descriptor(), native_box, Q(10), Q(1),
                            sphere.network.plate_ids, Q(1), 64, budget, endpoint_checkpoints=csaves2)
                        cstats2 = csaves2.family_stats('trace')
                    self.assertEqual((resumed_ext, resumed_cut_rec), (base_ext, base_cut_rec))
                    self.assertEqual(cstats2['hits'], 0)
                    self.assertGreater(cstats2['misses'], 0)
                    self.assertEqual(cstats2['written'], cstats2['misses'])    # #115: published by the stage

                    # Exercise enclose_differential_wall stop & resume in interval PreparedDifferentialTrace.
                    iv_trace_dir = self.directory / 'iv_trace'
                    iv_trace_dir.mkdir()
                    with T.PreparedDifferentialTrace(
                        prototype, case['volume_map'], interval, layer, network=sphere.network, plate_ids=plates,
                        endpoint=None, open_side='z0', max_moment_width=Q(1), max_volume_width=Q(1),
                        max_leaves=64, budget=budget,
                    ) as base_iv_trace:
                        base_iv_id = base_iv_trace.trace_id
                    orig_dw = G.enclose_differential_wall
                    dw_done = set()

                    def stop_dw(*a, **kw):
                        if len(dw_done) == 2:
                            raise _Stop
                        out = orig_dw(*a, **kw)
                        dw_done.add((a[1], a[3].cell_id, a[4], a[5]))
                        return out

                    with self.assertRaises(_Stop):
                        with EC.EndpointCheckpoints(
                            iv_trace_dir,
                            context=SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                            budget=budget,
                        ) as isaves1:
                            with mock.patch.object(G, 'enclose_differential_wall', side_effect=stop_dw):
                                T.PreparedDifferentialTrace(
                                    prototype, case['volume_map'], interval, layer, network=sphere.network,
                                    plate_ids=plates, endpoint=None, open_side='z0', max_moment_width=Q(1),
                                    max_volume_width=Q(1), max_leaves=64, budget=budget,
                                    endpoint_checkpoints=isaves1)
                    self.assertEqual(len(dw_done), 2)
                    istats1 = isaves1.family_stats('trace')
                    self.assertEqual(istats1['written'], 0)
                    self.assertEqual(istats1['unflushed'], 2)

                    with EC.EndpointCheckpoints(
                        iv_trace_dir,
                        context=SimpleNamespace(identity='b' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                        budget=budget,
                    ) as isaves2:
                        with T.PreparedDifferentialTrace(
                            prototype, case['volume_map'], interval, layer, network=sphere.network,
                            plate_ids=plates, endpoint=None, open_side='z0', max_moment_width=Q(1),
                            max_volume_width=Q(1), max_leaves=64, budget=budget,
                            endpoint_checkpoints=isaves2,
                        ) as resumed_iv_trace:
                            self.assertEqual(resumed_iv_trace.trace_id, base_iv_id)
                        istats2 = isaves2.family_stats('trace')
                    self.assertEqual(istats2['hits'], 0)
                    self.assertGreater(istats2['misses'], 0)
                    self.assertEqual(istats2['written'], istats2['misses'])    # #115: published by the stage

                    # Unmet trace measure is never saved, and restored trace work_units respect work ledger limits.
                    unmet_dir = self.directory / 'unmet_trace'
                    unmet_dir.mkdir()
                    with EC.EndpointCheckpoints(
                        unmet_dir,
                        context=SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                        budget=budget,
                    ) as usaves:
                        unmet_req = dict(kind='test', plate='A')
                        unmet_m = G._issue(G.DifferentialMeasure, dict(met=False, work_units=3), budget)
                        res_m = G._saved_trace_measure(usaves, unmet_req, {'id': 'x'}, budget, lambda: unmet_m)
                        self.assertFalse(res_m.record()['met'])
                        self.assertEqual(usaves.family_stats('trace')['written'], 0)

                        met_req = dict(kind='test-work', plate='A')
                        met_m = G._issue(G.DifferentialMeasure, dict(met=True, work_units=50), budget)
                        G._saved_trace_measure(usaves, met_req, {'id': 'w'}, budget, lambda: met_m)
                        usaves.flush()                                                   # as the asking stage does
                        self.assertEqual(usaves.family_stats('trace')['written'], 1)
                    tight_work = R.WorkBudget(128 << 20, max_predicate_work_units=10)
                    # Note: _ledger_limits is part of the trace key; check same-ledger limit failure
                    # via a budget with matching limit that drops available predicate work below 50.
                    with EC.EndpointCheckpoints(
                        unmet_dir,
                        context=SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                        budget=budget,
                    ) as wsaves:
                        tight_work_same = R.WorkBudget(1 << 30, max_predicate_work_units=1 << 30)
                        with tight_work_same.reserve_predicate_work((1 << 30) - 5, category='hold'):
                            with self.assertRaises(R.PredicateWorkLimitError):
                                G._saved_trace_measure(
                                    wsaves, met_req, {'id': 'w'}, tight_work_same,
                                    lambda: (_ for _ in ()).throw(AssertionError('must not recompute')))
                    self.assertEqual(tight_work_same.reserved_bytes, 0)
                    del tight_work

                    # Spatial transport save & byte-identical restore without PreparedSpatialTransport.advance.
                    tractions = {side: (saved_force.array('reservoir_native_traction_pa') if side == 'z0'
                                        else np.zeros_like(prototype.coordinates(side))) for side in SIDES}
                    forcing = F.authored_forcing(sphere.network, ORIGINAL_CONTROL.torques(sphere.network), drag=.001)
                    prepared_d = D.prepare(sphere.network, forcing)
                    exterior = D.balance(sphere.network, forcing, prepared=prepared_d,
                                         parent_state_id=sphere.state_id, interval=(0, 1, 0., duration))
                    basis, global_basis = ORIGINAL_CONTROL.basis(sphere.network, plates)
                    with T.PreparedDifferentialTrace(
                        prototype, case['volume_map'], current, layer, network=sphere.network, plate_ids=plates,
                        endpoint='current', open_side='z0', max_moment_width=mw, max_volume_width=0,
                        max_leaves=64, budget=budget, component_partition=uninterrupted_part,
                    ) as tr, \
                         T.DifferentialPlateBoundaryLift(
                             sphere.network, prototype, case['volume_map'], tr, boundary.boundary_id,
                             angular_rate_basis=basis, map_source='actual', constraint_source=ORIGINAL_CONTROL.constraint_source,
                             max_l2_error_squared=10000, max_work_error=10000, budget=budget) as lift, \
                         RD.PreparedRegionalDriving(
                             sphere.network, forcing, exterior, prepared_d, lift, budget=budget,
                             differential_pressure=saved_force, pressure_native=prototype,
                             global_angular_rate_basis=global_basis,
                             global_constraint_source=ORIGINAL_CONTROL.constraint_source) as driver:
                        flow_stage = collar.source_flow_stage(
                            state, duration, velocity_m_s=0., dynamic_traction_pa=tractions,
                            gravity_m_s2=C.radial_gravity_field(collar, datum, budget=budget),
                            additional_body_force_n_m3=0., driving_source=driver.driving_id,
                            heat_source_w_m3=0., heat_source='no extra heat', coupling=driver.coupling())
                    from atlas_tectonics.integration.coupling import spatial_ale as SALE
                    collar_cells = collar.cell_geometries()
                    collar_rows = [
                        dict(kind='collar', cell_id=c['cell_id'], index=i,
                             start_volume_m3=V._encoded(collar_cells[i].volume_m3),
                             end_volume_m3=V._encoded(collar_cells[i].volume_m3))
                        for i, c in enumerate(row for row in bounds.record()['cells'] if row['kind'] == 'collar')
                    ]
                    ext_rows = [
                        dict(kind='exterior', cell_id=c['cell_id'], source_key=c['source_key'],
                             start_volume_m3=c['volume_m3'], end_volume_m3=c['volume_m3'])
                        for c in owner.initial_state.record()['cells']
                    ]
                    closed_graph = SALE._issue(
                        SALE.SpatialALEGraph,
                        dict(schema='atlas.spatial-ale-graph.v1',
                             start_time_s=V._encoded(Q(0)), end_time_s=V._encoded(Q(duration)),
                             cells=collar_rows + ext_rows, transfers=[]),
                        budget,
                    )
                    transport_dir = self.directory / 'transport'
                    transport_dir.mkdir()
                    baseline_step = owner.transport(owner.initial_state, flow_stage, closed_graph, finite_exchanges=[])
                    self.assertIsNotNone(baseline_step.finite_proposal)
                    self.assertIsNotNone(baseline_step.measure_audit)
                    self.assertIsNotNone(baseline_step._graph_times)
                    with EC.EndpointCheckpoints(
                        transport_dir,
                        context=SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                        budget=budget,
                    ) as tr_saves1:
                        saved_step = owner.transport(
                            owner.initial_state, flow_stage, closed_graph,
                            finite_exchanges=[], endpoint_checkpoints=tr_saves1)
                        self.assertEqual(tr_saves1.transport['status'], 'saved')
                        self.assertGreater(tr_saves1.blob_cost('transport').bytes, 0)
                        self.assertGreaterEqual(tr_saves1.blob_cost('transport').seconds, 0.0)
                    self.assertEqual(saved_step.result_id, baseline_step.result_id)

                    with EC.EndpointCheckpoints(
                        transport_dir,
                        context=SimpleNamespace(identity='b' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                        budget=budget,
                    ) as tr_saves2:
                        with mock.patch.object(
                            PreparedSpatialTransport, 'advance',
                            side_effect=AssertionError('transport save must not rerun PreparedSpatialTransport.advance'),
                        ), mock.patch.object(
                            PreparedFiniteStocks, '_prepare_joined',
                            side_effect=AssertionError('transport save must not rerun _prepare_joined'),
                        ):
                            restored_step = owner.transport(
                                owner.initial_state, flow_stage, closed_graph,
                                finite_exchanges=[], endpoint_checkpoints=tr_saves2)
                        self.assertEqual(tr_saves2.transport['status'], 'restored')

                    self.assertEqual(restored_step.result_id, baseline_step.result_id)
                    self.assertEqual(restored_step.result.result_id, baseline_step.result.result_id)
                    self.assertEqual(restored_step.result._snapshot._metadata, baseline_step.result._snapshot._metadata)
                    restored_arrays = restored_step.result.arrays()
                    baseline_arrays = baseline_step.result.arrays()
                    self.assertEqual(set(restored_arrays), set(baseline_arrays))
                    for name in baseline_arrays:
                        self.assertTrue(
                            np.array_equal(restored_arrays[name], baseline_arrays[name]), name)
                    self.assertEqual(restored_step.finite_proposal.proposal_id, baseline_step.finite_proposal.proposal_id)
                    self.assertEqual({saved_step.finite_proposal: 'saved'}[restored_step.finite_proposal], 'saved')
                    self.assertEqual(restored_step.finite_proposal._encoded, baseline_step.finite_proposal._encoded)
                    self.assertEqual(restored_step.measure_audit, baseline_step.measure_audit)
                    self.assertEqual(restored_step._graph_times, baseline_step._graph_times)

                    # Different finite_exchanges produces a miss (not false hit).
                    exchanges_fake = [dict(stock_id='missing', physical_cell_id='x', direction='supply',
                                           face_id='f', volume_m3=V._encoded(1), physical_certificate_id='c')]
                    with EC.EndpointCheckpoints(
                        transport_dir,
                        context=SimpleNamespace(identity='b' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}}),
                        budget=budget,
                    ) as tr_saves3:
                        with self.assertRaises(KeyError):  # misses cache and validates bogus exchange
                            owner.transport(owner.initial_state, flow_stage, closed_graph,
                                            finite_exchanges=exchanges_fake, endpoint_checkpoints=tr_saves3)
                        self.assertEqual(tr_saves3.transport['status'], 'miss')

                    # Compact-scope (LIVE_SPATIAL.active_scope / create_retained_scope) transport save & restore parity.
                    from atlas_tectonics._private.codecs.content_cache import create_retained_scope
                    from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
                    compact_dir = self.directory / 'transport_compact'
                    compact_dir.mkdir()
                    compact_scope = create_retained_scope(budget, process_epoch='transport-compact-test')
                    c_saved = c_restored = c_arrays = c_skipped = None
                    try:
                        with LIVE_SPATIAL.construction(compact_scope, budget=budget):
                            self.assertIs(LIVE_SPATIAL.active_scope(budget), compact_scope)
                            with EC.EndpointCheckpoints(
                                compact_dir,
                                context=SimpleNamespace(identity='a' * 64, backend='serial',
                                                        _runtime={'versions': {}, 'binaries': {}}),
                                budget=budget,
                            ) as c_saves1:
                                c_saved = owner.transport(
                                    owner.initial_state, flow_stage, closed_graph,
                                    finite_exchanges=[], endpoint_checkpoints=c_saves1)
                                self.assertEqual(c_saves1.transport['status'], 'saved')
                            self.assertEqual(type(c_saved.result._snapshot).__name__, 'CompactTransportSnapshot')
                            self.assertEqual(type(c_saved.finite_proposal._encoded).__name__, 'CompactRecord')

                            with EC.EndpointCheckpoints(
                                compact_dir,
                                context=SimpleNamespace(identity='b' * 64, backend='serial',
                                                        _runtime={'versions': {}, 'binaries': {}}),
                                budget=budget,
                            ) as c_saves2:
                                with mock.patch.object(
                                    PreparedSpatialTransport, 'advance',
                                    side_effect=AssertionError('compact transport must restore without advance'),
                                ), mock.patch.object(
                                    PreparedFiniteStocks, '_prepare_joined',
                                    side_effect=AssertionError('compact transport must restore without _prepare_joined'),
                                ):
                                    c_restored = owner.transport(
                                        owner.initial_state, flow_stage, closed_graph,
                                        finite_exchanges=[], endpoint_checkpoints=c_saves2)
                                self.assertEqual(c_saves2.transport['status'], 'restored')
                            self.assertEqual(type(c_restored.result._snapshot).__name__, 'CompactTransportSnapshot')
                            self.assertEqual(type(c_restored.finite_proposal._encoded).__name__, 'CompactRecord')
                            self.assertEqual(c_restored.result_id, baseline_step.result_id)
                            self.assertEqual(c_restored.result.result_id, baseline_step.result.result_id)
                            c_arrays = c_restored.result.arrays()
                            self.assertEqual(set(c_arrays), set(baseline_arrays))
                            for name in baseline_arrays:
                                self.assertTrue(np.array_equal(c_arrays[name], baseline_arrays[name]), name)
                            self.assertEqual(c_restored.finite_proposal.proposal_id,
                                             baseline_step.finite_proposal.proposal_id)
                            self.assertEqual(c_restored.measure_audit, baseline_step.measure_audit)
                            self.assertEqual(c_restored._graph_times, baseline_step._graph_times)

                            # Full store skips compact transport & pressure packing BEFORE EC.pack_blob_parts.
                            full_dir = self.directory / 'transport_full'
                            full_dir.mkdir()
                            with EC.EndpointCheckpoints(
                                full_dir,
                                context=SimpleNamespace(identity='a' * 64, backend='serial',
                                                        _runtime={'versions': {}, 'binaries': {}}),
                                budget=budget,
                            ) as full_saves:
                                full_saves.max_entries = full_saves._entries
                                with mock.patch.object(
                                    EC, 'pack_blob_parts',
                                    side_effect=AssertionError('quota-full save must skip before pack_blob_parts'),
                                ):
                                    c_skipped = owner.transport(
                                        owner.initial_state, flow_stage, closed_graph,
                                        finite_exchanges=[], endpoint_checkpoints=full_saves)
                                    self.assertEqual(full_saves.transport['status'], 'not saved')
                                    self.assertEqual(c_skipped.result_id, baseline_step.result_id)
                                    p_skipped = P.differential_pressure_forcing(
                                        sphere, sphere.network, current, funding, collar, state, spatial_state,
                                        prototype, datum, reservoir,
                                        supports=uninterrupted_part.supports,
                                        exterior_parent_state_id=sphere.state_id, max_torque_width_n_m=torque_width,
                                        max_operator_error=Q(1, 10**20), max_leaves=2**15, budget=budget,
                                        endpoint_checkpoints=full_saves)
                                    self.assertEqual(full_saves.pressure['status'], 'not saved')
                                    self.assertEqual(p_skipped.forcing_id, expected_force.forcing_id)
                                    del p_skipped
                    finally:
                        del c_arrays, c_saved, c_restored, c_skipped
                        compact_scope.close()

    def test_corrupt_truncated_symlink_budget_check_and_meter_error_handling(self):
        from atlas_shared.execution import byte_frames

        # 1. Corrupt / truncated / missing-data / budget-refused blob stops recoverably with reserved_bytes == 0.
        blob_dir = self.directory / 'blob_err'
        blob_dir.mkdir()
        ctx = SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
        full_budget = R.WorkBudget(128 << 20)
        req = {'id': 'r1'}

        def restore_ok(meta, data):
            return meta, data

        with EC.EndpointCheckpoints(blob_dir, context=ctx, budget=full_budget) as saves:
            self.assertIsNone(saves.blob_before('pressure', 's.v1', 'c.v1', req, full_budget, restore_ok))
            self.assertEqual(saves.pressure['status'], 'miss')
            with mock.patch.object(byte_frames, 'write', wraps=byte_frames.write) as write_spy:
                self.assertTrue(saves.blob_after('pressure', {'ok': True}, b'payload-bytes', full_budget))
            self.assertEqual([c.kwargs.get('digest') for c in write_spy.call_args_list], [False, False])
        self.assertEqual(full_budget.reserved_bytes, 0)

        (idx_path,) = blob_dir.glob('*.pressure-index*')
        (data_path,) = blob_dir.glob('*.pressure-data*')
        good_idx = json.loads(byte_frames.read(idx_path, limit=EC.MAX_ENCLOSURE_INDEX))
        self.assertNotIn('data_sha256', good_idx)

        # Valid restore on blob_before performs no resume-time hashlib.sha256 pass on data.
        check_b = R.WorkBudget(128 << 20)
        with EC.EndpointCheckpoints(blob_dir, context=ctx, budget=check_b) as saves:
            with mock.patch.object(
                EC, 'hashlib', SimpleNamespace(sha256=mock.Mock(side_effect=AssertionError('blob_before must not hash')))
            ), mock.patch.object(hashlib, 'sha256', wraps=hashlib.sha256) as sha_spy:
                restored_meta, restored_data = saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok)
            self.assertEqual((restored_meta, restored_data), ({'ok': True}, b'payload-bytes'))
            self.assertEqual(len(sha_spy.call_args_list), 1)
            self.assertNotIn(b'payload-bytes', [bytes(c.args[0]) for c in sha_spy.call_args_list])
        self.assertEqual(check_b.reserved_bytes, 0)

        # Tight read budget refusal leaves reserved_bytes == 0.
        tight_open = R.WorkBudget(32 << 20)
        tiny_read = R.WorkBudget(1024)
        with EC.EndpointCheckpoints(blob_dir, context=ctx, budget=tight_open) as saves:
            with self.assertRaises(R.MemoryLimitError):
                saves.blob_before('pressure', 's.v1', 'c.v1', req, tiny_read, restore_ok)
        self.assertEqual(tiny_read.reserved_bytes, 0)
        self.assertEqual(tight_open.reserved_bytes, 0)

        # Truncated data frame stops cleanly with reserved_bytes == 0.
        orig_data = data_path.read_bytes()
        data_path.write_bytes(orig_data[:len(orig_data) // 2])
        with EC.EndpointCheckpoints(blob_dir, context=ctx, budget=check_b) as saves:
            with self.assertRaises(Exception):
                saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok)
        self.assertEqual(check_b.reserved_bytes, 0)

        # Size mismatch in byte_frames.read(expect=size) stops cleanly with reserved_bytes == 0.
        data_path.unlink()
        byte_frames.write(data_path, b'wrong-size', digest=False)
        with EC.EndpointCheckpoints(blob_dir, context=ctx, budget=check_b) as saves:
            with self.assertRaises(ValueError):
                saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok)
        self.assertEqual(check_b.reserved_bytes, 0)

        # Blosc2-corrupt frame header and chunk expanded-size header stop cleanly with reserved_bytes == 0.
        import blosc2
        data_path.unlink()
        data_path.write_bytes(orig_data)
        chunk0 = blosc2.open(str(data_path), mode='r').get_chunk(0)
        chunk0_off = orig_data.index(chunk0)
        for bad_off, exc_type in ((20, RuntimeError), (chunk0_off + 4, ValueError)):
            corrupted = bytearray(orig_data)
            corrupted[bad_off] ^= 0xFF
            data_path.write_bytes(bytes(corrupted))
            with EC.EndpointCheckpoints(blob_dir, context=ctx, budget=check_b) as saves:
                with self.assertRaises(exc_type):
                    saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok)
            self.assertEqual(check_b.reserved_bytes, 0)

        # Blosc2-corrupt ZSTD compressed chunk payload stops cleanly with reserved_bytes == 0.
        zstd_dir = self.directory / 'blob_zstd_err'
        zstd_dir.mkdir()
        with EC.EndpointCheckpoints(zstd_dir, context=ctx, budget=check_b) as saves:
            self.assertIsNone(saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok))
            self.assertTrue(saves.blob_after('pressure', {'ok': True}, b'z' * 4096, check_b))
        (zstd_data_path,) = zstd_dir.glob('*.pressure-data*')
        zstd_orig = zstd_data_path.read_bytes()
        zstd_chunk0 = blosc2.open(str(zstd_data_path), mode='r').get_chunk(0)
        zstd_corrupted = bytearray(zstd_orig)
        zstd_corrupted[zstd_orig.index(zstd_chunk0) + len(zstd_chunk0) - 1] ^= 0xFF
        zstd_data_path.write_bytes(bytes(zstd_corrupted))
        with EC.EndpointCheckpoints(zstd_dir, context=ctx, budget=check_b) as saves:
            with self.assertRaises(ValueError):
                saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok)
        self.assertEqual(check_b.reserved_bytes, 0)

        # Structural unpack_blob_parts checks (manifest schema, bounds, duplicates, length disagreement).
        pack_dir = self.directory / 'blob_unpack_err'
        pack_dir.mkdir()
        p_manifest, p_bytes = EC.pack_blob_parts({'meta': b'abc'}, [('field', (1,), b'12345678')])
        with EC.EndpointCheckpoints(pack_dir, context=ctx, budget=check_b) as saves:
            self.assertIsNone(saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok))
            self.assertTrue(saves.blob_after('pressure', {'manifest': p_manifest}, p_bytes, check_b))
        (pack_idx_path,) = pack_dir.glob('*.pressure-index*')
        good_pack_idx = json.loads(byte_frames.read(pack_idx_path, limit=EC.MAX_ENCLOSURE_INDEX))

        def restore_unpack(meta, data):
            return EC.unpack_blob_parts(meta.get('manifest'), data)

        bad_manifests = (
            None,
            {'parts': [['meta', 2]], 'fields': [['field', [1], 8]]},
            {'parts': [['meta', 99]], 'fields': [['field', [1], 8]]},
            {'parts': [['meta', 3], ['meta', 0]], 'fields': [['field', [1], 8]]},
            {'parts': [['meta', 3]], 'fields': [['field', [-1], 8]]},
            {'parts': [['meta', 3]], 'fields': [['field', [1], 8], ['field', [1], 0]]},
        )
        for bad_manifest in bad_manifests:
            with self.assertRaises(EC.CheckpointRefused):
                EC.unpack_blob_parts(bad_manifest, p_bytes)
            pack_idx_path.unlink()
            bad_idx = {**good_pack_idx, 'meta': {'manifest': bad_manifest}}
            byte_frames.write(pack_idx_path, json.dumps(bad_idx).encode(), digest=False)
            with EC.EndpointCheckpoints(pack_dir, context=ctx, budget=check_b) as saves:
                with self.assertRaises(EC.CheckpointRefused):
                    saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_unpack)
            self.assertEqual(check_b.reserved_bytes, 0)

        # Missing data frame when index exists stops recoverably (never silently treats as unfinished miss).
        data_path.unlink()
        with EC.EndpointCheckpoints(blob_dir, context=ctx, budget=check_b) as saves:
            with self.assertRaises(FileNotFoundError):
                saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok)
        self.assertEqual(check_b.reserved_bytes, 0)
        byte_frames.write(data_path, b'payload-bytes', digest=False)

        # Bad index fields stop cleanly with reserved_bytes == 0.
        for mut in (dict(schema='other'), dict(binding='{}'), dict(data_bytes=-1)):
            idx_path.unlink()
            byte_frames.write(idx_path, json.dumps({**good_idx, **mut}).encode(), digest=False)
            with EC.EndpointCheckpoints(blob_dir, context=ctx, budget=check_b) as saves:
                with self.assertRaises(EC.CheckpointRefused):
                    saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok)
            self.assertEqual(check_b.reserved_bytes, 0)
        idx_path.unlink()
        byte_frames.write(idx_path, json.dumps(good_idx).encode(), digest=False)

        # Symlink refusal on blob_before (real symlink when permitted, mocked fallback otherwise),
        # plus store-reopen refusal when a symlink already exists on disk.
        with EC.EndpointCheckpoints(blob_dir, context=ctx, budget=check_b) as saves:
            idx_path.unlink()
            try:
                os.symlink(data_path, idx_path)
                symlink_created = True
            except OSError:
                symlink_created = False
                byte_frames.write(idx_path, json.dumps(good_idx).encode(), digest=False)
            if symlink_created:
                with self.assertRaises(EC.CheckpointRefused):
                    saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok)
            else:
                with mock.patch.object(SP, '_plain_or_absent', side_effect=SP.SavePointRefused('a saved path may not be a link')):
                    with self.assertRaises(EC.CheckpointRefused):
                        saves.blob_before('pressure', 's.v1', 'c.v1', req, check_b, restore_ok)
        self.assertEqual(check_b.reserved_bytes, 0)
        if symlink_created:
            with self.assertRaises(SP.SavePointRefused):
                with EC.EndpointCheckpoints(blob_dir, context=ctx, budget=check_b):
                    pass
            idx_path.unlink()
            self.assertEqual(check_b.reserved_bytes, 0)

        # 2. Corrupt family_log stops with CheckpointRefused and reserved_bytes == 0.
        fam_dir = self.directory / 'fam_err'
        fam_dir.mkdir()
        fam_budget = R.WorkBudget(128 << 20)
        with EC.EndpointCheckpoints(fam_dir, context=ctx, budget=fam_budget) as saves:
            log = saves.family_log('walls', 'w.v1', 'cw.v1')
            self.assertTrue(log.put({'i': 0}, b'hello', budget=fam_budget))
        (seg_path,) = fam_dir.glob('*.walls.log')
        raw_seg = bytearray(seg_path.read_bytes())
        raw_seg[-40] ^= 0xFF
        seg_path.write_bytes(bytes(raw_seg))
        with EC.EndpointCheckpoints(fam_dir, context=ctx, budget=fam_budget) as saves:
            with self.assertRaises(EC.CheckpointRefused):
                saves.family_log('walls', 'w.v1', 'cw.v1')
        self.assertEqual(fam_budget.reserved_bytes, 0)

        # 3. check() refusals and meter.failed == True NEVER get swallowed in family_log.put or blob_after.
        class _CustomCheckRefusal(Exception):
            pass

        def fail_on_strict():
            # EndpointCheckpoints._live() calls cancel too; toggle via counter so __enter__ completes
            # and strict flush / blob_after check() raises.
            if strict_armed[0]:
                raise _CustomCheckRefusal('guard check refused')
            return False

        strict_armed = [False]
        chk_dir = self.directory / 'chk_err'
        chk_dir.mkdir()
        chk_budget = R.WorkBudget(128 << 20)
        with EC.EndpointCheckpoints(chk_dir, context=ctx, budget=chk_budget, cancel=fail_on_strict) as saves:
            log = saves.family_log('walls', 'w.v1', 'cw.v1')
            self.assertIsNone(saves.blob_before('transport', 't.v1', 'ct.v1', req, chk_budget, restore_ok))
            strict_armed[0] = True
            with self.assertRaises(_CustomCheckRefusal):
                saves.blob_after('transport', {'ok': 1}, b'xyz', chk_budget)
            with self.assertRaises(_CustomCheckRefusal):
                log.put({'i': 1}, b'payload', budget=chk_budget)
            strict_armed[0] = False  # allow clean exit of unpending store
        self.assertEqual(chk_budget.reserved_bytes, 0)

        # meter.failed == True propagation when reserve raises MemoryLimitError.
        meter_dir = self.directory / 'meter_err'
        meter_dir.mkdir()
        meter_budget = R.WorkBudget(128 << 20)
        fake_meter = SimpleNamespace(failed=True)
        with EC.EndpointCheckpoints(meter_dir, context=ctx, budget=meter_budget) as saves:
            saves.blob_before('transport', 't.v1', 'ct.v1', req, meter_budget, restore_ok)
            tiny_write = R.WorkBudget(1024)
            with mock.patch.object(METER, 'active', return_value=fake_meter):
                with self.assertRaises(R.MemoryLimitError):
                    saves.blob_after('transport', {'ok': 1}, b'xyz', tiny_write)
                log = saves.family_log('walls', 'w.v1', 'cw.v1')
                # Trigger MemoryLimitError inside _ensure_index_room with meter.failed == True.
                with mock.patch.object(saves, '_ensure_index_room', side_effect=R.MemoryLimitError('meter refused')):
                    with self.assertRaises(R.MemoryLimitError):
                        log.put({'i': 0}, b'xyz', budget=meter_budget)
        self.assertEqual(meter_budget.reserved_bytes, 0)

        # Unmetered tight write budget skips optional save gracefully (status='not saved', False) with 0 reserved bytes.
        skip_dir = self.directory / 'skip_opt'
        skip_dir.mkdir()
        tight_write = R.WorkBudget(1024)
        with EC.EndpointCheckpoints(skip_dir, context=ctx, budget=meter_budget) as saves:
            self.assertIsNone(saves.blob_before('transport', 't.v1', 'ct.v1', req, meter_budget, restore_ok))
            self.assertFalse(saves.blob_after('transport', {'ok': 1}, b'xyz', tight_write))
            self.assertEqual(saves.transport['status'], 'not saved')
        self.assertEqual(tight_write.reserved_bytes, 0)
        self.assertEqual(meter_budget.reserved_bytes, 0)

    def test_ose_write_failure_leaves_zero_tmp_and_zero_reserved_bytes(self):
        from atlas_shared.execution import byte_frames

        ctx = SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
        budget = R.WorkBudget(128 << 20)
        req = {'id': 'ose-1'}

        def restore_ok(meta, data):
            return meta, data

        # 1. OSError during byte_frames.publish on first (data) frame leaves zero .tmp files and 0 reserved bytes.
        fail_data_dir = self.directory / 'ose_data'
        fail_data_dir.mkdir()
        with EC.EndpointCheckpoints(fail_data_dir, context=ctx, budget=budget) as saves:
            self.assertIsNone(saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok))
            with mock.patch.object(byte_frames, 'publish', side_effect=OSError('simulated disk full')):
                with self.assertRaises(OSError):
                    saves.blob_after('pressure', {'ok': True}, b'payload-bytes', budget)
        self.assertEqual(budget.reserved_bytes, 0)
        self.assertEqual(list(fail_data_dir.glob('*.tmp')), [])
        self.assertEqual([p.name for p in fail_data_dir.iterdir() if p.name != 'owner.lock'], [])

        # 2. OSError on second (index) frame leaves zero .tmp files, 0 reserved bytes, and atomically replaces orphan on retry.
        fail_idx_dir = self.directory / 'ose_idx'
        fail_idx_dir.mkdir()
        fail_idx_resolved = SP.plain_path(fail_idx_dir)
        orig_publish = byte_frames.publish

        def fail_index_publish(pending, target):
            target_path = Path(target)
            if target_path.parent == fail_idx_resolved and '.pressure-index' in target_path.name:
                raise OSError('simulated index full')
            return orig_publish(pending, target)

        with EC.EndpointCheckpoints(fail_idx_dir, context=ctx, budget=budget) as saves:
            self.assertIsNone(saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok))
            with mock.patch.object(byte_frames, 'publish', side_effect=fail_index_publish):
                with self.assertRaises(OSError):
                    saves.blob_after('pressure', {'ok': True}, b'payload-bytes', budget)
        self.assertEqual(budget.reserved_bytes, 0)
        self.assertEqual(list(fail_idx_dir.glob('*.tmp')), [])
        self.assertEqual(list(fail_idx_dir.glob('*.stage')), [])
        self.assertEqual(list(fail_idx_dir.glob('.*.stage*')), [])
        self.assertEqual(len(list(fail_idx_dir.glob('*.pressure-data*'))), 1)
        self.assertEqual(list(fail_idx_dir.glob('*.pressure-index*')), [])

        # Replace orphan containing stale/mismatched bytes without reading it back; subsequent restore returns new bytes.
        (orphan_path,) = fail_idx_dir.glob('*.pressure-data*')
        orphan_path.unlink()
        stale_info = byte_frames.write(orphan_path, b'stale-wrong-orphan-payload', digest=False)
        with EC.EndpointCheckpoints(fail_idx_dir, context=ctx, budget=budget) as saves2:
            entries_before = saves2._entries
            self.assertEqual(saves2._used, stale_info['stored_bytes'])
            self.assertIsNone(saves2.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok))
            with mock.patch.object(byte_frames, 'read', side_effect=AssertionError('must not read back orphan')):
                self.assertTrue(saves2.blob_after('pressure', {'ok': True}, b'payload-bytes', budget))
            self.assertEqual(saves2._entries - entries_before, 1)
            (new_data_path,) = fail_idx_dir.glob('*.pressure-data*')
            (new_idx_path,) = fail_idx_dir.glob('*.pressure-index*')
            self.assertEqual(saves2._used, new_data_path.stat().st_size + new_idx_path.stat().st_size)
        with EC.EndpointCheckpoints(fail_idx_dir, context=ctx, budget=budget) as saves3:
            restored_meta, restored_data = saves3.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok)
            self.assertEqual((restored_meta, restored_data), ({'ok': True}, b'payload-bytes'))
        self.assertEqual(budget.reserved_bytes, 0)

        # 3. OSError during family_log flush leaves zero .tmp files and 0 reserved bytes.
        fail_fam_dir = self.directory / 'ose_fam'
        fail_fam_dir.mkdir()
        with EC.EndpointCheckpoints(fail_fam_dir, context=ctx, budget=budget) as saves:
            log = saves.family_log('walls', 'w.v1', 'cw.v1')
            with mock.patch.object(os, 'fsync', side_effect=OSError('simulated fsync error')):
                with self.assertRaises(OSError):
                    log.put({'i': 0}, b'hello', budget=budget)
        self.assertEqual(budget.reserved_bytes, 0)
        self.assertEqual(list(fail_fam_dir.glob('*.tmp')), [])

    def test_blob_quota_budget_restore_validation_and_nits(self):
        from atlas_shared.execution import byte_frames
        from atlas_tectonics._private.codecs.content_cache import create_retained_scope
        from atlas_tectonics._private.integration.geometry import live_spatial_patch as LIVE_SPATIAL
        from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot

        ctx = SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
        budget = R.WorkBudget(128 << 20)
        req = {'id': 'quota-1'}

        def restore_ok(meta, data):
            return meta, data

        # MINOR-1: quota and budget checks skip BEFORE SP.canonical(meta) and BEFORE blob_pack_room payload copies.
        q_dir = self.directory / 'quota_skip'
        q_dir.mkdir()
        with EC.EndpointCheckpoints(q_dir, context=ctx, budget=budget) as saves:
            saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok)
            saves.max_entries = saves._entries
            with mock.patch.object(SP, 'canonical', side_effect=AssertionError('must not encode meta when full')):
                self.assertFalse(saves.blob_after('pressure', {'ok': True}, b'payload', budget))
            self.assertEqual(saves.pressure['status'], 'not saved')

            saves.max_entries = 100
            saves.max_store_bytes = saves._used + 7
            saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok)
            with mock.patch.object(SP, 'canonical', side_effect=AssertionError('must not encode meta past store bytes')):
                self.assertFalse(saves.blob_after('pressure', {'ok': True}, b'1234567', budget))
            self.assertEqual(saves.pressure['status'], 'not saved')

            # Tight quota on incompressible small blob: len(data) + len(index) <= max_store_bytes < data_stored + index_stored.
            # Neither frame is published and _used never exceeds max_store_bytes.
            incomp = bytes(((i * 73) ^ (i >> 2)) & 0xFF for i in range(48))
            probe_dir = self.directory / 'probe_stored'
            probe_dir.mkdir()
            with EC.EndpointCheckpoints(probe_dir, context=ctx, budget=budget) as probe:
                self.assertIsNone(probe.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok))
                self.assertTrue(probe.blob_after('pressure', {'ok': True}, incomp, budget))
            (probe_idx,) = probe_dir.glob('*.pressure-index*')
            (probe_data,) = probe_dir.glob('*.pressure-data*')
            raw_idx_len = len(byte_frames.read(probe_idx, limit=EC.MAX_ENCLOSURE_INDEX))
            stored_total = probe_idx.stat().st_size + probe_data.stat().st_size
            raw_total = len(incomp) + raw_idx_len
            self.assertGreater(stored_total, raw_total)
            saves.max_store_bytes = saves._used + stored_total - 1
            self.assertGreaterEqual(saves.max_store_bytes - saves._used, raw_total)
            saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok)
            self.assertFalse(saves.blob_after('pressure', {'ok': True}, incomp, budget))
            self.assertEqual(saves.pressure['status'], 'not saved')
            self.assertLessEqual(saves._used, saves.max_store_bytes)
            self.assertEqual(list(q_dir.glob('*.pressure-*')), [])
            self.assertEqual(list(q_dir.glob('*.tmp')), [])
            self.assertEqual(list(q_dir.glob('*.stage')), [])
            self.assertEqual(list(q_dir.glob('.*.stage*')), [])

            # Leftover interrupted .data.stage / .index.stage residue is unlinked on reopen under
            # DirectoryLock, freeing disk quota so subsequent writes succeed, while symlinks still refuse.
            stage_dir = self.directory / 'leftover_stage'
            stage_dir.mkdir()
            leftover_data = stage_dir / '.pressure-99999-0123456789abcdef.data.stage'
            leftover_index = stage_dir / '.pressure-99999-0123456789abcdef.index.stage'
            leftover_data.write_bytes(b's' * 256)
            leftover_index.write_bytes(b'i' * 128)
            with EC.EndpointCheckpoints(
                stage_dir, context=ctx, budget=budget, max_store_bytes=stored_total,
            ) as stage_saves:
                self.assertEqual(stage_saves._used, 0)
                self.assertEqual(stage_saves._entries, 0)
                self.assertFalse(leftover_data.exists())
                self.assertFalse(leftover_index.exists())
                self.assertEqual(list(stage_dir.glob('*.stage')), [])
                self.assertIsNone(stage_saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok))
                self.assertTrue(stage_saves.blob_after('pressure', {'ok': True}, incomp, budget))
                self.assertEqual(stage_saves._used, stored_total)
                self.assertEqual(stage_saves._entries, 2)

            manual_stage_dir = self.directory / 'manual_stage'
            manual_stage_dir.mkdir()
            manual_stage = manual_stage_dir / '.manual.data.stage'
            matched_stage = manual_stage_dir / '.pressure-12345-0123456789abcdef.data.stage'
            manual_stage.write_bytes(b'keep-me')
            matched_stage.write_bytes(b'drop-me')
            with EC.EndpointCheckpoints(manual_stage_dir, context=ctx, budget=budget) as manual_saves:
                self.assertTrue(manual_stage.exists())
                self.assertFalse(matched_stage.exists())
                self.assertEqual(manual_saves._used, 7)

            stage_sym_dir = self.directory / 'stage_symlink'
            stage_sym_dir.mkdir()
            stage_target = stage_sym_dir / 'target.bin'
            stage_target.write_bytes(b'keep')
            stage_link = stage_sym_dir / '.pressure-99999-0123456789abcdef.data.stage'
            try:
                os.symlink(stage_target, stage_link)
                stage_symlink_created = True
            except OSError:
                stage_symlink_created = False
            if stage_symlink_created:
                with self.assertRaises(SP.SavePointRefused):
                    with EC.EndpointCheckpoints(stage_sym_dir, context=ctx, budget=budget):
                        pass
                self.assertTrue(os.path.lexists(stage_link))
            else:
                stage_link.write_bytes(b'stage')
                orig_plain_path = SP.plain_path
                resolved_link = orig_plain_path(stage_link)

                def refuse_stage_link(path, *, directory=None):
                    out = orig_plain_path(path, directory=directory)
                    if out == resolved_link:
                        raise SP.SavePointRefused('a saved path may not be a link: ' + str(path))
                    return out

                with mock.patch.object(SP, 'plain_path', side_effect=refuse_stage_link):
                    with self.assertRaises(SP.SavePointRefused):
                        with EC.EndpointCheckpoints(stage_sym_dir, context=ctx, budget=budget):
                            pass
                self.assertTrue(stage_link.exists())
            self.assertEqual(stage_target.read_bytes(), b'keep')

            # Tight quota with an existing orphan data file leaves existing orphan untouched and _used <= max_store_bytes.
            orphan_dir = self.directory / 'orphan_tight'
            orphan_dir.mkdir()
            orphan_key = SP.producer_save_key(
                schema='s.v1', contract='c.v1',
                runtime_sha256=saves._runtime_digest, ledger_ancestry=None, request=req, inputs=None)[1]
            orphan_file = orphan_dir / f'{orphan_key}.pressure-data{byte_frames.SUFFIX}'
            orphan_written = byte_frames.write(orphan_file, b'x' * 16, digest=False)['stored_bytes']
            with EC.EndpointCheckpoints(orphan_dir, context=ctx, budget=budget) as orphan_saves:
                orphan_saves.max_store_bytes = stored_total - 1
                self.assertIsNone(orphan_saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok))
                self.assertFalse(orphan_saves.blob_after('pressure', {'ok': True}, incomp, budget))
                self.assertEqual(orphan_saves.pressure['status'], 'not saved')
                self.assertEqual(orphan_saves._used, orphan_written)
                self.assertEqual(list(orphan_dir.glob('*.pressure-index*')), [])
                self.assertEqual(byte_frames.read(orphan_file, expect=16), b'x' * 16)

            saves.max_store_bytes = 1 << 30
            tight_write = R.WorkBudget(20 << 20)  # enough for pack alone, smaller than byte_frames.scratch_bytes()
            saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok)
            with saves.blob_pack_room('pressure', 16, 65552, tight_write) as pack_lease:
                self.assertIsNone(pack_lease)
            self.assertEqual(saves.pressure['status'], 'not saved')
            self.assertEqual(tight_write.reserved_bytes, 0)

            saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok)
            with mock.patch.object(SP, 'canonical', side_effect=AssertionError('must not encode meta before reserve')):
                self.assertFalse(saves.blob_after('pressure', {'ok': True}, b'payload', tight_write))
            self.assertEqual(saves.pressure['status'], 'not saved')
            self.assertEqual(tight_write.reserved_bytes, 0)

            # meter.failed == True propagates MemoryLimitError through blob_pack_room (never swallowed).
            tiny_meter = R.WorkBudget(1024)
            saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok)
            with mock.patch.object(METER, 'active', return_value=SimpleNamespace(failed=True)):
                with self.assertRaises(R.MemoryLimitError):
                    with saves.blob_pack_room('pressure', 16, 65552, tiny_meter):
                        pass
            self.assertEqual(tiny_meter.reserved_bytes, 0)
            saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok)
            with mock.patch.object(METER, 'active', return_value=SimpleNamespace(failed=True)):
                with self.assertRaises(R.MemoryLimitError):
                    with saves.blob_pack_room('pressure', 16, 65552, tight_write) as pack_lease:
                        self.assertIsNotNone(pack_lease)
                        saves.blob_after('pressure', {'ok': True}, b'payload', tight_write)
            self.assertEqual(tight_write.reserved_bytes, 0)
        self.assertEqual(budget.reserved_bytes, 0)

        # MINOR-2: _restore_pressure reserves EC.validation_capacity(meta_bytes) BEFORE json.loads(meta_bytes).
        p_dir = self.directory / 'pressure_cap'
        p_dir.mkdir()
        meta_bytes = SP.canonical({'schema': 'atlas.differential-pressure-forcing.v1', 'x': 'y' * 256})
        snap = RegionalMechanicalSnapshot(json.loads(meta_bytes), {'a': np.zeros((2, 2))})
        manifest, p_data = EC.pack_blob_parts({'metadata': snap._metadata}, snap._fields)
        p_meta = dict(forcing_id=snap.result_id, manifest=manifest)
        with EC.EndpointCheckpoints(p_dir, context=ctx, budget=budget) as saves:
            self.assertIsNone(saves.blob_before('pressure', 's.v1', 'c.v1', req, budget, restore_ok))
            self.assertTrue(saves.blob_after('pressure', p_meta, p_data, budget))
        (p_idx,) = p_dir.glob('*.pressure-index*')
        idx_read_nbytes = byte_frames.read(p_idx, limit=EC.MAX_ENCLOSURE_INDEX)
        idx_reserve = 65536 + 4 * len(idx_read_nbytes)
        data_reserve = 65536 + 2 * len(p_data)
        val_cap = EC.validation_capacity(snap._metadata)
        meta_bytes_cap = 65536 + len(snap._metadata)
        tight_restore = R.WorkBudget(idx_reserve + data_reserve + meta_bytes_cap + val_cap - 128)
        calls = []
        orig_loads = json.loads

        def tracking_loads(raw, *a, **kw):
            calls.append(raw)
            return orig_loads(raw, *a, **kw)

        def restore_like_pressure(meta, data):
            parts, raw_fields = EC.unpack_blob_parts(meta.get('manifest'), data)
            mb_view = parts.pop('metadata')
            del parts
            self.assertIsInstance(mb_view, memoryview)
            with EC.decoded_blob_json(
                mb_view, tight_restore, category='pressure-checkpoint-restore',
                invalid_message='saved pressure metadata is invalid',
            ) as md:
                return EC.restore_mechanical_snapshot(
                    md, raw_fields, tight_restore, category='pressure-checkpoint-fields',
                    invalid_message='saved pressure field payload is invalid')

        with EC.EndpointCheckpoints(p_dir, context=ctx, budget=budget) as saves:
            with mock.patch.object(json, 'loads', side_effect=tracking_loads):
                with self.assertRaises(R.MemoryLimitError):
                    saves.blob_before('pressure', 's.v1', 'c.v1', req, tight_restore, restore_like_pressure)
        self.assertEqual(len(calls), 1)  # only index decoded; metadata decode stopped at validation_capacity
        self.assertEqual(tight_restore.reserved_bytes, 0)

        # MINOR-2: malformed transport proposal_*_span / proposal_graph_content_id raise CheckpointRefused (not TypeError).
        t_dir = self.directory / 'malformed_spans'
        t_dir.mkdir()
        t_meta_bytes = SP.canonical({'schema': 'atlas.spatial-implicit-transport.v1', 'cells': []})
        t_snap = RegionalMechanicalSnapshot(json.loads(t_meta_bytes), {'arr': np.zeros((16, 16))})
        prop_bytes = SP.canonical({'schema': 'atlas.finite-spatial-stock-proposal.v1', 'graph': {'cells': []},
                                   'pad': 'p' * (64 << 10)})
        t_manifest, t_data = EC.pack_blob_parts({'metadata': t_snap._metadata, 'finite_proposal': prop_bytes,
                                                'measure_audit': b'{}'},
                                                t_snap._fields)
        t_req = dict(parent_state_id='s' * 64, source_id='r' * 64, graph_id='g' * 64,
                     owner_id='o' * 64, finite_exchanges_sha256=None)
        good_t_meta = dict(
            result_id=t_snap.result_id, has_finite_proposal=True, proposal_id='p' * 64,
            proposal_graph_content_id=None, proposal_graph_span=None, proposal_parent_span=None,
            proposal_delta_spans=None, graph_times=None, manifest=t_manifest,
        )
        with EC.EndpointCheckpoints(t_dir, context=ctx, budget=budget) as saves:
            self.assertIsNone(saves.blob_before(
                'transport', 'private.completed-spatial-transport.v1', 'atlas.spatial-transport-save.v2',
                t_req, budget, restore_ok))
            self.assertTrue(saves.blob_after('transport', good_t_meta, t_data, budget))
        (t_idx_path,) = t_dir.glob('*.transport-index*')
        good_t_idx = json.loads(byte_frames.read(t_idx_path, limit=EC.MAX_ENCLOSURE_INDEX))
        fake_owner = object.__new__(PreparedSpatialOwner)
        fake_owner._finite = object()
        fake_owner._budget = budget
        fake_owner.owner_id = 'o' * 64
        fake_owner._definition = {'method': 'implicit-upwind'}
        fake_owner._component_count = 0
        fake_owner._names = ()
        fake_state = SimpleNamespace(state_id='s' * 64)
        fake_source = SimpleNamespace(result_id='r' * 64)
        fake_graph = SimpleNamespace(geometry_id='g' * 64, _json=b'{}')
        bad_metas = (
            dict(proposal_graph_span=123),
            dict(proposal_parent_span=['a', 2]),
            dict(proposal_graph_span=[5, 2]),
            dict(proposal_delta_spans=[1, 2]),
            dict(proposal_delta_spans={'cells': 'bad'}),
            dict(proposal_graph_content_id=99),
        )
        for bad in bad_metas:
            t_idx_path.unlink()
            bad_idx = {**good_t_idx, 'meta': {**good_t_meta, **bad}}
            byte_frames.write(t_idx_path, json.dumps(bad_idx).encode(), digest=False)
            with EC.EndpointCheckpoints(t_dir, context=ctx, budget=budget) as saves:
                with self.assertRaises(EC.CheckpointRefused):
                    PreparedSpatialOwner.transport(
                        fake_owner, fake_state, fake_source, fake_graph, endpoint_checkpoints=saves)
            self.assertEqual(budget.reserved_bytes, 0)

        # MINOR-2: compact-scope _restore_transport reserves EC.validation_capacity(proposal_bytes) BEFORE json.loads.
        t_idx_path.unlink()
        byte_frames.write(t_idx_path, json.dumps(good_t_idx).encode(), digest=False)
        compact_tight = R.WorkBudget(1 << 20)  # fits blob_before + metadata snapshot (~400 KiB), stops at prop_cap (>1.5 MiB)
        compact_scope = create_retained_scope(compact_tight, process_epoch='transport-restore-cap')
        fake_owner._budget = compact_tight
        prop_loads_seen = []

        def guard_prop_loads(raw, *a, **kw):
            prop_loads_seen.append(raw)
            if raw == prop_bytes:
                raise AssertionError('proposal_bytes must not be decoded when validation_capacity refuses')
            return orig_loads(raw, *a, **kw)

        try:
            with LIVE_SPATIAL.construction(compact_scope, budget=compact_tight):
                with EC.EndpointCheckpoints(t_dir, context=ctx, budget=budget) as saves:
                    with mock.patch.object(json, 'loads', side_effect=guard_prop_loads):
                        with self.assertRaises(R.MemoryLimitError):
                            PreparedSpatialOwner.transport(
                                fake_owner, fake_state, fake_source, fake_graph, endpoint_checkpoints=saves)
        finally:
            compact_scope.close()
        self.assertGreaterEqual(len(prop_loads_seen), 2)  # index + snapshot metadata decoded; proposal_bytes blocked
        self.assertEqual(compact_tight.reserved_bytes, 0)
        self.assertEqual(budget.reserved_bytes, 0)

        # NITs: family_stats retained across close(), verify=False on open handle, strided sealed index room.
        nit_dir = self.directory / 'nits'
        nit_dir.mkdir()
        with EC.EndpointCheckpoints(nit_dir, context=ctx, budget=budget) as saves:
            log = saves.family_log('walls', 'w.v1', 'cw.v1', hold_entries=130)
            for idx in range(130):
                self.assertTrue(log.put({'i': idx}, b'val', budget=budget))
            with mock.patch.object(log._log, 'read', wraps=log._log.read) as read_spy:
                self.assertEqual(log.get({'i': 0}, budget), b'val')
                self.assertIs(read_spy.call_args.kwargs['verify'], False)
            before_close = saves.family_stats('walls')
            self.assertEqual(before_close['written'], 130)
            self.assertEqual(before_close['hits'], 1)
        after_close = saves.family_stats('walls')
        self.assertEqual(after_close, before_close)
        self.assertIsNone(saves.family_stats('trace'))
        self.assertEqual(budget.reserved_bytes, 0)

        with EC.EndpointCheckpoints(nit_dir, context=ctx, budget=budget) as saves2:
            with mock.patch.object(saves2._index_lease, 'resize', wraps=saves2._index_lease.resize) as resize_spy:
                log2 = saves2.family_log('walls', 'w.v1', 'cw.v1')
                self.assertEqual(log2.entries_at_open, 130)
                self.assertLessEqual(resize_spy.call_count, 4)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_gl3_temp_transport_save_contract(self):
        from atlas_shared.execution import byte_frames
        from atlas_tectonics.integration.coupling import spatial_owner as SO
        from atlas_tectonics.integration.geometry.dual_measures import B_NAME
        from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot

        budget = R.WorkBudget(128 << 20)
        ctx = SimpleNamespace(identity='a' * 64, backend='serial', _runtime={'versions': {}, 'binaries': {}})
        t_snap = RegionalMechanicalSnapshot(
            {'schema': 'atlas.spatial-implicit-transport.v1', 'cells': []},
            {'arr': np.zeros((2, 2))},
        )
        t_manifest, t_data = EC.pack_blob_parts(
            {'metadata': t_snap._metadata, 'measure_audit': b'{}'},
            t_snap._fields,
        )
        t_req = dict(
            parent_state_id='s' * 64, source_id='r' * 64, graph_id='g' * 64,
            owner_id='o' * 64, finite_exchanges_sha256=None,
        )
        t_meta = dict(
            result_id=t_snap.result_id, has_finite_proposal=False, proposal_id=None,
            proposal_graph_content_id=None, proposal_graph_span=None, proposal_parent_span=None,
            proposal_delta_spans=None, graph_times=None, manifest=t_manifest,
        )

        def make_owner(method, comp_count, names):
            owner = object.__new__(PreparedSpatialOwner)
            owner._finite = None
            owner._budget = budget
            owner.owner_id = 'o' * 64
            owner._definition = {'method': method}
            owner._component_count = comp_count
            owner._names = names
            owner._measure_policy = {}
            owner._errors = {}
            owner._nonnegative = ()
            return owner

        fake_state = SimpleNamespace(state_id='s' * 64)
        fake_source = SimpleNamespace(result_id='r' * 64, inventory=SimpleNamespace(array_names=(), array=lambda k: None))
        fake_graph = SimpleNamespace(geometry_id='g' * 64, _json=b'{}')
        fake_result = object.__new__(SO.SpatialTransportResult)
        object.__setattr__(fake_result, '_snapshot', t_snap)
        object.__setattr__(fake_result, '_budget', budget)

        class _FakePrepared:
            def __init__(self, *args, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def advance(self, *args, **kwargs):
                return fake_result

        # (a) Seed a pre-dev760 .v2 GL3 blob; GL3 with components + enthalpy_j misses and recomputes under .v3.
        self.assertEqual(SO.TRANSPORT_SAVE_CONTRACT, 'atlas.spatial-transport-save.v2')
        self.assertEqual(SO.TRANSPORT_GL3_TEMP_SAVE_CONTRACT, 'atlas.spatial-transport-save.v3')
        gl3_dir = self.directory / 'gl3_v3'
        gl3_dir.mkdir()
        with EC.EndpointCheckpoints(gl3_dir, context=ctx, budget=budget) as saves_old:
            self.assertIsNone(saves_old.blob_before(
                'transport', SO.TRANSPORT_SAVE_SCHEMA, SO.TRANSPORT_SAVE_CONTRACT,
                t_req, budget, lambda m, d: None))
            self.assertTrue(saves_old.blob_after('transport', t_meta, t_data, budget))
        old_key = SP.producer_save_key(
            schema=SO.TRANSPORT_SAVE_SCHEMA, contract=SO.TRANSPORT_SAVE_CONTRACT,
            runtime_sha256=saves_old._runtime_digest, ledger_ancestry=None, request=t_req, inputs=None)[1]
        new_key = SP.producer_save_key(
            schema=SO.TRANSPORT_SAVE_SCHEMA, contract=SO.TRANSPORT_GL3_TEMP_SAVE_CONTRACT,
            runtime_sha256=saves_old._runtime_digest, ledger_ancestry=None, request=t_req, inputs=None)[1]
        self.assertNotEqual(old_key, new_key)

        gl3_owner = make_owner(SO.PLM_GL3, 1, ('component_mass_kg:0', 'enthalpy_j', B_NAME))
        recomputed = []
        with mock.patch.object(SO.LIVE_SPATIAL, 'record_access', return_value=mock.MagicMock(
                __enter__=lambda s: {'cells': []}, __exit__=lambda s, *e: False)), \
             mock.patch.object(gl3_owner, '_bound', return_value={'thermal_mesh': {}, 'thermal_mesh_id': 'm'}), \
             mock.patch.object(SO, '_carried_start_cells', return_value={}), \
             mock.patch.object(SO, 'PreparedSpatialTransport', side_effect=lambda *a, **kw: (recomputed.append(kw.get('method')), _FakePrepared())[1]), \
             mock.patch.object(SO, 'transport_audit', return_value={}):
            with EC.EndpointCheckpoints(gl3_dir, context=ctx, budget=budget) as saves_miss:
                step1 = PreparedSpatialOwner.transport(
                    gl3_owner, fake_state, fake_source, fake_graph, endpoint_checkpoints=saves_miss)
                self.assertEqual(saves_miss.transport['status'], 'saved')
                self.assertEqual(saves_miss.transport['key'], new_key)
                self.assertEqual(recomputed, [SO.PLM_GL3])
            self.assertEqual(step1.result.result_id, t_snap.result_id)
        del step1

        # (b) Rerun hits and restores the newly written .v3 GL3 blob without recomputing.
        v3_idx = gl3_dir / f'{new_key}.transport-index{byte_frames.SUFFIX}'
        self.assertTrue(v3_idx.exists())
        with EC.EndpointCheckpoints(gl3_dir, context=ctx, budget=budget) as saves_hit:
            with mock.patch.object(SO, 'PreparedSpatialTransport', side_effect=AssertionError('must restore .v3')):
                step2 = PreparedSpatialOwner.transport(
                    gl3_owner, fake_state, fake_source, fake_graph, endpoint_checkpoints=saves_hit)
                self.assertEqual(saves_hit.transport['status'], 'restored')
                self.assertEqual(saves_hit.transport['key'], new_key)
        self.assertEqual(step2.result.result_id, t_snap.result_id)
        del step2

        # (c) Unaffected methods still restore under .v2 (old_key).
        for method, comp_count, names in (
            ('implicit-upwind', 1, ('component_mass_kg:0', 'enthalpy_j', B_NAME)),
            ('conservative-plm', 1, ('component_mass_kg:0', 'enthalpy_j', B_NAME)),
            (SO.PLM_GL3, 0, ('enthalpy_j', B_NAME)),
        ):
            owner_v2 = make_owner(method, comp_count, names)
            with EC.EndpointCheckpoints(gl3_dir, context=ctx, budget=budget) as saves_v2:
                with mock.patch.object(SO, 'PreparedSpatialTransport', side_effect=AssertionError('must restore .v2')):
                    step_v2 = PreparedSpatialOwner.transport(
                        owner_v2, fake_state, fake_source, fake_graph, endpoint_checkpoints=saves_v2)
                    self.assertEqual(saves_v2.transport['status'], 'restored')
                    self.assertEqual(saves_v2.transport['key'], old_key)
            self.assertEqual(step_v2.result.result_id, t_snap.result_id)
            del step_v2
        self.assertEqual(budget.reserved_bytes, 0)


class DerivedControlsWiring(unittest.TestCase):
    def test_joined_and_continuation_controls_thread_endpoint_checkpoints(self):
        from atlas_tectonics._private.integration.heat import (
            fresh_joined_control, original_continuation, prepared_joined_control,
        )
        from .heat_control_calls import control_calls
        for mod in (fresh_joined_control, prepared_joined_control):
            calls = control_calls(mod._advance_current_interval)
            self.assertIn('endpoint_checkpoints', [kw.get('endpoint_checkpoints') for name, _, kw in calls
                                                    if name == 'workflow.advance_spatial' and kw.get('cancel') == 'cancel'])
        calls = control_calls(original_continuation.continuation_pressure_force)
        self.assertIn('endpoint_checkpoints', [kw.get('endpoint_checkpoints') for _, _, kw in calls])

    @unittest.skipIf(SEEDED, 'already seeded')
    def test_seeded_run(self):
        expected = len(unittest.defaultTestLoader.getTestCaseNames(PressureAndTransportSaves))
        assert_seeded_run(self, f'{__name__}.PressureAndTransportSaves', expected)


if __name__ == '__main__':
    unittest.main()
