"""Focused unit tests for differential mesh support-size, raw-pose and decoded-record reuse."""
from contextlib import ExitStack
from fractions import Fraction as Q
import gc
from hashlib import sha256
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from atlas_tectonics._private.codecs import partition_tables as P
from atlas_tectonics._private.codecs import record_views as RV
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.integration.geometry import partition_adapter as PA
from atlas_shared.execution import budgets as R
from atlas_tectonics.integration.geometry import component_volume_parallel as CP
from atlas_tectonics.integration.geometry import cone_zero as C
from atlas_tectonics.integration.geometry import differential_geometry as D
from atlas_tectonics.integration.geometry import differential_mesh as H
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.geometry.component_volume_batch import ComponentVolumeQueries

if __package__ == 'integration':
    from fixtures.differential_fixtures import ident as _ident
else:
    from ..fixtures.differential_fixtures import ident as _ident


def _q(val):
    val = Q(val)
    return [hex(val.numerator), hex(val.denominator)]


def _make_partition_data(budget):
    omega = [_q(0), _q(0), _q(1)]
    ray_a = dict(direction=[_q(1), _q(0), _q(0)], angular_velocity_rad_s=omega, prior_rotations=[])
    ray_b = dict(direction=[_q(0), _q(1), _q(0)], angular_velocity_rad_s=omega, prior_rotations=[])
    constraints = {
        "edge": dict(kind="moving-ray-edge", rays=[ray_a, ray_b]),
        "plane_z": dict(kind="fixed-plane", normal=[_q(0), _q(0), _q(1)], offset=_q(0)),
        "unused_plane": dict(kind="fixed-plane", normal=[_q(1), _q(0), _q(0)], offset=_q(0)),
    }
    box = V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget)
    layer = V.RadialLayer(2, 0, 2, budget=budget)
    box_rec, layer_rec = box.record(), layer.record()
    del box, layer

    support = dict(
        schema=P.SUPPORT,
        interval_id=_ident("interval"),
        kind="inherited",
        plate_id="plate:A",
        source_key=["patch", 0],
        radial_layer=layer_rec,
        voxel=box_rec,
        exclusion_ids=[],
        exclusion_cells=[],
        material_angular_velocity_rad_s=omega,
        constraints=constraints,
        components=[
            dict(
                logical_cell_id=_ident("cell0"),
                partition_path=["inherited", 0, [1, -1]],
                owner_ray_ids=["vertex:a", "fan:b"],
                constraints=[["edge", 1], ["plane_z", 1]],
                parent_cell_id=_ident("parent0"),
                start_identity="same",
            ),
            dict(
                logical_cell_id=_ident("cell1"),
                partition_path=["inherited", 0, [1, 1]],
                owner_ray_ids=["vertex:a", "fan:b"],
                constraints=[["unused_plane", 1]],
                parent_cell_id=_ident("parent1"),
                start_identity="same",
            ),
        ],
        max_components=1000,
        work_units=123,
        start_time_s=_q(0),
        end_time_s=_q(1),
        duration_s=_q(1),
        coverage="synthetic",
        grid_id=_ident("grid"),
        voxel_index=[0, 0, 0],
        radial_band=0,
        chart=_ident("chart"),
        source_chart_id=_ident("chart"),
    )
    body = dict(
        schema=P.PARTITION,
        scope="physical-interval",
        funding_id=_ident("funding"),
        source={"fixture_only": True},
        collar_plan_id=_ident("collar"),
        volume_map_id=_ident("map"),
        current_geometry_id=None,
        network_id=_ident("network"),
        start_time_s=_q(0),
        end_time_s=_q(1),
        component_keys=[["patch", 0]],
        component_registry=None,
        grid_id=_ident("grid"),
        grid_lines=[[_q(0), _q(1)], [_q(0), _q(1)], [_q(0), _q(1)]],
        grid_origin_m=[_q(0)] * 3,
        grid_basis=[[_q(int(i == j)) for j in range(3)] for i in range(3)],
        initial_source_plate_ids=["plate:A"],
        source_regions=[dict(
            source_key=["patch", 0],
            plate_id="plate:A",
            radial_band=0,
            chart=_ident("chart"),
            radial_layer=layer_rec,
            source_chart_id=_ident("chart"),
            kind="inherited",
            source_constraint_chart=dict(constraints=constraints, literals=[["edge", 1]]),
            parent_owner_ray_ids=["vertex:a", "fan:b"],
            parent_cells={"0,0,0": _ident("parent0")},
            parent_chart={"parent_partition_id": _ident("previous")},
        )],
        excluded_static_cells=[],
        native_cells=[box_rec],
        support_ids=[D._record_hash(support)],
        native_contacts=[],
        max_components=1000,
        coverage="synthetic",
        stocks="none",
        interval_id=_ident("interval"),
        parent_partition_id=_ident("previous"),
        parent_network_id=_ident("network"),
        endpoint_network_id=_ident("next"),
        start_support_id=_ident("start"),
        end_support_id=_ident("end"),
        trajectory={"segments": []},
        trajectory_id=_ident("trajectory"),
        prior_trajectory_id=_ident("prior"),
        identity_start_cells=[
            dict(parent_cell_id=_ident("parent0"), cell_id=_ident("cell0")),
            dict(parent_cell_id=_ident("parent1"), cell_id=_ident("cell1")),
        ],
        start_remap="synthetic",
    )
    return body, support


class ComponentVolumeOwnerReuseTests(unittest.TestCase):
    category = 'component-owner-ray-cache'

    @staticmethod
    def budget(limit=128 << 20):
        return R.WorkBudget(limit, max_predicate_work_units=1 << 30)

    def setUp(self):
        source = self.budget()
        _, row = _make_partition_data(source)
        constraints = row['constraints']
        x, y = constraints['edge']['rays']
        omega = [_q(0), _q(0), _q(Q(1, 7))]
        x['angular_velocity_rad_s'] = y['angular_velocity_rad_s'] = omega
        # Two edges share the equatorial ray in the coaxial pair proof.
        f = dict(x, direction=[_q(0), _q(-1), _q(1)])
        q = dict(x, direction=[_q(0), _q(1), _q(1)])
        constraints['left'] = dict(kind='moving-ray-edge', rays=[f, x])
        constraints['right'] = dict(kind='moving-ray-edge', rays=[x, q])
        constraints['snapshot'] = dict(kind='snapshot-rotated', constraint=constraints['left'],
                                       snapshot_offset_s=_q(1), angular_velocity_rad_s=omega)
        first, second = row['components']
        first['constraints'] = [['left', 1], ['right', 1], ['snapshot', 1]]
        second['constraints'] = [['right', 1], ['left', 1], ['snapshot', 1]]
        row['components'].append(dict(first, logical_cell_id=_ident('cheap'), constraints=[['plane_z', 1]]))
        self.ids = [part['logical_cell_id'] for part in row['components']]
        self.support = D._issue(D.DifferentialSupport, row, source)
        self.constraints = constraints

    def measure(self, queries, index, endpoint='end'):
        result = queries.measure(self.ids[index], endpoint=endpoint, max_width_m3=Q(2),
                                 max_leaves=16, positive_witness=True)
        return result._json, result.measure_id, result.record()['work_units']

    def fresh(self, index, endpoint='end', budget=None):
        with ComponentVolumeQueries(self.support, budget=budget or self.budget()) as queries:
            return self.measure(queries, index, endpoint)

    def compare(self, order):
        budget = self.budget()
        with ComponentVolumeQueries(self.support, budget=budget, _reuse_poses=True) as queries:
            for index, endpoint in order:
                self.assertEqual(self.measure(queries, index, endpoint), self.fresh(index, endpoint))
        self.assertGreater(budget.statistics()['category_peaks'][self.category], 0)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_exact_json_identity_and_work(self):
        self.compare([(0, 'end'), (1, 'end'), (0, 'end')])

    def test_endpoint_isolation(self):
        for order in [('start', 'end'), ('end', 'start')]:
            self.compare([(0, endpoint) for endpoint in order])

    def test_pressure_retry_and_second_refusal(self):
        plain = self.budget()
        expected = self.fresh(0, budget=plain)
        for margin, refusals in [(1, 1), (-1, 2)]:
            budget = self.budget(plain.peak_reserved_bytes + margin)
            with ComponentVolumeQueries(self.support, budget=budget, _reuse_poses=True) as queries:
                self.measure(queries, 2)
                self.assertGreater(queries.cache_reserved_bytes, 0)
                if refusals == 1:
                    self.assertEqual(self.measure(queries, 0), expected)
                    self.assertEqual(self.measure(queries, 1), self.fresh(1))
                else:
                    with self.assertRaises(R.MemoryLimitError):
                        self.measure(queries, 0)
                self.assertEqual(queries.cache_reserved_bytes, 0)
            gc.collect()
            self.assertEqual(budget.statistics()['refusals'], refusals)
            self.assertEqual(budget.statistics()['predicate_work']['reserved_units'], 0)
            self.assertEqual(budget.reserved_bytes, 0)

    def test_two_ray_replay_and_overflow(self):
        budget = self.budget()
        shared = D._ComponentOwnerCache(budget)
        self.addCleanup(shared.close)
        edge = self.constraints['left']

        def exercise(owner, name):
            with D.B._Arena(budget) as arena:
                arena._component_ray_cache = D._ComponentRayCache(arena, _shared=owner)
                poses = [D._component_point_pose(name, edge, Q(1), 4, arena) for _ in range(2)]
                ray = edge['rays'][1]
                box = D._ray_box(D._load_vec(ray['direction']), D._load_vec(ray['angular_velocity_rad_s']),
                                 Q(1), Q(1), 4, arena)
                return poses, box, arena.work_units

        exercise(shared, 'left')
        with patch.object(D._ComponentRayCache, 'MAX_ENTRIES', 1):
            self.assertEqual(exercise(shared, 'left'), exercise(None, 'left'))
            self.compare([(0, 'end'), (1, 'end')])
            # The first pose cannot be shared if only one of its rays was funded.
            capped = D._ComponentOwnerCache(budget)
            self.addCleanup(capped.close)
            exercise(capped, 'left')
            self.assertFalse(capped.poses)

    def pose_query(self, shared, *, prime=None, pose=True):
        edge = self.constraints['left']
        with D.B._Arena(self.budget()) as arena:
            arena._component_ray_cache = D._ComponentRayCache(arena, _shared=shared)
            if prime is not None:
                for ray in edge['rays']:
                    D._ray_box(D._load_vec(ray['direction']), D._load_vec(ray['angular_velocity_rad_s']),
                               prime, prime, 4, arena)
            if pose:
                return D._component_point_pose('left', edge, Q(1), 4, arena), arena.work_units

    def test_declined_owner_ray_preserves_later_work(self):
        # Leave room for the smaller pose but one byte too little for both rays.
        sizing = D._ComponentOwnerCache(self.budget())
        self.addCleanup(sizing.close)
        self.pose_query(sizing, prime=Q(1), pose=False)
        shared = D._ComponentOwnerCache(self.budget(sizing.reserved_bytes - 1))
        self.addCleanup(shared.close)
        expected = self.pose_query(None)
        self.assertEqual(self.pose_query(shared), expected)
        self.assertEqual(len(shared.rays), 1)
        self.pose_query(shared, prime=Q(1))
        self.assertEqual(self.pose_query(shared), expected)

    def test_full_local_ray_table_preserves_later_work(self):
        shared = D._ComponentOwnerCache(self.budget())
        self.addCleanup(shared.close)
        with patch.object(D._ComponentRayCache, 'MAX_ENTRIES', 2):
            self.pose_query(shared, prime=Q(1), pose=False)
            self.assertEqual(len(shared.rays), 2)
            # Time 2 fills the local table before the time 1 owner hits.
            self.assertEqual(self.pose_query(shared, prime=Q(2)), self.pose_query(None, prime=Q(2)))
            self.assertEqual(self.pose_query(shared), self.pose_query(None))

    def test_funded_ray_keys(self):
        budget = self.budget()
        shared = D._ComponentOwnerCache(budget)
        self.addCleanup(shared.close)
        for names in [('left',), ('right', 'second')]:
            with D.B._Arena(budget) as arena:
                arena._component_ray_cache = D._ComponentRayCache(arena, _shared=shared)
                for name in names:
                    edge = self.constraints['left' if name == 'second' else name]
                    D._component_point_pose(name, edge, Q(1), 4, arena)
        self.assertEqual(len(shared.poses), 3)
        for _, _, deps, _ in shared.poses.values():
            self.assertEqual(len(deps), 2)
            for dep in deps:
                # Equal but distinct keys retain unfunded rational vectors.
                self.assertIs(dep, shared.rays[dep][0])

    def test_planes_are_worked_out_once_or_not_kept(self):
        ray = self.constraints['left']['rays'][0]
        across = dict(ray, direction=[_q(1), _q(0), _q(0)], angular_velocity_rad_s=[_q(Q(1, 7)), _q(0), _q(0)])
        cuts = dict(snapshot=self.constraints['snapshot'], bent=dict(kind='moving-ray-edge', rays=[ray, across]),
                    turning=dict(kind='rotated-normal', normal=[_q(1), _q(0), _q(0)],
                                 angular_velocity_rad_s=ray['angular_velocity_rad_s']),
                    beside=dict(kind='fixed-plane', normal=[_q(1), _q(0), _q(0)], offset=_q(1)))

        def candidates(shared):
            with D.B._Arena(self.budget()) as arena:
                return list(C._plane_candidates([(name, 1) for name in cuts], cuts, Q(1), arena, shared)), arena.work_units

        expected = candidates(None)
        self.assertEqual({name for name, *_ in expected[0]}, {'snapshot', 'turning'})
        shared, full = D._ComponentOwnerCache(self.budget()), D._ComponentOwnerCache(self.budget(1024))
        self.addCleanup(shared.close)
        for owner in (shared, full):
            self.assertEqual(candidates(owner), expected)
        self.assertEqual({name for name, cut in shared.planes.items() if cut[2] is None}, {'bent', 'beside'})
        with patch.object(D, '_rigid_plane_path', side_effect=AssertionError('worked out again')):
            self.assertEqual(candidates(shared), expected)
        for name, cut in cuts.items():
            path = D._rigid_plane_path(cut)
            self.assertEqual((shared.plane_path(name, cut), full.plane_path(name, cut)), (path, path))
        # Without room nothing is kept, booked or refused.
        self.assertEqual((full.planes, full.budget.peak_reserved_bytes, full.budget.statistics()['refusals']), ({}, 0, 0))

    def test_changed_constraint_bypasses_shared_pose(self):
        budget = self.budget()
        original = D._constraint_pose

        def shifted(*args, **kwargs):
            normal, error, offset = original(*args, **kwargs)
            return normal, error, offset + Q(1, 4)

        with ComponentVolumeQueries(self.support, budget=budget, _reuse_poses=True) as queries:
            before = self.measure(queries, 2)
            with patch.object(D, '_constraint_pose', shifted):
                after = self.measure(queries, 2)
                self.assertEqual(after, self.fresh(2))
                self.assertNotEqual(before, after)
        self.assertEqual(budget.reserved_bytes, 0)

    def test_retained_failure_owns_input_and_cache(self):
        budget = self.budget()
        try:
            with ComponentVolumeQueries(self.support, budget=budget, _reuse_poses=True) as queries:
                self.measure(queries, 0)
                queries.measure(_ident('absent'), endpoint='end', max_width_m3=Q(2), max_leaves=16)
        except V.VolumeError as exc:
            self.assertIn('unknown physical support component', str(exc))
            categories = budget.statistics()['categories']
            for category in (self.category, 'component-volume-decoded-input'):
                self.assertGreater(categories[category], 0)
        else:
            self.fail('missing component was accepted')
        gc.collect()
        self.assertEqual(budget.reserved_bytes, 0)

    def test_worker_baseline_pressure_and_leak(self):
        order = (2, 0, 1, 0)
        requests = [CP.request_for(self.support, self.ids[i], 'end', _q(1), Q(2), 16) for i in order]
        inputs = {self.support.support_id: self.support._json}
        expected = [self.fresh(i)[0] for i in order]

        def batch(ledger, items, cutoff=None):
            observed = dict(peak=0, body=0)
            answers = CP.component_answers(items, inputs, lambda: ledger, 1 << 20, observed, batch_seconds=cutoff)
            self.assertEqual(observed['peak'], ledger.peak_reserved_bytes)
            self.assertGreater(ledger.statistics()['category_peaks'][self.category], 0)
            return answers

        ledger = self.budget()
        self.assertEqual(batch(ledger, requests), expected)
        # A zero target still completes one query. Equality at the cutoff returns the untouched suffix.
        with patch.object(CP.time, 'perf_counter', return_value=0.0):
            self.assertEqual(batch(ledger, requests, 0.0), expected[:1] + ['returned'] * 3)
        self.assertEqual(ledger.reserved_bytes, 0)
        plain = self.budget()
        with D._defer_worker_measure_id():
            with ComponentVolumeQueries(self.support, budget=plain) as queries:
                queries.measure(self.ids[0], endpoint='end', max_width_m3=Q(2), max_leaves=16,
                                positive_witness=True)
        tight = self.budget(8192 + len(self.support._json) + plain.peak_reserved_bytes + 1)

        case = self

        class PressureRequests(list):
            def __iter__(self):
                yield self[0]
                case.assertGreater(tight.statistics()['categories'][case.category], 0)
                yield self[1]
                case.assertEqual(tight.statistics()['refusals'], 1)
                case.assertEqual(tight.statistics()['categories'].get(case.category, 0), 0)
                yield from self[2:]

        self.assertEqual(batch(tight, PressureRequests(requests)), expected)
        self.assertEqual(tight.statistics()['refusals'], 1)
        self.assertEqual(tight.reserved_bytes, 0)

        with ExitStack() as leak:
            class Requests(list):
                def __iter__(self):
                    yield self[0]
                    leak.enter_context(ledger.reserve(1))
                    yield from self[1:]

            self.assertEqual(batch(ledger, Requests(requests), 0.0), expected[:1] + ['declined'] * 3)
            self.assertEqual(ledger.reserved_bytes, 1)
        self.assertEqual(ledger.reserved_bytes, 0)


class DifferentialMeshSupportReuseTests(unittest.TestCase):
    def setUp(self):
        self.budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        self.scope = create_retained_scope(self.budget, process_epoch="mesh7a-r3-test")
        self.body, self.support_row = _make_partition_data(self.budget)
        self.native = D._issue(D.DifferentialSupport, self.support_row, self.budget)
        self.view = PA.pack_partition_v2(
            self.body, iter([self.support_row]),
            expected_partition_id=D._record_hash(self.body),
            scope=self.scope,
        )

    def tearDown(self):
        del self.native
        self.view.close()
        gc.collect()
        self.scope.close()
        gc.collect()
        self.assertEqual(self.budget.reserved_bytes, 0, self.budget.statistics())

    def test_opening_takes_each_hash_and_length_from_the_record(self):
        with patch.object(RV.CompactRecord, "_renderer", side_effect=AssertionError("support written out")), \
                patch.object(PA.PartitionBodyRef, "identity", side_effect=AssertionError("body hashed")):
            view = PA.pack_partition_v2(self.body, iter([self.support_row]), scope=self.scope,
                                        expected_partition_id=D._record_hash(self.body))
        try:
            with view.support(0) as support:
                found = support.identity()
            saved = view.support_identity(view.support_id(0))
            self.assertEqual((saved.sha256, saved.canonical_bytes), (found.sha256, found.canonical_bytes))
            with view.root() as body:
                self.assertEqual(body._sealed_body_length, body.identity().canonical_bytes)
                self.assertEqual(body.identity().sha256, view.partition_id)
        finally:
            view.close()

    def test_support_json_bytes_uses_v2_index_and_native_fallback(self):
        v2_supports = SimpleNamespace(view=self.view)
        self.assertEqual(H._support_json_bytes(v2_supports), len(self.native._json))
        self.assertEqual(H._support_json_bytes((self.native,)), len(self.native._json))

    def test_raw_mesh_pose_and_compact_witness_parity(self):
        row = self.native.record()
        c0 = row["components"][0]["logical_cell_id"]
        c1 = row["components"][1]["logical_cell_id"]
        booked = {c0: Q(1, 4), c1: Q(0)}

        posed_text = D._mesh_posed_support_data(
            self.native, row, endpoint="end", booked=booked, budget=self.budget, _raw=False,
        )
        posed_raw = D._mesh_posed_support_data(
            self.native, row, endpoint="end", booked=booked, budget=self.budget, _raw=True,
        )
        self.assertEqual(set(posed_raw["constraints"]), {"edge", "plane_z"})
        self.assertEqual(set(posed_text["constraints"]), set(posed_raw["constraints"]))
        for name, item_raw in posed_raw["constraints"].items():
            self.assertIs(type(item_raw), tuple)
            item_txt = posed_text["constraints"][name]
            self.assertEqual(item_raw[0], tuple(D.W._decode(v) for v in item_txt["normal"]))
            self.assertEqual(item_raw[1], D.W._decode(item_txt["error_euclidean"]))
            self.assertEqual(item_raw[2], D.W._decode(item_txt["offset"]))

        box = V.CartesianCell.from_record(row["voxel"], budget=self.budget)
        layer = V.RadialLayer(*(D.W._decode(row["radial_layer"][k]) for k in ("radius_m", "top_depth_m", "bottom_depth_m")), budget=self.budget)
        point = [_q(Q(1, 2)), _q(Q(1, 2)), _q(Q(1, 2))]
        w_text = H._compact_witness(box, point, row["components"][0], posed_text, layer)
        w_raw = H._compact_witness(box, point, row["components"][0], posed_raw, layer)
        self.assertEqual(w_text, w_raw)

    def test_component_volume_queries_reuses_given_record_and_clears_reference(self):
        row = self.native.record()
        c0 = row["components"][0]["logical_cell_id"]

        plain_budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        with ComponentVolumeQueries(self.native, budget=plain_budget) as plain:
            expected = plain.measure(c0, endpoint="end", max_width_m3=Q(1, 100), max_leaves=64)
        expected_id, expected_json = expected.measure_id, expected._json
        del expected
        self.assertGreater(plain_budget.statistics()["category_peaks"].get("component-volume-decoder", 0), 0)
        self.assertEqual(plain_budget.reserved_bytes, 0)

        reused_budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        with patch.object(D.DifferentialSupport, "record", side_effect=AssertionError("must not re-decode")):
            with ComponentVolumeQueries(self.native, budget=reused_budget, _record=row) as reused:
                self.assertIs(reused._given, row)
                actual = reused.measure(c0, endpoint="end", max_width_m3=Q(1, 100), max_leaves=64)
                self.assertIsNone(reused._given)
        self.assertEqual(actual.measure_id, expected_id)
        self.assertEqual(actual._json, expected_json)
        del actual
        self.assertEqual(reused_budget.statistics()["category_peaks"].get("component-volume-decoder", 0), 0)
        self.assertEqual(reused_budget.reserved_bytes, 0)

    def test_component_volume_queries_uses_the_given_layer_and_box(self):
        row = self.native.record()
        asks = [(part["logical_cell_id"], endpoint) for part in row["components"] for endpoint in ("start", "end")]
        ask = dict(max_width_m3=Q(1, 100), max_leaves=64)
        with ComponentVolumeQueries(self.native, budget=self.budget) as plain:
            expected = [plain.measure(key, endpoint=endpoint, **ask)._json for key, endpoint in asks]
        box = V.CartesianCell.from_record(row["voxel"], budget=self.budget)
        layer = V.RadialLayer(*(D.W._decode(row["radial_layer"][k]) for k in ("radius_m", "top_depth_m", "bottom_depth_m")), budget=self.budget)
        with patch.object(V.CartesianCell, "from_record", side_effect=AssertionError("must not restore the box again")):
            with ComponentVolumeQueries(self.native, budget=self.budget, _record=row, _geometry=(layer, box)) as given:
                actual = [given.measure(key, endpoint=endpoint, **ask)._json for key, endpoint in asks]
        self.assertEqual(actual, expected)
        self.assertIsNone(given._geometry)

    def test_materialise_support_presets_support_id_without_rehashing(self):
        from atlas_tectonics._private.integration.geometry import partition_native_patch as PNP

        before = self.budget.reserved_bytes
        sup = PNP.materialise_support(self.view, 0)
        expected_id = sha256(sup._json).hexdigest()
        self.assertEqual(sup._support_id, expected_id)
        with patch.object(D.hashlib, "sha256", side_effect=AssertionError("must not re-hash")):
            self.assertEqual(sup.support_id, expected_id)
        del sup
        self.assertEqual(self.budget.reserved_bytes, before)


if __name__ == "__main__":
    unittest.main()
