"""Focused unit tests for differential mesh support-size, raw-pose and decoded-record reuse."""
from fractions import Fraction as Q
import gc
from hashlib import sha256
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from atlas_tectonics._private.codecs import partition_tables as P
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.integration.geometry import partition_adapter as PA
from atlas_shared.execution import budgets as R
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
