# `atlas_shared.machine`

What this machine has and what a run may use of it. The monitor measures cores, load, memory and
timings; the gate decides worker widths and memory limits from a reading handed to it.
Execution only: nothing here enters a scientific result.

## Public names

[`resources_monitor.py`](../src/atlas_shared/machine/resources_monitor.py): measurements

- `reading()`: one reading of cores, logical CPUs, load sample, busy cores and free and total memory.
- `machine_cores`, `reported_cores`: physical cores (half the logical CPUs where they cannot be told apart) and psutil's own count.
- `free_memory`, `machine_memory`: free and total physical memory in bytes.
- `launch_load`, `load_series`: the one CPU sample a launch decides from, and a record of the load after it.
- `tree_mark`, `others_load`: the share of logical CPUs other processes kept busy between two marks.
- `Timings`, `use_store`, `save_store`: one pass's measured samples and the per-machine store they are kept in.

[`resources_gate.py`](../src/atlas_shared/machine/resources_gate.py): decisions

- `setting`: the `ATLAS_RESOURCES` setting, checked against a reading.
- `run_cores`, `pool_ceiling`, `free_cores`: the cores a run may use and the widest pool allowed.
- `launch_width`, `step_down`: a pool's width at launch, stepped down to what fits.
- `start_need`, `under_guard`: the free memory a start waits for and whether a width stays under the memory cap.
- `memory_limits`, `limits`, `check_limits`, `cap_bound`: a run's memory cap and ledger, and their checks.
- `widths_record`: the launch's record of the setting, mode, cores and widths.
- `ResourcesRefused`: a setting or request the gate refuses.

## Callers

- [`fresh_interval_driver.py`](../../tectonics/src/atlas_tectonics/_private/integration/fresh_interval_driver.py)
  takes a reading and passes it, with policy and stage, to `launch_width`.
- The [run queue](../../tools/runs/runq.py) uses the monitor and gate for admission.

## Invariants and limits

- `ATLAS_RESOURCES` unset or empty is adaptive (measured cores or the ticket's booking, stepped
  down at launch); `adaptive,cores=..,memory_gib=..` sets ceilings that only lower;
  `manual,cores=..,memory_gib=..` needs both values and may name a stage width. A bad value stops
  the run at launch.
- A figure comes from samples in a fixed order (this pass, the run's earlier passes, then the
  store for this machine); none is assumed.
- `resources_monitor.py` uses the standard library and psutil only and imports nothing of the
  package, so the chain driver and run queue can load it by path.
