"""Focused unit tests for single-support wall screen decoding and cache isolation."""
from collections import deque
from fractions import Fraction as Q
import gc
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
else:
    from ..fixtures.differential_fixtures import ident as _ident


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


def _make_rolling_walls(budget, *, screen_bytes=8 << 20, screen_units=65536, batch_seconds=20.0):
    policy = SEL.InterfaceParallelPolicy(
        mode="auto",
        minimum_seconds=0.0,
        workers=2,
        lookahead=16,
        minimum_samples=1,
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
            self._seed_class(rolling, components, boxes, k0, row0, row0["components"][0], 2, 0, mean_s=0.01)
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

                # 447 more undecided walls (511 total < 512): still stays enabled.
                rolling.offer(window64 * 6 + window64[:63])
                self.assertEqual(rolling.report["screen"]["screened"], 511)
                self.assertFalse(rolling.report["screen"]["off"])

                # Crossing 512 cumulative screened walls with seconds >= saved disables screening.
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


if __name__ == "__main__":
    unittest.main()
