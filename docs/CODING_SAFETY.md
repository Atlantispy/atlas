# Coding Atlas without losing the active route

Navigation and contract descriptions reconciled against public source snapshot
`d7bc3c277235eff4f1a9f31646debb08adf77862` on 3 November 2026.
This is a source-navigation and change-review map, not an installed runtime,
complete call graph, scientific sign-off or replacement for execution bindings.
See [current delivery and acceptance](CURRENT_STATE.md#current-delivery-and-acceptance).

### Legacy document and format bindings

Atlas uses engineering and scientific status, without worldbuilding canon labels.
Existing saved-world formats still emit the legacy literal `WORKING NON-CANON`;
that value is a compatibility field, not an Atlas acceptance category. Changing
the format needs a separately scoped consumer migration.

Thirteen frozen method documents also retain their original wording because live
receipt guards or selected constructor fixtures consume their exact bytes. The
[I01 matrix](../tectonics/docs/I01_CLOSURE_MATRIX.md#1-how-to-read-it) identifies
the column chain and Plan39 fixtures; the W06–W09 workflow owners interpret their
four frozen designs. Mutable owner documents carry current meaning. Documentation
maintenance does not silently repin those inputs or renew scientific evidence.

Historical export inventories, including the retired `optimisation/MANIFEST.json` and the
document rows in the Plan02, Plan22 gate and Plan40 pressure publication records,
retain publication-time prose identities. They do not authenticate today's
mutable explanations. Selected implementation payloads retain their actual
constructor checks. Original-source pins and scientific receipts stay intact when
documentation is edited.

## 1. Choose the route before reading the stack

Paths below are repository paths. The wider R31 generator, runtime R12 and native
terrain R1–R5 stacks left this branch with the `engineering/` tree (#111); they remain
in `main` history and are no longer routes here.

| Requested change | Start here | Retained wiring that matters |
| --- | --- | --- |
| Current W12 tectonics assembly | Repository paths `tectonics/src/atlas_tectonics/mechanics/assembly.py`, `workflow_ports.py`, `tectonics/tools/run/w12_graph.py` | Explicit current producer and read-only consumer use the W12 graph kernel beside it (`w12_snapshot.py`, `w12_executor.py`, `w12_store.py`); the kernel's bytes are part of the binding identity and the job source set. They do not load R31's scientific registry or retarget its historical tectonics operation. Run the focused `test_w12_*.py` seams, including `test_w12_graph_kernel.py`, for changes here. |
| Read-only saved tectonics result connection | Repository path `tectonics/tools/report/read_tectonics.py` | Uses existing native verification/restoration on a temporary SQLite snapshot, never starts or repins a simulation. Keep presentation adapters outside the source-bound package; `tectonics/tests/integration/test_read_tectonics.py` has small guards and explicitly opted-in retained-result checks. |
| Managed W12 UI runs and recovery | Repository paths `tectonics/tools/run/tectonics_job.py`, `w12_job_worker.py` | Trusted local CLI paths; one process-locked worker per jobs root, immutable inputs/source/runtime, cooperative cancellation and original native restore. Focused `test_tectonics_job.py` and `test_w12_job_worker.py` use isolated fake seams; a small authorised process test verifies native parity. No detached worker, new numerical scheduler or silent rebind. |
| Calculated W12 section and saved-time inspection | Repository paths `tectonics/tools/report/view_tectonics.py`, `w12_section_geometry.py` | Read-only native checkpoint catalogue; selected-output restoration and parcel geometry. Preserve source bindings, top-to-bottom compaction order, separate cohort totals, relative depth and signed/masked support curves. Focused `test_view_tectonics.py` and `test_w12_section_geometry.py`; never run a simulation to fill missing saved times. |
| New-world seed/settings contract | Repository paths `tectonics/tools/run/new_world_contract.py`, `new_world.py` | Configuration-only, outside pinned native sources: strict Fixed/Auto inputs, named seed streams, scientific/execution identities and no-overwrite plan persistence. Focused `test_new_world_contract.py` and `test_new_world_cli.py`. Independent random draws never imply independent physical components; dependent crust/plate calculations still require invalidation. No world or simulation is produced here. |
| New-world candidate plate layouts | Repository paths `tectonics/tools/run/new_world_layout.py`, `assess_plate_layout_morphology.py` | Strict step-1 plan consumption; variable exposed-reference size prior; native shared sphere and connected sparse cuts. Focused `test_new_world_layout.py` and `test_new_world_layout_morphology.py`. Preserve one-attempt refusals, source/runtime identities and reference split; descriptive morphology is not geological acceptance. Native package remains unchanged. |
| Seeded starting crust and lithosphere | Repository paths `tectonics/tools/run/new_world_structure.py`, `new_world_thermal.py` | Plate/grid-independent native geological precursor; joint columns, ages and bounded analytical thermal tables. Focused `test_new_world_structure.py` and `test_new_world_thermal.py`, plus the affected project/session seams. Preserve material-reference versus thermal-law distinctions, explicit unknown inheritance, spherical mixed-cell accounts, source bindings and v1/v2 archive compatibility. Native package remains unchanged. |
| Saved new-world candidate projects | Repository path `tectonics/tools/run/new_world_project.py` | Single portable file containing the original plan/report and lossless native atlas. No-overwrite save and read-only source-file reopening through a temporary native store; no regeneration, source repin or simulation restart. Focused `test_new_world_project.py`. Separate from the UI request/presentation project format. |
| Generated regional continuation | Repository paths `tectonics/tools/run/new_world_native.py`, `new_world_evolution.py`, `new_world_job.py` | Actual S2/S3/S4 initial state and native S5 inventories feed full-vector W08 material deformation plus explicitly dry local Airy support. Focused `test_new_world_native.py`, `test_new_world_evolution.py`, `test_new_world_job.py`. Keep source/input checks on cache hits, immutable committed outputs, unknown heat and full normal/shear motion. No global topology evolution, W12 fixture substitution, native source edit or historical repin. |
| Combined new-world acceptance | Repository path `tectonics/tools/check/check_new_world_acceptance.py` | Fixed three-case real workflow, fresh-process continuation and independent finite-area/column-weight checks; source-only tool outside native package. `test_new_world_acceptance.py` checks fail-closed reporting without a campaign. Do not retry rejected seeds, rewrite historical receipts or rerun the matrix just for documentation changes. |
| Portable initial world and regional results | Repository path `tectonics/tools/run/new_world_bundle.py` | New wrapper preserves original source-bound adapters, archive bytes and committed prefixes. `test_new_world_bundle.py` has bounded synthetic archive/lifecycle guards; actual complete/partial portability evidence is separate. Never call submit on import, extract arbitrary member paths, overwrite destinations, copy process locks or repin old jobs. Only the UI owner registers imported job roots. |
| New/Save/Load World native UI adapter | Repository path `tectonics/tools/run/new_world_session.py` | Explicit bounded candidate generation and lossless reopening; path-free machine responses and actual indexed spherical geometry. UI server owns managed file paths and serves original project bytes. Focused `test_new_world_session.py`; preserve current world on refusals and leave UI rendering/server ownership with the UI task. |
| Historical Diadem builders | [Retirement register](RETIRED.md) | The archived terrain, population and species builders left the current tree in #120. |

### Supported routes and packaging state (#69 Box 6)

This inventory covers `remake` through `v0.1.0.dev309` with `atlas-shared==0.1.44`. The checkout tools, desktop builder and development harness have separate owners. The [retirement register](RETIRED.md) records the removals under #111 and #120.

**Eight-stage diagnostic chain.** The [Windows x64 pilot](https://github.com/Atlantispy/atlas/issues/69#issuecomment-7659171265) used `atlas-shared==0.1.39` and `atlas-tectonics==0.1.0.dev290` (`af2a44aa`). The [promoted pair](https://github.com/Atlantispy/atlas/issues/73#issuecomment-7659171448) shared the profile's `native` directory, with one metadata directory per distribution. Root and IV1 passed independent reopen and adoption. Producer steps 1 and 5 invoked `atlas_runtime.py` directly, leaving the console launcher untested by those steps. All 839 Root chunks and 3,572 of 3,575 IV1 chunks matched the reference. The meaning of the 576 differing bytes in three IV1 chunks remains unresolved.

**Wheel packaging.** Dev305 (`767eb808`) brought MI and WP10 onto the shared [native loader](SHARED_ENGINEERING.md) for path, digest and Windows mapping checks. The one-off dev309 check covers installation outside the checkout, payload and import origins, both native libraries, the payload-bound `atlas-runtime.exe` and fresh command assembly without `--launch`. The eight-stage evidence remains specific to dev290. Full-interval runs remain held.

Use only the selected Windows x64 environment for this pilot. The generic wheel filename does not establish platform support. The compact route needs the separately supplied WP10 library and notices at build time. [Both native loaders](SHARED_ENGINEERING.md) resolve resources in the selected package. The former ancestor search is retired. The public checkout alone cannot reproduce the private compact payload. Follow the [Windows pilot installation guide](DEVELOPMENT_TOOLS.md#installing-the-private-windows-diagnostic-pair) to bind the console launcher to the payload interpreter.

| Supported route | Owner files | Packaging and migration state |
| --- | --- | --- |
| `atlas-tectonics` + `atlas-shared` + `atlas-runtime` | `shared/pyproject.toml`, `shared/src/atlas_shared/`, `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/`, `tectonics/src/atlas_runtime.py` | Both distributions use setuptools and a `src` layout. Tectonics pins `atlas-shared[storage]` and registers `atlas-runtime = "atlas_runtime:main"`. The `src` layout uses a local version manifest and allows a sibling `shared/src` fallback. The installed pilot uses wheel metadata. `numba_cache.py` uses imported package roots. `_load_engine` requires the profile's `workspace / native_root` to resolve to the directory containing `atlas_runtime.py`. The direct `run_*.py` and `reopen_*.py` scripts use `parents[3]` and `heat/continuation_guard.py` uses `parents[4]` to locate that same directory (`tectonics/src` or the installed `native`). For moved saves (#126), `run_fresh_interval.py` and the guard use `save_points.workspace_holding` via `relocate_profile` to match the profile's relative `native_root`. Arbitrary site-packages layouts are unqualified. `RestartSources` adds missing profile import roots to `sys.path`. The pilot declares only `native`. Keep the four [heat control](SHARED_ENGINEERING.md) entry modules resolvable by existing profiles ([#127](https://github.com/Atlantispy/atlas/issues/127)). Both paths through the prepared driver inspect the joined signature for `endpoint_checkpoints`. [#38](https://github.com/Atlantispy/atlas/issues/38) covers future I-module slices. |
| `tools/atlas.py` & `tools/runs/` | `tools/atlas.py`, `tools/runs/{iv1_chain,runq,chain_restart,save_layout,check3_receiving_diagnostic_r6,migrate_run_profile}.py`, `tools/*.py` | **Checkout-coupled tooling (unpacked repo scripts; not packaged).** `tools/atlas.py` dispatches fixed repo-relative scripts (`tools/runs/...`, `tectonics/verify.py`, `tectonics/src/atlas_runtime.py`, `tectonics/tools/report/...`) and inserts `shared/src` onto `sys.path` for `run prepare`, `report profile` and `--settings`. `tools/runs/` resolves `shared/src` from repo ancestors or `RUNQ_MACHINE_RESOURCES` / `machine.json` (`shared_src`) and pins checkout `tectonics/src` workspace roots (`native_root`, `_private/` files). |
| `tectonics/tools/{run,check,report}/` | `tectonics/tools/run/` (including W12 graph kernel `w12_{graph,snapshot,executor,store}.py`, `tectonics_job.py`, `w12_job_worker.py`, `new_world*.py`), `tectonics/tools/check/`, `tectonics/tools/report/` (`read_tectonics.py`, `view_tectonics.py`, `w12_section_geometry.py`) | **Checkout-coupled repo/payload scripts (outside the `atlas-tectonics` wheel).** `tectonics/pyproject.toml` packages `where = ["src"]` only. These tools prepend `parents[3]` (`tectonics.tools.*`) and `tectonics/src` (`parents[2] / 'src'`, `examples`, `tools`) onto `sys.path`, bind `tectonics/{cases,docs,examples}` relative paths, and rely on `atlas_tectonics.__init__` or caller `PYTHONPATH` for sibling `shared/src` in checkouts and desktop-staged `resources/atlas` payloads. |
| `desktop/build.py` | `desktop/build.py`, `desktop/prepare_python.py`, `desktop/{main,runtime,smoke}.cjs`, `desktop/ui-snapshot.json` | **Checkout-coupled standalone Windows app builder (`Atlas.exe`); not a wheel installer.** `portable_sources` uses `git ls-files` to select tracked files in the two source packages, `tectonics/src/atlas_runtime.py`, `tectonics/tools/**/*.py`, `tectonics/cases/**/*.json` and `tectonics/requirements`. `copy_native_payload` stages these under `resources/atlas/` and adds `tectonics/examples/w12_column_case.py`, licences and `pyproject.toml` manifests. The builder also bundles the `resources/python` runtime and pinned external UI snapshot. `desktop/runtime.cjs` constructs the clean environment (`environment()`, setting `ATLAS_CHECKOUT` to `resources/atlas`) passed by `desktop/main.cjs` to `serve.mjs`. See [current delivery](CURRENT_STATE.md#current-delivery-and-acceptance) and [desktop README](../desktop/README.md) for `#73` build-tooling and EXE qualification status. |
| `tools/develop.py` | `tools/develop.py`, `development/atlas_dev/`, `development/PROFILES.json`, `tests/test_development.py` | **Checkout-coupled offline stdlib harness (`PUBLIC_SYNTHETIC_DEVELOPMENT_ONLY`).** Creates `.atlas-dev/venv` without `pip`, exposes `development/` via a path-only `atlas_public_source.pth`, computes SHA-256 inventories over `development/`, `tools/` and `tests/` in `atlas_dev.core.source_inventory` while `_DevelopmentFinder` serves `atlas_dev` imports, and runs only the `tooling` profile (`all-public`); separate from wheel packaging and the native scientific environment. |

## 2. The non-obvious injected implementations

The R31 and native R5 adapter seams, the three clone helpers and the static
coding-safety inventory that guarded them left with the `engineering/` tree (#111).
The W12 kernel has no injected implementation: `w12_graph.py` imports it directly.

## 3. Choose focused tests by the changed boundary

These are **paths to inspect**, not commands authorising execution. Existing
source-capture loaders, native libraries and input bindings can prevent them from
running in the public source-only environment. Do not weaken those checks.
The construction tests of the retired Plan 18–22, 30, 31, 40 and combined-runtime workbench builders
are in the [archived revision](https://github.com/Atlantispy/atlas/tree/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench) (#111).

| Changed boundary | Existing focused evidence to inspect/run when authorised and compatible |
| --- | --- |
| I02 common state, ledger, accepted clock or column workflow | `tectonics/tests/integration/test_i02_common_state.py`, `test_i02_evolution.py`, `test_i02_exchange.py`, `test_i02_clock.py`, `test_i02_persistence.py`, `test_i02_workflow.py`, `test_i02_joined.py`; `test_i02_persistence.py` also covers the finite-admission restoration path (`restored()`) and `test_i01_finite_admission.py` the rest of that tool; storage, resource-budget (`test_combined_resources.py`) and job-tool tests where their seams change |
| I04 weakening, belt coverage/products or coupled feedback | `tectonics/tests/integration/test_i04_strength.py` and `test_i04_feedback.py` cover the actual reduced-belt and outer consumer. Retain the missing-upper-bracket-request parent failure and actual numerical negatives. Identify `solve_at`, `BeltTerm`, balance/Newton and `solve_line/resultant`; a route named `advance` or `advance_spatial` is not sufficient evidence. Real product/bulge and stored two-interval gaps remain explicit. |
| I04 plate solve and regional gather/scatter | Inspect `test_i04_driving.py`, `test_i04_partition_sensitivity.py` and the retained external physical-order/Strength/regional qualification definitions on their actual source. Enter the existing `atlas_runtime.application_sources()` lease before fixture imports and keep it through teardown. Compare both matrix axes and mapped rates, forces, residual/work/error fields in physical plate rows and authored mode columns. Free one-exterior and later global/constrained/datum results have distinct actual source/control bindings; the maintenance control is unexecuted. None covers a two-exterior reversal or every current-pose/owned-heat route. |


For a future adapter simplification, require focused evidence for keyword-only
arguments, closure/default handling, private recursion, non-mutation of parents,
source drift refusal and relevant restart/cache paths. Static AST agreement alone
cannot establish any of these runtime behaviours.

The existing tectonics verifier also has explicit `--i01`, `--i02`,
and `--regional3d` selections; see
[focused regression selections](../tectonics/README.md#focused-regression-selections).
These select coverage, not weaker numerical tolerances. No-argument
verification retains the full suite; a selected pass is not a full-suite pass.

## 4. Migration and source-identity boundaries

### Release and Debug runs

Atlas has one execution. A checkout, a test, a worker, the queue and the desktop
start the same way; no marker file, flag or environment variable selects another
checking policy. Each backend's execution identity is captured once per process and
reused. It is a key for caches and checkpoints and is recorded in project/store
manifests and `ExecutionContext.provenance`. Older manifests may carry an
`execution_mode` field; readers accept and ignore it.

A **Debug** run is an ordinary run started with `--run-profile` set to anything but
`off`. `stages` writes per-stage timing and the worker schedule's piece, batch and pause
rows (`dev-stage-timing.jsonl`), `stacks` starts
the stack sampler, and `tree`, given together with `--profile-tool <sampler>`,
records a whole-process-tree profile that `tools/atlas.py profile` reads offline.
The run's receipt records `run_mode: debug`. Debug changes no physical equation,
tolerance, reduction order, step limit, native thread ownership or check; its
timings are diagnostics, not scientific acceptance evidence. Existing
source/runtime compatibility rules still apply: old-version saves are not made
restartable under new code.

- Sanitised public sources cannot be labelled byte-identical to historical private
  execution bindings. A portability implementation needs its own reviewed identity
  and focused evidence. Code approval does not grant scientific acceptance.

## 5. Source-only check and change procedure

From the repository root, Python 3.10 or later, standard library only.
For public tectonics documentation, cases or figure changes, run
the read-only personal-home-path guard and its focused tests:

```text
python -B tools/check_public_paths.py
python -B -m unittest discover -s tests -p test_public_paths.py -v
```

Use the explicit `LOCAL_USER` placeholder for published home paths. Redacting a
historical report requires an old/new publication digest trail; it must not alter
scientific measurements, repin source/runtime identities or claim a rerun.

Before publishing a change to any Python file, commit it and run the lint check
that `quick-tests` runs, with Ruff 0.16.9 on the path:

```text
python -B tools/atlas.py check ruff <last published commit>
```

It reads the rules from `ruff.toml`. Do not list rules by hand, since a shorter list
can pass locally and fail in CI. The check counts the findings in each file and names
the last ones, which may not be the ones you added, so look through your own changes.
`quick-tests` compares each push with the one before. If a new finding does get
published, later runs won't report it, so fix it.

The historical `tectonics/evidence/` receipts, `tools/check_current_evidence.py`
and the [archived register at `1542b8d7`](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/docs/CURRENT_EVIDENCE.md)
were retired from this branch in #111. Known native/runtime drift still requires
honest documentation; do not rerun numerical campaigns just to obtain a label.

For changes to the [tectonics environment record](TECTONICS_ENVIRONMENT.md), pip
inputs or their checker, run `python -B -m unittest discover -s tests -p
test_tectonics_environment.py -v`. With the actual interpreter being checked,
`python -I -B tools/atlas.py check environment --all` (see [`tools/atlas.py`](DEVELOPMENT_TOOLS.md#one-command-toolsatlaspy)) compares installed metadata
with the selected pins without importing numerical libraries or installing anything.
Run that environment check only when the environment or relevant record/checker
has changed or its verification is missing. A metadata pass is not native restart
compatibility or scientific acceptance.

`tools/verification-checks.json` (`verification-checks/v1`) is the check inventory
named in `AGENTS.md`. No tool reads it; it is a reviewed record. Its `coverage` is
`PARTIAL` and its `scope` says what it covers. Every entry of `checks` has `id`,
`module`, `entry_point`, `purpose`, `process`, `owner`, `consumers`,
`classification` with `classification_reason` and `classification_refs` (links
into these documents), `execution` (`stages`, `trigger`, `release_state`,
`debug_state`, `control`, and in most entries `actual_enabled`), `on_failure`,
`affected_by` and `evidence`. Some entries add `qualification_scope`, `cost_note`
or `retirement_basis`. A classification describes the check; it never disables it.

A completion report should contain the changed files, source/runtime-binding
impact, exact checks actually run and their outcome, and untested dependencies.
Keep the report bounded to the request. No repeated broad audit or coordination
acknowledgement loop is needed.

### Before every commit

A Windows working copy can hold CRLF bytes for files that Git stores with LF, so a
check run in place can pass on bytes that no clone receives. Before committing
tectonics code, cases or documentation, run from the
repository root with the tested tectonics interpreter (the I01/I02 modules need
NumPy, SciPy and threadpoolctl):

```text
python -B tools/check_before_commit.py --staged
```

Use this final staged candidate once. The alternative form without `--staged`
checks everything `git add --all` would stage, including unstaged and untracked
files; it is useful before staging, not an additional mandatory pass.
`--staged` checks exactly the index and names each working-tree change it leaves
out. Reuse an earlier result only when the final candidate bytes, relevant tools,
dependencies, configuration and external bindings are demonstrably identical.
If they differ, check the affected final candidate.

Both forms copy the index to a temporary file, export
the Git-normalised candidate bytes and always run
`tectonics/tests/integration/test_digest_line_endings.py` on that export. The I01/I02
test modules also run unless every candidate change only adds or modifies a
regular file in this reviewed navigation/planning-document list:

- `README.md` and `tectonics/README.md`;
- `docs/CURRENT_STATE.md`, `docs/ATLAS_ROADMAP.md`, `docs/CODING_SAFETY.md`;
- `tectonics/docs/TECTONICS_PLAN.md`, `tectonics/docs/OPTIMISATION_REFERENCE.md`.

This is not a general Markdown exemption. Method contracts, evidence, code,
tests, configuration, unknown paths, deletions, non-regular files and ambiguous
or empty changes keep the full I01/I02 selection. In particular, I01 tests read
some method documents as inputs. Extend the list only after reviewing consumers;
do not infer independence from a `.md` suffix. `--full` forces the I01/I02 suite;
an explicit `--tests PATTERN` runs that requested selection. The printed scope
states which checks actually ran. Documentation-only changes still require their
relevant content/link and source-only checks above.

The real index, working tree and Git settings are not changed; like
`git add`, the tool may store Git objects for changed files. It is not an installed
hook and never commits. Qualify changes to the guard or its relevant environment
with `python -B -m unittest discover -s tests -p test_check_before_commit.py -v`.
Those tests use throwaway repositories; reuse adequate unchanged qualification
instead of rerunning it for every documentation edit. A failure names the file:
fix the writer or source line endings rather than editing a recorded digest to
make the guard pass.

Git must not start other programs while the candidate is built. Every Git call,
from the first, disables the fsmonitor hook or daemon and finds hook files only in
an empty private directory; these are per-command options, not setting changes.
The guard refuses, and checks nothing, when a candidate path has an applicable
external clean or process filter (a Git LFS attribute, for example), when a hook
is configured for `post-index-change` (Git 2.54 and later run hooks defined in
configuration as well as hook files) or when the index holds a submodule. A filter
is never skipped, because the bytes without it are not the bytes Git would commit.
Remove an unintended filter, hook or submodule, or check such a commit without this
guard; it is not a general Git sandbox.

### Keep changes and current status small

Use [CURRENT_STATE.md](CURRENT_STATE.md) as the single current checkpoint; update
its affected status and next action rather than prepend dated progress. Do not
keep separate historical document versions; use Git history for committed
versions. Retain necessary method/evidence detail in its existing owner document
and link it. Superseded tectonics-plan status sections are not competing current
instructions; remove stale status as the affected sections are revised. Retire
old code and documents as [Retiring old code](REPOSITORY_LAYOUT.md#retiring-old-code)
describes and record each retirement in [RETIRED.md](RETIRED.md).

When committing is authorised, group one coherent change with a descriptive
message, its focused regression (where relevant), and its evidence-status update.
Do not sweep unrelated dirty files into a large catch-all commit. State whether
source/runtime identities or publication bytes changed, which current claims are
affected, and which evidence remains historical. Reuse unaffected valid results;
rerun only for changed relevant inputs, an unresolved failure, missing necessary
coverage or a mandatory check. Never rewrite an old receipt to make it current.

## 6. Changed expectations and landing obligations

The 16 October 2026 I03–I05 comparison covered remake `1a58e0b`, the heat-repair
tests accompanying composed-r2 and their 4 October fidelity origin. Fifteen test
files differed: five only added obligations, ten changed expectations. No numerical
bound was widened. Atlan accepted A–D/E1–E10 at about 17:53, conditional on no
accuracy loss. This supersedes the original report's earlier acceptance gap;
it unblocked only the expectations side of U2, not merge/run authority or X1/R1
dependencies. The [original comparison](https://github.com/Atlantispy/atlas/blob/1f1d78a6dd2ab3d1c533af9f9b5b79e769ce57fd/tectonics/optimisation/docs/release/EXPECTATIONS.md)
retains complete assertion/provenance details.

| Change | Retained contract |
| --- | --- |
| E1/E2 producer replay | Prepared/stored overlap rows are recomputed from their declared producer before occupancy checks. Forgery refuses earlier with the same code; sliver refusal deadline is unchanged, and occupancy remains independently tested. Restart replay costs bounded extra work. |
| E3 exact rigid sweep | Two former expected failures become ordinary passing equivalence tests at the original C7 bound; disabling the precise map still fails. No added slack. |
| E4 sub-ulp merger tie | Binary64 area totals may tie while exact recorded piece accounts differ (+3/1024 m² in the original case). Rotation follows the larger exact account, deterministically. |
| E5 schema successor | Motion/map IDs remain equal; state ID changes with material schema v3 and survives restoration. Record the new state as a successor observation; never edit the old baseline. |
| E6 density and positions | Identical stock arrays do not establish identical provenance: declared density is part of identity. Shared-face cohorts without explicit footprints refuse rather than invent positions. Legacy records remain inspectable without position records. |
| E7 heat account | Exact balance is over patch heat; piece projection rounding has its own exact residual, and split support is recorded. No tolerance replaces exact balance. |
| E8 physical growth witness | The original fixture's apparent growth was at most 9.09e−13 K round-off against 175 K contrast. A separate hot-base (+50 K) fixture supplies genuine growth; unchanged start/end/zero refusal and passing controls remain. |
| E9 properties | Fixtures explicitly write patch heat; P1 opts into cell means. Corrupt 30-epsilon reference density refuses when a physical field is supplied. |
| E10 approximation | Current `moving_columns` defaults to exact material support (`allow_cell_mean=False`). Legacy controls must pass `allow_cell_mean=True` to average an unresolved mixed face with bitwise-equal layer structure. Coupled feedback uses `material_trace_support` without opting in. Automatic averaging belonged to the pre-#101 primary implementation. See the [P1 contract](../tectonics/docs/I04_I05_PORTS.md). |

For a landing that affects these expectations, reuse an adequate unchanged
comparison or rerun the affected owner comparison with its actual inputs. The
original `rm/reconcile/expect.py` is a private comparison route, not a command
supplied by this public checkout. Refuse any looser assertion bound and bring the
relevant S-line tests and documentation with the method change. Legacy remake records may open with different IDs; an old I05
state without per-column temperatures cannot continue. These contracts do not
authorise editing tests to disguise a rejected method or silently migrating state.

## 7. Conditional compiled-kernel development

The [16 October language assessment](https://github.com/Atlantispy/atlas/blob/1f1d78a6dd2ab3d1c533af9f9b5b79e769ce57fd/tectonics/optimisation/docs/release/LANGUAGES.md)
was a plan, with no installation/compilation/run. Its installed-version facts and
gain estimates remain dated. L2/L3/L5 were accepted as recommended; L4 identity
work was approved for the next planned identity change through assembly. L1 was
a conditional compiler proposal; N1–N4 preparation was deferred to the Step-19
reprofile. Nothing here installs tools, resumes held work or enables a kernel.

Keep the Python reference as the unchanged specification/fallback. Compile only
after Python-level fixes and the final reprofile: normally at least ~10% of
interval CPU for the group and ~5% projected interval saving. The compiler
proposal additionally requires K1/K2 together to retain at least ~15% of interface
CPU. Rank the whole interval, including previously unprofiled driver/recovery/I/O;
component/cProfile shares are not interval timings. Adoption needs measured gain,
D-b parity (all numbers/fields identical, only declared identities differ), required
review and the existing ticket/GO for heavy work. Recommended sequence is K2
rational pilot → K1 Decimal leaf → optional K3 clipping/K4 AOT heat for memory or
packaging. Keep numba where already selected; no wholesale generator rewrite.

| Kernel | Exactness and ownership conditions |
| --- | --- |
| K1 Decimal-80 jets | Cython/libmpdec at leaf granularity using the same library version as the reference. Read live precision, rounding, Emin/Emax, clamp and traps; update flags identically or prove they are unread. Preserve first-of-equals exponent/signed-zero choice and all original trap/refusal positions. Decline subclasses or instance-replaced attributes. A private PyDecObject layout is eligible only with pinned `_decimal` binary/layout self-test; otherwise fall back. Per-operation string conversion was rejected as too costly. |
| K2 rational jets/K3 exact clipping | Cython via the same gmpy2 GMP/MPFR C ABI. Free GMP allocations using GMP, preserve `CEILING_BITS = 2**27`, exact types and shared D5/P4 work charges including settlement/retained surcharges. Honour `ATLAS_EXACT_ARITHMETIC`; do not bypass it with a direct dependency import. |
| K4 heat dots | Retain H3 numba unless a separate AOT memory/packaging case is demonstrated. Existing MPFR operations, original self-tests and strict resource/identity controls remain. AOT saving estimates are not measured whole-heat speed. |

Recommended build route is MSVC v143/x64 plus the Windows SDK and hash-pinned
Cython/setuptools/wheel in a separate build environment using the same CPython
ABI. Never install build packages into the scientific environment. Atlan owns
compiler installation/licence/PATH decisions. Preserve `/O2 /fp:strict`, no fastmath,
FMA contraction or architecture-specific AVX2 requirement, and `/Brepro` without
embedded private PDB paths. Source arithmetic remains in libmpdec/GMP/MPFR rather
than host floating point. Ship only `.pyd`, import self-test and build record;
the compiler/build environment/fuzz harness are not runtime dependencies.

Each build record binds source/shim/library/generated-C hashes, compiler/linker/
Cython versions, flags, import-library/dependency hashes and output digest. Loaded
`.pyd` bytes, version, once-chosen compiled/Python route and build-record digest
join the existing runtime binary identity at first capture; no new reduced boundary
is introduced. The original assessment identified `_decimal.pyd`, `python312.dll`
and probably stdlib fractions/decimal sources as identity gaps. Confirm and close
them in the authorised identity successor, including libmpdec version; do not
claim they were already pinned or silently repin historical records.

Qualification requires import-self-test reference parity (any failure/exception
selects Python), bitwise differential fuzzing, planted mutants, real-call capture/
replay and same-ticket complete D-b control parity. Decimal `as_tuple()` and flags
catch exponent/zero differences; rationals compare numerator/denominator/type.
Cover zero endpoints, signs, exponent/range boundaries, digit-80 carries, cancellation,
huge/tiny rationals and reachable NaN/Inf. Mutants include wrong rounding/precision,
corner order, jet term/truncation, unreduced rationals, zero sign, work charge,
live context and subclass acceptance. Preserve mandated per-kernel independent
review and affected-fix review. Two reproducible builds must agree; otherwise the
shipped pinned binary remains authoritative and a rebuild needs a declared successor.

MPFR/Arb replacing Decimal endpoints is D-c and requires separate method authority/
rebaseline. Rust's second arithmetic stack, FLINT/C++ build burden, python-flint
boundary conversion/dependency and mypyc's limited logic gain did not justify
selection. Compiled libraries already handle most solver/storage/hash work;
memoisation/hoisting and correct identity-boundary policy address repetition
without a language rewrite. Exact original rankings, figures and rejected routes
remain in the linked assessment; no unmeasured gain is asserted here.
