# Retired code

The retirement register that [Retiring old code](REPOSITORY_LAYOUT.md#retiring-old-code) asks for:
one line per retirement. Git history is the archive: read a retired path at the parent of its commit.
Moves are in [SOURCE_MOVES.tsv](SOURCE_MOVES.tsv). Retired development entry points name their [`tools/atlas.py`](DEVELOPMENT_TOOLS.md#one-command-toolsatlaspy) command.

| Retired path | Commit | Replacement or disposition | Reason |
| --- | --- | --- | --- |
| `tectonics/optimisation/working-snapshot-20261113/atlas_tectonics/_private/q297_end_{packaged_factory,pieces,provider_integration}_candidate.py` | `28a4bebf` (dev46) | The second-generation END capture route | Obsolete first-generation END capture |
| `tectonics/optimisation/working-snapshot-20261113/atlas_tectonics/integration_belt_resolved.py` | `4d59e7b9` (dev47) | None; its shared solver dependencies remain | Unused fixed-Cartesian belt solver |
| `tectonics/optimisation/working-snapshot-20261113/atlas_tectonics/_private/private_heat_finish_entry_owned_r1.py` | `c5975d54` (dev48) | `tectonics/src/atlas_tectonics/_private/integration/heat/finish_entry_arithmetic.py` | FINISH entry consolidated into the active implementation |
| `engineering/` | `a7b0ec1b` (#111) | W12 kernel moved to `tectonics/tools/run/w12_{snapshot,executor,store}.py` | Retired engineering work trees |
| `tectonics/evidence/` | `7ed5fe5f` (#111) | Archived at [`1542b8d7`](https://github.com/Atlantispy/atlas/tree/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence) | Historical receipts and milestone verifiers |
| `tectonics/optimisation/` | `2a28dd1e`, `10d2a9eb` (#111), then `c1fb8a77` to `594c02c2` | Archived at [`1542b8d7`](https://github.com/Atlantispy/atlas/tree/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation) | Historical optimisation drivers, workbench and pending trees |
| `tectonics/src/atlas_tectonics/integration/heat/exterior_heat.py` | `01778f62` (#101) | None | Unreferenced `_exact` helper left after `a61afc0d` removed the rest of the module. No active checkout dependency found (`docs/SOURCE_MOVES.tsv` keeps the path); a 9 Dec 2026 scan of the local development folder and run task folders found it only inside self-contained snapshot copies, each carrying its own file |
| `tectonics/src/atlas_tectonics/_private/private_heat_finish_kernel_r1.py` | `8448ed41` (#101) | None; its only reader, the issue-stage charge in `_private/integration/heat/finish_inventory.py`, now holds its size as `FIXED_FINISH_KERNEL_SOURCE_CHARS` | Superseded FINISH kernel kept only so that charge could read its size |
| `tectonics/src/atlas_tectonics/_private/private_heat_finish_kernel_r2.py` | `8448ed41` (#101) | None; the live FINISH is `_private/integration/heat/finish_kernel.py` / `finish_kernel_owned.py` | No repository caller. Its name is not a `REQUIRED_MODULES` / `FRESH_MODULES` / `COMPACT_MODULES` key, though a profile could map a key to any file path. A 9 Dec 2026 scan of the local development folder and run task folders found no active binding: only other checkouts, file inventories and issued snapshot copies, each carrying its own file |
| `tectonics/src/atlas_tectonics/_private/private_heat_low_solver_kernel_r2.py` | `b37170f0` (#101) | None; the live LOW solver is `_private/integration/heat/low_solver_kernel.py` (formerly `r5`) | No repository caller. Its name is not a `REQUIRED_MODULES` / `FRESH_MODULES` / `COMPACT_MODULES` key, though a profile could map a key to any file path. A 9 Dec 2026 scan of the local development folder and run task folders found no active binding: only other checkouts, file inventories and issued snapshot copies, each carrying its own file |
| `shared_generator/` | Deletion commit for [#120](https://github.com/Atlantispy/atlas/issues/120), parent `f3649994` | [Final tree before deletion](https://github.com/Atlantispy/atlas/tree/f3649994353071ee40ed982cca6562d45042498f/shared_generator). New public development bindings cover `development/`, `tools/` and `tests/`. | The Diadem builders and their terrain launcher left this branch. |
| `tools/check_tectonics_environment.py` as a script (its `main` remains) | #104 | `python -I -B tools/atlas.py check environment`; the old entry point exits 2 | One command for the development tools |
| `tools/verify_candidate.py` as a script (its `main` remains) | #104 | `python -B tools/atlas.py check candidate`; the old entry point exits 2 | One command for the development tools |
| `tectonics/cases/plate_reference_use_policy.json` | Deletion commit for dev491, parent `82e60bd9` | `tectonics/src/atlas_tectonics/plates/plate_reference_use_policy.json` | The checkout and installed package now read the same byte-identical policy beside `plates/reference_use.py`. |

Issue #120 retired the six `cleanup.step4.terrain-*` qualifications together with the launcher they checked: `entry-selection`, `private-import`, `load-isolation`, `source-pin-refusal`, `no-fallback` and `launch-source-closure`. The focused Python lint check continues with the retired terrain test removed from its evidence list. The [historical test source](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/shared_generator/engine/tests/test_terrain_reference_integration.py) and the [final check definitions](https://github.com/Atlantispy/atlas/blob/f3649994353071ee40ed982cca6562d45042498f/tools/verification-checks.json) preserve their original scope.

## Kept on purpose

- `tectonics/src/atlas_tectonics/integration/heat/private_heat_cold.py` and
  `_private/integration/heat/cold_bridge.py`: the bridge keeps the public module at its diag20 bytes so the
  strict callable inventory still sees it (`cold_bridge.py:3-8`). Retained until its external consumers
  are established.
- `tectonics/tests/fixtures/i02_workflow_fixtures.py`, `i03_fixtures.py`, `i04_fixtures.py`: `sys.modules`
  shims over the packaged `atlas_tectonics._fixtures.tests` modules. Widely imported by tests, and
  `tectonics/tools/check/check_i01_finite_admission.py` binds `i02_workflow_fixtures.py` in its digest list.
- Legacy identifiers: `_H3_NAME = 'private_heat_compiled_dot_r1'` names the compiled module whose symbols
  the Plan15 assembly policy in `functionals_parallel.py` pins; the `FRESH_MODULES` / `REQUIRED_MODULES` /
  `COMPACT_MODULES` keys (`run_fresh_interval.py` / `run_prepared_restart.py`) index the `modules` table of external run profiles.
