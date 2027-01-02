# Development speed tools

These tools make development checks faster. None of them is a gate, a scientific acceptance
or a replacement for `tectonics/verify.py`; they never relax a test, a tolerance or a refusal.

| Tool | Purpose |
| --- | --- |
| `tectonics/verify.py --ci` | The full or a focused selection without the measured slow tests (`SLOW_TESTS`). `--quick` remains an alias. |
| `tools/run_tests_parallel.py` | Run unittest suites in parallel worker processes, with per-test outcomes and durations. |
| `tools/test_impact.py` | Record what each test unit executes and opens; select the tests a change can affect. |
| `tools/verify_candidate.py` | Verify a patch set in a scratch clone: trees, bytes, static checks and one test tier. |

## One command: `tools/atlas.py`

`python -B tools/atlas.py <group> <target> [arguments]` runs the existing tool with its usual interpreter flags,
passes every later argument (including `--help`) to it unchanged and returns its exit code. Without a settings file the runtime launcher clears any inherited settings-file digest. `python -B tools/atlas.py --help` lists the targets.

| Command | Runs |
| --- | --- |
| `run prepare` (alias `prepare-run`) | Prepare a saved IV chain configuration without launching |
| `run chain`, `run queue`, `run runtime` | `tools/runs/iv1_chain.py`, `tools/runs/runq.py` (`-I`), `tectonics/src/atlas_runtime.py` |
| `check public-paths`, `check ruff` | `tools/check_public_paths.py`, `tools/check_introduced_ruff.py` (`-I`) |
| `check environment` | `check_tectonics_environment.main` runs in this process. Use `python -I -B tools/atlas.py check environment`. Direct script invocation exits 2. |
| `report profile` (alias `profile`), `report read`, `report view` | The profile views; `tectonics/tools/report/{read,view}_tectonics.py` |
| `report interval export`, `report interval read` | A small summary of a finished interval that can be sent to someone and read with no engine copy, store or other file; `tectonics/tools/report/interval_result.py`. See [export, field checks and interpretation](INTERVAL_RESULTS.md). |
| `develop` | `tools/develop.py` (`-I`) |

Run qualification tools directly from a checkout. The queue recognises `tectonics/verify.py`,
`tools/run_tests_parallel.py` and `tools/verify_candidate.py` (except `--tier none`) as CI workloads.
For pre-commit checks use `python -B tools/check_before_commit.py`.

The four tools in the first table use the standard library only. Invoke `verify.py` with the tested tectonics interpreter;
the other three tools accept that interpreter explicitly through `--python`.
No interpreter or private path is written into tracked files. Keep their outputs (run folders, maps,
summaries) outside tracked files, for example under the ignored `.atlas-dev/`.

### One settings file per run (`atlas.run-settings.v1`)

Place the options before the runtime target:

```text
python -B tools/atlas.py run --settings settings.json --settings-sha256 DIGEST runtime fresh --profile PROFILE --profile-sha256 PIN
```

The same options work with `prepared`. The optional digest pins the raw UTF-8 file. Without the settings option the target inherits its normal environment.

For `run chain`, the pinned `CHAIN-CONFIG.json` selects the package, interpreter, profile, producer and reader routes, and stage bookings. Its `environment` maps switch names to strings. Keep `ATLAS_HEAT_WORKERS_STRICT` set to `"1"`. Set the optional top-level boolean `diagnostic_captures` to `true` to request captures from diagnostic producers only.

The driver waits for the producer before starting its reader. Even with `record_failed_steps`, a failed producer or invalid CHECK3 result stops the chain before reader dispatch. Set `record_failed_steps` to false to run a recorded failed producer again. A read or publication failure also stops the chain. A historical failed reader cannot count as a completed step. The chain no longer accepts `overlap` or `reader_files_only` for new work.

For the fresh reader, supply the pinned profile, mode and producer receipt digest. With no action the [reader](../tectonics/src/atlas_tectonics/_private/integration/reopen_fresh_restart.py) checks the producer inputs and prints the `--commit-interval` command without admission. To run it, include the reader's `--booking-bytes` and `--booking-basis`. See [promotion recovery](DIAGNOSTIC_RESTART.md#retrying-an-interrupted-interval-promotion) for old saves and proof selection.

Before probing the interpreter the driver checks names against the selected package's [`run_settings.SUPPORTED_VARIABLES`](../shared/src/atlas_shared/execution/run_settings.py), available from `atlas-shared` 0.1.44. Older settings modules without this list accept any upper-case `ATLAS_*` name, so a typo may go unnoticed. Both routes accept `NUMBA_DISABLE_JIT` and `NUMBA_CACHE_DIR`.

Chain children use hash seed 0 and refuse undeclared ambient `ATLAS_*` variables. The [production start gate](../tectonics/src/atlas_tectonics/_private/integration/start_gate.py#L90) requires hash randomisation to be off. Run the fresh reader with `PYTHONHASHSEED=0` and without `-I` or `-E` so the interpreter honours the seed. This is the Python hash seed, independent of the world seed. The chain discards ambient `NUMBA_DISABLE_JIT` and inherits `NUMBA_CACHE_DIR` unless overridden. It records both switches when present in the child environment. Changing either affects resume eligibility, including when an older journal lacks a value now in use.

Start with `{"schema":"atlas.run-settings.v1"}`. Omitted or null fields use the defaults. The optional fields are:

| Field | Values |
| --- | --- |
| exact_arithmetic, mi_native, interface_parallel | Respectively auto/python/gmpy2, auto/off/required, auto/serial/off |
| resources | An ordinary ATLAS_RESOURCES setting on unqueued runs. Omit on heavy tickets, which retain their issued resources. Settings-enabled runs refuse small slots. |
| diagnostic_captures | Boolean. True adds `--diagnostic-captures` to the runtime command; false adds nothing and does not override a profile's own captures. |
| heat_workers_strict | Boolean. True sets ATLAS_HEAT_WORKERS_STRICT=1. |
| plan15_assembly_contract | An object with an absolute file path in `path` and its lowercase SHA-256 in `sha256` |
| interface_profile, focused_artifact_dir, record_spill_dir, real_input_qualification | Absolute paths. Qualification requires an existing directory. |
| closed_graph_interval | Positive interval number |
| caches | An object. Each of j3, width_scan, record_codec, record_emitter and heat_support takes auto, off or an absolute directory. numba_disable_jit takes a boolean and numba_cache_dir takes an absolute directory. |

With settings supplied, ambient ATLAS variables and NUMBA_DISABLE_JIT are cleared before applying the file and ticket. PYTHON and RUNQ variables pass through. NUMBA_CACHE_DIR is inherited unless explicitly set. The launcher leaves output directories for their owners to create.

Retain the file and its digest to identify these inputs later. The launched runtime records its profile digest, interpreter seed, launch environment, runtime identity and start-gate limits. The fresh, prepared and reopening runtime records each carry a `run_settings` entry: the settings-file SHA-256 the launcher supplied and every settings variable present (resources, arithmetic and interface options, cache paths, artefact and spill directories, closed-graph interval and qualification path). `tools/atlas.py` supplies the digest of the file it applied and removes an inherited one when it applies none, so through it the digest is null without a settings file. A runtime started without `tools/atlas.py` records whatever digest its environment carried. The fresh reader logs differing setting names as a warning after a successful guarded read. A difference alone does not prevent adoption. Prepared readers and older split readers report the differences in `reopen-final.json` under `run_settings_differing`.

## Installing the private Windows diagnostic pair

For the [qualified dev290 pair](https://github.com/Atlantispy/atlas/issues/73#issuecomment-7659171448),
use a fresh pilot folder at its final location. Start with the approved Windows x64 Python 3.12
payload and its dependencies in `rt`. Set `$wheels` to the directory containing the promoted archives.
From the pilot folder, use a separate Python with pip and explicitly target the payload interpreter.
Using `--target` alone embeds the installer's Python in the console launcher.

```powershell
$native = Join-Path $PWD 'native'
python -I -B -m pip --isolated --python "$PWD\rt\python.exe" install --no-index --no-deps --no-compile --target $native `
    "$wheels\atlas_shared-0.1.39-py3-none-any.whl" "$wheels\atlas_tectonics-0.1.0.dev290-py3-none-any.whl"
if ($LASTEXITCODE) { throw 'Wheel installation failed' }
Set-Content -LiteralPath .\rt\Lib\site-packages\atlas-installed.pth -Value "$native`n" -Encoding ascii -NoNewline
```

Use a plain ASCII pilot path for this layout. Keep the selected interpreter, native directory and
one-line path file together. Stage the profile, historical inputs and output parent before invoking
`native\bin\atlas-runtime.exe fresh --profile PROFILE --profile-sha256 PIN --mode root`.
Use the normal isolated pilot environment without external Python paths or user packages.
Without `--launch` this prints the guarded command only. The separate desktop build has its own runtime.

## Resume or extend a chain

Use the [restart guide](DIAGNOSTIC_RESTART.md) to choose the source journal, determine the first affected step and supply any additional bookings. To inspect completed work without advancing the chain, use [interval results](INTERVAL_RESULTS.md).

A fresh or prepared profile from before the `source_manifest` field was removed can be migrated with `python -I -B tools/runs/migrate_run_profile.py OLD_PROFILE OLD_SHA256 NEW_PROFILE`. The [migration command](../tools/runs/migrate_run_profile.py) reads the pinned profile and manifest, promotes `completed_query_store` and `qualification_status` into a new file, and prints its digest. The destination must be new. The [fresh profile reader](../tectonics/src/atlas_tectonics/_private/integration/run_fresh_interval.py) identifies when migration is needed.

## Moving a diagnostic chain save: what the recipient must supply

A diagnostic chain save (`tools/runs/iv1_chain.py`) can be copied to another folder and resumed there with
`tools/runs/chain_restart.py`, which rebases the save's recorded paths (#126). The save carries its own interpreter
with its installed packages, the profile, issue record, store, completed queries, saved heat and journals.
The traced Root-to-IV1 driver and the layout tool it starts used the following inputs besides those. The
configuration pins the five scripts by SHA-256, two of them inside the layout arguments. It specifies the layout
interpreter by path, and the layout tool checks the payload folder against a manifest digest.

From `0.1.0.dev427` there are two routes. Naming the journal alone takes the save as data: the recipient's own
Atlas and Python continue it, the five pinned scripts, the layout interpreter and the payload folder are not used,
and the run is branded. The recipient then supplies:

| The recipient supplies | Notes |
| --- | --- |
| A Python 3.12 outside the save, with no user site-packages and at most one `.pth` file | hashed once when it differs from the earlier run's (about 7,900 files, 410 MB: two walks and one read of every file; one listing walk afterwards) |
| Atlas: a checkout's `tectonics/src`, or a package folder of its own named by that one `.pth` | a package in the shared `site-packages` is refused |
| `atlas_shared` importable from inside that Python's tree or the package folder | it must hold a `save_points.py` that can rebase a carried profile. The version number alone does not show that |
| The issue record and its successor grid | `--issue-record`, `--successor-grid` |
| The save with its `store` and `queries` folders beside its outputs | the save's own layout |

Naming a configuration (`--config-template`), or `--trust-owner-runtime` on an unmoved save, keeps the earlier
route described below.

From `0.1.0.dev287` the five pinned scripts travel in the save: whenever a configuration is frozen
(`run prepare`, or `chain_restart.py` staging a restart or a continuation), each is copied into the attempt's
`carried-scripts/` folder, checked against its pin, and the configuration names the copy. Every existing check then
reads the copy against the same pin; a reused step's CHECK3 record, which names the reader where it then was, is
accepted only when that is the reader the attempt that wrote it journaled and the one in use is its carried copy. A save whose configuration was frozen before that, or by another tool, carries
them once a restart is staged where the originals are. A recipient supplies only the layout interpreter and the
payload folder.

| Input | Configuration key | Used for |
| --- | --- | --- |
| Delivery materialiser script | `delivery.materialiser.path` | authenticated and used to compute the delivery inventory |
| CHECK3 reader script | `check3.reader.path` | authenticated and used when the driver processes CHECK3 evidence |
| Layout checking script | `layout_check.script.path` | confirmed, then run |
| Interpreter for the layout tool (not carried) | `layout_check.python` | started as a child process |
| Python payload folder (about 7,900 files, 409 MB; not carried) | `layout_check.args` (`--payload`) | read in full by the layout tool |
| Payload audit script | `layout_check.args` (`--payload-audit`) | read once by the layout tool |
| A second materialiser script, an earlier revision than the delivery one | `layout_check.args` (`--materialiser`) | read once by the layout tool |

The person resuming also needs a Python 3.12 to start the chain driver, and a checkout that provides
`tools/runs/chain_restart.py`.

On the moved copy, the driver used the saved issue record. It did not open the original record, its cited grid
path or its 19 evidence and provenance paths. The older split IV1 reader, finaliser and adoption recorded no outside
file access. The IV1 producer, warm and cold, with its heat and interface workers, recorded two kinds of access
outside the save:

- compiled-code caches under the user's local application-data folder (`atlas/`); these can be rebuilt when
  absent or redirected with the `caches` settings;
- temporary files and work folders in the system temporary folder.

These observations cover a moved-folder driver trace on dev281 and individual step traces on dev282 to dev285 on
one Windows host. On the warm producer every Python process seen was traced; on the cold producer that
cross-check was not obtained. Whether the payload folder must travel, or its digest alone can serve, is undecided.
A different machine, drive or account remains untested.

## When the full gate is still required

Run `python -I -B tectonics/verify.py` or an exact profile when the changed route,
evidence writer or assigned stage requires it. A bounded result can pass its named
checks without becoming a full-suite pass. Documentation-only changes use the
[focused publication procedure](CODING_SAFETY.md#5-source-only-check-and-change-procedure),
not an unrelated numerical campaign. A quick, focused, parallel or impact-selected
run is evidence about the tests it ran, and only those. In particular:

- `--ci` omits real tests; its JSON reports `PASS_QUICK_SELECTION_ONLY`, never the gate's status.
- A parallel run reports the same per-test outcomes as a serial run of the same selection (checked once, below), but
  it is not `verify.py`: it does not write verify's source-inventory record.
- An impact selection rests on stated assumptions (below). Use it to select affected
  checks; it cannot replace a full gate or exact qualification explicitly required
  by the route or stage. Reuse adequate unchanged results at the final candidate.

## Test tiers: `SLOW_TESTS` and `--ci`

`tectonics/verify.py` keeps every test in full discovery. `SLOW_TESTS` names measured slow tests by exact test ID, or
by class ID where the class fixture dominates. The current list has 19 entries at the 30 s threshold. `--ci` omits them, either alone (the full discovery, native checks
included) or with one focused profile:

```text
python -I -B tectonics/verify.py --ci
python -I -B tectonics/verify.py --ci --i02
```

`--ci` refuses to combine with `--core`, `--native`, `--acceptance`, `--w01`, `--w04`, `--w05` and
`--w06`; acceptance selections are exact and stay whole. A registry entry whose module the selection covers must name
a discovered test or class exactly, or the run refuses as stale; an entry for a module outside the selection is not
judged. An empty quick partition refuses. The full run, `_checks_passed` (no skips) and the local-bytecode refusal are
unchanged.

The registry was measured at `30a79e6`: wall time per test, or per class fixture, of at least
`SLOW_TEST_THRESHOLD_SECONDS` (30 s) in a full parallel run (14 workers on 16 logical CPUs, so under load). Add or
remove entries only from a new measurement, recording the run; never to make a run pass.

## Debug runs: `--run-profile`

A run without `--run-profile` is Release. `--run-profile stages,stacks,tree` picks any of three instruments: stage timings, stack samples, and a whole-process-tree sample.
`tree` needs `--profile-tool <sampling profiler executable>` (and the tool needs `tree`); the raw file is `profile-tree.raw` in the run's output folder.
The chain sends `tree` and `--profile-tool` only to the producer. With `tree,stacks`, the reader receives only `stacks`.
Read it with `python -I -B tools/atlas.py report profile <active|check-share|callers|rows> <raw file> [view arguments]`; this reads a finished file only.
A `tree` run's recorded command begins with the profiler, so `route2_gate` does not accept it as a peak record: a
profiled peak is not a booking basis.

## `run_tests_parallel.py`

```text
python -B tools/run_tests_parallel.py --root . --python <tested python> --pattern "test_i0[12]_*.py"
python -B tools/run_tests_parallel.py --root . --python <tested python> --serial --pattern "test_i0[12]_*.py"
python -B tools/run_tests_parallel.py --compare RUN_A/summary.json RUN_B/summary.json
```

- **Default selection.** Without `--pattern`, a run uses the tree's full `verify.py` discovery. That is its
  `FULL_PATTERNS`, currently `test_*.py`. For trees without this setting the runner falls back to
  `test_*.py` and `check_native_transport.py`. A default run is therefore never narrower than the full gate's discovery. `--only ID`
  (repeatable) restricts the run to these test, class or module IDs (`test_impact.py select --only-args` prints
  them); `--tests-dir DIR` (default `ROOT/tectonics/tests`) and `--src DIR` (default `ROOT/tectonics/src`, prepended to
  `PYTHONPATH`) name the trees.
- **Units.** A unit is a test class, or a whole module when it defines `setUpModule`, `tearDownModule` or
  `load_tests`, so fixtures keep their meaning. A unit never splits across processes. Units start longest first when
  `--durations` names an earlier `results.jsonl`.
- **Workers.** `--workers N` sets their number (default: the queue ticket's `RUNQ_WORKERS` when set, else CPU count
  minus 2, at least 1). Each worker is a separate process of the tested interpreter, started in `--cwd DIR`
  (default: the root), with:
  - single-threaded BLAS/OpenMP (`OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS`, `MKL_NUM_THREADS`, ... = 1);
  - `PYTHONPATH` beginning with the selected `tectonics/src`, followed by the inherited entries (resolved before the
    worker changes directory);
  - its own short temporary folder beside the inherited one, or under `--tmp-root DIR` (keep it short), because
    several tests budget Windows path lengths from it; `--keep-tmp` keeps those folders;
  - `PYTHONPYCACHEPREFIX` pointing at a cache outside `src` and `tests` (`--pycache DIR`). By default this is a
    new short folder, removed afterwards. A deep cache path plus a deep source path can exceed the Windows path
    limit, and then Python silently recompiles every module in every worker.

  The run refuses a cache inside `src` or `tests`, and fails if any local `.pyc` exists there at the end.
- **Serial group.** `--serial-unit ID` and `SERIAL_UNITS` in the tool run units after the parallel phase, one at a
  time, each in its own new process. The runner isolates `test_regional_multigrid3d.MultigridPlanTests`. Its test
  `test_default_budget_admits_a_nine_cube_...` failed in 2 of 7 shared-worker full runs and passed in every other
  run, including alone on the same trees. Its outcome depends on which units ran earlier in the same process. The
  conventional serial order passes. The cause is not yet identified.
  Eight heat classes also run in separate processes because retained memory can trigger a skip or a budget refusal.
  These are `InwardFinish`, `LowBeside`, `WorkerAllowance`, `GeometryCellRelease`, `Layers`, `RangeCheckOne`,
  `MovingRepresentedSplitAndHistory` and `HeatAccuracyTests`. Their memory limits stay unchanged.
- **Reference.** `--serial` runs the whole selection in one process in discovery order: the conventional run that
  parallel outcomes are compared with.
- **Records.** Results stream to `RUN/results.jsonl` as units finish, in `--run-dir RUN` (default: a new temporary
  folder); `RUN/summary.json` (or `--summary PATH`) is written atomically with
  per-test outcome, seconds and detail, per-unit wall time, counts, the omitted slow tests and the bytecode check.
  Subtests are recorded separately and their parent test is recorded as failed, errored or skipped accordingly. A
  worker that dies or exceeds `--unit-timeout` is reported for every test of its unit and replaced.
  Traced runs bind the clean commit, tracked blobs, actual file hashes and worker runtime/import environment before
  discovery. Keep the program files fixed for the run. When rebuilding a map from an existing trace, the recorder
  checks that snapshot against the current checkout and worker environment. Older traces also need matching recorded
  before and after snapshots.
  The summary (`atlas.dev.parallel-test-run.v2`) holds `root`, `patterns`, `quick`, `only`, `provenance`,
  `omitted_slow`, `serial_reference`, `workers`, `fresh_process_per_unit`, `wall_seconds`, `worker_tmp_root`,
  `pycache`, `tests_selected`, `counts`, `passed`, `local_bytecode`, `units` (per unit `wall_seconds`, `crashed`,
  `timeout`) and `tests` (per test ID). `--compare` reads only `tests` and reports differing outcomes.
- **Exit code.** 0 only when nothing failed, errored or unexpectedly succeeded, every selected test has a result and
  no local bytecode exists. Skips are reported, not hidden; unlike `verify.py`, they do not fail the run.

`--ci` reads the tree's `SLOW_TESTS` (or `--slow-file`, a JSON object of ID to seconds) and refuses a stale entry
as `verify.py` does.

## `test_impact.py`

```text
python -B tools/test_impact.py record --root <clean checkout> --python <tested python> --map .atlas-dev/impact.json
python -B tools/test_impact.py select --map .atlas-dev/impact.json --root . --python <tested python> BASE HEAD
python -B tools/test_impact.py select --map .atlas-dev/impact.json --root . --python <tested python> --files PATH...
```

**Scope.** The map covers the tectonics suite (`tectonics/tests`, `test_*.py`). A
changed test file elsewhere is reported as `outside_scope`, and a changed file that no recorded unit touched as
`untouched`: some other suite (for example the repository-root `tests/`) must cover those. `tools/verify_candidate.py --tier
impact` runs the root suite in that case.

`record` runs every unit in its own fresh process from before the unit is loaded. It uses `sys.monitoring`, which
reports every code object that starts. Functions, methods, lambdas and generator expressions count as execution;
module and class bodies count as import. An audit hook records:

- byte reads by code;
- the sources of `shutil` copies, `sqlite3` connections and `ctypes` loads;
- directory listings;
- process starts.

The import system's own work is not counted: compiling a module it imports, and searching `sys.path`. Numba dispatchers
that compiled are found afterwards by a scan of live objects. The run must be a clean commit. The map records:

- that commit and every tracked file's blob;
- the AST-detected numba files and code-inspecting functions;
- a fingerprint: the interpreter, installed distributions, and the `ATLAS_*`, `NUMBA_*` and `PYTHON*` environment.

`record --from-run RUN` rebuilds the map from a complete earlier traced run of the same clean commit. It preserves
that run's original provenance and refuses missing provenance, source drift, runtime/import-path changes or a narrowed
selection. A second source/runtime check covers map construction itself. Old traced runs without these snapshots
must be recorded again; they cannot be relabelled with the present commit or environment. The v4 map schema makes
this boundary explicit. Outputs must be ignored or outside the repository so they do not dirty the source snapshot.
The map (`atlas.dev.test-impact-map.v4`) holds `commit`, `scope` (`tests_dir`, `patterns`), `fingerprint`, `files`,
`provenance`, `numba_files`, `code_observers`, `units` and `recorded_with` (runner exit, run folder, wall time,
counts, tests selected). `select` refuses a map with another schema.
Inherited `PYTHONPATH` entries are part of the observed worker import paths, including their order. A change selects
all tests. The runner-controlled source/test paths are represented relative to the root so equivalent clean clones
can reuse a map. This records the configured import environment, not arbitrary external file bytes; changing an
external dependency in place still requires a fresh map.

`select` is conservative: a false positive is allowed, a false negative is not. The full rules are in the tool's
docstring. In short:

- **Everything.** Added, deleted, renamed or type-changed files, `.gitattributes`, unknown files, unopened data files,
  a map that differs from BASE in membership, and a different fingerprint all select every test. A file whose content
  differs between the map and BASE is treated as structurally changed.
- **Body-only changes.** A change confined to function bodies selects:
  - the units that ran code of the file, read it or listed its folder;
  - code-inspecting units that imported it.
  It counts as body-only only if it keeps docstrings, keeps generator and coroutine status, and still compiles under
  the tested interpreter with warnings as errors.
- **Other changes.** Any other change also selects the units that imported the file, with their whole modules.
- **Numba files.** These select every unit that compiled a kernel.
- **Always selected.** Units that started a process, skipped or failed a test, or have no trace.
- **Test files.** A changed test file of the suite selects its whole module.

`--files` names working-tree changes against the root's HEAD and applies the same rules. `select --only-args` prints
the selection as `run_tests_parallel.py --only` arguments. `record` also takes `--workers N` (default: CPU count
minus 2), `--durations` (an earlier `results.jsonl`, to start long units first) and `--run-dir` (a new or empty
folder for the traced run).

**Assumptions.**

- Tests are deterministic for a given tree and fingerprint. Re-record after a base commit moves.
- A unit's outcome does not depend on units run before it in the same process. The map is recorded one unit per
  process, and `verify_candidate` runs a selection the same way (`--fresh`).
- A test observes a repository file only in one of these ways:
  - by running its code, importing it, reading its bytes or listing its folder;
  - for units that ran code-inspecting functions such as the identity guard, by inspecting the code objects or line
    numbers of modules it imported.
- A file's existence is covered by the added/deleted rule.

These assumptions were attacked by an independent adversarial review. The handoff lists its findings and what each
change did about them.

**Why package changes select many tests.** Two mechanisms make this a real dependency, not a tracing artefact:

- `ExecutionContext` re-reads every package source file on every verify, so every unit that creates one depends on
  every package source byte.
- Several modules hash their own source when imported.

## `verify_candidate.py`

```text
python -B tools/verify_candidate.py --repo <checkout to clone> --base 30a79e6 \
    --chain first.patch second.patch --combined combined.patch --expect-tree 99878a45 \
    --python <tested python> --tier quick --summary .atlas-dev/verify-summary.json
```

It clones `--repo` without hard links into `--work DIR`, which must not exist (default: a new short temporary
folder; never inside the repository), applies the chain and the combined patch in two working trees, and records
each step in the summary JSON (`atlas.dev.candidate-verification.v1`: `base`, `base_commit`, `work`, `patches` (path
to SHA-256), `steps`, `completed`, `passed` and `wall_seconds`). Each step records its own `passed`; their names are
`trees`, `bytes_and_paths`, `static:<name>`, `root_tests`, `tier` and, after an unexpected failure, `error`:

1. equal tree hashes (and `--expect-tree`);
2. no CR byte in a patch or a changed file; patch paths relative and outside `.atlas-dev/`; the combined patch names
   exactly the chain's changed paths; optional `--forbid-paths` and `--expect-paths` lists;
3. `check_public_paths`, one focused static-check module (`tests/test_public_paths.py`) and the default
   `check_before_commit`; the latter runs `tectonics/tests/integration/test_digest_line_endings.py` and the default I01/I02 selection
   (`test_i0[12]_*.py`) on the Git-normalised candidate export. The selection is skipped only for a nonempty
   set of allowlisted regular file additions or modifications with no skipped entries.
4. one tier through `run_tests_parallel.py`: `quick`, `full`, `impact` or `none`, with `--workers N` (default: CPU
   count minus 2) and `--pattern` (repeatable; default: the candidate's `verify.py` full discovery).
   - `--slow-file` supplies a registry when the candidate tree has none.
   - `impact` needs `--impact-map`. It commits the candidate inside the scratch clone, selects BASE..HEAD, and runs
     the selection one unit per process. It also runs the root `tests/` suite when a change lies outside what the
     recorded suite covers. In that root-suite branch, the exact root module already passed by STATIC is
     reused in the same combined checkout and tested interpreter; the summary records the stem `test_public_paths` in
     `root_tests.reused_static_modules`. Remaining modules retain ordinary discovery, package fixtures and import
     failures. With `--skip-static`, root discovery runs in full and the reused list is empty.

The exit code is 0 only when every requested step passes. During execution the summary has `completed: false` and
`passed: false`; an interrupted run cannot leave a green receipt. Missing required tier arguments refuse before a
scratch run is created. A completed pass is evidence for those commands only; even the full parallel tier is not the
`verify.py` gate and is not scientific acceptance.

Tree/byte failures finish as a completed rejection before static execution. Static failures finish as a completed
rejection before the test tier. The summary retains the actual failure and executed steps. Check-before-commit runs
its line-ending digest check and default I01/I02 selection on a Git-normalised export (the standalone evidence-register
check was retired with `tectonics/evidence/` in #111). Guard and parallel-tier numerical tests remain separate because their import environments,
temporary folders and process isolation differ. No numerical test result is cached or substituted across them.

## Measured at `30a79e6`

These are single runs on one Windows machine (16 logical CPUs, 14 workers, the pinned tested interpreter). They
describe that run, not a performance guarantee.

| Run | Tests | Serial | Parallel | Per-test outcomes |
| --- | --- | --- | --- | --- |
| I01/I02 (`test_i0[12]_*.py`) | 759 | 268.3 s | 103.3 s | identical (759 passed) |
| I03 (`test_i03_*.py`) | 325 | 190.2 s | 34.4 s | identical (323 passed, 2 expected failures) |
| full suite (`test_*.py`, `check_native_transport.py`) | 5356 | not run | 476.1 s | 17 host skips, 2 expected failures, no failures |

The full suite was also run one unit per fresh process, while recording the impact map. Its per-test outcomes equal
the shared-worker run's. Seven later shared-worker full runs, on mutated trees, exposed the one order-dependent unit
now in the serial group.

The I01/I02 and I03 timings predate the short default bytecode cache. Their parallel workers recompiled every package
module, so the parallel times are, if anything, pessimistic.

`SLOW_TESTS` at a 30 s threshold had 22 entries (37 tests, about 19% of the measured unit-seconds). A 60 s threshold
would have had 5 entries (about 6%).

The historical impact map covered 602 units / 5,356 tests. Package edits
selected many tests for the source-identity reasons described above; 71 units
(907 tests) were always selected because they started processes or skipped tests.
These snapshot counts are not a current selection guarantee.

Mutation check: seven injected faults, each followed by one full-suite run. The faults were three package function
bodies, a package constant, a numba kernel, a test helper and a data file. Every test whose outcome changed under
fresh-per-unit execution was selected. The one exception seen in shared-worker runs was the order-dependent unit now in
the serial group. This is evidence for the rules above, not a proof.
