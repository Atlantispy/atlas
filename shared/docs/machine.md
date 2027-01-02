# `atlas_shared.machine`

What this machine has and what a run may use of it. The monitor measures cores, load, memory and
timings; the gate decides worker widths and memory limits from a reading handed to it.
Execution only: nothing here enters a scientific result.

## Public names

[`resources_monitor.py`](../src/atlas_shared/machine/resources_monitor.py): measurements

- `reading()`: one reading of cores, logical CPUs, load sample, busy cores and free and total memory.
- `machine_cores`, `reported_cores`: physical cores (half the logical CPUs where they cannot be told apart) and psutil's own count.
- `free_memory`, `machine_memory`, `process_rss`: free and total physical memory and live `(parent_rss_bytes, tree_rss_bytes)` in bytes (`None` if the tree reading is incomplete).
- `launch_load`, `load_series`: the one CPU sample a launch decides from, and a record of the load after it.
- `tree_mark`, `others_load`: the share of logical CPUs other processes kept busy between two marks.
- `Timings`, `use_store`, `save_store`: one pass's measured samples and the per-machine store they are kept in. Concurrent save_store calls write machine-resources.json without a cross-process lock. One writer can lose another's latest advisory samples. Later runs replenish them. Scientific results do not depend on these samples.

[`resources_gate.py`](../src/atlas_shared/machine/resources_gate.py): decisions

- `setting`: the `ATLAS_RESOURCES` setting, checked against a reading.
- `run_cores`, `pool_ceiling`, `free_cores`, `available_cores`: the cores a run may use, the widest pool allowed and the machine's free cores capped by a booking or core ceiling.
- `launch_width`, `step_down`: a pool's width at launch, stepped down to what fits. The load read at launch is
  other work on the machine: it is taken off the machine's cores, and a booking or core ceiling caps what is left.
- `start_need`, `under_guard`, `resource_room`: the free memory a start waits for, whether a width stays under the memory cap, and the single physical memory-room helper separating `admit_open`, `fits_now`, and ordered `shrink_fits` across OS free RAM and a launch-fixed `rss_cap_bytes`.
- `memory_limits`, `limits`, `check_limits`, `cap_bound`: a run's memory cap and ledger, and their checks.
- `widths_record`: the launch's record of the setting, mode, cores and widths.
- `ResourcesRefused`: a setting or request the gate refuses.

[`windows_process.py`](../src/atlas_shared/machine/windows_process.py): Windows processes, jobs and durable file calls

- `kernel()`: kernel32 with typed process, job, module lookup (`GetModuleHandleW`, `GetModuleFileNameW`) and durable-file (`FlushFileBuffers`, `MoveFileExW`) functions, bound once per process; `checked(result)` raises the last Win32 error for a zero result.
- `process_snapshot(pid, refuse)`: creation FILETIME and running state from one handle, or `None` when no process has that pid.
- `QUERY_LIMITED_INFORMATION`, `SYNCHRONIZE`: the process access rights the snapshot opens with.
- `process_identity(pid, refuse)`, `process_alive(identity, refuse)`: `{pid, created_ticks}` and whether that very process still runs.

## Callers

- [`fresh_interval_driver.py`](../../tectonics/src/atlas_tectonics/_private/integration/fresh_interval_driver.py)
  takes a reading and passes it, with policy and stage, to `launch_width`.
- The [run queue](../../tools/runs/runq.py) uses the monitor and gate for admission.
- [`reader_overlap_gate.py`](../../tectonics/src/atlas_tectonics/_private/integration/geometry/reader_overlap_gate.py) checks launcher liveness
  with `process_identity` and `process_alive`; [`windows_workload_job.py`](../../tectonics/src/atlas_tectonics/_private/integration/windows_workload_job.py)
  builds its job and process handles on `kernel` and `checked`; [`save_points.py`](../src/atlas_shared/execution/save_points.py)
  flushes and renames durably with `kernel` and `checked`.

## Invariants and limits

- `ATLAS_RESOURCES` unset or empty is adaptive (measured cores or the ticket's booking, stepped
  down at launch); `adaptive,cores=..,memory_gib=..` sets ceilings that only lower;
  `manual,cores=..,memory_gib=..` needs both values and may name a stage width. A bad value stops
  the run at launch.
- Medians use the first available samples from the pass, run or machine store. Worker peaks use the
  maximum across all three. Each successful save contributes one maximum for each peak key sampled
  since the previous successful save. Five later contributions for the same key displace it from
  the store. The running process still retains its own high-water mark.
- `resources_monitor.py` uses the standard library and psutil only and imports nothing of the
  package, so the chain driver and run queue can load it by path.
- `windows_process.py` uses the standard library only and binds nothing until first used. A pid that
  is not a positive DWORD `int` (negative, too large or `bool`) is refused before any call, since
  ctypes would truncate it onto another process. Any failure other than "no such pid" raises the
  caller's own refusal type, chained to the Win32 error where there is one. When
  the chain driver loads a selected gate by path, the gate imports it from that selection's own
  `atlas_shared` (an older selection's gate does not need it). The chain driver and run queue keep
  their own kernel32 copies: they load shared code only from a selected root, and their own
  process checks run without one.
