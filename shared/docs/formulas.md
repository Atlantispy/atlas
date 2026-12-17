# `atlas_shared.formulas`

Small formulas that more than one module computes: angles between directions on a sphere,
exact 3-vector products and edge-pose certification, and exact pair counting for spatial queries.

## Public names

[`graph_order.py`](../src/atlas_shared/formulas/graph_order.py) supplies `dissect_edge_order(node_weights, edge_weights, *, check=None)`. Supply non-negative node weights and positive weights for unique pairs `u < v` joining positive-weight nodes. The result lists each edge once, placing separator edges after the two partitions. The optional callback can interrupt the traversal.

[`sphere.py`](../src/atlas_shared/formulas/sphere.py): binary64 spherical angles and Cartesian components

- `angle_scalar`: unsigned minor-arc angle between two directions.
- `angle_scalar_from_chords`: the same with the difference and sum vectors already computed.
- `angle_array`, `angle_array_from_chords`: many angles, broadcasting over leading dimensions.
- `angle_driving_cross`: keeps the driving moment's refusal of an improper arc.
- `angle_family_cross`: keeps the Voronoi edge's choice of construction at 120 degrees.
- `angle_ring_sampling_cross`: keeps the arc lengths used to count and place ring samples.
- `lonlat_cartesian`: longitude and latitude in radians to Cartesian, with the caller's trigonometry.

[`geometry_pose.py`](../src/atlas_shared/formulas/geometry_pose.py): exact standard-library helpers

- `vec3_dot`, `vec3_cross`: exact dot and cross products of 3-vectors.
- `pose_edge_cross_normal_error`: uncertified cross normal and conservative L1 product error for two ray boxes.
- `certify_axial_edge_pose`: certify the fixed axial orientation of a coaxial moving edge, or return `None`.
- `canonical_set_sha256`: SHA-256 of sorted distinct encoded items, optionally memoised by key.

[`counting.py`](../src/atlas_shared/formulas/counting.py)

- `PairQueryCounter(contiguous=False)`: counts components and token pairs `sum m*(m+1)//2`.

## Callers

- The heat solver's `region_order` assigns six degrees of freedom per interior face, combines repeated pairs and expands each ordered edge back into the original face ordinals.
- [`driving.py`](../../tectonics/src/atlas_tectonics/integration/coupling/driving.py) and
  [`strength.py`](../../tectonics/src/atlas_tectonics/integration/coupling/strength.py) use the sphere angles.
- [`differential_geometry.py`](../../tectonics/src/atlas_tectonics/integration/geometry/differential_geometry.py)
  uses `geometry_pose` and `PairQueryCounter`.

## Invariants and limits

- Each `*_cross` and `*_from_chords` variant exists to reproduce one caller's established
  binary64 result; use the plain `angle_scalar` or `angle_array` unless you must match one of them.
- The compiled `_geometry_native._angle` twin stays for Numba callers (see the
  [index](../../docs/SHARED_ENGINEERING.md)).
- `geometry_pose` uses the standard library only and is exact for exact operands. Certification
  needs strict separation from zero with no epsilon; otherwise `certify_axial_edge_pose` returns
  `None` rather than an uncertified answer.
