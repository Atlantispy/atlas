# `atlas_shared.execution`

How a run executes, independent of any science: the byte and work ledger, saved stage results and
their keys, worker batch scheduling, bounded memoisation, compressed byte files, run directories, the run journal and
opt-in profiling. Nothing here imports a domain package.

## Public names

[`budgets.py`](../src/atlas_shared/execution/budgets.py): the byte and work ledger

- `WorkBudget(max_bytes, ...)`: a parent-aware ledger of admitted bytes and work units; `reserve` charges every distinct ancestor once.
- `reserve_budgets`: one admission charged against several budgets together.
- `MemoryLimitError`, `PredicateWorkLimitError`: a reservation the ledger refuses.
- `SCOPE_ADMISSION`: the admission scope a measured-memory caller looks up beside `WorkBudget`.
- `_workspace`, `_preserve_workspace`, `_drop_preserved_workspaces`: scoped leases that stay charged while an escaping error holds their frame, and their release once that error is handled.

[`owner.py`](../src/atlas_shared/execution/owner.py)

- `RevocableOwner`: revocable ownership of funded optional work; `nodes_for(budgets)`: a budget set's unique ancestry in the ledger's lock order.

[`save_points.py`](../src/atlas_shared/execution/save_points.py)

- `producer_save_key`, `prepare_producer_key`: the binding bytes and key of a saved result.
- `runtime_compat_digest`, `legacy_runtime_digest`: the numerical runtime digest a store is keyed by, now and as an earlier build recorded it.
- `FramedLog`: an append-only file of self-describing frames, written in committed batches.
- `DirectoryLock`: the one writer of a save folder, held through `owner.lock`.
- `canonical`, `parse_digest`, `plain_path`, `absolute_path`: canonical JSON, digest parsing and link-free paths.
- `atomic_write`, `replace_with_retry`: exclusive sibling-temp atomic replacement (`attempts=1` default) and Windows `PermissionError` retry (`replace_with_retry` defaults to `attempts=50`).
- `flush_file`, `durable_replace`, `durable_move`, `ordinary_path`, `ordinary_info`, `ordinary_leaf`: flush buffers, link/hard-link checks and durable rename/replace (`MoveFileExW` write-through on Windows, parent-directory `fsync` elsewhere).
- `SavePointCorrupt`, `SavePointRefused`: a damaged file (never repaired) and a request that cannot be honoured.

[`schedule.py`](../src/atlas_shared/execution/schedule.py)

- `schedule(...)`: the best set of eligible positions to dispatch to at most `workers`; pure.
- `Schedule`: one pass's rolling batch schedule; the router calls `offer` and `advance`.
- `expectation`, `line`: expected seconds of one contact and the bounds a class of requests gives.

[`memo.py`](../src/atlas_shared/execution/memo.py)

- `BoundedLRUMemo(cap_fn, namespaces)`: thread-safe namespaced LRU memo bounded by accounted bytes.
- `memo_bytes(value)`: byte footprint of exact rational, `Decimal` and container values.

[`byte_frames.py`](../src/atlas_shared/execution/byte_frames.py)

- `write`, `read`, `publish`: exact bytes to and from one Blosc2 zstd frame file, published atomically.
- `scratch_bytes(threads)`: the codec's working-memory allowance for `write`.

[`run_layout.py`](../src/atlas_shared/execution/run_layout.py) and [`run_logging.py`](../src/atlas_shared/execution/run_logging.py)

- `component`, `module_directory`, `new_attempt`: portable run and module directory names, and a unique attempt folder.
- `open_run_log`, `RunLog`: the optional `run.log` journal of JSON event lines.
- `emit(level, message)` writes to the active journal in its owning process. When the process has no active journal of its own, diagnostics go to stderr, which the chain captures per step.

[`profiling.py`](../src/atlas_shared/execution/profiling.py) and [`profile_reports.py`](../src/atlas_shared/execution/profile_reports.py)

- `collect`, `checkpoint`, `inclusive_timing`, `Recorder`: opt-in stage timing at existing checkpoints.
- `start_stacks`, `profile_selection`, `profile_command`, `profile_tool`: the optional stack sampler.
- `report`: read a saved capture through one view of `profile_reports` (`active`, `check_share`, `callers`, `rows`).
- `diagnostic_captures`, `diagnostic_captures_enabled`: scope `ATLAS_DIAGNOSTIC_CAPTURES`.

## Callers

- Tectonics admits all estimated work through `budgets`; `DEFAULT_BUDGET`, `select_budget` and the record
  helpers stay in [`resources.py`](../../tectonics/src/atlas_tectonics/integration/resources.py).
  [`dispatch.py`](../../tectonics/src/atlas_tectonics/integration/parallel/dispatch.py) owns optional work through `RevocableOwner`.
- [`run_fresh_interval.py`](../../tectonics/src/atlas_tectonics/_private/integration/run_fresh_interval.py) and
  [`endpoint_checkpoints.py`](../../tectonics/src/atlas_tectonics/integration/endpoint_checkpoints.py) save stage results.
- [`selection.py`](../../tectonics/src/atlas_tectonics/integration/parallel/selection.py) schedules worker batches;
  [`iv1_chain.py`](../../tools/runs/iv1_chain.py) opens the run journal.
- Fresh interval, restart, compact-store and partition-routing callers use `emit` for human-readable diagnostics.
- [`interval_admission.py`](../../tectonics/src/atlas_tectonics/_private/integration/interval_admission.py), [`interval_catalog.py`](../../tectonics/src/atlas_tectonics/_private/codecs/interval_catalog.py), [`interval_store_set.py`](../../tectonics/src/atlas_tectonics/_private/codecs/interval_store_set.py), [`reopen_fresh_restart.py`](../../tectonics/src/atlas_tectonics/_private/integration/reopen_fresh_restart.py), [`run_fresh_interval.py`](../../tectonics/src/atlas_tectonics/_private/integration/run_fresh_interval.py), [`continuation_guard.py`](../../tectonics/src/atlas_tectonics/_private/integration/heat/continuation_guard.py), [`door.py`](../../tectonics/src/atlas_tectonics/_private/integration/heat/door.py), [`dispatch.py`](../../tectonics/src/atlas_tectonics/integration/parallel/dispatch.py), [`profile.py`](../../tectonics/src/atlas_tectonics/integration/parallel/profile.py), [`wall_measures.py`](../../tectonics/src/atlas_tectonics/integration/geometry/wall_measures.py) and [`profiling.py`](../src/atlas_shared/execution/profiling.py) use `atomic_write`, `replace_with_retry`, `flush_file`, `durable_replace`, `durable_move` and `ordinary_path`.

## Invariants and limits

- `WorkBudget` admits estimated allocations, not process RSS. `WorkBudget`, `SCOPE_ADMISSION`,
  `_ResizableLease` and `MemoryLimitError` share one module, because a measured-memory caller
  finds them through `type(budget).__module__`.
- A saved result is keyed by what can change it: request, inputs, family contract, numerical
  runtime and ledger limits. The package version is not part of a key; callers record the
  producing build beside the result as provenance.
- A schedule decides from estimates only. It never computes, validates or adopts a result; the
  session and issuer do that at the parent's serial position, as without a schedule.
- `byte_frames` publishes a name only if nothing holds it; of two writers one is refused and
  neither file is harmed. The caller reserves `scratch_bytes` around `write`.
- `BoundedLRUMemo.put` skips an entry larger than the cap and evicts oldest entries first.
- Profiling is diagnostic: once recording has started, an error in `collect`, `checkpoint` or event
  emission disables recording and never replaces a scientific result,
  cancellation or exception. A journal write error closes the log silently.
- `atomic_write` unconditionally creates an exclusive per-invocation sibling temporary file (`delete=False`), removes only that temporary file on error, and calls `replace_with_retry` forwarding the caller's `attempts` (`atomic_write` defaults to `attempts=1`; `replace_with_retry` defaults to `50` total tries); `durable_replace` and `durable_move` require link-free ordinary paths and request write-through rename without establishing a hardware power-loss guarantee (on Windows `MoveFileExW` enforces non-replacement atomically; on POSIX `durable_move` relies on exclusive caller directory ownership).
