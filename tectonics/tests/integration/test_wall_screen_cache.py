"""Focused unit tests for single-support wall screen decoding and cache isolation."""
from collections import deque
from contextlib import ExitStack
from fractions import Fraction as Q
import gc
from itertools import count
import sys
from types import SimpleNamespace
import unittest
from unittest import mock
import weakref

from atlas_shared.execution import budgets as R
from atlas_tectonics.integration.coupling import routing_views as RV
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.parallel import dispatch as D
from atlas_tectonics.integration.parallel import profile as PF
from atlas_tectonics.integration.parallel import selection as SEL
from atlas_tectonics._private.codecs import partition_tables as P
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.integration.geometry import partition_adapter as PA
from atlas_tectonics._private.integration.geometry import partition_routing_patch as RP

if __package__ == 'integration':
    from fixtures.differential_fixtures import ident as _ident
    from integration.test_schedule_parent_reasons import _HandbackSession
else:
    from ..fixtures.differential_fixtures import ident as _ident
    from .test_schedule_parent_reasons import _HandbackSession


def _q(val):
    val = Q(val)
    return [hex(val.numerator), hex(val.denominator)]


def _make_partition_data(budget, count=3):
    omega = [_q(0), _q(0), _q(1)]
    ray_a = dict(direction=[_q(1), _q(0), _q(0)], angular_velocity_rad_s=omega, prior_rotations=[])
    ray_b = dict(direction=[_q(0), _q(1), _q(0)], angular_velocity_rad_s=omega, prior_rotations=[])
    constraints = {
        "edge": dict(kind="moving-ray-edge", rays=[ray_a, ray_b]),
        "plane_z": dict(kind="fixed-plane", normal=[_q(0), _q(0), _q(1)], offset=_q(0)),
    }
    box = V.CartesianCell((0, 0, 0), (1, 1, 1), budget=budget)
    layer = V.RadialLayer(2, 0, 2, budget=budget)
    box_rec, layer_rec = box.record(), layer.record()
    del box, layer

    supports = []
    for i in range(count):
        supports.append(dict(
            schema=P.SUPPORT,
            interval_id=_ident("interval"),
            kind="inherited",
            plate_id="plate:A",
            source_key=["patch", i],
            radial_layer=layer_rec,
            voxel=box_rec,
            exclusion_ids=[],
            exclusion_cells=[],
            material_angular_velocity_rad_s=omega,
            constraints=constraints,
            components=[dict(
                logical_cell_id=_ident(f"cell{i}"),
                partition_path=["inherited", i, [1, -1]],
                owner_ray_ids=["vertex:a", "fan:b"],
                constraints=[["edge", 1], ["plane_z", 1]],
                parent_cell_id=_ident(f"parent{i}"),
                start_identity="same",
            )],
            max_components=1000,
            work_units=123,
            start_time_s=_q(0),
            end_time_s=_q(1),
            duration_s=_q(1),
            coverage="synthetic",
            grid_id=_ident("grid"),
            voxel_index=[i, 0, 0],
            radial_band=0,
            chart=_ident("chart"),
            source_chart_id=_ident("chart"),
        ))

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
        component_keys=[["patch", i] for i in range(count)],
        component_registry=None,
        grid_id=_ident("grid"),
        grid_lines=[[_q(i) for i in range(count + 1)], [_q(0), _q(1)], [_q(0), _q(1)]],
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
        support_ids=[G._record_hash(r) for r in supports],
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
        identity_start_cells=[dict(parent_cell_id=_ident(f"parent{i}"), cell_id=_ident(f"cell{i}")) for i in range(count)],
        start_remap="synthetic",
    )
    return body, supports


def _make_rolling_walls(budget, *, screen_bytes=8 << 20, screen_units=65536, batch_seconds=20.0, minimum_samples=1):
    policy = SEL.InterfaceParallelPolicy(
        mode="auto",
        minimum_seconds=0.0,
        workers=2,
        lookahead=16,
        minimum_samples=minimum_samples,
        benefit_ratio=1.0,
        screen_bytes=screen_bytes,
        screen_units=screen_units,
        use_exact=False,
        batch_seconds=batch_seconds,
        batch_jobs=8,
        horizon=64,
    )
    store = PF.open_store(None)[0]
    code = "a" * 64
    record = PF.current_binding(budget, code=code, family="wall")
    parent = SimpleNamespace(
        policy=policy,
        budget=budget,
        store=store,
        code=code,
        leaves=8,
        bucket=0,
        width_text=G._qtext(G.W._q(Q(1, 1000))),
        admitted=True,
        observer=SimpleNamespace(instrumented=False, session=None),
        decision={"binding": dict(record, timing_changed=False)},
        shared_session=None,
    )
    rolling = SEL._RollingWalls(parent)
    components = {}
    boxes = {}
    rolling.bind(components, boxes)
    return rolling, parent, components, boxes


class WallScreenCacheTests(unittest.TestCase):
    def setUp(self):
        G._ROTATION_TABLE.clear()
        self.budget = R.WorkBudget(128 << 20, max_predicate_work_units=1 << 30)
        self.scope = create_retained_scope(self.budget, process_epoch="wall-screen-cache-test")
        self.body, self.supports = _make_partition_data(self.budget, count=3)
        # Two further exact-zero cases. The rotating cone stays wholly on the
        # positive side of x=0, but its independent outer planes leave a gap.
        outer, cone = self.supports[1:]
        outer["components"][0]["constraints"] = [["plane_z", -1]]
        cone["voxel"] = V.CartesianCell((0, -1, -1), (1, 1, 1), budget=self.budget).record()
        motion = cone["material_angular_velocity_rad_s"] = [_q(0), _q(0), _q(Q(1, 64))]
        rays = [dict(direction=list(map(_q, vector)), angular_velocity_rad_s=motion, prior_rotations=[])
                for vector in ((1, 1, 1), (1, 2, 1), (1, 1, 2))]
        cone["constraints"] = {str(j): dict(kind="moving-ray-edge", rays=[ray, rays[(j+1) % 3]])
                               for j, ray in enumerate(rays)}
        cone["components"][0]["constraints"] = [[name, 1] for name in cone["constraints"]]
        self.body["support_ids"] = list(map(G._record_hash, self.supports))
        self.view = PA.pack_partition_v2(
            self.body, iter(self.supports),
            expected_partition_id=G._record_hash(self.body),
            scope=self.scope,
        )
        self.natives = [G._issue(G.DifferentialSupport, row, self.budget) for row in self.supports]
        self.handles = []
        for i in range(3):
            sid = self.view.support_id(i)
            ref = self.view.support(i)
            enc_len = self.view._index.value[2][i].canonical_bytes
            cap = RV._decoded_json_capacity(self.natives[i]._json)
            self.handles.append(RP.retain_compact_ref(ref, sid, self.budget, encoded_size=enc_len, decoded_capacity=cap))
        with G._support_lock:
            G._support_records = type(G._support_records)(lambda: G._support_records_cap_bytes, ("support",))

    def tearDown(self):
        del self.handles, self.natives
        self.view.close()
        gc.collect()
        self.scope.close()
        gc.collect()
        self.assertEqual(self.budget.reserved_bytes, 0, self.budget.statistics())

    def _seed_class(self, rolling, components, boxes, key, row, part, axis, end, mean_s=0.05):
        components[key] = (None, row, part)
        at = tuple(row["voxel_index"])
        boxes[at] = V.CartesianCell((at[0], 0, 0), (at[0] + 1, 1, 1), budget=self.budget)
        label = rolling._label(key, axis, end)
        rolling.rows[label] = [0, 5, deque([mean_s] * 5, maxlen=PF.MAX_SAMPLES)]
        return label

    def test_the_cone_proof_starts_after_the_outer_one_lets_go(self):
        owner, ask = G._WallBoxOwner(self.budget), dict(max_width_m3=Q(1, 100), max_leaves=64, budget=self.budget)
        self.addCleanup(owner.close)
        wall = lambda **options: G.enclose_component_wall(self.natives[2], _ident("cell2"), 0, 0, **ask, **options)._json
        expected = wall()
        self.assertIn(b'"whole-interval-ray-cone-zero-area"', expected)
        cone = G._wall_cone_zero_measure

        def pressed(*args, **options):
            (*_, clips), = owner._faces.values()
            self.assertTrue(clips)
            free = self.budget.available_bytes+owner._retained_bytes-owner.HEADROOM_BYTES+1
            with self.budget.reserve(free, category="other"):
                proof = cone(*args, **options)          # sheds what the outer proof kept
                self.assertEqual((owner._faces, owner._retained_bytes), ({}, 0))
                self.assertEqual(sys.getrefcount(clips), 2)     # this name and the call: nothing unbooked is still held
            return proof
        self.assertEqual(wall(_box_owner=owner), expected)
        with mock.patch.object(G, "_wall_cone_zero_measure", side_effect=pressed) as cones:
            self.assertEqual(wall(_box_owner=owner), expected)
        cones.assert_called_once()

    def test_decided_carry_matches_issued_wall_and_progress(self):
        rolling, parent, components, boxes = _make_rolling_walls(self.budget)
        owner = G._WallBoxOwner(self.budget)
        screen = rolling.report["screen"]
        options = dict(max_width_m3=G.W._decode(parent.width_text), max_leaves=parent.leaves,
                       budget=self.budget, _box_owner=owner)
        try:
            for i, method in enumerate((None, "whole-interval-outer-face-zero-area",
                                        "whole-interval-ray-cone-zero-area")):
                axis = 2 if i == 0 else 0
                row = self.supports[i]
                part = row["components"][0]
                key = part["logical_cell_id"]
                label = self._seed_class(rolling, components, boxes, key, row, part, axis, 0)
                for support in (self.natives[i], self.handles[i]):
                    for warm in (False, True):
                        if not warm:
                            owner._reset()
                            rolling._clear_screen()
                        args = support, key, axis, 0
                        job = support, key, axis, dict(end=0)
                        self.assertEqual(rolling._screen(rolling.schedule, job, label), "decided")
                        self.assertEqual(screen["outstanding"], 1)
                        before = screen["consumed"]
                        with mock.patch.object(G, "_GEOMETRY_PROGRESS") as progress:
                            actual = RP.exterior_wall(*args, _screened=rolling.screen_consumer, **options)
                            calls = list(progress.mock_calls)
                            progress.reset_mock()
                            with mock.patch.object(G, "_wall_verdict_key", side_effect=AssertionError):
                                expected = RP.exterior_wall(*args, _screened=rolling.screen_consumer, **options)
                            self.assertEqual(calls, progress.mock_calls)
                        self.assertEqual(screen["consumed"], before+1)
                        self.assertEqual(actual._json, expected._json)
                        self.assertEqual(actual.measure_id, expected.measure_id)
                        record = actual.record()
                        if method is None:
                            self.assertIn("exact_zero_normal_flux", record)
                        else:
                            self.assertEqual(record["exact_zero_wall_measure"]["method"], method)
            self.assertIsNone(rolling.screen_consumer)
            self.assertEqual(screen["stored"], screen["consumed"])
        finally:
            rolling.close()
            owner.close()

    def test_screen_key_and_non_decisions(self):
        row = self.supports[0]
        huge = Q(1 << 9999, 3)
        args = ("ab", row, "c", 0, 1, huge, 8, (-huge, Q(0), Q(1)), huge)
        key = G._wall_verdict_key(*args)
        self.assertEqual(len(key), 32)
        self.assertNotEqual(key, G._wall_verdict_key("a", row, "bc", *args[3:]))
        with mock.patch.object(G, "canonical_json", side_effect=ValueError):
            self.assertIsNone(G._wall_verdict_key(*args))
        logical = row["components"][0]["logical_cell_id"]
        carry = []
        request = D._wall_request(self.handles[0], logical, 0, dict(end=0), Q(1), 8)
        self.assertEqual(D.WallParallelSession._screen(
            None, self.handles[0], None, request, scratch_bytes=8 << 20,
            scratch_units=65536, _carry_out=carry), "integrator")
        self.assertEqual(carry, [])
        with mock.patch.object(G, "_wall_verdict_key", return_value=None):
            result = G.enclose_component_wall(self.natives[0], logical, 2, 0,
                budget=self.budget, max_width_m3=1, max_leaves=8, _screened=self.fail)
            self.assertIn("exact_zero_normal_flux", result.record())
        G.enclose_component_wall(self.natives[0], logical, 2, 0, normal_polynomial={},
            budget=self.budget, max_width_m3=1, max_leaves=8, _screened=self.fail)

    def test_carry_lease_and_consumption_credit(self):
        rolling, _, _, _ = _make_rolling_walls(self.budget)
        report = rolling.report["screen"]
        stats = rolling._class_screen["x"] = [1, 0.0]
        store = rolling._screen_verdicts
        key = b"x"*32
        payload = b'{"method":"test"}'
        args = self.budget, "x", key, False, payload, 12, 1024, 0.125
        start = self.budget.reserved_bytes
        try:
            store.store(*args)
            store.store(*args)
            self.assertEqual(self.budget.reserved_bytes-start, 512+len(payload))
            self.assertIsNone(rolling.take_screened(b"other"))
            for size, units in ((1023, 12), (1024, 11), (1024, 12)):
                with G.B._Arena(R.WorkBudget(size, max_predicate_work_units=units)) as arena:
                    self.assertEqual(stats[1], 0.0)
                    replay = G._replay_wall_prefix(arena, rolling.take_screened(key))
                    self.assertEqual(arena.work_units, 0 if replay is None else 12)
                self.assertEqual(arena.resource.reserved_bytes, 0)
                store.store(*args)
            self.assertEqual(stats[1], 0.125)
            with mock.patch.object(SEL, "MAX_SCREEN_VERDICT_BYTES", 512):
                store.store(self.budget, "x", b"y"*32, *args[3:])
            self.assertEqual(report["outstanding"], 1)
        finally:
            rolling.close()
        self.assertEqual(self.budget.reserved_bytes, start)
        self.assertEqual(stats[1], 0.125)
        self.assertEqual([report[k] for k in ("stored", "consumed", "headroom_fallback", "overwritten",
                                             "cleared_unused", "cap_declined", "outstanding")],
                         [5, 1, 2, 1, 1, 1, 0])

    def test_decoded_capacity_none_miss_refused_cached_vs_parent_kept_hit(self):
        rolling, parent, components, boxes = _make_rolling_walls(self.budget)
        try:
            row0 = self.supports[0]
            k0 = row0["components"][0]["logical_cell_id"]
            by_id = RP.retain_compact_by_id(self.view, self.view.support_id(0))
            self.assertIsNone(by_id.decoded_capacity)
            req0 = D._wall_request(by_id, k0, 2, dict(end=0), G.W._decode(parent.width_text), parent.leaves)

            with mock.patch.object(D, "compact_screen_bytes", side_effect=AssertionError("must not read on decoded_capacity=None miss")):
                out1 = D.WallParallelSession._screen(
                    None, by_id, None, req0,
                    scratch_bytes=8 << 20, scratch_units=65536, _cache=rolling._screen_cache,
                )
                out2 = D.WallParallelSession._screen(
                    None, by_id, None, req0,
                    scratch_bytes=8 << 20, scratch_units=65536, _cache=rolling._screen_cache,
                )
            self.assertEqual((out1, out2), ("refused", "refused"))
            self.assertIsNotNone(rolling._screen_cache[0])
            self.assertIsNone(rolling._screen_cache[0][2])

            _, memory_key = RP._verified_v2_ref(by_id._ref, by_id._resource, by_id.support_id, by_id.encoded_size, marked=False)
            self.assertIsNotNone(memory_key)
            object.__setattr__(self.natives[0], "_v2_memo_key", memory_key)
            G._support_cache_put(self.natives[0], self.natives[0].record())
            cache_hit = [None]
            with mock.patch.object(D, "compact_screen_bytes", side_effect=AssertionError("must not read on parent-kept hit")):
                out_hit = D.WallParallelSession._screen(
                    None, by_id, None, req0,
                    scratch_bytes=8 << 20, scratch_units=65536, _cache=cache_hit,
                )
            self.assertEqual(out_hit, "decided")
            self.assertIsNotNone(cache_hit[0][2])
            del by_id
        finally:
            with G._support_lock:
                G._support_records = type(G._support_records)(lambda: G._support_records_cap_bytes, ("support",))
            rolling.close()
            del boxes

    def test_tight_budget_supports_counter_and_legacy_max_scalar(self):
        rolling, parent, components, boxes = _make_rolling_walls(self.budget)
        try:
            row0 = self.supports[0]
            k0 = row0["components"][0]["logical_cell_id"]
            self._seed_class(rolling, components, boxes, k0, row0, row0["components"][0], 2, 0, mean_s=0.5)

            mock_revoker = mock.Mock()
            self.budget._revoker = mock_revoker
            try:
                with self.budget.reserve(self.budget.available_bytes - 4096, category="test-tight-parent"):
                    rolling.offer([
                        dict(key=k0, support=self.handles[0], axis=2, end=0, query=True),
                        dict(key=k0, support=self.handles[0], axis=2, end=0, query=True),
                    ])
                self.assertEqual(mock_revoker.revoke.call_count, 0)
                self.assertEqual(rolling.report["screen"]["supports"], 0)
                self.assertIsNone(rolling._screen_cache[0])

                rolling.report["screen"]["off"] = False
                rolling.offer([
                    dict(key=k0, support=self.handles[0], axis=2, end=0, query=True),
                    dict(key=k0, support=self.handles[0], axis=2, end=0, query=True),
                ])
                self.assertEqual(rolling.report["screen"]["supports"], 1)
                self.assertEqual(rolling.report["screen"]["decided"], 2)
                self.assertEqual(mock_revoker.revoke.call_count, 0)

                rolling._screen_cache[0] = None
                metadata, arrays = P.pack_partition(
                    self.body, self.supports,
                    expected_partition_id=G._record_hash(self.body), budget=self.budget,
                )
                legacy_view = P.CompactPartition(
                    metadata, arrays, expected_partition_id=G._record_hash(self.body), budget=self.budget,
                )
                try:
                    legacy_view._max_scalar = 1 << 20
                    legacy_handle = RP.retain_compact_ref(
                        legacy_view.support(0), legacy_view.support_id(0), self.budget,
                        encoded_size=self.handles[0].encoded_size, decoded_capacity=self.handles[0].decoded_capacity,
                    )
                    req0 = D._wall_request(legacy_handle, k0, 2, dict(end=0), G.W._decode(parent.width_text), parent.leaves)
                    with self.budget.reserve(self.budget.available_bytes - (1536 << 10), category="test-legacy-short"):
                        out_short = D.WallParallelSession._screen(
                            None, legacy_handle, None, req0,
                            scratch_bytes=8 << 20, scratch_units=65536, _cache=rolling._screen_cache,
                        )
                    self.assertEqual(out_short, "refused")
                    self.assertEqual(mock_revoker.revoke.call_count, 0)
                    self.assertIsNone(rolling._screen_cache[0])

                    needed = 131072 + 2 * (1 << 20) + legacy_handle.encoded_size
                    with self.budget.reserve(self.budget.available_bytes - needed, category="test-legacy-fit"):
                        out_fit = D.WallParallelSession._screen(
                            None, legacy_handle, None, req0,
                            scratch_bytes=8 << 20, scratch_units=65536, _cache=rolling._screen_cache,
                        )
                    self.assertEqual(out_fit, "decided")
                    self.assertEqual(mock_revoker.revoke.call_count, 0)
                    del legacy_handle
                finally:
                    del legacy_view, metadata, arrays
            finally:
                self.budget._revoker = None
        finally:
            rolling.close()
            del boxes

    def test_support_records_non_eviction_and_drop_before_next(self):
        rolling, parent, components, boxes = _make_rolling_walls(self.budget)
        try:
            for i in (0, 1):
                row = self.supports[i]
                self._seed_class(rolling, components, boxes, row["components"][0]["logical_cell_id"], row, row["components"][0], 2, 0, mean_s=0.5)
            k0 = self.supports[0]["components"][0]["logical_cell_id"]
            k1 = self.supports[1]["components"][0]["logical_cell_id"]

            with G._support_lock:
                G._support_records = type(G._support_records)(lambda: 20000, ("support",))
                G._support_records.put("support", ("v2-memory-proven", "parent"), ("x" * 10000, {}))
                before_order = list(G._support_records._order.keys())

            class _TrackedDict(dict):
                pass
            orig_decode = D._screen_decode
            decoded_refs = []

            def spy_decode(support, scratch_bytes):
                if len(decoded_refs) == 1:
                    gc.collect()
                    self.assertIsNone(decoded_refs[0]())
                kept, size = orig_decode(support, scratch_bytes)
                if kept is not None:
                    tracked = _TrackedDict(kept[0])
                    decoded_refs.append(weakref.ref(tracked))
                    kept = (tracked, kept[1])
                return kept, size

            D._screen_decode = spy_decode
            try:
                rolling.offer([
                    dict(key=k0, support=self.handles[0], axis=2, end=0, query=True),
                    dict(key=k1, support=self.handles[1], axis=2, end=0, query=True),
                ])
            finally:
                D._screen_decode = orig_decode

            self.assertEqual(len(decoded_refs), 2)
            self.assertEqual(rolling.report["screen"]["supports"], 2)
            with G._support_lock:
                self.assertEqual(list(G._support_records._order.keys()), before_order)
                self.assertIsNotNone(G._support_records.get("support", ("v2-memory-proven", "parent")))
        finally:
            with G._support_lock:
                G._support_records = type(G._support_records)(lambda: G._support_records_cap_bytes, ("support",))
            rolling.close()
            del boxes

    def test_screen_off_survives_noisy_64_window_and_disables_after_512_net_negative(self):
        rolling, parent, components, boxes = _make_rolling_walls(self.budget)
        try:
            row0 = self.supports[0]
            k0 = row0["components"][0]["logical_cell_id"]
            self._seed_class(rolling, components, boxes, k0, row0, row0["components"][0], 2, 0, mean_s=0.0015)
            ticks = [0.0]
            screen_calls = [0]

            def fake_perf():
                ticks[0] += 0.002
                return ticks[0]

            def fake_integrator(*args, **kwargs):
                screen_calls[0] += 1
                return "integrator"

            with mock.patch.object(SEL, "perf_counter", side_effect=fake_perf), \
                 mock.patch.object(D.WallParallelSession, "_screen", side_effect=fake_integrator):
                window64 = [dict(key=k0, support=self.handles[0], axis=2, end=0, query=True) for _ in range(64)]
                rolling.offer(window64)
                self.assertEqual(rolling.report["screen"]["screened"], 64)
                self.assertFalse(rolling.report["screen"]["off"])

                # 447 more undecided walls, each found to cost less than its screen (511 total < 512): still enabled.
                rolling.offer(window64 * 6 + window64[:63])
                self.assertEqual(rolling.report["screen"]["screened"], 511)
                self.assertFalse(rolling.report["screen"]["off"])

                # At 512 screened walls, a class that has cost more than it found stops.
                rolling.offer(window64[:1])
                self.assertEqual(rolling.report["screen"]["screened"], 512)
                self.assertGreater(rolling.report["screen"]["seconds"], rolling.report["screen"]["saved"])
                self.assertTrue(rolling.report["screen"]["off"])
                self.assertIsNone(rolling._screen_cache[0])

                calls_at_disable = screen_calls[0]
                rolling.offer(window64[:8])
                self.assertEqual(screen_calls[0], calls_at_disable)
                self._seed_class(rolling, components, boxes, k0, row0, row0["components"][0], 1, 0)
                rolling.offer([dict(window64[0], axis=1)])
                self.assertEqual(screen_calls[0], calls_at_disable+1)
                self.assertFalse(rolling.report["screen"]["off"])
                self.assertTrue(rolling.schedule.ahead[-1][7])
        finally:
            rolling.close()
            del boxes
            gc.collect()

        # Net-positive cumulative screening stays enabled past 512 screened walls.
        rolling_pos, _, components_pos, boxes_pos = _make_rolling_walls(self.budget)
        try:
            row0 = self.supports[0]
            k0 = row0["components"][0]["logical_cell_id"]
            self._seed_class(rolling_pos, components_pos, boxes_pos, k0, row0, row0["components"][0], 2, 0, mean_s=0.5)
            ticks = [0.0]

            def fast_perf():
                ticks[0] += 0.0005
                return ticks[0]

            with mock.patch.object(SEL, "perf_counter", side_effect=fast_perf), \
                 mock.patch.object(D.WallParallelSession, "_screen", side_effect=lambda *a, **k: "decided"):
                window64 = [dict(key=k0, support=self.handles[0], axis=2, end=0, query=True) for _ in range(64)]
                rolling_pos.offer(window64 * 8)
            self.assertEqual(rolling_pos.report["screen"]["screened"], 512)
            self.assertGreater(rolling_pos.report["screen"]["saved"], rolling_pos.report["screen"]["seconds"])
            self.assertFalse(rolling_pos.report["screen"]["off"])
        finally:
            rolling_pos.close()
            del boxes_pos
            gc.collect()

    def test_wall_screen_unwind_does_not_leak_box_owner_bytes(self):
        # M2: MemoryLimitError / PredicateWorkLimitError during _enclose_component_wall_resolved
        # never leaks _WallBoxOwner retained bytes or leaves half-prepared held[4].
        row0 = self.supports[0]
        k0 = row0["components"][0]["logical_cell_id"]
        req0 = D._wall_request(self.handles[0], k0, 2, dict(end=0), G.W._decode(G._qtext(G.W._q(Q(1, 1000)))), 8)
        cache = [None]
        seen_owners = []
        orig_owner_cls = G._WallBoxOwner

        def spy_owner(*args, **kwargs):
            owner = orig_owner_cls(*args, **kwargs)
            seen_owners.append(owner)
            return owner

        def fail_after_admit(support_id, record, component, layer, cell, logical_cell_id, axis, end, *,
                             _box_owner=None, **kwargs):
            _box_owner.cone_graph(support_id, logical_cell_id, record['constraints'], component['constraints'], Q(1))
            assert _box_owner._retained_bytes > 0
            raise R.MemoryLimitError('synthetic memory limit during screen')

        try:
            with mock.patch.object(G, "_WallBoxOwner", side_effect=spy_owner), \
                 mock.patch.object(G, "_enclose_component_wall_resolved", side_effect=fail_after_admit):
                out1 = D.WallParallelSession._screen(
                    None, self.handles[0], None, req0,
                    scratch_bytes=16 << 20, scratch_units=65536, _cache=cache,
                )
            self.assertEqual(out1, "refused")
            self.assertIsNotNone(cache[0])
            self.assertIsNone(cache[0][4])
            self.assertEqual(len(seen_owners), 1)
            self.assertEqual(seen_owners[0]._retained_bytes, 0)
            self.assertIsNone(seen_owners[0]._budget)

            # First wall succeeds -> populates held[4]; second wall fails with PredicateWorkLimitError.
            def succeed_after_admit(support_id, record, component, layer, cell, logical_cell_id, axis, end, *,
                                    _box_owner=None, **kwargs):
                _box_owner.cone_graph(support_id, logical_cell_id, record['constraints'], component['constraints'], Q(1))
                return {'method': 'synthetic'}

            with mock.patch.object(G, "_enclose_component_wall_resolved", side_effect=succeed_after_admit):
                out_ok = D.WallParallelSession._screen(
                    None, self.handles[0], None, req0,
                    scratch_bytes=16 << 20, scratch_units=65536, _cache=cache,
                )
            self.assertEqual(out_ok, "decided")
            prepared = cache[0][4]
            self.assertIsNotNone(prepared)
            self.assertGreater(prepared.owner._retained_bytes, 0)
            self.assertEqual(prepared.budget.reserved_bytes, prepared.owner._retained_bytes)

            def fail_pred_after_admit(*args, **kwargs):
                raise R.PredicateWorkLimitError(10, 'synthetic-predicate-limit')

            with mock.patch.object(G, "_enclose_component_wall_resolved", side_effect=fail_pred_after_admit):
                out_pred = D.WallParallelSession._screen(
                    None, self.handles[0], None, req0,
                    scratch_bytes=16 << 20, scratch_units=65536, _cache=cache,
                )
            self.assertEqual(out_pred, "refused")
            self.assertEqual(prepared.owner._retained_bytes, 0)
            self.assertEqual(prepared.budget.reserved_bytes, 0)
        finally:
            D.WallParallelSession.clear_screen(cache)


class WallConstraintBoxTests(unittest.TestCase):
    """Walls share each constraint's whole-interval box, within a support and between supports."""

    def setUp(self):
        G._ROTATION_TABLE.clear()
        self.addCleanup(G._ROTATION_TABLE.clear)
        self.budget = R.WorkBudget(64 << 20, max_predicate_work_units=1 << 30)
        self.owner = G._WallBoxOwner(self.budget)
        self.addCleanup(self.assertEqual, 0, self.budget.reserved_bytes)
        self.addCleanup(self.owner.close)

    def _box(self, constraints, name, duration=Q(1), support_id="a", owner=None):
        with G.B._Arena(self.budget) as arena, G.B._ChildArena(arena) as scratch:
            box = (G._constraint_boxes(constraints[name], Q(0), duration, 0, scratch) if owner is None else
                   owner.constraint_boxes(support_id, constraints, name, duration, scratch))
            return box, arena.work_units

    def test_each_kind_is_evaluated_once_per_duration(self):
        spin = [_q(0), _q(Q(1, 9)), _q(Q(1, 7))]
        ray = dict(direction=[_q(1), _q(2), _q(3)], angular_velocity_rad_s=spin, prior_rotations=[])
        turned = dict(ray, prior_rotations=[dict(angular_velocity_rad_s=spin[::-1], duration_s=_q(Q(1, 3)))])
        normal = dict(kind="rotated-normal", normal=[_q(1), _q(0), _q(2)], angular_velocity_rad_s=spin)
        constraints = {
            "plane": dict(kind="fixed-plane", normal=[_q(0), _q(1), _q(1)], offset=_q(Q(1, 5))),
            "normal": normal,
            "edge": dict(kind="moving-ray-edge", rays=[ray, turned]),
            "snapshot": dict(kind="snapshot-rotated", snapshot_offset_s=_q(Q(1, 2)), constraint=normal,
                             angular_velocity_rad_s=spin),
        }
        keys = (("a", Q(1)), ("a", Q(2)), ("b", Q(2)))
        expected = {(name, duration): self._box(constraints, name, duration) for name in constraints for _, duration in keys}
        with mock.patch.object(G, "_constraint_boxes", wraps=G._constraint_boxes) as evaluated:
            for support_id, duration in keys:       # only a new duration starts again
                evaluated.reset_mock()
                for name in (*constraints, *constraints):
                    self.assertEqual(self._box(constraints, name, duration, support_id, self.owner),
                                     expected[name, duration])
                self.assertEqual(evaluated.call_count, 0 if support_id == "b" else len(constraints))

    def test_another_support_reuses_content_not_names(self):
        spin, other = ([_q(0), _q(Q(1, 9)), _q(Q(1, 7))], [_q(Q(1, 5)), _q(0), _q(Q(1, 8))])
        turns = [dict(angular_velocity_rad_s=rate, duration_s=_q(Q(1, 3))) for rate in (spin, other)]
        ray = dict(direction=[_q(1), _q(2), _q(3)], angular_velocity_rad_s=spin, prior_rotations=turns)
        back = dict(ray, prior_rotations=turns[::-1])
        normal = dict(kind="rotated-normal", normal=[_q(1), _q(0), _q(2)], angular_velocity_rad_s=spin)
        snapshot = dict(kind="snapshot-rotated", snapshot_offset_s=_q(Q(1, 2)), constraint=normal, angular_velocity_rad_s=spin)
        variants = [dict(kind="moving-ray-edge", rays=rays) for rays in ([ray, back], [back, ray], [ray, ray])]
        variants += [normal, dict(normal, angular_velocity_rad_s=other), snapshot, dict(snapshot, snapshot_offset_s=_q(Q(1, 3)))]
        expected = [self._box({"n": literal}, "n") for literal in variants]
        with mock.patch.object(G, "_constraint_boxes", wraps=G._constraint_boxes) as evaluated:
            for renamed in ("n", "m"):      # one name for every constraint, then another
                self.assertEqual([self._box({renamed: literal}, renamed, support_id=(renamed, j), owner=self.owner)
                                  for j, literal in enumerate(variants)], expected)
                self.assertEqual(evaluated.call_count, len(variants))

    def test_a_refused_evaluation_keeps_nothing(self):
        constraints = {"normal": dict(kind="rotated-normal", normal=[_q(1), _q(0), _q(2)],
                                      angular_velocity_rad_s=[_q(0), _q(Q(1, 9)), _q(Q(1, 7))])}
        with mock.patch.object(G, "_rotation_boxes", side_effect=R.PredicateWorkLimitError(10, "synthetic")):
            with self.assertRaises(R.PredicateWorkLimitError):
                self._box(constraints, "normal", owner=self.owner)
        self.assertEqual((G._ROTATION_TABLE.tables["wall_cbox"], self.owner._boxes), ({}, {}))
        expected = self._box(constraints, "normal", owner=self.owner)
        small = R.WorkBudget(64 << 20, max_predicate_work_units=expected[1]-1)      # a kept box is charged in full
        owner = G._WallBoxOwner(small)
        with self.assertRaises(R.PredicateWorkLimitError), G.B._Arena(small) as arena, G.B._ChildArena(arena) as scratch:
            owner.constraint_boxes("b", constraints, "normal", Q(1), scratch)
        self.assertEqual((owner._boxes, small.reserved_bytes), ({}, 0))

    def test_a_box_is_not_kept_without_free_memory(self):
        constraints = {"normal": dict(kind="rotated-normal", normal=[_q(1), _q(0), _q(2)],
                                      angular_velocity_rad_s=[_q(0), _q(Q(1, 9)), _q(Q(1, 7))])}
        expected = self._box(constraints, "normal")
        self.assertEqual(self._box(constraints, "normal", owner=self.owner), expected)
        self.assertGreater(self.owner._retained_bytes, 0)
        with (self.budget.reserve(self.budget.available_bytes-G._WallBoxOwner.HEADROOM_BYTES+1, category="other"),
              mock.patch.object(G, "ROTATION_TABLE_CAP_BYTES", 0),      # or the shared table would answer
              mock.patch.object(G, "_constraint_boxes", wraps=G._constraint_boxes) as evaluated):
            for _ in range(2):
                self.assertEqual(self._box(constraints, "normal", owner=self.owner), expected)
                self.assertEqual(self.owner._retained_bytes, 0)
            self.assertEqual(evaluated.call_count, 2)

    def test_edges_sharing_a_ray_fit_the_same_budget(self):
        rays = [dict(direction=list(map(_q, vector)), angular_velocity_rad_s=[_q(0), _q(0), _q(Q(1, 64))], prior_rotations=[])
                for vector in ((1, 1, 1), (1, 2, 1), (1, 1, 2))]
        constraints = {str(j): dict(kind="moving-ray-edge", rays=[ray, rays[(j+1) % 3]]) for j, ray in enumerate(rays)}

        def face(size, shared):
            budget = R.WorkBudget(size, max_predicate_work_units=1 << 30)
            owner = G._WallBoxOwner(budget)
            try:
                with G.B._Arena(budget) as arena, G.B._ChildArena(arena) as scratch:
                    return [owner.constraint_boxes("a", constraints, name, Q(1), scratch) if shared else
                            G._constraint_boxes(constraints[name], Q(0), Q(1), 0, scratch)
                            for name in constraints], arena.work_units
            finally:
                owner.close()
                self.assertEqual(budget.reserved_bytes, 0)

        low, high = 0, 1 << 20
        while high-low > 1:     # the smallest budget one face's edges fit in
            size = (low+high)//2
            try:
                face(size, False)
            except R.MemoryLimitError:
                low = size
            else:
                high = size
        expected = face(high, False)
        for warm in ((), *constraints):     # a kept edge no longer leaves its rays for the next one
            G._ROTATION_TABLE.clear()
            for name in warm:
                self._box(constraints, name, owner=self.owner)
            self.owner.close()
            self.assertEqual(face(high, True), expected)

    def _proofs(self):
        """Every (component, face) pair of a cell whose faces the shell or the constraints empty, or leave open."""
        spin = [_q(0), _q(Q(1, 9)), _q(Q(1, 7))]
        plane = lambda offset: dict(kind="fixed-plane", normal=[_q(0), _q(1), _q(0)], offset=_q(offset))
        self.record = dict(constraints=dict(
            loose=plane(-1), wide=plane(-2), half=plane(Q(1, 2)), beyond=plane(2),
            turning=dict(kind="rotated-normal", normal=[_q(1), _q(2), _q(3)], angular_velocity_rad_s=spin)))
        self.components = [dict(constraints=constraints) for constraints in (
            [("loose", 1), ("half", 1), ("beyond", 1)],
            [("wide", 1), ("half", 1), ("turning", 1)],     # another way to the polygon that half cuts
            [("half", -1), ("turning", 1), ("half", 1)],
            [("turning", 1)], [])]
        cell = V.CartesianCell((Q(1, 3),)*3, (1, 1, 1), budget=self.budget)
        self.layer = V.RadialLayer(Q(3, 2), 0, Q(3, 4), budget=self.budget)
        return [(component, lambda axis=axis, end=end: G.W._face(cell, axis, end))
                for component in self.components for axis in range(3) for end in (0, 1)]

    def _prove(self, component, face, owner=None, budget=None, support_id="a", layer=None):
        with G.B._Arena(budget or self.budget) as arena:
            proof = G._wall_outer_zero_measure(self.record, component, layer or self.layer, face(), Q(1), arena,
                                               _box_owner=owner, support_id=support_id)
            return proof, arena.work_units

    def test_each_face_and_clip_is_worked_out_once_per_support(self):
        proofs = self._proofs()
        expected = [self._prove(*proof) for proof in proofs]
        self.assertEqual({proof is None for proof, _ in expected}, {True, False})
        for support_id in "ab":
            with mock.patch.object(G.W, "_radial_planes_pair", wraps=G.W._radial_planes_pair) as shells, \
                    mock.patch.object(G, "_boxed_constraint_lines", wraps=G._boxed_constraint_lines) as lines:
                self.assertEqual([self._prove(*proof, self.owner, support_id=support_id) for proof in proofs], expected)
                self.assertEqual(shells.call_count, 6)
                steps = [step for face in self.owner._faces.values() for step in face[3].items()]
                self.assertTrue(all(key[0] == id(kept[0]) for key, kept in steps))      # or its id could be used again
                self.assertEqual(lines.call_count, len(steps))
                self.assertLess(len(steps), sum(proof["angular_literals_examined"] if proof else len(component["constraints"])
                                                for (proof, _), (component, _) in zip(expected, proofs, strict=True)))
                self.assertEqual([self._prove(*proof, self.owner, support_id=support_id) for proof in proofs], expected)
                self.assertEqual((shells.call_count, lines.call_count), (6, len(steps)))
        far = V.RadialLayer(Q(1, 4), 0, Q(1, 8), budget=self.budget)
        empty = [self._prove(*proof, layer=far) for proof in proofs]
        self.assertTrue(all(proof["angular_literals_examined"] == 0 for proof, _ in empty))
        self.assertEqual([self._prove(*proof, self.owner, support_id="c", layer=far) for proof in proofs*2], empty*2)

    def test_face_clips_stay_booked_and_optional(self):
        proofs = self._proofs()
        expected = [self._prove(*proof) for proof in proofs]
        for limit in (0, 3000, 12000, 40000):       # room for no face, one face, some clips, more of them
            with mock.patch.object(G._WallBoxOwner, "MAX_BYTES", limit):
                self.assertEqual([self._prove(*proof, self.owner, support_id=limit) for proof in proofs], expected)
                self.assertLessEqual(self.owner._retained_bytes, limit)
        small = R.WorkBudget(6 << 20, max_predicate_work_units=1 << 30)     # less than the headroom
        owner = G._WallBoxOwner(small)
        self.assertEqual([self._prove(*proof, owner, small) for proof in proofs], expected)
        self.assertEqual((owner._faces, small.reserved_bytes), ({}, 0))

        # Memory runs short partway through a proof: what it is using stays booked, and the next proof sheds it.
        self._prove(*proofs[0], self.owner, support_id="short")
        boxes, short = G._constraint_boxes, ExitStack()

        def fill():
            free = self.budget.available_bytes+self.owner._retained_bytes-G._WallBoxOwner.HEADROOM_BYTES+1
            if free > 0:
                short.enter_context(self.budget.reserve(free, category="other"))

        def pressed(*args):
            fill()
            self.assertTrue(self.owner._faces and self.owner._retained_bytes)
            return boxes(*args)
        with short:
            with (mock.patch.object(G, "ROTATION_TABLE_CAP_BYTES", 0),      # so that every clip evaluates its boxes
                  mock.patch.object(G, "_constraint_boxes", side_effect=pressed) as evaluated):
                self.assertEqual(self._prove(*proofs[6], self.owner, support_id="short"), expected[6])
            self.assertGreater(evaluated.call_count, 1)
            fill()
            self.assertEqual(self._prove(*proofs[6], self.owner, support_id="short"), expected[6])
            self.assertEqual((self.owner._faces, self.owner._retained_bytes), ({}, 0))

    def test_a_replaced_wall_function_sees_every_call(self):
        proofs = self._proofs()
        expected = [self._prove(*proof, self.owner) for proof in proofs]       # kept clips the replacements must not use
        for module, name in ((G.W, "_clip2"), (G.W, "_line"), (G.W, "_integral"), (G.W, "_radial_planes"),
                             (G, "_boxed_constraint_line")):
            with self.subTest(name), mock.patch.object(module, name, wraps=getattr(module, name)) as replaced:
                self.assertEqual([self._prove(*proof) for proof in proofs], expected)
                calls = replaced.call_count
                self.assertGreater(calls, 0)
                self.assertEqual([self._prove(*proof, self.owner) for proof in proofs], expected)
                self.assertEqual(replaced.call_count, 2*calls)


class WaitingWallTests(unittest.TestCase):
    """Walls offered before their class had an estimate are screened once it has one."""

    def setUp(self):
        self.budget = R.WorkBudget(64 << 20, max_predicate_work_units=1 << 30)
        self.rolling = _make_rolling_walls(self.budget, minimum_samples=5)[0]
        self.schedule = self.rolling.schedule
        self.label = '["wall",8,0,%d]'.__mod__
        self.asked = []
        for patch in (mock.patch.object(self.rolling, "_label", side_effect=lambda key, axis, end: self.label(axis)),
                      mock.patch.object(self.rolling, "_shippable", return_value=True),
                      mock.patch.object(self.rolling, "_weigh", return_value=()),
                      mock.patch.object(D, "_wall_request", side_effect=lambda support, key, *rest: key),
                      mock.patch.object(D.WallParallelSession, "_screen", side_effect=self._screen)):
            patch.start()
            self.addCleanup(patch.stop)
        # The schedule holds these two by reference from its construction.
        self.schedule._shippable, self.schedule._weigh = self.rolling._shippable, self.rolling._weigh

    def tearDown(self):
        self.rolling.close()
        self.assertEqual(self.budget.reserved_bytes, 0)

    def _screen(self, _, support, session, key, **options):
        self.asked.append(key)
        return {"f": "integrator", "z": "decided", "r": "refused"}[key[0]]

    def _offer(self, *walls):
        """Walls named by what a screen says of them: (f)ull, (z)ero or (r)efused, with their class's axis."""
        self.rolling.offer([dict(key="%s%d" % (name, self.schedule.offered+at), support=object(), axis=axis, end=0, query=True)
                            for at, (name, axis) in enumerate(walls)])

    def _learn(self, axis, times=5, seconds=2.0, integrator=True):
        for _ in range(times):
            self.rolling._learn(self.label(axis), integrator, seconds)

    def _check_sight(self):
        waiting = [entry for entry in self.schedule.ahead if entry[2] is None]
        self.assertAlmostEqual(self.schedule._sight, sum(entry[5] for entry in waiting))
        self.assertEqual(self.schedule._free, len(waiting))

    def test_only_the_fifth_timed_calculation_queues_the_class(self):
        self._offer(*[("z", 0), ("z", 1)]*4)
        self._learn(0, times=9, integrator=False)
        self._learn(0, seconds=None)
        self._learn(0, times=4)
        self.assertEqual((self.asked, self.rolling._late), ([], []))
        self._learn(0, times=1)
        self.assertEqual(self.rolling._late, [6, 4, 2, 0])
        self._learn(0)
        self._learn(1)
        self.assertEqual(self.rolling._late, list(range(8))[::-1])      # both classes, nearest wall last
        self._offer(("z", 0))
        self.assertEqual((self.asked, len(self.rolling._late)), (["z8"], 8))     # a later wall is screened as offered

        known = _make_rolling_walls(self.budget, minimum_samples=5)[0]
        try:
            known.rows[self.label(0)] = [0, 5, deque([2.0]*5, maxlen=PF.MAX_SAMPLES)]
            known.schedule.offer(("job",), 0.0, self.label(0))
            known._learn(self.label(0), True, 2.0)
            self.assertEqual(known._late, [])
        finally:
            known.close()

    def test_each_step_looks_at_no_more_than_its_share_and_books_the_answers(self):
        cap = SEL.RESCREEN_PER_STEP
        self._offer(*[("z", 0), ("f", 0), ("r", 0)]*20)
        self._learn(0, times=5, integrator=False)       # half its walls are zero
        self._learn(0)
        self.schedule._again = again = (0, 0, 0, 0, 0, None)
        ahead = list(self.schedule.ahead)
        ahead[3][4] = 0.0, 0.0          # known exactly by now
        ahead[4][6] = True              # not for a worker
        self.rolling._look_again()
        self.assertEqual(len(self.rolling._late), 60-cap)
        self.assertEqual([int(key[1:]) for key in self.asked], [at for at in range(1, cap) if at not in (3, 4)])
        for at, entry in enumerate(ahead):
            screened = at < cap and at not in (0, 3, 4)
            self.assertEqual(entry[7], screened and at % 3 == 1)
            self.assertEqual(entry[4], (0.0, 0.0) if at == 3 or screened and at % 3 == 0 else None)
            self.assertEqual(entry[5], 2.0 if entry[7] else 0.0)
        self.assertIsNone(self.schedule._again)
        self._check_sight()

        # A zero wall alone gives the planner no new reason to plan.
        self.rolling._late, self.schedule._again = [33], again
        self.rolling._look_again()
        self.assertEqual((ahead[33][4], self.schedule._again), ((0.0, 0.0), again))
        self._check_sight()

    def test_passed_walls_and_a_class_that_stopped_screening_are_left(self):
        self._offer(*[("z", 0)]*6, *[("z", 1)]*2)
        self._learn(0)
        self._learn(1)
        for _ in range(3):
            self.schedule.reached()
        self.rolling._class_screen[self.label(0)] = [512, -1.0]
        self.rolling._look_again()
        self.assertEqual((self.asked, self.rolling._late), (["z6", "z7"], []))
        self._check_sight()

    def test_a_class_is_credited_with_the_full_walls_it_finds(self):
        # A quarter of the class is full at 3 ms, the scale is 2 and a look takes 4 ms: a found full wall is priced
        # at 6 ms, a zero wall saves the class average of 1.5 ms and a refused look earns nothing.
        self.schedule.scale = 2.0
        for axis, (name, credit) in enumerate((("f", 0.006), ("z", 0.0015), ("r", 0.0))):
            label, screen = self.label(axis), self.rolling.report["screen"]
            self.rolling.rows[label] = [15, 5, deque([0.003]*5, maxlen=PF.MAX_SAMPLES)]
            saved, looks = screen["saved"], len(self.asked)
            ticks = count(step=0.004)
            with self.subTest(name), mock.patch.object(SEL, "perf_counter", side_effect=lambda: next(ticks)):
                for at in range(513):
                    self.rolling._screen(self.schedule, (object(), "%s%d" % (name, at), axis, {}), label)
                stays = name == "f"
                self.assertEqual(len(self.asked)-looks, 513 if stays else 512)
                self.assertAlmostEqual(self.rolling._class_screen[label][1], (credit-0.004)*(513 if stays else 512))
                self.assertAlmostEqual(screen["saved"]-saved, 512*credit if name == "z" else 0.0)

    def test_a_waiting_full_wall_goes_to_a_worker(self):
        session = _HandbackSession()
        self.schedule._open = lambda: session
        self.schedule.minimum = 0.0
        self.schedule.worth = 0.0
        self._offer(*[("z", 0)]*8, ("f", 0), ("f", 0), *[("z", 0)]*6)
        with mock.patch.object(self.rolling, "_widen"):
            self.rolling.begin_wall()
            self.assertEqual(session.launched, [])
            self._learn(0)
            self.rolling.begin_wall()
        self.assertIsNone(self.schedule.stopped)
        sent = [job[1] for batch in session.launched for job in batch["jobs"]]
        self.assertEqual(sorted(sent), ["f8", "f9"])
        self.schedule.session = None

    def test_a_stop_or_an_error_leaves_nothing_waiting(self):
        self._offer(*[("z", 0)]*50)
        self._learn(0)
        with mock.patch.object(self.rolling, "_widen"), \
                mock.patch.object(self.schedule, "advance", side_effect=lambda: self.schedule._stop("ended", None)):
            self.rolling.begin_wall()
        self.assertEqual((len(self.asked), self.rolling._late), (SEL.RESCREEN_PER_STEP-1, []))
        self.schedule.offer(("job",), 0.0, self.label(1))
        self._learn(1)      # the parent still times its own walls after a stop
        self.assertEqual((self.rolling._expect(self.label(1))[0], self.rolling._late), (2.0, []))

        other = _make_rolling_walls(self.budget, minimum_samples=5)[0]
        try:
            other.schedule.offer(("job",), 0.0, "class")
            other.schedule.offer(("job",), 0.0, "class")
            other._late = [1]
            with mock.patch.object(other, "_screen", side_effect=ValueError("screen failed")), \
                    mock.patch.object(other, "_widen"):
                other.begin_wall()
            self.assertEqual((other.schedule.stopped, other._late), ("schedule error", []))
        finally:
            other.close()


class WallFrontierPinTests(unittest.TestCase):
    def test_a_timed_wall_stays_the_frontier_until_it_is_done(self):
        budget = R.WorkBudget(64 << 20, max_predicate_work_units=1 << 30)
        rolling = _make_rolling_walls(budget)[0]
        try:
            real, rolling.schedule = rolling.schedule, mock.Mock()
            order = rolling.schedule
            with mock.patch.object(rolling, "_widen"), mock.patch.object(rolling, "_label"), \
                    mock.patch.object(rolling, "_paid") as paid:
                order.attach_mock(paid, "paid")
                rolling.begin_wall()
                self.assertEqual([call[0] for call in order.mock_calls], ["advance"])
                rolling.wall("k", 0, 0, {}, 0.5)
                self.assertEqual([call[0] for call in order.mock_calls], ["advance", "reached", "paid"])
                order.reset_mock()
                rolling.begin_wall()
                rolling.begin_wall()        # the first wall never came back: it is counted before the next
                self.assertEqual([call[0] for call in order.mock_calls], ["advance", "reached", "advance"])
                order.reset_mock()
                rolling.schedule = real
                rolling.close()
                self.assertFalse(rolling._pinned)
                rolling.schedule, rolling.batch_target = order, None        # untimed: as before
                rolling.begin_wall()
                self.assertEqual([call[0] for call in order.mock_calls], ["reached", "advance"])
        finally:
            rolling.schedule = real
            rolling.close()
        self.assertEqual(budget.reserved_bytes, 0)


class WallWorkerBoxOwnerTests(unittest.TestCase):
    """Moving-wall batch workers reuse a per-batch _WallBoxOwner and drop it with the ledger."""
    setUp = WallScreenCacheTests.setUp
    tearDown = WallScreenCacheTests.tearDown

    def _run_batch(self, requests, *, batch_seconds=None, use_owner=True, on_after_call=None, clock=None):
        from contextlib import nullcontext
        from pathlib import Path
        import tempfile
        child_limits = dict(max_bytes=32 << 20, max_predicate_work_units=1 << 30)
        record = dict(child_budget=child_limits)
        if batch_seconds is not None:
            record['batch_seconds'] = batch_seconds
        inputs = {self.natives[i].support_id: self.natives[i]._json for i in (1, 2)}
        observed = dict(body=0.0, peak=0)
        ledgers, owners, events, raws, works = [], [], [], [], []
        orig_complete = D._bound_batch_complete
        orig_owner_cls = G._WallBoxOwner
        orig_call = D._call
        orig_arena = G.B._Arena

        def tracked_complete(rec, *, requests, run, _echo_binding):
            def tracked_run(new_ledger):
                def tracked_ledger():
                    ledger = new_ledger()
                    events.append(('open_ledger', len(ledgers)))
                    ledgers.append(ledger)
                    return ledger
                return run(tracked_ledger)
            return orig_complete(rec, requests=requests, run=tracked_run, _echo_binding=_echo_binding)

        def tracked_owner(*args, **kwargs):
            owner = orig_owner_cls(*args, **kwargs)
            events.append(('open_owner', len(owners)))
            owners.append(owner)
            return owner

        class _TrackedArena(orig_arena):
            def __exit__(self, *exc):
                works.append(self.work_units)
                return super().__exit__(*exc)

        def tracked_call(support, other, request, budget, *, screen_only=False, _box_owner=None):
            idx = len(raws)
            result = orig_call(
                support, other, request, budget, screen_only=screen_only,
                _box_owner=_box_owner if use_owner else None,
            )
            raws.append(result._json)
            if on_after_call is not None:
                on_after_call(idx, request, budget, _box_owner)
            return result

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(D, '_bound_batch_complete', tracked_complete), \
                mock.patch.object(G, '_WallBoxOwner', tracked_owner), \
                mock.patch.object(G.B, '_Arena', _TrackedArena), \
                mock.patch.object(D, '_call', tracked_call), \
                mock.patch.object(D.W, 'load_pose_memo', lambda path: None), \
                mock.patch.object(D.W, 'save_pose_memo', lambda path, held: None), \
                mock.patch.object(D.gc, 'collect', wraps=gc.collect) as gc_calls, \
                (mock.patch.object(D.time, 'perf_counter', clock) if clock is not None else nullcontext()):
            D._complete(Path(folder), b'{}', requests, inputs, record, observed, batch_seconds=batch_seconds)
            receipt = (Path(folder)/'result.json').read_bytes()
        return dict(
            receipt=receipt, raws=raws, works=works, observed=observed,
            ledgers=ledgers, owners=owners, events=events, gc_calls=gc_calls.call_count,
        )

    def _wall_req(self, idx, axis=0, end=0):
        key = self.supports[idx]['components'][0]['logical_cell_id']
        return D._wall_request(self.natives[idx], key, axis, dict(end=end), Q(1, 1000), 8)

    def test_same_support_reuse_without_spurious_gc_and_exact_parity(self):
        requests = [self._wall_req(2) for _ in range(4)]
        with mock.patch.object(G, '_constraint_boxes', wraps=G._constraint_boxes) as box_eval, \
                mock.patch.object(G, '_build_wall_cone_graph', wraps=G._build_wall_cone_graph) as cone_eval:
            base = self._run_batch(requests, use_owner=False)
            base_boxes, base_cones = box_eval.call_count, cone_eval.call_count
            box_eval.reset_mock()
            cone_eval.reset_mock()
            seen_retained = []
            cached = self._run_batch(
                requests, use_owner=True,
                on_after_call=lambda idx, req, budget, owner: seen_retained.append(owner._retained_bytes),
            )
            cached_boxes, cached_cones = box_eval.call_count, cone_eval.call_count
        self.assertGreater(base_boxes, 0)
        self.assertEqual(base_cones, 4)
        self.assertEqual(base_boxes, 4 * cached_boxes)
        self.assertEqual(cached_cones, 1)
        self.assertEqual(cached['gc_calls'], 0)
        self.assertTrue(all(size > 0 for size in seen_retained))
        self.assertEqual(cached['receipt'], base['receipt'])
        self.assertEqual(cached['raws'], base['raws'])
        self.assertEqual(cached['works'], base['works'])
        self.assertEqual(len(cached['owners']), 1)
        self.assertEqual(len(cached['ledgers']), 1)

    def test_real_non_cache_leak_still_triggers_gc_and_replaces_owner(self):
        requests = [self._wall_req(2), self._wall_req(2)]
        leaks = []

        def inject_leak(idx, req, budget, owner):
            if idx == 0:
                self.assertGreater(owner._retained_bytes, 0)
                lease = budget.reserve(1, category='test-non-cache-leak')
                lease.__enter__()
                leaks.append(lease)

        try:
            out = self._run_batch(requests, on_after_call=inject_leak)
            self.assertGreaterEqual(out['gc_calls'], 1)
            self.assertEqual(len(out['owners']), 2)
            self.assertEqual(len(out['ledgers']), 2)
            self.assertIsNot(out['owners'][0], out['owners'][1])
            self.assertIsNot(out['ledgers'][0], out['ledgers'][1])
            # Only the injected 1 B lease plus the spy-held owner bytes remain on ledger 0.
            self.assertEqual(out['ledgers'][0].reserved_bytes, 1 + out['owners'][0]._retained_bytes)
            self.assertEqual(out['ledgers'][1].reserved_bytes, out['owners'][1]._retained_bytes)
        finally:
            for lease in leaks:
                lease.__exit__(None, None, None)
        self.assertEqual(out['ledgers'][0].reserved_bytes, out['owners'][0]._retained_bytes)

    def test_exception_and_batch_seconds_exit_cleanly(self):
        class _Cancel(BaseException):
            pass

        requests = [self._wall_req(2), self._wall_req(2)]
        for label, make_error, is_value_error in (
            ('MemoryLimitError', lambda: R.MemoryLimitError('synthetic memory'), True),
            ('PredicateWorkLimitError', lambda: R.PredicateWorkLimitError(10, 'synthetic-work'), True),
            ('_Cancel', lambda: _Cancel('synthetic cancel'), False),
        ):
            with self.subTest(error=label):
                def fail_after_admit(idx, req, budget, owner, factory=make_error):
                    self.assertGreater(owner._retained_bytes, 0)
                    raise factory()

                if is_value_error:
                    out = self._run_batch(requests, on_after_call=fail_after_admit)
                    self.assertIn(b'"outcome":"declined"', out['receipt'])
                    self.assertEqual(len(out['owners']), 2)
                    self.assertIsNot(out['owners'][0], out['owners'][1])
                    self.assertIsNot(out['ledgers'][0], out['ledgers'][1])
                else:
                    captured = []

                    def capture_owner(idx, req, budget, owner, factory=make_error):
                        captured.append(weakref.ref(owner))
                        self.assertGreater(owner._retained_bytes, 0)
                        raise factory()

                    with self.assertRaises(_Cancel):
                        self._run_batch(requests, on_after_call=capture_owner)
                    gc.collect()
                    self.assertIsNone(captured[0]())

        with self.subTest(cutoff='batch_seconds'):
            ticks = [0.0]

            def advance():
                ticks[0] += 0.2
                return ticks[0]

            out = self._run_batch(requests, batch_seconds=0.1, clock=advance)
            self.assertEqual(len(out['raws']), 1)
            self.assertIn(b'"outcome":"returned"', out['receipt'])
            self.assertGreater(out['observed']['peak'], 0)
            self.assertEqual(len(out['owners']), 1)
            self.assertEqual(len(out['ledgers']), 1)

    def test_support_switch_replaces_owner_for_next_ledger(self):
        requests = [self._wall_req(1), self._wall_req(1), self._wall_req(2), self._wall_req(2)]
        with mock.patch.object(G, '_constraint_boxes', wraps=G._constraint_boxes) as box_eval, \
                mock.patch.object(G, '_build_wall_cone_graph', wraps=G._build_wall_cone_graph) as cone_eval:
            out = self._run_batch(requests)
            self.assertGreater(box_eval.call_count, 0)
            self.assertEqual(cone_eval.call_count, 1)
        self.assertEqual(out['gc_calls'], 0)
        self.assertEqual(len(out['owners']), 2)
        self.assertEqual(len(out['ledgers']), 2)
        self.assertIsNot(out['owners'][0], out['owners'][1])
        self.assertEqual(
            out['events'],
            [('open_ledger', 0), ('open_owner', 0), ('open_ledger', 1), ('open_owner', 1)],
        )


if __name__ == "__main__":
    unittest.main()
