# Shared engineering index

Use this index to find an existing implementation before adding another. The links point to code in this checkout. Modules under `_private` support their owning implementation; their interfaces may change between releases.

Each `atlas_shared` subpackage has a page with its public names, callers and limits: [exact](../shared/docs/exact.md), [execution](../shared/docs/execution.md), [formulas](../shared/docs/formulas.md) and [machine](../shared/docs/machine.md).

For worker admission, read the machine limits before selecting a width. Use the scheduling helpers once the width is known. For a stored result, establish its reuse boundary first. [Cache identities and lifetime](../tectonics/docs/OPTIMISATION_REFERENCE.md#cache-contract)

## Examples from the code

- The [fresh interval driver](../tectonics/src/atlas_tectonics/_private/integration/fresh_interval_driver.py) passes its machine reading, policy and stage to `launch_width`.
- [Regional forcing](../tectonics/src/atlas_tectonics/regional/forcing.py) uses `angle_scalar_from_chords` when it already has the difference and sum vectors.
- The [queue](../tools/runs/runq.py) uses the shared machine monitor and resource gate for admission.

## Execution and resources

| Task | Implementation |
| --- | --- |
| Choose a worker count within a booking | [`launch_width`](../shared/src/atlas_shared/machine/resources_gate.py), [`step_down`](../shared/src/atlas_shared/machine/resources_gate.py) |
| Read and apply runtime settings before dispatch | [`load_settings`, `validate_settings`, `resolve_run_settings`](../shared/src/atlas_shared/execution/run_settings.py) |
| Choose jobs now or keep a rolling batch | [`schedule`](../shared/src/atlas_shared/execution/schedule.py), [`Schedule`](../shared/src/atlas_shared/execution/schedule.py); [`Schedule.wake`](../shared/src/atlas_shared/execution/schedule.py) re-plans on new timing evidence instead of sleeping out a backoff; `adoption == 0.0` prices mixed batches without `1/s` inflation, `hungry()` keeps `target` sight behind the last held batch, and timed hand-back spans pack forward and defer sub-threshold micro-batches while lookahead can grow |
| Record stages or sample available RAM | [`collect`](../shared/src/atlas_shared/execution/profiling.py), [`checkpoint`](../shared/src/atlas_shared/execution/profiling.py), [`reading`](../shared/src/atlas_shared/machine/resources_monitor.py) |
| Choose an exact arithmetic backend | [`select`](../shared/src/atlas_shared/exact/exact_arithmetic.py), [`_exact_runtime.py`](../tectonics/src/atlas_tectonics/_exact_runtime.py) |
| Read usable cores or available memory | [`machine_cores`](../shared/src/atlas_shared/machine/resources_monitor.py), [`free_memory`](../shared/src/atlas_shared/machine/resources_monitor.py) |
| Sample launch load or keep timing estimates | [`launch_load`](../shared/src/atlas_shared/machine/resources_monitor.py), [`Timings`](../shared/src/atlas_shared/machine/resources_monitor.py), [`use_store`](../shared/src/atlas_shared/machine/resources_monitor.py), [`save_store`](../shared/src/atlas_shared/machine/resources_monitor.py) |
| Resolve the configured core or memory policy | [`setting`](../shared/src/atlas_shared/machine/resources_gate.py), [`run_cores`](../shared/src/atlas_shared/machine/resources_gate.py), [`pool_ceiling`](../shared/src/atlas_shared/machine/resources_gate.py), [`start_need`](../shared/src/atlas_shared/machine/resources_gate.py), [`limits`](../shared/src/atlas_shared/machine/resources_gate.py) |
| Build a tectonics start gate | [`add_arguments`](../tectonics/src/atlas_tectonics/_private/integration/start_gate.py), [`admit`](../tectonics/src/atlas_tectonics/_private/integration/start_gate.py) |
| Drive the profiler or inspect its saved output | [`Recorder`](../shared/src/atlas_shared/execution/profiling.py), [`start_stacks`](../shared/src/atlas_shared/execution/profiling.py), [`report`](../shared/src/atlas_shared/execution/profiling.py) |
| Choose a saved profiling view | [`samples`](../shared/src/atlas_shared/execution/profile_reports.py), [`active`](../shared/src/atlas_shared/execution/profile_reports.py), [`check_share`](../shared/src/atlas_shared/execution/profile_reports.py), [`callers`](../shared/src/atlas_shared/execution/profile_reports.py) |
| Write journal events and timestamped diagnostics | [`open_run_log`, `RunLog`, `emit`](../shared/src/atlas_shared/execution/run_logging.py) |
| Key, lock, append or atomically write saved stage results | [`producer_save_key`](../shared/src/atlas_shared/execution/save_points.py), [`runtime_compat_digest`](../shared/src/atlas_shared/execution/save_points.py), [`DirectoryLock`](../shared/src/atlas_shared/execution/save_points.py), [`plain_path`](../shared/src/atlas_shared/execution/save_points.py), [`FramedLog`](../shared/src/atlas_shared/execution/save_points.py) (`read(verify=False)` on the handle that scanned the frame skips re-hashing; #91 Slice 4), [`atomic_write`](../shared/src/atlas_shared/execution/save_points.py), [`replace_with_retry`](../shared/src/atlas_shared/execution/save_points.py) |
| Record what each save costs (bytes on disk, seconds to write) | [`WriteCost`](../shared/src/atlas_shared/execution/save_points.py): one per save family; the writer passes the bytes it actually put on disk, framing and commit records included. Observations only. Used by completed queries, moving interfaces, heat saved faces and heat saved predictors; any new save point uses it. |
| Save a heat call's LOW and LOW+HIGH FINISH inputs for a restart | [`predictor_saves`](../tectonics/src/atlas_tectonics/_private/integration/heat/predictor_saves.py) (#91 Slice 2): named by the issued call's `call_id` alone (no runtime, build or hash-seed key); stored as plain JSON streamed a chunk at a time (`door.write_view`, with the guard read after each chunk) and committed whole (`save_points.atomic_write`); read back without re-hashing as declared metered steps (`process_meter.burst`: the text, then its parse booked from `issuer_resources.json_cost`); encoded with the heat door's [`_view`/`_decoded_view`](../tectonics/src/atlas_tectonics/_private/integration/heat/door.py) and booked with its per-view `view_text` (shared with `door._size`); the inverse-map allowance sized with [`physical_order.finish_bytes`](../tectonics/src/atlas_tectonics/_private/integration/heat/physical_order.py). Save-game model (dev238): no build or version key, the restart's selected save folder decides; a step whose heat calls were all restored is accepted by `iv1_chain.check_pool` through the receipt's own `f13_paths[*].predictor_saves.taken` record (no second ledger, no re-hash), with CHECK3 reader r6 (`tools/runs/check3_receiving_diagnostic_r6.py`). |
| Save and restore heat FINISH sub-phases (`correction`, `guard`, `issue`) | [`Saves.take_finish`, `Saves.save_finish`, `finish_held`](../tectonics/src/atlas_tectonics/_private/integration/heat/predictor_saves.py) and [`finish_kernel_owned`](../tectonics/src/atlas_tectonics/_private/integration/heat/finish_kernel_owned.py) (#91 Slice B): reuses `predictor_saves`'s shared `_read_json`/`_save_stream` (`SP.plain_path`, `SP.atomic_write`, `WriteCost`, two-step `METER.burst` + `issuer_resources.json_cost`, `ExitStack`, `meter.failed`, and `notes`) to commit `{key}.heat-finish-correction.json`, `{key}.heat-finish-guard.json` (closed domains), and `{key}.heat-finish.json` using `door` exact hex rationals, IEEE-754 hex floats, and streamed sealed JSON bytes. `forward_kernel._run` restores complete `issue` (`heat-finish.json`) before geometry/order prep or predictor loads/solves (`predictor_saves.taken` stays empty; `finish_taken` records `['issue']`), and `iv1_chain.check_pool` accepts restored `issue` alongside restored `low-high`. `correction` and `guard` omit `residual` and recompute it from fresh inputs on restore (`_recompute_residual`) so `issue` checks against the fresh ledger. |
| Choose an error base | [`AtlasError`](../shared/src/atlas_shared/errors.py), [`TectonicsError`](../tectonics/src/atlas_tectonics/_validation.py) |
| Check a run profile's `world` settings before creating a save or starting a run | [`validate_world_spec`, `is_seeded`](../shared/src/atlas_shared/execution/world_spec.py) |
| Generate and place a seeded world, refusing it before any mechanics, or preview it before binding a profile | [`seeded_physical_source`](../tectonics/src/atlas_tectonics/_private/regional/runtime_regional_source.py), [`world_preflight`](../tectonics/src/atlas_tectonics/_private/integration/world_preflight.py) |

## Implementation patterns

| Task | Implementation |
| --- | --- |
| Account for support workspace on fresh and restored transfer paths | [`_step_workspace`](../tectonics/src/atlas_tectonics/integration/transfer.py), [`reserve`](../shared/src/atlas_shared/execution/budgets.py), [`try_reserve`](../shared/src/atlas_shared/execution/budgets.py), [`reserve_budgets`](../shared/src/atlas_shared/execution/budgets.py), [`_admit_budgets`](../shared/src/atlas_shared/execution/budgets.py) |
| Reuse a point pose inside one component-volume query | [`differential_geometry.py`](../tectonics/src/atlas_tectonics/integration/geometry/differential_geometry.py), [`_Charges`](../tectonics/src/atlas_tectonics/integration/geometry/wall_measures.py), [`_replay`](../tectonics/src/atlas_tectonics/integration/geometry/differential_geometry.py), [`measure_leaf`](../tectonics/src/atlas_tectonics/integration/geometry/differential_geometry.py) |
| Carry a journal-local bytecode cache into child interpreters | [`worker_bootstrap.py`](../tectonics/src/atlas_tectonics/integration/parallel/worker_bootstrap.py) |
| Clip an ordered convex 2D polygon against a half-plane | [`_clip2`](../tectonics/src/atlas_tectonics/integration/geometry/wall_measures.py), [`_wall_leaf`](../tectonics/src/atlas_tectonics/integration/geometry/wall_measures.py), [`wall_measures.py`](../tectonics/src/atlas_tectonics/integration/geometry/wall_measures.py) |
| Project both exact radial shell cuts on one face | [`wall_measures.py`](../tectonics/src/atlas_tectonics/integration/geometry/wall_measures.py), [`_quadratic_radial_planes`](../tectonics/src/atlas_tectonics/integration/geometry/differential_geometry.py), [`_radial_planes_pair`](../tectonics/src/atlas_tectonics/integration/geometry/wall_measures.py) |
| Cube an exact-grid pressure jet or construct exact pressure bounds | [`pressure_coupling.py`](../tectonics/src/atlas_tectonics/integration/coupling/pressure_coupling.py), [`_over`](../tectonics/src/atlas_tectonics/mechanics/pressure_midpoint_values.py) |
| Offer and adopt funded work while the parent handles the rest | [`offer`](../shared/src/atlas_shared/execution/schedule.py), [`advance`](../shared/src/atlas_shared/execution/schedule.py), [`component_volume_auto.py`](../tectonics/src/atlas_tectonics/integration/geometry/component_volume_auto.py), [`endpoint_geometry_provider.py`](../tectonics/src/atlas_tectonics/_private/integration/geometry/endpoint_geometry_provider.py) |
| Orient one decoded normal per plain heat incidence | [`mimetic_heat.py`](../tectonics/src/atlas_tectonics/integration/heat/mimetic_heat.py), [`restored_binding.py`](../tectonics/src/atlas_tectonics/_private/integration/heat/restored_binding.py) |
| Publish ordered measurement-cache misses | [`storage.py`](../tectonics/src/atlas_tectonics/codecs/storage.py) |
| Derive runnable code from a pinned source file by exact text edits | [`read_source`, `replace_exact`, `function_text`](../tectonics/src/atlas_tectonics/_private/integration/heat/derived_source.py) |

## Tectonics budgets and execution

| Task | Implementation |
| --- | --- |
| Admit work against a byte ledger | [`WorkBudget`](../shared/src/atlas_shared/execution/budgets.py), [`reserve_budgets`](../shared/src/atlas_shared/execution/budgets.py), [`select_budget`](../tectonics/src/atlas_tectonics/integration/resources.py) |
| Keep leases charged while an escaping error holds their frame | [`_workspace`, `_preserve_workspace`, `_drop_preserved_workspaces`](../shared/src/atlas_shared/execution/budgets.py) |
| Own funded optional work that can be revoked | [`RevocableOwner`, `nodes_for`](../shared/src/atlas_shared/execution/owner.py) |
| Prevent a prepared operation from re-entering | [`_operation`](../tectonics/src/atlas_tectonics/integration/resources.py) |
| Keep a result or failed frame funded | [`_retain_result`](../tectonics/src/atlas_tectonics/integration/resources.py), [`_retain_failure`](../tectonics/src/atlas_tectonics/integration/resources.py) |
| Manage an owned charge or consumed stack | [`_retained_charge`](../tectonics/src/atlas_tectonics/integration/resources.py), [`_release_retained_charge`](../tectonics/src/atlas_tectonics/integration/resources.py), [`_close_consumed_stack`](../tectonics/src/atlas_tectonics/integration/resources.py) |
| Set up an arena or report its accounting | [`_arena_init`](../tectonics/src/atlas_tectonics/integration/resources.py), [`_budget_statistics`](../tectonics/src/atlas_tectonics/integration/resources.py) |
| Budget exact-integer scratch | [`_difference_bits`](../tectonics/src/atlas_tectonics/integration/resources.py), [`_integer_storage`](../tectonics/src/atlas_tectonics/integration/resources.py) |
| Implement copy hooks for an already immutable value | [`_immutable_copy`](../tectonics/src/atlas_tectonics/integration/resources.py), [`_immutable_deepcopy`](../tectonics/src/atlas_tectonics/integration/resources.py) |
| Poll for cancellation in the accepted input form | [`check_event`](../tectonics/src/atlas_tectonics/integration/resources.py), [`check_event_or_callable`](../tectonics/src/atlas_tectonics/integration/resources.py), [`_Cancellation`](../tectonics/src/atlas_tectonics/materials/constitutive_execution.py) |
| Carry source identity or decide result reuse | [`ExecutionContext`](../tectonics/src/atlas_tectonics/integration/reuse.py), [`CachePolicy`](../tectonics/src/atlas_tectonics/integration/reuse.py), [`ReuseController`](../tectonics/src/atlas_tectonics/integration/reuse.py) |
| Read an existing gate or wait for its publication | [`read_gate`](../tectonics/src/atlas_tectonics/_private/integration/geometry/reader_overlap_gate.py), [`wait_gate`](../tectonics/src/atlas_tectonics/_private/integration/geometry/reader_overlap_gate.py), [`admitted_before_gate`](../tectonics/src/atlas_tectonics/_private/integration/geometry/overlap_reader.py) |

## Storage, heat and recovery

| Task | Implementation |
| --- | --- |
| Open a completed-query store and record its stage counters | [`query_store_arguments`, `QueryStages`, `completed_queries`](../tectonics/src/atlas_tectonics/_private/integration/run_prepared_restart.py) |
| Store ordinary arrays or choose compression and chunking | [`ArrayStore`](../tectonics/src/atlas_tectonics/codecs/storage.py), [`storage_profile`](../tectonics/src/atlas_tectonics/codecs/storage.py) |
| Open a sealed interval or seal a candidate | [`open_catalog`](../tectonics/src/atlas_tectonics/_private/codecs/interval_store_set.py), [`seal`](../tectonics/src/atlas_tectonics/_private/codecs/interval_store_set.py) |
| Read catalogue metadata or publish a checked replacement | [`read_catalog`](../tectonics/src/atlas_tectonics/_private/codecs/interval_catalog.py), [`publish_catalog`](../tectonics/src/atlas_tectonics/_private/codecs/interval_catalog.py), [`relative_file`](../tectonics/src/atlas_tectonics/_private/codecs/interval_catalog.py) |
| Replace an existing file durably or move to a fresh name | [`durable_replace`](../shared/src/atlas_shared/execution/save_points.py), [`durable_move`](../shared/src/atlas_shared/execution/save_points.py), [`flush_file`](../shared/src/atlas_shared/execution/save_points.py) |
| Publish or traverse a segmented record | [`SegmentBackend`](../tectonics/src/atlas_tectonics/_private/codecs/segment_store.py), [`SegmentView`](../tectonics/src/atlas_tectonics/_private/codecs/segment_store.py) |
| Encode a whole record or build it incrementally | [`RecordCodec`](../tectonics/src/atlas_tectonics/_private/codecs/record_tables.py), [`RecordBuilder`](../tectonics/src/atlas_tectonics/_private/codecs/record_tables.py), [`StreamingRows`](../tectonics/src/atlas_tectonics/_private/codecs/record_tables.py) |
| Pack canonical JSON bytes into a compact record | [`compiled_record_codec.py`](../tectonics/src/atlas_tectonics/_private/codecs/compiled_record_codec.py) |
| Stream canonical JSON from a packed in-memory record | [`compiled_record_emitter.py`](../tectonics/src/atlas_tectonics/_private/codecs/compiled_record_emitter.py), [`mesh_tables.py`](../tectonics/src/atlas_tectonics/_private/codecs/mesh_tables.py) |
| Scan a canonical JSON byte stream for integer bit widths | [`compiled_width_scan.py`](../tectonics/src/atlas_tectonics/_private/integration/compiled_width_scan.py) |
| Decode an in-memory PartitionV2 support without rendering its bytes | [`partition_native_patch.py`](../tectonics/src/atlas_tectonics/_private/integration/geometry/partition_native_patch.py) |
| Serialise Numba disk-cache rebind, prewarm and load-only install | [`numba_cache.py`](../tectonics/src/atlas_tectonics/_private/numba_cache.py) |
| Carry or traverse a packed record | [`RecordRef`](../tectonics/src/atlas_tectonics/_private/codecs/record_views.py), [`CompactRecord`](../tectonics/src/atlas_tectonics/_private/codecs/record_views.py), [`iter_state_cells`](../tectonics/src/atlas_tectonics/_private/integration/geometry/spatial_indexed_patch.py), [`differential_pressure.py`](../tectonics/src/atlas_tectonics/integration/geometry/differential_pressure.py) |
| Bind historical file identity or classify a compact composite | [`_identity`](../tectonics/src/atlas_tectonics/_private/integration/historical_input_contract.py), [`is_compact`](../tectonics/src/atlas_tectonics/_private/integration/live_composite.py) |
| Capture an exact byte stream | [`write_capture`](../tectonics/src/atlas_tectonics/_private/codecs/capture_store.py), [`CaptureReader`](../tectonics/src/atlas_tectonics/_private/codecs/capture_store.py) |
| Fund heat blocks and total a caller inventory | [`total`](../tectonics/src/atlas_tectonics/_private/integration/heat/decimal_sparse_core.py) |
| Hold a sealed file or contain a Windows process tree | [`acquire`](../tectonics/src/atlas_tectonics/_private/integration/sealed_guard_set.py), [`GuardSet`](../tectonics/src/atlas_tectonics/_private/integration/sealed_guard_set.py), [`WindowsJob`](../tectonics/src/atlas_tectonics/_private/integration/windows_workload_job.py) |
| Bind kernel32 process, job and durable-file calls or read an exact process identity | [`kernel`, `checked`, `process_snapshot`, `process_identity`, `process_alive`](../shared/src/atlas_shared/machine/windows_process.py) |

## Validation, numbers and model helpers

| Task | Implementation |
| --- | --- |
| Check an existing array or require a particular shape | [`finite_array`](../tectonics/src/atlas_tectonics/_validation.py), [`shaped_finite_array`](../tectonics/src/atlas_tectonics/_validation.py) |
| Normalise direction rows | [`unit_rows`](../tectonics/src/atlas_tectonics/_validation.py), which refuses a zero or non-finite row; [`kinematics._unit`](../tectonics/src/atlas_tectonics/kinematics.py) is the 1-D `math.hypot` form. [`spherical_geometry._directions`](../tectonics/src/atlas_tectonics/planet/spherical_geometry.py) stays separate: a zero row gives NaN, which `classify` reports as -1 beside valid rows |
| Freeze an array with the right layout | [`frozen_asarray`](../tectonics/src/atlas_tectonics/_validation.py), [`frozen_c_order`](../tectonics/src/atlas_tectonics/_validation.py), [`frozen_contiguous`](../tectonics/src/atlas_tectonics/_validation.py) |
| Read an owner’s stored float64 array | [`_stored_array`](../tectonics/src/atlas_tectonics/_validation.py) |
| Bound an encoded record or verify budget ancestry | [`bounded_record`](../tectonics/src/atlas_tectonics/_validation.py), [`within_budget`](../tectonics/src/atlas_tectonics/_validation.py) |
| Reuse an existing owner thread check or coded refusal | [`_check_owner_thread`](../tectonics/src/atlas_tectonics/_validation.py), [`_coded_refusal`](../tectonics/src/atlas_tectonics/_validation.py) |
| Require a condition or issue an already validated value | [`require`](../tectonics/src/atlas_tectonics/integration/resources.py), [`issue`](../tectonics/src/atlas_tectonics/integration/resources.py) |
| Encode a canonical record or bind its bytes | [`canonical_json`](../tectonics/src/atlas_tectonics/integration/resources.py), [`json_sha256`](../tectonics/src/atlas_tectonics/integration/resources.py), [`record_id`](../tectonics/src/atlas_tectonics/integration/resources.py) |
| Recognise or require a SHA-256 string | [`is_sha256`](../tectonics/src/atlas_tectonics/integration/resources.py), [`require_sha256`](../tectonics/src/atlas_tectonics/integration/resources.py), [`resources.py`](../tectonics/src/atlas_tectonics/integration/resources.py) |
| Sum float-converted values with math.fsum and translate ValueError or OverflowError to the caller’s TectonicsError. | [`fsum_checked`](../tectonics/src/atlas_tectonics/_validation.py); sums with a different coercion or refusal contract ([`magmatic_thermodynamics`](../tectonics/src/atlas_tectonics/thermal/magmatic_thermodynamics.py), [`magmatic_emplacement`](../tectonics/src/atlas_tectonics/thermal/magmatic_emplacement.py), [`heat3d`](../tectonics/src/atlas_tectonics/regional/heat3d.py), [`shortening`](../tectonics/src/atlas_tectonics/crust/shortening.py)) keep their own |
| Divide by or take the square root of an exact rational interval | [`_divide`](../tectonics/src/atlas_tectonics/mechanics/pressure_midpoint_values.py), [`_sqrt`](../tectonics/src/atlas_tectonics/mechanics/pressure_midpoint_values.py) |
| Assemble a CSR matrix from per-element local blocks, or from coordinate triples | [`surface_stokes._csr`](../tectonics/src/atlas_tectonics/regional/surface_stokes.py), [`stokes._csr`](../tectonics/src/atlas_tectonics/regional/stokes.py) |
| Weakened yield terms, plastic inverse viscosity or the initial stress bracket | [`_yield_terms`](../tectonics/src/atlas_tectonics/integration/_weakening.py), [`_plastic_inv`](../tectonics/src/atlas_tectonics/integration/_weakening.py), [`_yield_bounds`](../tectonics/src/atlas_tectonics/integration/_weakening.py) |
| Regional section basis, section circle points or plate motion relative to a section | [`_section_basis`](../tectonics/src/atlas_tectonics/regional/forcing.py), [`_section_circle_points`](../tectonics/src/atlas_tectonics/regional/forcing.py), [`_relative_motion`](../tectonics/src/atlas_tectonics/regional/forcing.py) (`check_finite=False` only for motions already checked) |
| Primitive of erfc for cooling-age means | [`_erfc_primitive`](../tectonics/src/atlas_tectonics/plates/cooling.py); the margin corner terms [`_smoothed_corner`](../tectonics/src/atlas_tectonics/spreading/margin_cooling.py) and [`_tail_integral`](../tectonics/src/atlas_tectonics/spreading/margin_cooling.py) use their own cut-offs and stay separate |
| Half-space temperature | [`half_space_temperature`](../tectonics/src/atlas_tectonics/thermal/thermal.py) for arrays from depth and age; [`_half_space_scalar`](../tectonics/src/atlas_tectonics/thermal/thermal.py) for one depth with the diffusion length known |
| One monotone-chain hull half of projected face points | [`_monotone_half`](../tectonics/src/atlas_tectonics/integration/geometry/volume_overlap.py) |
| Rotate unit rows along their minor arcs | [`_rotate_minor_arc_rows`](../tectonics/src/atlas_tectonics/planet/spherical_geometry.py); [`family._arc`](../tectonics/src/atlas_tectonics/integration/family.py) stays whole, since its branches use different formulas |
| Drop cyclic repeats from a ring of vertex IDs | [`_collapsed`](../tectonics/src/atlas_tectonics/integration/geometry/sphere.py) |
| Solve an existing banded system | [`banded_solvers`](../tectonics/src/atlas_tectonics/_validation.py) |
| Subtract using the supplied arithmetic or get binary64 quanta | [`_arithmetic_sub`](../tectonics/src/atlas_tectonics/_validation.py), [`_float_quanta`](../tectonics/src/atlas_tectonics/_validation.py) |
| Compute a rational dot product | [`dot_exact`](../tectonics/src/atlas_tectonics/mechanics/_mimetic_enclosure.py) |
| Hash a record and its ordered named arrays | [`named_array_record_id`](../tectonics/src/atlas_tectonics/_validation.py) |
| Combine pressure interval operands | [`_add`](../tectonics/src/atlas_tectonics/mechanics/pressure_midpoint_values.py), [`_minus`](../tectonics/src/atlas_tectonics/mechanics/pressure_midpoint_values.py), [`_mul`](../tectonics/src/atlas_tectonics/mechanics/pressure_midpoint_values.py), [`_scale`](../tectonics/src/atlas_tectonics/mechanics/pressure_midpoint_values.py) |
| Round a pressure interval outward to a dyadic grid | [`_dyadic_outward`](../tectonics/src/atlas_tectonics/mechanics/pressure_midpoint_values.py) |
| Read edge, side or vertex topology | [`edge_count`](../tectonics/src/atlas_tectonics/plates/boundaries.py), [`vertex_count`](../tectonics/src/atlas_tectonics/plates/boundaries.py), [`edge_vertices`](../tectonics/src/atlas_tectonics/plates/boundaries.py), [`side_regions`](../tectonics/src/atlas_tectonics/plates/boundaries.py) |
| Release a geometry index | [`close`](../tectonics/src/atlas_tectonics/planet/geometry_index.py) |
| Push-stream and hash a `RecordRef` / `_ObjectRecordRef` without intermediate `iter_json` chunk leases | [`_feed_json`](../tectonics/src/atlas_tectonics/_private/codecs/record_views.py) |
| Turn an exact backend result already in lowest terms into a `Fraction` without a second gcd | [`reduced_fraction`](../shared/src/atlas_shared/exact/exact_arithmetic.py) |
| Check polygon parcels or enter a prepared deformation query | [`_check_parcel_overlap`](../tectonics/src/atlas_tectonics/plates/deformation_network.py), [`_query`](../tectonics/src/atlas_tectonics/plates/deformation_network.py) |
| Read a deformation result | [`deformation_gradient`](../tectonics/src/atlas_tectonics/plates/deformation_network.py), [`jacobian`](../tectonics/src/atlas_tectonics/plates/deformation_network.py), [`descriptor`](../tectonics/src/atlas_tectonics/plates/deformation_network.py) |
| Read planar material fields | [`descriptor`](../tectonics/src/atlas_tectonics/plates/transform.py), [`enthalpy_j`](../tectonics/src/atlas_tectonics/plates/transform.py), [`mass_kg`](../tectonics/src/atlas_tectonics/plates/transform.py), [`volume_m3`](../tectonics/src/atlas_tectonics/plates/transform.py) |
| Read extension support at face centres | [`face_centre_response`](../tectonics/src/atlas_tectonics/crust/extension_support.py) |
| Release a prepared rheology, spreading or erosion owner | [`close`](../tectonics/src/atlas_tectonics/materials/constitutive_execution.py), [`close`](../tectonics/src/atlas_tectonics/spreading/spreading.py), [`PreparedErosion.close`](../tectonics/src/atlas_tectonics/surface/erosion.py) |
| Read spreading mass or cooling depth edges | [`accounts_kg`](../tectonics/src/atlas_tectonics/spreading/spreading.py) |
| Construct a spreading thermal state for evolution or checkpoint restore | [`cooling._state`](../tectonics/src/atlas_tectonics/spreading/cooling.py) and [`history_cooling._state`](../tectonics/src/atlas_tectonics/spreading/history_cooling.py) are called by [`restore_ocean`](../tectonics/src/atlas_tectonics/codecs/spreading_checkpoint.py). |
| Enter a native Stokes operation | [`_native_operation`](../tectonics/src/atlas_tectonics/mechanics/stokes_execution.py) |

## Public development and verification

| Task | Implementation |
| --- | --- |
| Create a public development environment or inspect capabilities | [`develop.py`](../tools/develop.py) — `bootstrap` or `doctor` |
| Bind changed development source or verify an existing binding | [`develop.py capture` or `check`](../tools/develop.py) |
| Run a public test profile with an exact binding | [`develop.py`](../tools/develop.py) — `test --binding BINDING --profile PROFILE` |
| Run the documented quick suite or a caller-selected unittest group | [`run_tests_parallel.py`](../tools/run_tests_parallel.py) |
| Compare saved parallel test summaries | [`run_tests_parallel.py`](../tools/run_tests_parallel.py) — `--compare A B` |
| Find affected tests or check a scratch patch | [`test_impact.py`](../tools/test_impact.py) (`select`, `record`), [`verify_candidate.py`](../tools/verify_candidate.py) (run as `atlas.py check candidate`) |
| Run the pre-commit checks or a particular check | [`atlas.py check ...`](DEVELOPMENT_TOOLS.md#one-command-toolsatlaspy), [`check_before_commit.py`](../tools/check_before_commit.py), [`check_public_paths.py`](../tools/check_public_paths.py), [`check_tectonics_environment.py`](../tools/check_tectonics_environment.py) (run as `atlas.py check environment`) |
| Check one-cell finite-stock adoption | [`e4_collar_finite_adoption.py`](../tools/e4_collar_finite_adoption.py) |

## Published sphere formulas

| Task | Implementation |
| --- | --- |
| One unsigned minor-arc angle from two directions | [`angle_scalar`](../shared/src/atlas_shared/formulas/sphere.py), [`precursor_sampling.py`](../tectonics/src/atlas_tectonics/crust/precursor_sampling.py), [`strength.py`](../tectonics/src/atlas_tectonics/integration/coupling/strength.py); the compiled [`_geometry_native._angle`](../tectonics/src/atlas_tectonics/planet/_geometry_native.py) twin stays for Numba callers |
| One unsigned angle with difference and sum already computed | [`angle_scalar_from_chords`](../shared/src/atlas_shared/formulas/sphere.py), [`spherical_geometry.py`](../tectonics/src/atlas_tectonics/planet/spherical_geometry.py) |
| Many unsigned directions with broadcast-compatible operands | [`angle_array`](../shared/src/atlas_shared/formulas/sphere.py), [`family.py`](../tectonics/src/atlas_tectonics/integration/family.py), [`transfer.py`](../tectonics/src/atlas_tectonics/integration/transfer.py) |
| Many unsigned angles with both chord arrays ready | [`angle_array_from_chords`](../shared/src/atlas_shared/formulas/sphere.py), [`family.py`](../tectonics/src/atlas_tectonics/integration/family.py), [`boundaries.py`](../tectonics/src/atlas_tectonics/plates/boundaries.py) |
| Driving moment with the caller’s cross product ready | [`angle_driving_cross`](../shared/src/atlas_shared/formulas/sphere.py), [`driving.py`](../tectonics/src/atlas_tectonics/integration/coupling/driving.py) |
| Voronoi family edge whose construction can switch at 120 degrees | [`angle_family_cross`](../shared/src/atlas_shared/formulas/sphere.py), [`family.py`](../tectonics/src/atlas_tectonics/integration/family.py) |
| Reference ring or endpoint arcs that determine sample count or placement | [`angle_ring_sampling_cross`](../shared/src/atlas_shared/formulas/sphere.py), [`reference_dataset.py`](../tectonics/src/atlas_tectonics/plates/reference_dataset.py) |
| Spherical fan solid angle | No shared helper: the shifted and unshifted forms in [`family.py`](../tectonics/src/atlas_tectonics/integration/family.py), [`spherical_geometry.py`](../tectonics/src/atlas_tectonics/planet/spherical_geometry.py), [`geometry/sphere.py`](../tectonics/src/atlas_tectonics/integration/geometry/sphere.py) and [`reference_dataset.py`](../tectonics/src/atlas_tectonics/plates/reference_dataset.py) are shifted or unshifted variants, kept separate by #99 decision R4 even where two share terms |
| Plain longitude and latitude in radians | [`lonlat_cartesian`](../shared/src/atlas_shared/formulas/sphere.py), [`reference.py`](../tectonics/src/atlas_tectonics/plates/reference.py) |

## Execution, geometry and heat callers

| Task | Implementation |
| --- | --- |
| Select or execute a worker policy | [`ExecutionPolicy`, `KernelExecutor`](../tectonics/src/atlas_tectonics/integration/parallel/execution.py) |
| Hold a parallel session across batches | [`BatchParallelSession`](../tectonics/src/atlas_tectonics/integration/parallel/dispatch.py) |
| Resume a completed endpoint query | [`EndpointCheckpoints`](../tectonics/src/atlas_tectonics/integration/endpoint_checkpoints.py) |
| Resume an interval after its final trace and exact closure (a save game) | [`PreparedDifferentialIteration.saved_certify`](../tectonics/src/atlas_tectonics/integration/geometry/differential_coupling.py) over [`EndpointCheckpoints.solution_before/after`](../tectonics/src/atlas_tectonics/integration/endpoint_checkpoints.py) (#91 Slice 3): an index (solution and audit records) and the closed graph's bytes, its key names no package version, and `keeps_enclosure` keeps or sets aside both enclosure and solution; wired into both joined controls by [`solution_save_patch`](../tectonics/src/atlas_tectonics/_private/integration/geometry/solution_save_patch.py). A missing save is unfinished work; an unreadable one stops. |
| Charge an existing object at the blocks it owns, not a worst-case estimate | [`own_bytes`, `supported`, `refused_bytes`](../shared/src/atlas_shared/exact/counted_blocks.py) |
| Decide a side or orientation with filtered predicates | [`orientation2d`, `plane_side`](../shared/src/atlas_shared/exact/filtered_predicates.py) |
| Compute deterministic three-vector dot products, norms and chart transforms | [`_dot3`, `_dots3`, `_norm3`, `_transform3`](../tectonics/src/atlas_tectonics/planet/spherical_geometry.py) |
| Compute paired heat dot products | [`pair_dots`](../tectonics/src/atlas_tectonics/_private/integration/heat/compiled_dot.py) |
| Meter a domain's workspace by measured process memory | [`Policy`, `open`, `scope`, `read_scope`, `tick`](../shared/src/atlas_shared/execution/process_meter.py), heat's [`HEAT`](../tectonics/src/atlas_tectonics/_private/integration/heat/meter_policy.py) |
| Test a stored heat temperature against the loaded bounds | [`enclosed`](../tectonics/src/atlas_tectonics/_private/integration/heat/public_float.py): `float(E)/float(c)` must lie between the same projection of `c*lower` and `c*upper`. Readers of stored values call it; producers publishing from their exact state test exact containment and finiteness, which imply it. |
| Select the cold heat bridge | [`selected`](../tectonics/src/atlas_tectonics/_private/integration/heat/cold_bridge.py) |
| Construct the heat arithmetic owner and monotonic getter envelope (`_getter_reserved`, released on `settle`) | [`getter_envelope`, `Arithmetic`](../tectonics/src/atlas_tectonics/_private/integration/heat/finish_entry_arithmetic.py) |
| Observe heat assembly | [`configure_assembly_observer`](../tectonics/src/atlas_tectonics/_private/integration/heat/functionals_parallel.py) |
| Round an exact rational to a Decimal context with the same tuple and flags as integer division | [`dec`](../tectonics/src/atlas_tectonics/_private/integration/heat/rational_decimal_kernel.py): GMP guard-digit route without huge Decimal integers; other rounding/clamp contexts fall back to `context.divide`. Pass `_gmp` when the caller already holds the selected library (the small-cell rule does). Used by the small-cell rule, only past `SMALL_BITS` (1,800 bits; Decimal division is faster below), and by the endpoint, interval and certification assemblies. |
| Sum exact rational terms with bounded live partials, optionally through a charged combine; `CarrySum` when a loop streams its terms instead of indexing them | [`tree_sum`, `CarrySum`](../shared/src/atlas_shared/exact/exact_arithmetic.py) |
| Advance tuple-level rational bit shapes `(n_bits, d_bits, dyadic)` or size a GMP/Fraction slot | [`add_shape_raw`, `multiply_shape_raw`, `shape_tuple`](../tectonics/src/atlas_tectonics/_private/integration/heat/endpoint_assembly_inventory.py), [`op_raw`, `slot_bytes`](../tectonics/src/atlas_tectonics/_private/integration/heat/low_ledger_inventory.py), [`native_slot_bytes`](../tectonics/src/atlas_tectonics/_private/integration/heat/gmp_resources.py) |
| Charge a child geometry arena | [`_ChildArena`](../tectonics/src/atlas_tectonics/integration/geometry/volume_bounds.py) |
| Size retained exact geometry values or keep a charged running total | [`_keep_bytes`, `_ScalarSum`, `NATIVE_RETAINED`](../tectonics/src/atlas_tectonics/integration/geometry/volume.py) |
| Scale a Q2 trace or pressure-torque width to the world's size (smallest native cell face; loaded radius and shell depth) | [`trace_moment_width`, `pressure_torque_width_n_m`](../tectonics/src/atlas_tectonics/_private/integration/coupling/initial_pressure_force.py) |
| Total an adaptive refinement's live leaves exactly, without a running sum (O(1) width guard, charged carry and tree; the charged form of `CarrySum` that lends its partials to the guard) | [`_LeafSum`](../tectonics/src/atlas_tectonics/integration/geometry/volume.py) |
| Read the stored exterior deviation | [`_stored_deviation`](../tectonics/src/atlas_tectonics/integration/coupling/exterior_mesh.py) |
| Build a differential thermal mesh, native or compact, with an optional thermal-only facet span cap | [`build_differential_mesh`](../tectonics/src/atlas_tectonics/integration/geometry/differential_mesh.py) (`compact_context` selects compact output; `max_thermal_span_m` needs witness refinement and no end provider). Seeded worlds pass `R/10` from [`runtime_radial_fixture`](../tectonics/src/atlas_tectonics/_private/integration/heat/runtime_radial_fixture.py), and seeded ridge stock `finite_area_m2 = (R/10)^2` |
| Restore heat state from a retained binding | [`restore`](../tectonics/src/atlas_tectonics/_private/integration/heat/restored_binding.py) |
| Restore from the RAM context | [`restore`](../tectonics/src/atlas_tectonics/_private/integration/heat/restored_binding_ram_context.py) |
| Restore through RAM recovery | [`restore`](../tectonics/src/atlas_tectonics/_private/integration/heat/restored_binding_ram_recovery.py) |
| Inventory a chain tree, digest it or find the live checkpoint | [`tree_inventory`, `tree_digest`, `live_checkpoint`](../tools/runs/iv1_chain.py) |
| Enumerate, validate or map IV(n) chain steps, folders and CHECK3 journal keys | [`validate_intervals`, `stage_name`, `stage_index`, `interval_steps`, `chain_steps`, `step_interval`, `folder`, `check3_key`](../tools/runs/iv1_chain.py) |
| Determine an earlier journal's configured interval extent, enforce resume bounds and validate `continuation` | [`pinned_sibling_config`, `earlier_extent`, `validate_resume_extent`, `validate_continuation`](../tools/runs/iv1_chain.py) |
| Stage a diagnostic chain restart, clean IV(n) continuation or mechanical package-change record | [`stage_restart`, `stage_continuation`, `prepare_package_change`](../tools/runs/chain_restart.py); a package change keeps every completed-work family the keeps leave out (`KEPT_BY_DEFAULT`, #91 Slice 2c), `false` is the explicit discard |
| Select a tracked worker and admit a queue ticket | [`worker_ticket`, `cmd_run`](../tools/runs/runq.py) |

## End-to-end exact-rational hot paths (`gmpy2.mpq`)

When [`selected.library()`](../tectonics/src/atlas_tectonics/_exact_runtime.py) supplies `gmpy2`, step-loop exact-rational kernels convert inputs once to `mpq`, keep all bulk arithmetic (`tree_sum`, `CarrySum`, residual/GCL checks, geometric reductions, and finish bookkeeping) in native `mpq`, and convert once at the exit boundary:

- **Exit conversions (never leak `gmpy2.mpz`):**
  - Hex records: [`_enc`](../tectonics/src/atlas_tectonics/integration/heat/mimetic_heat.py) fast-paths `mpq` and `Fraction` directly to `[hex(numerator), hex(denominator)]` (and `int` to `[hex(value), '0x1']`) without constructing an intermediate `Fraction`.
  - `Fraction` boundary: [`reduced_fraction`](../shared/src/atlas_shared/exact/exact_arithmetic.py) converts `mpq` to `Fraction(int, int)` without a second gcd and without leaving `gmpy2.mpz` inside `Fraction.numerator`/`denominator` (which would break `Decimal(mpz)` and integer-only consumers).
  - Compact record leaves: [`joined_consumer.finish`](../tectonics/src/atlas_tectonics/_private/integration/heat/joined_consumer.py) wraps `_ExactRationalPair(int(v.numerator), int(v.denominator))`.
  - Work-budget sizing: [`_width`](../tectonics/src/atlas_tectonics/integration/coupling/regional_inventory.py) and [`_exact_bits`](../tectonics/src/atlas_tectonics/integration/coupling/spatial_transport.py) size `mpq` identically to `Fraction` so `WorkBudget` reservations match bit-for-bit.
- **Migrated runtime hot paths:** [`PreparedSpatialTransport`](../tectonics/src/atlas_tectonics/integration/coupling/spatial_transport.py), [`MimeticGeometry` / `PreparedMimeticHeat3D`](../tectonics/src/atlas_tectonics/integration/heat/mimetic_heat.py), [`low_geometry_kernel`](../tectonics/src/atlas_tectonics/_private/integration/heat/low_geometry_kernel.py), [`joined_consumer.finish`](../tectonics/src/atlas_tectonics/_private/integration/heat/joined_consumer.py), and [`PreparedSpatialOwner.finish`](../tectonics/src/atlas_tectonics/integration/coupling/spatial_owner.py).
- **Retained Python `Fraction` boundaries (explicit trade-offs):**
  - `ATLAS_EXACT_ARITHMETIC=python` reference fallback: every migrated path falls back to `fractions.Fraction` when `selected.library()` is `None`, keeping bit-for-bit parity and execution without `gmpy2`.
  - `SMALL_BITS=1800` small-operand Decimal rounding: [`small_cell_rule.py`](../tectonics/src/atlas_tectonics/_private/integration/heat/small_cell_rule.py) retains `Decimal(int)/Decimal(int)` at or below 1,800 bits, where Python division is measured faster than GMP's [`dec`](../tectonics/src/atlas_tectonics/_private/integration/heat/rational_decimal_kernel.py).
  - One-time `MimeticGeometry._cells` setup boundary: [`MimeticGeometry`](../tectonics/src/atlas_tectonics/integration/heat/mimetic_heat.py) validates cells in `mpq` and converts once via `reduced_fraction` at `_admitted_moment_fails` and `self._cells` storage, keeping downstream `Decimal`/`Fraction`/moment consumers unchanged with pure `int` parts.
