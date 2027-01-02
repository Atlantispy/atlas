# Regional mechanics at the start of a step

[`evolution3d.py`](../src/atlas_tectonics/regional/evolution3d.py) connects the
[three-dimensional mechanical solve](REGIONAL_MECHANICS_3D.md) to the joined
regional route. It solves the flow at the start of a step, books heating and
strain, and records the carried state once material and heat have moved.
The next step solves that state with its own driving. The
[joined spatial operators](how-it-works/06-physical-integration.md#moving-geometry-transport-and-heat-limitations)
do the moving and the conduction. The box is fixed, Cartesian and Boussinesq.
This isn't completion of I01, I05, I07 or the planet.

Up to `v0.1.0.dev796` this module also had its own `advance`, which moved
material by a donor-cell method and conducted heat on the fixed box. Only tests
called it. [Retired paths](../../docs/RETIRED.md) links to its last source.

## Physical state and one interval

`PreparedRegionalEvolution3D` takes the existing `BoussinesqMaterial`,
`RheologyProfile`, `DiffusiveScales`, mechanical scales, six mechanical boundary
patterns and explicit transport-correction allowances. Array order is x,y,z,
with z fastest; z increases upwards from the box bottom. All public quantities
are SI. Each immutable state holds component masses (kg), sensible enthalpy
`m cp T` (J), mass-weighted damage, accumulated scalar strain and optional
mass-weighted scalar histories. The latter are not elastic stress tensors.
Temperature is derived, not independently duplicated in the saved state.

The reference density, heat capacity and conductivity are constant in this
branch. Component proportions and temperature change the buoyancy anomaly;
they do not change reference mass. The registered local constitutive law uses
temperature, depth, solved three-dimensional strain rate and, where supported,
carried damage. Cell temperature/damage/composition are piecewise constant;
depth and strain are evaluated at the mechanical Gauss points. No new mixture
viscosity rule, mineral equation of state or experimental calibration is implied.

Constitutive depth is the distance down from the top of the box divided by
`depth_scale_m`: the top face is depth zero, and a Gauss-point depth beyond the
depth scale is refused. `vertical_datum` is recorded in the plan and in every
state but does not move that origin, so a box whose top is not the surface is
still evaluated as if it were; no top-depth input exists. The plan definition
records the convention as `depth`, as the two-dimensional regional route does.

One interval has these steps. Atlas calls `source_stage` for the first three
and `endpoint_from_sources` for the last (no forces are solved there):

1. Solve mechanics and its local rheology together at the starting state.
   The invariant is `sqrt(D:D/2)` with `D=sym(grad u)`, including all three axes.
   The largest absolute difference between the log viscosity used for the
   solve and the log viscosity predicted from its result must be at most
   `1e-8`. The iteration limit is 32, 96 for radial power-law creep
   without plasticity, or up to 32 plain iterations followed by one
   32-iteration safeguarded Anderson fallback (64 total) for radial sources
   with plasticity. The force and work residual gates also apply.
   Those gates are relative to their own operands (see
   [solving and safe reuse](REGIONAL_MECHANICS_3D.md#solving-and-safe-reuse)), so
   the mechanical scales chosen here change conditioning, not acceptance. Each
   mechanical solve that would previously have returned zero or inaccurate velocity
   for small dimensionless loads is now either accurate or refused.
   On the plain law, every such solve starts its fixed-point iteration from
   zero strain rate, using the law's zero-rate viscosity. It never starts
   from the rate left by an earlier solve on the same plan. Radial-strength
   runs override `constitutive_start` in `PreparedRegionalEvolution3D.__init__`,
   start at the declared reference viscosity (`self._cs.viscosity_pa_s`) in
   `PreparedRegionalEvolution3D._radial_mechanics`, and retain the original
   operator in `radial_strength._solve_attempt` (only derived
   `with_viscosity` operators are closed on exit).
   A published result is therefore a function of the
   state, the frozen driving and the plan definition alone
   ([heat and reuse](#heat-and-reuse) gives the reason and the cost).

   For a [radial strength source](../src/atlas_tectonics/integration/coupling/radial_strength.py)
   with a nonlinear creep mechanism and no plastic viscosity in any material,
   Atlas uses [Anderson acceleration](../src/atlas_tectonics/mechanics/anderson.py).
   It combines recent log-viscosity fields using their residuals, then
   evaluates the proposed viscosity in the next mechanical solve. If that
   residual exceeds twice the best so far, Atlas clears the mixing history
   and uses the viscosity predicted by the current solve for the next step.
   The iteration limit forms part of the saved plan. A custom save that
   specified 32 for this case cannot resume under the 96-iteration plan.
   Sources with plasticity still run the original plain fixed-point update up to
   32 iterations first; converging plain solves and existing saves are unchanged.
   If plain iteration exhausts 32 iterations on a plastic source, Atlas restarts
   from the original plan viscosity (the declared reference viscosity for
   radial regional evolution) and runs one safeguarded Anderson-accelerated attempt
   using `POWER_LAW_ANDERSON` for up to 32 more iterations (64 iterations total)
   before refusing. Rescued solves record `constitutive_rescue`
   (`atlas.radial-anderson-fallback.v1`) in the constitutive snapshot and
   in `source_audit` for a start-of-step rescue. Older saves from rescue-capable
   laws may carry `advance.endpoint_constitutive_rescue` from the removed
   end-of-step solve. New saves omit it, and existing saves remain readable.
   Current direct `n=1` creep routes (`plastic_viscosity_pa_s=None`) cannot
   emit this note.
2. Convert solved Q2 velocity to shared conservative transport-face streams.
3. Update the registered BF23 scalar memory by its exact frozen-coefficient
   material-point formula, and accumulate scalar strain. Apply the declared
   volume heating once to donor enthalpy. Optional viscous heating is `2 eta D:D`
   from the actual solve; elastic work and pressure work are not called heat.
4. The joined route moves component masses, enthalpy and scalar histories, then
   conducts heat.
5. Book the carried state from the moved and heated fields. The next interval
   solves its mechanics using the new temperature, composition, damage and
   updated driving. A terminal interval receives no endpoint force test.

This is explicitly **first-order operator splitting**. Driving and thermal
boundary values are frozen over the interval. There is no hidden subdivision,
clipping or elastic/fracture state reset. A failure publishes no new state and
leaves the caller's inputs unchanged.

Tractions and pressures are dynamic, relative to removed reference hydrostatics.
This branch must not supply a pressure-dependent strength law with that dynamic
pressure as though it were total confinement. Imported elastic tensors, moving
surfaces and arbitrary new fields are not silently discarded or evolved.

## Conservative flow, without changing the driving

Continuous Q2/Q1 velocity/pressure elements conserve volume weakly, not exactly
in every transport cell. [`transport3d.py`](../src/atlas_tectonics/regional/transport3d.py) integrates the actual Q2
normal velocity at 3x3 face Gauss points. It keeps both directions when a face
contains simultaneous inflow and outflow; taking just its net sign would lose
real exchange. Signed integration is exact for Q2, whereas positive/negative
stream integration is a stated quadrature approximation.

A prepared [direct solve](REGIONAL_MECHANICS_3D.md#solving-and-safe-reuse) supplies the minimum weighted interior
face-flux correction (`distance/area` weight). Every exterior velocity sample
is unchanged. A globally incompatible boundary flux is refused; an interior
correction cannot repair it. The tiny compatible mean residual is reported,
not erased by changing a boundary. Both absolute velocity correction and its
fraction of the original sampled speed must satisfy caller-declared limits.
The residual check includes an explicit original-flux machine-roundoff floor,
including when a field is projected towards zero. These are numerical method
controls, not scientific error bars or a cosmetic alteration of generated maps.

The joined route reads the face samples and this correction separately from the
solved velocity. It starts from the exact volume that the solved velocity carries
through each face and works out its own correction. Saved plan descriptions still name the
donor-cell method, because plan IDs contain that text. It doesn't select anything.

## Heat and reuse

[`heat3d.py`](../src/atlas_tectonics/regional/heat3d.py) records the heat grid and
properties for saved plan IDs. It solves nothing. It also keeps its earlier
memory booking, because the memory left over decides which mechanics solvers a
plan admits.

The geometry and projection solver are prepared once. Mechanics retains one
operator for exactly unchanged viscosity, plus the last solve result, reusable
when state and driving identities match. Production rebuilds driving each
interval, so a fresh start normally solves anew. Changed viscosity rebuilds
the operator. Atlas never reuses it
because a change merely looks small. Old factors are released before replacement.
The rebuild goes through `with_viscosity(..., release=True)`: the old plan is
closed first, then the new plan reuses only the viscosity-independent mesh tables,
divergence matrix, masks and patterns. The results are bitwise the same as
preparing afresh. `mechanics_method` selects `auto` (default), `gmres`,
`direct` or the
[matrix-free multigrid method](REGIONAL_MECHANICS_3D.md#matrix-free-multigrid-candidate-i072-solver-scaling),
and the choice is part of the plan identity. Under
[`auto`](REGIONAL_MECHANICS_3D.md#automatic-choice-between-gmres-and-multigrid-methodauto),
each prepared operator chooses multigrid or gmres from its own inputs, exactly as
a fresh plan with the same selection allowance would, so a viscosity drifting across the rule's range switches
method at that step. A change of method shares no preparation. The evolution
definition records the selection policy. The mechanical allowance is established
after fixed preparation, leaving room for the stage workspace. It can refuse the
chosen method, but cannot choose another. Every actual reservation still uses the live
budget. A saved state can be reopened under a different limit if the chosen
method still fits. Viscosity
changes can still switch methods under the recorded policy.
Statistics count preparations by resolved method and method switches. Focused
regressions cover compatible budgets and temporary contention
followed by recovery, without rerunning the numerical benchmark campaign.
Source/runtime identities, frame, parent, source and result hashes remain bound.
Admission uses the shared byte budget; it is not an operating-system memory cap.
The projection reserves its direct solver's arrays before building them. Multigrid
reserves native SuperLU initial allocation, factor growth and temporary work
before execution, and checks realised fill with the same model.
The corrected accounting can refuse a formerly admitted grid at the same budget;
it changes neither the equations nor the default 256 MiB limit. See the
[memory model](REGIONAL_MECHANICS_3D.md) for the bounded measurements and admission
examples. This is an allocation estimate, not an allocator or peak-RSS guarantee.

**Declared constitutive start (R7, 1 October 2026).** On the plain law, every
mechanical solve starts its fixed-point iteration from zero strain rate.
Radial-strength runs override `constitutive_start` in
`PreparedRegionalEvolution3D.__init__`, start at the declared reference
viscosity (`self._cs.viscosity_pa_s`) in
`PreparedRegionalEvolution3D._radial_mechanics`, and retain the original
operator in `radial_strength._solve_attempt`. Before R7 the plain law
started from the strain rate of whatever the plan had solved last: another
state, another driving, or the start of an interval that was refused afterwards.
That rate was not an argument, not part of the reuse key and not recorded. The
same state and driving therefore published different result ids and array bits
after a different call order and on a new plan continuing a saved state
(differences from round-off size up to a few parts in 1e9, inside the `1e-8`
log-viscosity tolerance), and near the 32-iteration ceiling the same interval
was accepted on one history and refused on another. With the declared start a
result depends only on its state, driving and plan definition. For radial
sources with plasticity, the saved plan definition continues to record
`constitutive_max_iterations=32` as the first-attempt plain limit rather than
encoding the fallback policy, so existing saves remain readable and a saved
plan ID that previously refused at 32 iterations can succeed via the bounded
Anderson fallback after this version. A reused result is exactly what a
fresh solve of the same state and driving would publish. In the synthetic
fixture a new plan given a saved state and its remaining stocks must reproduce
the continuous run bit for bit under `auto`, `multigrid`, `gmres` and `direct`.
Exact restart of the production chain remains to be verified on the actual
build. Under `auto` on the plain law, the method that prepares each intermediate
operator is fixed too, because the first operator always serves the zero-rate
viscosity. Radial-strength runs instead create the initial operator at reference
viscosity in `PreparedRegionalEvolution3D._radial_mechanics` and retain it in
`radial_strength._solve_attempt`.
Nothing else solved earlier reaches a later result: the linear solvers start
from zero, the retained operator serves only exactly equal viscosity, and the
finite-mode response cache belongs to that one operator.

**The accepted cost.** A state whose viscosity depends on strain rate paid the
full iteration count at both solves of every interval in R7's measurement.
Production now makes one start mechanics request per proposal (potentially
reused) and no end solve. In `runtime_joined_control`, `iteration.propose`
runs before and inside the loop over `interval_predictor_proposals`. Only
the selected proposal advances. The historical R7 timings below predate both
the removal of this module's transport and heat step and the end solve removal.
On the four-interval
3x3x3 buoyancy-driven yielding example used to scope the repair, the iterations
per interval went from 14 and 5 (then 5 and 5) to 14 and 14, and the operator
preparations from 34 to 70, under each of the four methods; its final arrays
moved by at most 6e-10 relative. In a matched scratch measurement on one Windows
machine that was otherwise idle (2 October 2026; a fresh process for each run,
three runs per tree, medians; not an evidence receipt) the whole example took
12.1 s before and 21.5 s after with `direct`, 12.3 s and 22.1 s with `gmres`,
15.3 s and 27.7 s with `multigrid`, and 12.3 s and 22.0 s with `auto`: about 1.8
times the run time for about twice the operator preparations. (The scoping run
of the prototype had recorded 12.6 s and 31.6 s in one unrepeated run.) On the
2x2x2 yielding test fixture a first interval takes 4 preparations where it took
3, and each following interval 2 where it took 1; four intervals took 3.9 s
before and 4.9 s after (4.2 s and 5.2 s with `multigrid`). Constant and
rate-independent viscosity is unchanged (about 2.8 s on both trees). An interval that reached the tolerance within 32
iterations only because of the leftover rate is now refused on every history;
the ceiling was not raised to compensate.

A declared warm start could win the speed back without the hidden input. The
caller would pass the parent interval's accepted mechanics, whose result id
would enter the reuse key and the constitutive records, in the way the
two-dimensional thermochemical route declares its `nonlinear_start` and records
its starting-guess ids. A restart would then need that snapshot as well as the
state and stocks. It is a design item for when a consumer needs it, and is not
implemented. R7's integration retains the deterministic zero start: adding a
saved starting guess is a separate state/continuation contract change, not a
reason to reintroduce an unrecorded cache dependency or raise the iteration
ceiling. The measured nonlinear cost above is retained explicitly.

## What the bounded checks establish

The projection tests cover exact signed Q2 integration, opposite streams through
one face, unchanged boundary samples, declared correction limits and a box with
40 cells along one side. The interval fixture runs `source_stage`, books the
carried state with `endpoint_from_sources`, and runs a synthetic second
`source_stage` with nothing moved between them. The tests check solved
translation on every axis, a flow on a
2 x 25 x 2 box, heat-dependent force-driven motion, the three-dimensional
yielding convention, healing of carried damage, viscous heating booked once, and
cancellation. The small boxes don't show accuracy on a large cube.

Controls added with the declared start (R7) run two yielding intervals under
`auto`, `multigrid`, `gmres` and `direct`. A new plan continuing from a state
rebuilt from its descriptor and arrays must publish the same
second interval as the continuous run, and the first interval solved again on a
plan that has just solved the second must equal its first solution: mechanics
and state ids, iteration records and arrays identical. A
force-driven yielding interval must be unchanged by another interval solved in
between. These establish independence from call history for the tested cases on
Windows/CPython 3.12.14, not for every platform or BLAS build.

Remaining integration is explicit: objective elastic/finite-strain tensor
history, physically supported separation, moving surfaces/ALE geometry, spherical
plate mapping, global transfers and accepted-time feedback. The fixed-box
connection does not replace those responsibilities or forget whole-planet scope.

## Research and existing software actually consulted

- [ASPECT discretisation documentation](https://aspect-documentation.readthedocs.io/en/stable/parameters/Discretization.html),
  especially its locally conservative option: continuous Taylor-Hood pressure
  does not provide cellwise volume conservation. No ASPECT run was performed.
- [Odsæter, Wheeler, Kvamsdal and Larson, conservative flux postprocessing](https://arxiv.org/html/1605.04076v2):
  weighted correction and fixed-boundary compatibility. Its examples concern
  Darcy flow; this velocity-to-transport application and its tests are Atlas's.
- [Becker and Fuchs (2023)](https://doi.org/10.1029/2023GC011179):
  the existing explicit scalar weakening/healing law is connected, not replaced.
- The already documented [Tosi et al. (2015)](https://doi.org/10.1002/2015GC005807)
  constitutive implementation is reused with its own strain-norm convention.
  This pass inspected that code; the publisher fetch was unavailable, so it is
  not claimed as a newly reread paper or a new benchmark reproduction.
- The declared constitutive start (R7, 1 October 2026) consulted no paper or
  external software. It applies the zero-rate start that the two-dimensional
  regional route (`regional_rheology.py`) already uses, and its checks are
  Atlas's own.
