# I02.1: the common physical state around the finite-strain column

**30 September 2026. I02.1 and I02.2 (the package-owned solver
and its continuation, including the prepared-runner ownership correction, section 9)
are reviewed and accepted for their bounded scope. I02.3–I02.8 are now integrated
locally, described in [I02 workflow](I02_WORKFLOW.md); the current-state record
owns final verification and platform coverage.**
This is the first of the eight I02 steps in the [integration plan](INTEGRATION_PLAN.md#i02--common-state-exchange-transactions-and-accepted-time-controller).
It defines the shared state envelope and the initial-state contract of the first
physical route. It does not complete I02, run or continue physics, or establish a
connected world. [Current state](../../docs/CURRENT_STATE.md) owns progress.

## 1. What this step provides

[`integration_state.py`](../src/atlas_tectonics/integration/state.py) holds one
immutable, bounded, versioned **common-state envelope** for the declared initial
state of the first I02 route: the layered constant-drive
[finite-strain column](I01_FINITE_STRAIN.md). In that closed strip, temperature
changes strength and motion, deformation changes geometry and heating, and each
interval inherits those changes. The envelope records everything that later
continuation needs, without serialising prepared operators, functions or pickle.

The envelope itself performs no physics. Since I02.2b its `Continuation` connects it
to the package-owned core, which advances the column and issues successor envelopes
(section 9). Transfers, the store transaction, checkpoints, the accepted clock and
the command workflow are integrated through I02.3–I02.8 in
[I02 workflow](I02_WORKFLOW.md), which also adds the envelope's engine-owned
`restore`; remapping and a user interface belong to later stages. Nothing here
creates material or confers physical admission.

## 2. What an accepted state records

The [I01 contract](I01_PHYSICAL_CONTRACT.md#2-product-and-feedback-ownership) and
[section 4 of the plan](INTEGRATION_PLAN.md#4-architecture-one-evolving-physical-state)
set the required content. Each quantity has exactly one owner and one producer in
the module's `CATALOGUE`; `CommonState.declaration()` reports it with units, support,
status and whether this instance carries it.

| Group | Recorded content | Owner |
| --- | --- | --- |
| Identity | World and scenario labels, named epoch, caller-declared source and runtime SHA-256, SI unit declaration | `StateIdentity` |
| Time and schedule | History start (SI seconds in the epoch), elapsed time since the reference, accepted steps; fixed global schedule `step_s = duration_s/steps`; cumulative step ceiling set by the caller's policy | Global schedule |
| Lineage | `parent_state_id` and `initial_state_id` (both empty for an initial state), `state_id` | Envelope |
| Frame and support | Frame label, strip geometry convention, vertical reference, Gauss control volumes (layer, depth, width) and their `support_id` | Mechanical reference |
| Mechanical reference | Pinned preparation inputs and fingerprint, layer thicknesses, `h0`, overburden `P0`, mechanical density where the closure defines it, pore pressure exactly zero; `w0` is the drive width | Column preparation |
| Thermal reference | Pinned thermal inputs and fingerprint, steady geotherm, capacity `C0`, radiogenic source, thermal density, boundary temperatures, departure basis | Thermal preparation |
| Closure, parameters, policy | The six representation texts, production solver configuration, weakening law, drive, heat fractions, the numerical policy verbatim, stretch/temperature window and 5 K step guard | `ColumnSettings` |
| Column history | Stretch, thermal clock, displacement, log-strain path and quadrature, initial and current departure `theta`, initial and current raw plastic history `kappa`, 14 accounts, counters, extrema, per-point yield counts | `ColumnState` |
| Native payloads | W02 [`MaterialState`](../src/atlas_tectonics/materials/materials.py) cohorts (required); W08 [`W08Inventory`](../src/atlas_tectonics/history/finite_stock_inventory.py) exterior stocks (optional) | Their native owners |
| Unknown here | Elastic stress, melt fraction, absolute elevation, global position, lateral structure, external loads | Later stages named in the catalogue |

Scientific identity covers only these contents. Wall-clock time, host names and
resource peaks are operational records and never enter an identity.

## 3. Handing over the real column

Package code never imports a campaign tool or edits `sys.path`. The caller hands
over the retained preparation's own values; the focused test builds them from
`tools/check/check_i01_finite_strain.py` fixtures.

`ColumnReference(mechanical=..., thermal=...)` takes two mappings with exactly these
keys:

- `mechanical`: `key` (the preparation inputs `(layers, order, closure, gravity)`),
  `fingerprint`, `layer`, `depth_m`, `weight`, `reference_pa`, `density` (`None` for a
  supplied-pressure column) and `thickness_m`.
- `thermal`: `provider` (must be `COLUMN_THERMAL_BASIS`), `inputs` (`thicknesses`, `props`,
  `densities`, `boundaries`, `reference_temperature`), `fingerprint`,
  `mechanical_fingerprint`, `layer`, `depth_m`, `volume_m`, `reference_density_kg_m3`,
  `capacity`, `radiogenic`, `steady_k`, `boundary_temperature` and `thickness_m`.

`ColumnSettings(representation, law, drive, heat_fractions, policy, schedule)` takes
the case representation (six texts plus the two windows and the step guard), the
weakening-law and drive fields, the two heat fractions, the policy and
`{duration_s, steps}`.

```python
state = initial_state(
    identity=StateIdentity(world_id=..., scenario_id=..., epoch_id=..., source_id=...,
                           runtime_id=..., unit_system=UNIT_SYSTEM),
    start_time_s=..., frame_id=..., reference=reference, settings=settings,
    theta0_k=theta0, kappa0=kappa0, materials=cohorts, layer_cohorts=cohort_ids_in_layer_order,
    reservoirs=None, reservoir_basis=None)
```

Every argument except `budget` is required; `reservoirs=None` explicitly declares
that the closed strip has no attached finite stocks. Omitted or `None` required
data refuse. Zero is never supplied for a missing temperature or history.

## 4. What is checked and what is carried as declared

Checked exactly before acceptance:

- The pinned inputs reproduce the retained mechanical preparation fingerprint and
  the thermal-support fingerprint, which also binds the support bytes. A stale,
  stretched or foreign column cannot pose as the `lam = 1` reference.
- The support follows the retained supplied-support rules: whole layers of the pinned
  quadrature order, strictly increasing depths, positive widths summing to each
  layer thickness within the existing `8 (n + 3) u` round-off allowance, and points
  inside their layers. The thermal support must equal the mechanical quadrature.
- Mechanical density equals the pinned layer densities; the thermal inventory
  density equals it for lithostatic columns. Capacity equals `rho cp q0` and the
  radiogenic source equals `q0 A`, both by the preparation's own expressions, so
  scaled units or another support refuse. Thicknesses, boundary temperatures and
  the column total (the kernel's sequential sum) agree. Lithostatic overburden
  cannot decrease with depth. Supplied pore pressure is exactly zero.
- Only the retained representation, production solver configuration, frozen
  stretch/temperature ceilings, 5 K guard and a positive whole step ceiling are
  admitted; steps must fit that ceiling. Any positive finite duration is admitted
  if its time step and step times can be represented (see
  [Long durations](#long-durations)). Weakening, drive and heat-fraction values
  keep their retained domains. Initial temperatures `T_steady + theta0` lie inside
  the declared window.
- Material cohorts share the frame, epoch and history-start time, fill one strip
  cell of the reference width, and correspond one-to-one with the layers by
  material name and reference thickness. Attached reservoirs share the state time
  and their declared enthalpy basis.

Carried as declared and bound into the identity: the prepared overburden values,
the steady geotherm and the source/runtime digests. A later rebuild must reproduce
the first two bitwise; the focused test demonstrates that through the retained
preparation. Constitutive and thermal admission (law certification, the drag-only
window guarantee and the evolve kernel's refusals) stays with the producer. Declared
support is not empirical truth.

### Long durations

An admitted duration is not a claim that the result is accurate. The caller chooses the
number of steps, and long runs need at least two step counts compared.

The former limit of 1e14 s (about 3.2 million years) came from the authored case. No
physical or numerical reason for applying it to every history was found. It also
allowed 1e14 s to be taken in one step, so it did not control time-step error.

The layered case was run once for 1e16 s with 100 times the drag, at 32 points in each
of its four layers. Runs of 64, 128 and 256 steps all completed with closed accounts, and
52 of the 128 points yielded. The table compares 128 with 256 steps, using the I01
finite-strain time gates:

| Quantity | Change | Gate | Result |
| --- | --- | --- | --- |
| Logarithmic stretch | 2.23e-5 | 1e-4 | met |
| End velocity | 1.29e-7 | 1e-4 | met |
| Temperature | 0.00045 K | 0.01 K | met |
| Work and heat | 2.46e-5 | 1e-4 | met |
| Plastic history, worst point | 3.89e-4 | 1e-4 | **missed by 3.9 times** |

Every change was smaller than from 64 to 128 steps.

The same case was later run with 256, 512 and 1,024 steps on `v0.1.0.dev693`. A separate
solver then integrated the same 128-point equations through time, which gives an estimate
of the time-step error itself:

| Steps | Largest plastic-history error | Gate | All five gates |
| --- | --- | --- | --- |
| 256 | 1.70e-4 | 1e-4 | **missed, on history only** |
| 512 | 4.63e-5 | 1e-4 | met |
| 1,024 | 1.20e-5 | 1e-4 | met |

For this case, 256 steps miss the plastic-history gate and 512 meet it. We divide the
largest absolute error by the column's largest gain. The error peaks at 14.2 km reference
depth. The step-count comparison shows a gradual build-up whose cause remains unknown.
Tightening the separate solver's tolerance tenfold changed plastic history by at most
1.7e-8 on the same normalised scale.

The separate solver also repeated the case with 16, 32, 64 and 128 points in each layer.
A result counts as settled if each doubling at least halves the change. At 32 points,
the difference from 128 points plus the last change is:

| Quantity | Share of the 128-point value | Limit | Settled |
| --- | --- | --- | --- |
| Logarithmic stretch | 1.09e-4 | 3e-3 | yes |
| Work of the driving force | 1.21e-4 | 3e-3 | yes |
| Heat | 3.64e-5 | 1e-2 | yes |
| Thermal energy | 1.56e-4 | 1e-2 | yes |
| Mean plastic history | 4.91e-4 | 1e-2 | yes |
| Final stretching speed | 2.64e-4 | 3e-3 | **no: the last change is 0.58 of the one before** |

These are comparisons between grids, not proven bounds. Adding 48, 80, 96 and 112 points per
layer shows that the difference in final stretching speed from the 128-point result varies
non-monotonically across the sampled grids, spanning −2.63e-5 to +1.29e-5 from 80 points up
(a spread of 3.92e-5, or 1.3% of the 3e-3 limit) and staying within about 2.16e-4 from 32 points up.
Much of the scatter comes from the sum over depth, which steps over the point where yielding
stops. For one fixed end state interpolated to each grid, the plain sum spreads by 3.27e-5 from
80 points up. Splitting it at that point, which also adds sample points, cuts the spread to
4.6e-7. Atlas keeps the plain sum, because the spread is already small beside the limit. The
first table's worst point was not compared between grids.

#### Other histories

The separate solver then followed six variations of the same column. The I01 check allows at
most 256 steps, so these comparisons raised that allowance for themselves only.

The first three columns give the largest plastic-history error against the separate solver, at
32 points per layer. The last two give the change between one step count and the next, which is
all a caller can see without a separate solver. The limit is 1e-4, and figures in bold miss it:

| Case | Error, 256 steps | Error, 512 | Error, 1,024 | Change, 256 to 512 | Change, 512 to 1,024 |
| --- | --- | --- | --- | --- | --- |
| The case above | **1.70e-4** | 4.63e-5 | 1.20e-5 | **1.24e-4** | 3.43e-5 |
| 3e15 s with 30 times the drag | 5.70e-5 | 1.47e-5 | 3.70e-6 | 4.23e-5 | 1.10e-5 |
| 3e16 s with 300 times the drag | **4.18e-4** | **1.30e-4** | 3.71e-5 | **2.88e-4** | 9.33e-5 |
| Cohesion and friction fall to a tenth | **1.75e-4** | 4.74e-5 | 1.28e-5 | **1.28e-4** | 3.45e-5 |
| History starts at 0.8, before weakening begins at 1 | **1.63e-4** | 4.43e-5 | 1.19e-5 | **1.19e-4** | 3.24e-5 |
| History starts at 2.8, near full weakening at 3 | **1.63e-4** | 4.74e-5 | 1.25e-5 | **1.16e-4** | 3.48e-5 |
| Force reversed, so the column shortens to 0.862 | **2.33e-4** | 6.19e-5 | 1.59e-5 | **1.71e-4** | 4.59e-5 |

At 512 steps the error is within the limit in six cases, but the change from 256 steps confirms
that in only one. Comparing 512 with 1,024 steps meets the limit in all seven. The separate
solver was repeated with a tighter tolerance wherever its own change exceeded 1% of the limit.
The other four errors against the separate solver fit the I01 tolerances in every case, even at
256 steps.

At 512 steps, the changes from 64 to 128 points per layer are within the I01 depth limits in
every case. Those limits judge the mean plastic history, not its worst point.

Every run reached its end time. On `v0.1.0.dev801`, which supplied the stretching figures, the
3e16 s case and the case starting at 0.8 failed the final check, because heat was calculated
from a second stress solve that did not always match the first. Atlas now uses the first
solve for both, which removes the mismatch. The shortening case includes that change.

For the first case at 512 steps, geometry feedback raises the final speed by 32.8% at 128
points per layer. That figure changes by 0.13% from 64 points (limit 3%).

These cases share one layered column, and both solvers share its equations and inputs. They
don't give a minimum step count for every history. Compare at least two step counts, and look
at plastic history first.

## 5. Ownership, units and bases

Units follow the spelling of the existing export ports in
[`workflow_ports.py`](../src/atlas_tectonics/integration/workflows/workflow_ports.py). Strip extensive
quantities are per metre of strike: accounts in J/m, reference mass in kg/m and
volume in m². W08 stocks are whole kilograms and joules, so they cannot be added to
strip quantities without a declared strike length.

The column's thermal basis is a sensible-heat departure from the fixed steady
reference with constant per-material density and heat capacity. Its departure
enthalpy `w0 sum(C0 theta)` is signed: a cooler-than-reference column has negative
content. This basis is not interchangeable with the common-Gibbs provider or a W08
stock convention. The envelope never sums the two, and refuses a reservoir that
claims the column basis or a thermal support that names another provider.

Native material and reservoirs have disjoint ownership. Every native cohort owns
exactly one layer; a cohort cannot own two layers, and unowned or missing material
refuses. Reservoir rows may not reuse a cohort identity or carry W08 `crust` or
`mantle` kinds, which would be a second copy of lithospheric material. Receiver
provenance stays in the native payloads.

Reference mass `w0 sum(rho q0)` is invariant under affine stretch and the volume
`w0 h0` is conserved. Current geometry is derived from the original reference as
`w0 lam`, `h0/lam` and `z0/lam`; it is never stored as a new reference. A
supplied-pressure column has no mechanical density, so its reference mass is
unknown (`None`), not zero.

## 6. The initial state

The only state issued in I02.1 is the reference state: `lam = 1`, zero elapsed time
and zero accepted steps. Nothing has been booked since the reference, so the 14
cumulative accounts and the counters are exactly zero; running extrema are undefined
(`None`) because no stage has been observed. The initial departure `theta0` and
inherited history `kappa0` are explicit inputs, including nonzero and negative
departures where the declared window permits them. They stay separate from the
current fields that a continuation advances (section 9), and every successor shares
them unchanged. The history start is independent of elapsed time. The native cohort
formation times remain unknown where the scenario gives none.

## 7. Immutability, identity and resources

Proven immutable native arrays are borrowed through the existing
[`snapshot`](../src/atlas_tectonics/_validation.py) rule; every other array is
detached once, so later caller edits cannot change the envelope. Nested metadata is
held as canonical JSON bytes and returned only as fresh copies; array accessors
return fresh descriptors directly over immutable bytes, so editing a returned
array's shape/dtype or its `.base` descriptor cannot reach a retained descriptor.
The payload is still shared without copying. Envelopes are not pickled, `dataclasses.replace` cannot
build an unvalidated copy, and copying returns the same immutable object. Nonfinite,
Boolean, text, masked and wrongly shaped values refuse; signed quantities that
native code allows are preserved.

Identities follow the native pattern: SHA-256 of canonical JSON plus each array's
descriptor and exact binary64 bytes, including the sign of zero. `reference_id`,
`settings_id` (with separate closure, parameter and policy identities),
`column_state_id` and the native payload identities feed `state_id`. Successor states
can therefore share an unchanged reference and settings without rehashing them.

Construction reserves only transient capture workspace in the caller's
[`WorkBudget`](../../shared/src/atlas_shared/execution/budgets.py); this is not an RSS limit, and
retained payloads remain the caller's to account. Metadata is bounded at 512 KiB.
There is no fixed element limit beyond the retained route's own 64-layer,
128-point-order limit.

Adding this module changes the package execution identity: every package source file
participates in `ExecutionContext` source membership, so contexts created before the
addition refuse and new contexts receive a new identity. The loaded-code identity
module list and all existing receipts are unchanged; nothing was repinned. The
three registered whole-package receipts are now historical for the changed source
membership, not failures of their unchanged physical methods. Since repair batch R1
(30 September 2026) the loaded-code set is derived from the package source membership
rather than a fixed list, so new modules are bound automatically; this changed every
package execution identity without repinning any receipt.

## 8. Finite admission is not conferred

`CommonState.admission` is always `NOT_CONFERRED`, for successors as well as the
root. The [finite-admission tool](I01_FINITE_ADMISSION.md) issues states only from its
own retained evolution and, through I02.5, from an accepted ledger
commit that the package ledger re-reads and restores itself
([I02 workflow](I02_WORKFLOW.md#5-saving-reopening-and-continuing)). Passing the
envelope, or a `State` rebuilt from its values and preparation fingerprint, to that
tool is refused. Holding a fingerprint authorises nothing.

## 9. The package-owned solver (I02.2a) and its continuation (I02.2b)

**I02.2a: extraction reviewed.** The coupled
calculation this envelope describes now has one implementation inside the package.
It was moved from the six I01 tools without changing an equation, arithmetic order,
tolerance, type, refusal or deadline check. In dependency order:

| Package module | Owns |
| --- | --- |
| [`_integration_column`](../src/atlas_tectonics/integration/_column.py) | Creep laws, regularised friction, the scalar local solve and the prepared depth quadrature |
| [`_integration_weakening`](../src/atlas_tectonics/integration/_weakening.py) | The fingerprinted column preparation, the weakening law on raw plastic history and the vectorised stress/force response |
| [`_integration_heat`](../src/atlas_tectonics/integration/heat/_heat.py) | The thermal support on the Gauss control volumes, exact modal (ETD2) conduction, the Arrhenius rebuild and once-only heat deposition |
| [`_integration_motion`](../src/atlas_tectonics/integration/_motion.py) | The drive and the force balance against disjoint drag and column resistance |
| [`_integration_thermomechanical`](../src/atlas_tectonics/integration/_thermomechanical.py) | One force-balanced stage with its heat taken from that same solved state |
| [`integration_evolution`](../src/atlas_tectonics/integration/evolution.py) | The finite-strain core and its `evolve` wrapper (split in I02.2b, below): current geometry from the original reference, the thermal clock and its single reused eigensystem, stage weights, refusals and the endpoint re-solved before commit |

The package modules import only the standard library, NumPy, SciPy and each other:
no campaign tool, `sys.path` edit, dynamic loading or copied code. The I01 tools
re-export these same objects, so a class checked with `type(x) is ...` in one tool is
the class used by every other tool and by the package. They keep their case loading,
campaigns, reports, CLI, timings, independent oracles and analytical controls, and
the tool-owned small-strain evolutions of the weakening, motion, heat and
thermomechanical controls. `evolve` keeps its signature and uninterrupted algorithm;
its default path still reuses one eigensystem and warm starts, while the rebuilt
operator and cold roots remain opt-in comparators.

The tools' source bindings now also bind the package files they execute, located
where they were actually imported from. Existing receipts are not rewritten: their
recorded tool bytes no longer match, so their drift checks now report them as stale
rather than current. Adding six package modules again changes the package source
membership and execution identity. New evidence, if needed, follows review.

Focused checks in [`test_i02_evolution.py`](../tests/integration/test_i02_evolution.py) cover a
package-only process that prepares and evolves the real layered column with no tool
importable, exact object identity between tools and package, the absence of a second
implementation in the tools, strict type checks, extension, compression and rest,
reference and input immutability, complete signed accounts, operator reuse and
independent homogeneous oracles. The existing finite-strain checks now patch the
package module that actually runs. Review also completed package-owner bindings
in the three downstream admission/breakup tools. All 13 extraction checks pass
in 1.388 s; 206 methods pass across the eleven focused suites. Two old
source-freshness methods correctly fail because their receipts predate the move.
The nine affected campaign records are historical, not silently rebound. The
dependency-ordered campaign refresh was subsequently captured as successor
evidence, as recorded in section 10 and [I02 workflow](I02_WORKFLOW.md#8-evidence-effects).
This extraction review establishes ownership/execution parity,
not completion of the continuable workflow or a new speedup.

**I02.2b: one continuable core, connected to this envelope (reviewed, including the
prepared-runner ownership correction).** The same implementation is now split around one
immutable prepared `Runner` in
[`integration_evolution`](../src/atlas_tectonics/integration/evolution.py), and
`Continuation` in [`integration_state`](../src/atlas_tectonics/integration/state.py)
connects it to this envelope. In execution order:

1. **Prepare once.** `Continuation(state)` verifies the state (below), rebuilds the
   mechanical preparation from the pinned preparation inputs and the thermal support
   from the pinned thermal inputs, and compares every carried reference byte with the
   rebuild: support layers, depths and widths, overburden, mechanical and thermal
   density, heat capacity, radiogenic source, steady geotherm, thicknesses and
   boundary temperatures, as well as both fingerprints. Any difference refuses, so a
   changed runtime or an edited reference cannot continue a history. `prepare_run`
   then builds the runner with the frozen creep terms and the one reference
   eigensystem, in the production configuration the settings declare, and keeps
   private copies of the checked preparation, support and eigensystem (see
   "Prepared-runner ownership" below). Operators are never serialised, and no later
   piece rebuilds them.
2. **Begin a root.** For a declared initial state, `begin` balances the reference
   stage once and notes it once. Nothing is accepted yet.
3. **Advance whole scheduled steps.** `Continuation.advance(state, steps)` takes an
   integer from 1 to `state.remaining_steps`. The declared schedule's
   `dt = duration_s/steps` is used unchanged: a piece never chooses a new duration or
   budget. Booleans, non-integers, zero, negative and overrunning requests refuse, and
   a completed history cannot be extended by a new continuation. The step
   ceiling, the scheduled duration, the declared windows and the 5 K guard remain those
   of the settings. `integration_evolution.advance` is the one step loop, moved
   unchanged from `evolve`. Each trial works on local candidate values, and only
   accepted steps reach the returned prefix. A stretch-window, temperature-window,
   temperature-step, constitutive or deadline refusal, including expiry after the final
   endpoint solve, returns the exact accepted prefix with the retained status and
   reason; when nothing was accepted, that is the input state itself. An exception
   leaves the input state and the continuation's warm data unchanged.
4. **Issue the successor.** A successor `CommonState` names its parent and root and
   shares the parent's reference, settings, native payloads and original
   `theta0`/`kappa0` bytes. It keeps the root's world, scenario, epoch, frame, history
   start and declared source and runtime identities; a continuation refuses states
   whose declarations differ. I02.5 verifies those bindings on reopen; a source or
   runtime change does not silently rebind an existing history. Its new column record carries stretch, thermal clock,
   displacement, log-strain path and quadrature, the global accepted-step index with
   elapsed time `accepted*step_s`, the 14 accounts, counters, extrema, per-point yield
   counts and the reference velocity and force. It also carries the endpoint
   predictor below. `COLUMN_EFFORT` excludes only
   `counters.evaluations` and `counters.iterations` through `_column_identity`;
   the record still carries both as provenance. The remaining record and exact
   array bytes stay identity-bound. `Advance.status` is `PIECE_COMPLETE` or `HISTORY_COMPLETE` for a
   completed request: finishing a piece is not finishing the history.
5. **Report.** `Continuation.report(state)` returns the retained `evolve` result of an
   accepted state through `finish`. Derived account identities are built on a copy and
   never carried; returned arrays and the final stage are copies.

`evolve` keeps its signature, defaults and output as a wrapper over exactly
`prepare_run`, `begin`, one `advance` of every step and `finish`. Its rebuilt-operator,
cold-root, conduction-off and geometry-off comparators remain `evolve` options; a
continuation uses only the production configuration. `resume` rebuilds a carried
prefix for a state that is not a continuation's own warm head.

**Carried endpoint predictor.** A prefix retains the `x` array and
`rate` of the predictor from which its last accepted endpoint was solved. The
assignment occurs only when the step is accepted, so a later refused trial cannot
replace it. It carries no complete solved stage. `Prefix.carried()` returns fresh
descriptors over immutable values; the successor column stores those same inputs.

The column schema is `atlas.i02-finite-strain-column-state.v2`. Its sixth array,
`endpoint_guess_x`, is finite binary64, one value per material point, or an
immutable empty binary64 array when there was no guess. Its tenth scalar,
`endpoint_guess_rate`, is the finite solver rate, exactly zero with an empty
array. Both enter the existing canonical column identity, retaining the two
effort-counter exclusions. The root has no accepted predictor and carries the
empty array and zero rate. `restore` reads v2 only. An older v1 record has no
predictor, so it's refused, and nothing is migrated or deleted. The refusal can
come from an earlier check, such as a missing field or a different build, before
the one on the schema name.

`Continuation._prefix` uses `begin` for a root and the held prefix for the
identical warm-head state. For another accepted state it passes the column's
owned immutable arrays, accounts, ordered diagnostics and stored predictor to
`_resume_owned`. Public `resume` validates its raw inputs and captures immutable
values before calling the same core. Persisted checkpoints pass through `restore`
before they become issued states. Both paths solve the endpoint once with
the same deadline and `trial=False`. On one build, with identical prepared inputs
and runtime, this gives the endpoint an uninterrupted run held, and later steps
follow bit for bit without replaying accepted ones. A save made by another
build continues with the loaded build's calculation, so it may not match either
build's uninterrupted run exactly.
With `warm_start` disabled the solver ignores the guess in both paths. Reports
use this same route while keeping the held warm head.

Counters, extrema and yield counts still cover booked stages only: the reference
balance once, then a predictor and an endpoint per accepted step. The resumed
endpoint's operational work is reported in `Advance.reconstruction_evaluations`
and `reconstruction_iterations`, never booked twice. The `warm` flag and these
reconstruction counters describe execution, rather than new physical state.
The tests compare pieces inside one session bit for bit. They compare a rebuilt or
new-process continuation with an uninterrupted run within the `1e-8` parity allowance.

**Native payload decision.** The W02 cohorts and any W08 stocks are carried unchanged
with their own date, the history start, and the record labels their roles. The
material inventory is the unchanged reference inventory (partial thickness `h_k` at
`lam = 1`); the exterior stocks, to which the closed strip transfers nothing, are not
re-dated. Current geometry (`w0 lam`, `h0/lam`, `h_k/lam`, `z0/lam`) and temperature
are always derived from the original reference and the accepted stretch at the
state's time; nothing is written back. Re-dating unchanged stocks or committing a
transfer needs their native owners and belongs to I02.3.

**Integrity.** Every call checks the exact types, recomputes the state, column,
reference and settings identities from their records and arrays, and cross-checks
labels, joins, clock and lineage. A look-alike, a swapped part or an edit behind an
identity refuses, as does a state of another root, reference, settings or payload.
Introspection that rewrites a whole envelope and all its identities consistently is
not defended. Nothing confers finite admission.

**Prepared-runner ownership (reviewed correction).** Review found that
the runner kept the preparation, thermal support and eigensystem it was given and
returned those same objects through `Continuation.runner`. Frozen dataclasses and
read-only arrays do not stop a caller changing an array's shape or dtype in place:
reshaping the public weight array made the next piece fail with a `TypeError`, and
reshaping the public eigenvalues produced a false `REFUSED_CONSTITUTIVE`. Accepted
states did not change, but the reusable solver did. `prepare_run` now captures the
checked objects once, straight after the existing checks, as private copies whose
arrays are new descriptors over the same immutable bytes. No payload is copied,
rehashed or factorised; only an array without compact immutable backing, which the
package's own preparations never produce, is copied once. Every piece reads only
these private copies. `Runner.base`, `thermal`, `modes`, `coeffs` and `rebuild` now
return a fresh copy of the same type on every access, so `evolve` and the tools still
accept them; inspection costs only new array descriptors and, for `rebuild`, a small
nested copy. Editing such a copy
(its shape, dtype, `.base` chain or nested rebuild data), or editing the objects
originally passed to `prepare_run` and `begin`, cannot reach a later piece. The
corrupting paths are removed rather than detected, so no new refusal was needed.
Because `runner.modes is runner.modes` is now false, the operator-reuse check instead
requires every inspection copy to share the owned eigensystem's memory. Private
fields, `object.__setattr__`, patched package functions and other deliberate
introspection are not defended.

**Consolidation.** The carrier now takes the stretch and temperature ceilings, the 5 K
guard ceiling, account names, representation texts and limits from
`integration_evolution`; closure names and the preparation fingerprint from
`_integration_weakening`; the 64-layer and 128-point limits from `_integration_column`;
and the width round-off rule from `_integration_heat`. The finite-strain tool
re-exports the same representation. The dependency runs from carrier to core only,
so `evolve` and the tools execute exactly the package modules they did before.
Remaining duplicates need files outside this assignment: the thermal-support
fingerprint is inline in `_integration_heat.prepare_thermal` (there is no owner
function to call), and `tools/check/check_i01_finite_admission.py` keeps
its own `1e14 s` horizon.

```python
from atlas_tectonics import integration_state as common

run = common.Continuation(state)         # rebuild once; verify every carried reference byte
first = run.advance(state, 3)            # three whole steps of the fixed schedule
rest = run.advance(first.state, first.state.remaining_steps)
result = run.report(rest.state)          # the retained evolve result of that accepted state
```

**Evidence limits.** These edits change `integration_evolution`, `integration_state` and
the finite-strain tool, and therefore the whole-package execution identity again. The
nine historical campaign records stay unrebound; the dependency-ordered successor
captures are recorded in section 10 and the workflow's evidence effects. The ownership correction changed the bytes of
`integration_evolution` and `integration_state` again; nothing is rebound. No
campaign, timing or speedup is claimed.

## 10. Checks and remaining work

Focused checks, [`test_i02_common_state.py`](../tests/integration/test_i02_common_state.py), use
order-8 layered and order-4 homogeneous fixtures and run no evolution:

```text
python -B -m unittest discover -s tectonics/tests -p test_i02_common_state.py -v
```

They check the real initial column's two references, units, support, nonzero thermal
and weakening history and native provenance; determinism and content binding;
retained negative enthalpy; refusals for wrong time, epoch, frame, units, support,
reference, provider and duplicated ownership; unknown optional fields; required-input
refusal; caller mutation and alias isolation; resource reservation; a bitwise rebuild
of the references through the retained preparation; and refused finite admission.
A drift guard compares the carried route constants with the retained tool; since
I02.2b it also asserts that they are the package owners' own objects, that the root's
identities recompute from its records and arrays, and that the root carries its
native payload date and role. Passing these checks establishes the carrier contract
only.

Codex review reproduced and corrected a public `.base` descriptor-alias bug and
added the retained duration ceiling. The corrected **16 tests pass in 0.083 s**
on the existing Windows test environment, with no skips. The mutation regression
covers all public reference/history arrays and confirms their immutable payload
is still shared. Static coding-safety and public-path checks also pass; the
coding-safety suite retains its existing Windows symlink-privilege skip. No
physical campaign or performance benchmark was needed for this carrier review.

The I02.2a extraction checks of section 9 passed at review. The same file now also
holds the I02.2b continuation checks. Before the ownership correction, review ran
them: 23 continuation tests pass in 2.503 s and 16 shared-state tests in 0.099 s, and
the affected finite-strain, finite-admission and breakup numerical checks passed,
with the then-stale receipt check still failing. That historical failure is now
resolved by fresh successor captures. The corrected ownership and continuation
checks passed within the final 30 September Git-normalised I01/I02 suite (758 tests):

```text
python -B -m unittest discover -s tectonics/tests -p test_i02_evolution.py -v
```

They use the same tiny cases: the order-8 layered column over eight steps of
`dt = 6.25e12 s` and the order-4 homogeneous layer. Pieces of 3 + 5 and 1 + 2 + 4 + 1
steps must reproduce one uninterrupted `evolve` bitwise inside one continuation. This
covers extension, compression and rest, a signed initial departure and inherited
history, temperature, geometry, clock, displacement, the 14 carried energy accounts
and the report's ten derived totals/relative identities, conservation and every
retained diagnostic. An independently prepared column must
agree at round-off. A rebuilt session must agree within the
`1e-8` parity allowance while booking each stage once. A two-piece homogeneous continuation is
judged against the independent DOP853/Brent oracle, not only against the wrapper. The
retained original-algorithm checks remain. Instrumentation counts stage solves and
refuses any eigensystem, support or preparation rebuild, to show that pieces do not
rerun accepted steps. Other checks cover the whole-step schedule and its exhaustion,
exact prefixes after stretch-window and temperature-step refusals, expiry after the
final endpoint solve, immutable prior states and caller edits, look-alike, swapped,
edited and incompatible states, and rebuilt-reference mismatches of one overburden or
geotherm value. The package-only child process now also continues the route from a
common state. Receipt-freshness checks now pass against the renewed evidence;
they were not converted or skipped.

The ownership correction adds two checks and adapts one. Review's two reproductions
(reshaping the public weight array or eigenvalues), and shape, dtype and `.base`-chain
edits of every inspected preparation, support, eigensystem and creep-term array before
each piece, must leave both successor identities and the reported result bitwise equal
to an untouched session. In direct core use, the caller edits the preparation, support
and eigensystem it handed to `prepare_run`, the arrays it gave `begin`, the inspected
creep terms and, for the rebuilt-operator comparator, its original nested rebuild
mapping and a fresh inspection copy. The pieces must then match an unedited run
bitwise; the comparator, which factorises again at every step, must match at
round-off. The operator-reuse check now requires inspection copies to share the owned
eigensystem's memory rather than be the same object. Its refusal of any eigensystem,
support or preparation rebuild and its stage counts are unchanged.

The remaining I02 machinery is integrated: joint commits of state and finite
exchanges, one accepted clock, save/reopen/continue, the command workflow and
joined verification with measured overhead. The precision repair retains the
original constitutive tolerance and iteration ceiling; failed-step exceptions
also identify the last accepted checkpoint. Fresh finite-admission evidence is
captured. See [I02 workflow](I02_WORKFLOW.md) and the current-state record for
final acceptance; Linux execution remains a separate platform coverage gap.

## 11. Sources

Newly inspected for this contract: the repository's own finite-strain,
finite-admission, weakening, column, column-heat, thermomechanical and motion tools;
the `materials`, `mesh`, `regional`, `tectonic_history`, `timebase`, `_validation`,
`resources`, `reuse`, `storage`, `w08_inventory` and `workflow_ports` modules; and the
finite-strain, column-heat and weakening case records. `tectonic_history` provides
the dated-output and time conventions; the finite-strain route has no dated-history
payload in this step.

Reused I01 evidence: the physical basis and references recorded in the
[finite-strain](I01_FINITE_STRAIN.md) and [finite-admission](I01_FINITE_ADMISSION.md)
methods, which were not reread here. No new papers or external software were
consulted or run for this contract.

Inspected for I02.2a: the six moved tools (column, weakening, column-heat,
motion-coupling, thermomechanical-motion and finite-strain), their focused tests, the
retained finite-admission, column-admission and breakup-closure callers, and the
package `__init__`, `reuse` source inventory and this carrier. The move reuses the I01
methods and their recorded references unchanged; no paper or external software was
newly consulted or run.

Inspected for I02.2b: the package `integration_evolution`, `integration_state` and the
five `_integration_*` helper modules it calls; `_validation`, `materials` and
`timebase`; the finite-strain, thermomechanical-motion, column-heat, weakening and
finite-admission tools and the breakup-closure caller; the finite-strain and
column-heat case records; and the focused state, evolution and finite-strain tests.
The continuation reuses the I01 finite-strain and column-heat methods and their
recorded references unchanged. No paper or external software was newly consulted,
installed or run.

Inspected for the ownership correction: `integration_evolution` and
`integration_state`; the prepared types and helpers they hold (`PreparedColumn` and
`frozen` in `_integration_weakening`; `ThermalColumn`, `Propagator`, `valid_thermal`
and `same_support` in `_integration_heat`); the stage and motion owners; the
`_validation` immutable-view helpers; the finite-strain, thermomechanical-motion,
column-heat and weakening tool fixtures the checks use; and the focused evolution,
state and finite-strain tests. No paper, external documentation or software was
consulted, installed or run.
