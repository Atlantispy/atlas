# `atlas_shared.execution`

How a run executes, independent of any science: the byte and work ledger, saved stage results and
their keys, worker batch scheduling, bounded memoisation, compressed byte files, run directories, the run journal and
opt-in profiling. Nothing here imports a domain package.

## Public names

[`temp_arrays.py`](../src/atlas_shared/execution/temp_arrays.py) supplies `temp_array(stack, shape, dtype=float, *, threshold_bytes=1 << 24)`. Numeric scratch below the threshold stays in memory. Larger arrays and those exactly at the threshold use a temporary mapping. Release every view before the exit stack closes the mapping and file. The caller owns budget accounting.

For bounded access, `BoundedMappedArray(stack, shape, dtype, budget=...)` reserves
the resident allocation or maps a single axis-zero window at a time. The default
RAM threshold is the larger of 16 MiB and a quarter of available bytes. An
explicit threshold includes equality. File windows default to 64 MiB plus any
alignment prefix. Each row must fit a window. Flatten larger records before
storage. `from_stream` takes a complete temporary file or promotes a BytesIO
buffer, spilling when the additional RAM reservation cannot fit. The caller
keeps the source funded until transfer completes.

A budget with `rss_cap_bytes` also limits the threshold to a quarter of the real
memory left. `real_room_bytes(budget)` reads that: the smaller of what is left
before the run's cap and before the machine's reserve. It returns `None` without a
cap, and 0 when memory can't be read, so arrays then go to disk. A budget with a cap
needs `psutil`, from the `acceptance` extra.
`effective_threshold(budget, room_bytes=...)` takes a reading the caller already
has, so that related choices agree. Pass `room_bytes=None` to ignore real memory,
for example when estimating how much a caller could use. A reading counts memory
in use now, so fill each array before choosing the next. The guard still does the
stopping.

Use `with a.open_window(start, stop) as win` and consume `win.array` within
the scope. Request `write=True` for writes. A surviving file view prevents
remapping. Release all aliases and retry close before reusing the budget.
Use `map_window` for a callback, `ram_view` for a read-only RAM borrow or
`read_slice` for an owned copy. Callers fund copy space including any larger
explicit `max_copy_bytes`. Use `copy_into` and `write_slice` for transfers
across windows. For contiguous numeric arrays, owned scratch files (including
spilled BytesIO data) transfer directly in chunks bounded by the smaller of
16 MiB and the window limit. The destination remains caller-funded. Adopted
files, strided arrays and other dtypes use mapped windows. A borrowed window
must be released before either transfer. Closing provides no durability guarantee.

[`run_settings.py`](../src/atlas_shared/execution/run_settings.py) supplies `load_settings`, `read_settings` (the values with the file's digest), `validate_settings` and `resolve_run_settings` to the runtime dispatcher, `settings_receipt` to the runtime for its record, and `settings_differences` to a reader for its final record. The dispatcher uses these only when given a settings file. The resolver prepares arguments and a child environment in memory. Heavy tickets retain their resource policy. See the [settings format](../../docs/DEVELOPMENT_TOOLS.md#one-settings-file-per-run-atlasrun-settingsv1).

`SUPPORTED_VARIABLES` lists the environment switches recorded by `settings_receipt`, including the J3, width scan, record codec and heat support cache roots. The [IV chain driver](../../tools/runs/iv1_chain.py) reads this list from the selected package. Older settings modules without the list retain upper-case `ATLAS_*` support.

[`budgets.py`](../src/atlas_shared/execution/budgets.py): the byte and work ledger

- `WorkBudget(max_bytes, ...)`: a parent-aware ledger of admitted bytes and work units; `reserve` charges every distinct ancestor once. `rss_cap_bytes` holds a guarded run's limit on real memory, and child budgets inherit it. It guides the choice between memory and disk; `reserve` doesn't use it.
- `reserve_budgets`: one admission charged against several budgets together.
- `MemoryLimitError`, `PredicateWorkLimitError`: a reservation the ledger refuses.
- `SCOPE_ADMISSION`: the admission scope a measured-memory caller looks up beside `WorkBudget`.
- `_workspace`, `_preserve_workspace`, `_drop_preserved_workspaces`: scoped leases that stay charged while an escaping error holds their frame, and their release once that error is handled.

[`owner.py`](../src/atlas_shared/execution/owner.py)

- `RevocableOwner`: enter once to register funded optional work on unclaimed budget ancestry. Failed stops remain registered and re-raise the original error. Only explicit exit retries interrupted cleanup. `nodes_for(budgets)`: a budget set's unique ancestry in the ledger's lock order.

[`process_meter.py`](../src/atlas_shared/execution/process_meter.py): measured memory admission

- `Policy(schema, category, prefix, kept, carried, worker_peak_key=None)`: one domain's report schema and the categories that are its own.
- `open(budget, policy, *, categories=None, name='forward-call')`, `scope(budget, policy, categories, name)`, `read_scope(budget, policy, name='committed-read')`: meter a forward call, one workspace, or a re-read of committed records; `finish(meter)` closes one and keeps its report.
- `tick(budget)`, `burst(budget, count)`, `active(budget, policy=None)`: the producer's safe points, single large steps and its meter in progress.
- `settle(budget, policy=None)`, `settle_carried(budget=None, policy=None)`: release what a failed call or a re-read left. A domain passes its policy and touches only its own meters; the budget's owner (a runner's final accounting, as in `run_prepared_restart`) passes None.
- `record(budget, policy)`, `unmetered_report(budget, policy)`: what a driver writes into its receipt; `runtime`, `supported` and `fits` say why a call was not metered.

[`save_points.py`](../src/atlas_shared/execution/save_points.py)

- [`WriteCost`](../src/atlas_shared/execution/save_points.py#L281) collects bytes and elapsed write time per family. The [checkpoint writer](../../tectonics/src/atlas_tectonics/integration/endpoint_checkpoints.py#L1622) calls `add` after a write. `record()` exposes `written_bytes` and `write_seconds` for reporting.
- Use `FramedLog.count_retained` for inactive quota counts and `scan_entries` to index results. Use `read_entry(verify=False)` only after scanning under the same uninterrupted folder lock.

- `producer_save_key`, `prepare_producer_key`: the binding bytes and key of a saved result.
- `runtime_compat_digest`, `legacy_runtime_digest`: the numerical runtime digest a store is keyed by, now and as an earlier build recorded it.
- `FramedLog` writes compressed groups with a SHA-256 digest. Opening and scanning check the PACK header CRC32 and decompress the zlib stream. They skip the stored group digest, which `read` and `read_entry` check by default (`verify=True`). Scans still check legacy plain frame and commit digests. `file_bytes` is the size on disk.
- `DirectoryLock`: the one writer of a save folder, held through `owner.lock`.
- `canonical`, `parse_digest`, `plain_path`, `absolute_path`: canonical JSON and digest parsing. `absolute_path` returns a lexical absolute path. `plain_path` also rejects a link or junction at the leaf only.
- `atomic_write(..., durable=False)`, `replace_with_retry(..., replace=None)`: exclusive sibling-temp atomic replacement (`attempts=1` default) and Windows `PermissionError` retry (`replace_with_retry` defaults to `attempts=50`).
- `flush_file`, `durable_replace`, `durable_move`, `ordinary_path`, `ordinary_info`, `ordinary_leaf`: flush buffers, link/hard-link checks and durable rename/replace (`MoveFileExW` write-through on Windows, parent-directory `fsync` elsewhere).
- `save_root`, `relocate`, `relocate_profile`, `profile_relocation`, `workspace_holding`: a save's own root as written, the workspace holding a package folder at a profile's relative `native_root`, and its recorded absolute paths (and a profile's) rebased lexically, without file access, from the one root each record was written at onto where a shared or moved save now is; `keep` names keys holding a record's own history (partial, #126).
- `SavePointCorrupt`, `SavePointRefused`: a damaged file (never repaired) and a request that cannot be honoured.

[`schedule.py`](../src/atlas_shared/execution/schedule.py)

- `schedule(...)`: the best set of eligible positions to dispatch to at most `workers`; pure.
- [`Schedule.offer`](../src/atlas_shared/execution/schedule.py#L327) takes a job and its estimate. Give it an exact cost when available. The [fixed-wall router](../../tectonics/src/atlas_tectonics/integration/parallel/selection.py#L2179) can prepare one further window during a wait. It keeps screening useful classes and accounts for that preparation separately from wall execution. The router calls `advance` as the pass moves on.
- For worker width, apply [`available_cores`](../src/atlas_shared/machine/resources_gate.py) to the observed host load and the run’s core limit. The [parallel selector](../../tectonics/src/atlas_tectonics/integration/parallel/selection.py#L841) also considers available memory. A booking alone cannot predict the launch width.
- `expectation`, `line`: expected seconds of one contact and the bounds a class of requests gives.

[`memo.py`](../src/atlas_shared/execution/memo.py)

- `BoundedLRUMemo(cap_fn, namespaces)`: thread-safe namespaced LRU memo bounded by accounted bytes.
- `memo_bytes(value)`: byte footprint of exact rational, `Decimal` and container values.

[`byte_frames.py`](../src/atlas_shared/execution/byte_frames.py)

- `write`, `read`, `publish`: exact bytes to and from one Blosc2 zstd frame file, published atomically. `write` uses `flush_file` on the closed frame reopened for writing before `publish`.
- `scratch_bytes(threads)`: the codec's working-memory allowance for `write`.

[`run_layout.py`](../src/atlas_shared/execution/run_layout.py) and [`run_logging.py`](../src/atlas_shared/execution/run_logging.py)

- `component`, `module_directory`, `new_attempt`: portable run and module directory names, and a unique attempt folder.
- `open_run_log`, `RunLog`: the optional `run.log` journal of JSON event lines.
- `emit(level, message)` writes to the active journal in its owning process. When the process has no active journal of its own, diagnostics go to stderr, which the chain captures per step.

[`world_spec.py`](../src/atlas_shared/execution/world_spec.py): the settings of a run profile's optional `world` block

- `validate_world_spec(raw)`: the selected world with omitted lengths and depths filled in; `None` and the fixture block select `FIXTURE`. Refuses unknown keys, out-of-range numbers, plate counts other than 2 and 3, `seeded-plate-layout`, and a `boundary_classification_rule` that does not match the plate count (`RULES`).
- `is_seeded(world)`, `WorldSpecError`: whether a validated world is seeded, and the refusal (a `ValueError`).

[`profiling.py`](../src/atlas_shared/execution/profiling.py) and [`profile_reports.py`](../src/atlas_shared/execution/profile_reports.py)

- `collect`, `checkpoint`, `inclusive_timing`, `Recorder`: opt-in stage timing at existing checkpoints. The default recorder samples memory, reservations and Python's allocated blocks at session start, at each checkpoint and at session end. The last is a number of blocks, not bytes, and is null if it can't be read.
- `current`, `Recorder.channel`, `Recorder.text`: many small rows from one caller, kept in memory and written with the next checkpoint. The last sixteenth of the file is left to checkpoints; rows that no longer fit are dropped and counted in `dropped_rows`. A text's number is never used again, and a text can get a second number once many have been given. Full garbage collections are recorded as `pause` rows.
- `start_stacks`, `profile_selection`, `profile_command`, `profile_tool`: the optional stack sampler.
- `report`: read a saved capture through one view of `profile_reports` (`active`, `check_share`, `callers`, `rows`).
- `diagnostic_captures`, `diagnostic_captures_enabled`: scope `ATLAS_DIAGNOSTIC_CAPTURES`.

## Callers

- The heat solver uses `BoundedMappedArray` for its sparse indices and values, and chooses memory or disk by the real memory left in a guarded run. Assembly passes its growing stiffness stream to `BoundedMappedArray` and reuses a window across adjacent blocks.
- Tectonics admits all estimated work through `budgets`; `DEFAULT_BUDGET`, `select_budget` and the record
  helpers stay in [`resources.py`](../../tectonics/src/atlas_tectonics/integration/resources.py).
  [`dispatch.py`](../../tectonics/src/atlas_tectonics/integration/parallel/dispatch.py) owns optional work through `RevocableOwner`.
- The heat stages meter with `process_meter` under the heat policy in
  [`meter_policy.py`](../../tectonics/src/atlas_tectonics/_private/integration/heat/meter_policy.py).
- [`run_fresh_interval.py`](../../tectonics/src/atlas_tectonics/_private/integration/run_fresh_interval.py) and
  [`endpoint_checkpoints.py`](../../tectonics/src/atlas_tectonics/integration/endpoint_checkpoints.py) save stage results.
- [`selection.py`](../../tectonics/src/atlas_tectonics/integration/parallel/selection.py) schedules worker batches;
  [`iv1_chain.py`](../../tools/runs/iv1_chain.py) opens the run journal.
- Fresh interval, restart, compact-store and partition-routing callers use `emit` for human-readable diagnostics.
- [`save_layout.py`](../../tools/runs/save_layout.py) checks `world` before it creates a save, and
  [`run_fresh_interval.py`](../../tectonics/src/atlas_tectonics/_private/integration/run_fresh_interval.py) again when it reads the pinned profile.
  Checks that need the generated world stay in tectonics: `seeded_physical_source` and `world_preflight`.
- [`interval_admission.py`](../../tectonics/src/atlas_tectonics/_private/integration/interval_admission.py), [`interval_catalog.py`](../../tectonics/src/atlas_tectonics/_private/codecs/interval_catalog.py), [`interval_store_set.py`](../../tectonics/src/atlas_tectonics/_private/codecs/interval_store_set.py), [`reopen_fresh_restart.py`](../../tectonics/src/atlas_tectonics/_private/integration/reopen_fresh_restart.py), [`run_fresh_interval.py`](../../tectonics/src/atlas_tectonics/_private/integration/run_fresh_interval.py), [`continuation_guard.py`](../../tectonics/src/atlas_tectonics/_private/integration/heat/continuation_guard.py), [`door.py`](../../tectonics/src/atlas_tectonics/_private/integration/heat/door.py), [`dispatch.py`](../../tectonics/src/atlas_tectonics/integration/parallel/dispatch.py), [`profile.py`](../../tectonics/src/atlas_tectonics/integration/parallel/profile.py), [`wall_measures.py`](../../tectonics/src/atlas_tectonics/integration/geometry/wall_measures.py) and [`profiling.py`](../src/atlas_shared/execution/profiling.py) use `atomic_write`, `replace_with_retry`, `flush_file`, `durable_replace`, `durable_move` and `ordinary_path`.

## Invariants and limits

- `WorkBudget` admits estimated allocations, not process RSS. `WorkBudget`, `SCOPE_ADMISSION`,
  `_ResizableLease` and `MemoryLimitError` share one module, because a measured-memory caller
  finds them through `type(budget).__module__`.
- `process_meter` is a meter with a margin, not a calculated upper limit, and only on the runtime it was
  measured on (CPython 3.12, 64-bit Windows, default allocator, untraced); elsewhere `open` returns None
  and the earlier rules apply. One budget carries one meter at a time: `open` and `scope` raise
  `RuntimeError` for another policy's scope on a budget whose meter (installed or failed) is not
  settled, before that scope allocates, and `active` with a policy sees only that domain's meter.
  `open`, `scope`, `record` and `unmetered_report` refuse a malformed `Policy` (`TypeError`). A meter charges the whole process to its
  own budget, so two domains metered at once on two budgets under one parent charge the process twice
  (conservative: it can refuse early, never admit too much). Reports and counts are kept per policy (the
  whole `Policy`, not only its schema), and a carried lease is lowered only to what its own meter's side
  ledger still holds.
- A saved result is keyed by what can change it: request, inputs, family contract, numerical
  runtime and ledger limits. The package version is not part of a key; callers record the
  producing build beside the result as provenance.
- A schedule decides from estimates only. It never computes, validates or adopts a result; the
  session and issuer do that at the parent's serial position, as without a schedule.
- `byte_frames` flushes contents without syncing the parent directory and publishes a name only if nothing holds it; of two writers one is refused and
  neither file is harmed. The caller reserves `scratch_bytes` around `write`.
- `BoundedLRUMemo.put` skips an entry larger than the cap and evicts oldest entries first.
- Profiling is diagnostic: once recording has started, an error in `collect`, `checkpoint` or event
  emission disables recording and never replaces a scientific result,
  cancellation or exception. A journal write error closes the log silently.
- `atomic_write` with `durable=True` selects a write-through replacement via `replace_with_retry` while retaining the file sync settings. Each call creates an exclusive per-invocation sibling temporary file (`delete=False`), removes only that temporary file on error, and calls `replace_with_retry` forwarding the caller's `attempts` (`atomic_write` defaults to `attempts=1`; `replace_with_retry` defaults to `50` total tries); `durable_replace` and `durable_move` require link-free ordinary paths and request write-through rename without establishing a hardware power-loss guarantee (on Windows `MoveFileExW` enforces non-replacement atomically; on POSIX `durable_move` relies on exclusive caller directory ownership).
