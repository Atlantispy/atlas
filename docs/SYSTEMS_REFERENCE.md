# Atlas systems reference

[Start in plain English](ATLAS_GUIDE.md) · [Implementation status](CURRENT_STATE.md) · [Science guide](../tectonics/docs/HOW_TECTONICS_IS_MADE.md) · [Shared engineering](SHARED_ENGINEERING.md)

Use this page to follow a quantity across system boundaries. The linked method chapters contain the full derivations, choices of discretisation, reference problems and limitations. Symbols below are local to their section. Equations describe the stated model or accounting identity. A link to a design identifies a specification, not evidence that every caller implements it.

## Choose the execution route

| Route | Starting information | Result and scope | Implementation and contract |
| --- | --- | --- | --- |
| Public development | A checkout and an explicit development binding | Reproducible component exercises with public inputs | [Bootstrap and profiles](INDEPENDENT_DEVELOPMENT.md), [development tool](../tools/develop.py) |
| Assembled tectonics | Selected component inputs and dependencies | A supported graph of calculations, snapshots and exports | [Graph](../tectonics/tools/run/w12_graph.py), [executor](../tectonics/tools/run/w12_executor.py), [W12 contract](../tectonics/docs/W12_ASSEMBLY.md) |
| Generated starting world | Seed, settings and initial assumptions | A starting layout and eligible regional experiments | [Job](../tectonics/tools/run/new_world_job.py), [initialisation](../tectonics/docs/NEW_WORLD_CONTRACT.md), [evolution](../tectonics/docs/NEW_WORLD_EVOLUTION.md) |
| Coupled columns | Physical columns, interfaces, time and exchange rules | Accepted updates with model-specific limits | [I02 driver](../tectonics/tools/run/i02_column_workflow.py), [workflow](../tectonics/docs/I02_WORKFLOW.md) |
| Diagnostic intervals | Selected profile, root, store and chain settings | An attempt, reader outcome and, on success, an adopted state | [Chain](../tools/runs/iv1_chain.py), [producer](../tectonics/src/atlas_tectonics/_private/integration/fresh_interval_driver.py), [reader](../tectonics/src/atlas_tectonics/_private/integration/reopen_fresh_restart.py) |
| Inspection | An adopted store, exported summary or supported saved project | Different views of existing data | [Reports](INTERVAL_RESULTS.md), [desktop](../desktop/README.md), [exporter](../tectonics/tools/report/interval_result.py) |

The W numbers identify component work. The I numbers organise integration. Neither is a universal execution order. The [integration plan](../tectonics/docs/INTEGRATION_PLAN.md) separates I01–I05 physical decisions, state, spherical history, initialisation and moving material from I06–I12 process integration, feedback, delivery and acceptance. Follow the caller for the particular experiment. Private source links below explain behaviour and are not public API promises.

## State and units

| Quantity | Representation and handoff | Common interpretation error |
| --- | --- | --- |
| Position and motion | A surface direction needs a radius for length. A rotation needs an axis, sign, frame and elapsed time. | Treating angular speed as uniform surface speed |
| Occupancy | Intersect a material region with a spatial cell. Different materials can occupy distinct portions. | Treating a sampling point or a bounding box as the occupied volume |
| Material | Keep composition, mass, density basis, birth time and inherited history together. | Resetting age on remapping or deriving mass from volume without the density law |
| Thermal state | Energy in J, capacity in J/K, temperature in K, power in W, heat flux density in W/m² | Summing temperatures or treating a flux density as a face transfer |
| Mechanics | Pressure and stress in Pa, force in N and torque in N m under the declared sign and reference convention | Adding a traction directly to a torque |
| Time | Geological age, model elapsed time, accepted interval, numerical substep and elapsed computer time are distinct. | Applying an age increment with the wrong sign or using a runtime as a physical duration |

Use the [common state](../tectonics/docs/I02_COMMON_STATE.md) and [model-specific physical contract](../tectonics/docs/I01_PHYSICAL_CONTRACT.md) for exact field definitions. The [shared formula library](../shared/docs/formulas.md) distinguishes angle, vector, pose and counting operations. For unit directions a and b, the minor angle can be computed as `2 atan2(||a−b||, ||a+b||)`. If a caller already owns the two chords it can use the chord form. A signed orientation requires additional information.

## From a world to a moving plate

1. **Initial conditions.** [Layout](../tectonics/docs/NEW_WORLD_LAYOUT.md) supplies connected regions. [Structure](../tectonics/docs/NEW_WORLD_STRUCTURE.md) describes crust and inheritance. [New World](../tectonics/docs/how-it-works/04-new-worlds.md) follows the seed through thermal initialisation, initial plate motion and regional selection. Preserve which quantities were drawn, fitted, prescribed or solved.
2. **Motion.** A rigid plate with angular velocity ω has instantaneous velocity `v = ω × r` at position r. For a unit boundary normal n pointing from A towards B, `(v_B − v_A) · n` is positive for opening in this convention. Resolve tangential slip separately. Finite rotations generally do not commute. Replaying rotations in a different order can change which region owns a point. See [prescribed motion](../tectonics/docs/W01_REGIONAL_WORKFLOW.md), [spherical history](../tectonics/docs/I03_SPHERICAL_NETWORK.md) and [causal start](../tectonics/docs/I04_CAUSAL_START.md).
3. **Forces.** Column mass distribution determines gravitational potential energy relative to the selected reference. Spatial differences contribute driving forces. The moment of a traction t is integrated as `∫ r × t dA`. Use the declared frame to separate a common rotation from relative motion. [GPE](../tectonics/docs/I01_GPE.md), [basal closure](../tectonics/docs/I01_BASAL_CLOSURE.md) and [thermomechanical motion](../tectonics/docs/I01_THERMOMECHANICAL_MOTION.md) specify the terms and approximations.
4. **Resistance and memory.** Temperature, pressure, strain rate and material affect strength. Elastic deformation can return stored energy. Irreversible deformation can localise, weaken material and dissipate energy. The [strength](../tectonics/docs/I01_STRENGTH.md), [elastic memory](../tectonics/docs/I01_ELASTIC_MEMORY.md), [finite strain](../tectonics/docs/I01_FINITE_STRAIN.md) and [weakening](../tectonics/docs/I01_WEAKENING.md) references define what each experiment carries forward. A prescribed weakening length has physical units and must be distinguished from the numerical cell size.

### The regional calculation

In an incompressible creeping-flow example, `−∇p + ∇·τ + ρg = 0` and `∇·v = 0`. For a Newtonian material, `τ = 2η ε(v)` with `ε(v) = (∇v + ∇vᵀ)/2`. Other constitutive choices change the stress law. A pressure offset, boundary condition or constrained rigid mode can change how a comparison must be made. Integrated resistance must refer to the same region, frame and time as the plate motion receiving it.

[Regional solver](../tectonics/docs/W07_REGIONAL_SOLVER.md) · [Surface and strength](../tectonics/docs/W07_SURFACE_STRENGTH.md) · [3D mechanics](../tectonics/docs/REGIONAL_MECHANICS_3D.md) · [3D evolution](../tectonics/docs/REGIONAL_EVOLUTION_3D.md) · [Evolving mechanics](../tectonics/docs/EVOLVING_MECHANICS.md) · [Regional Stokes measurements](../tectonics/docs/how-it-works/06-physical-integration.md#measure-regional-stokes-accuracy)

The physical Q2 boundary projection solves each velocity component separately. The global condition number still uses the largest singular value across all blocks divided by the smallest across all blocks. Equal masks share the scalar face mass. Changed rounding can invalidate a saved trace and its dependent solutions even when the face moments remain reusable.

For regional dry strength, the normalisation scale includes the magnitude of effective pressure. This matters under tension even when deviatoric stress vanishes. At a discontinuity the selected endpoint and its adjacent cell must agree on ownership. Missing point owners and unsupported endpoint choices raise `MotionReductionError`. See the [regional corrections](../CHANGELOG.md#010dev516---2026-12-20).

## Motion and transfer

The [moving-state method](../tectonics/docs/I05_MOVING_STATE.md) separates transport of history from updates to properties. For a control face with velocity w, oriented normal n and material velocity v, let `u = (v−w)·n`. The two volume streams are the integrals of `max(u,0)` and `max(−u,0)` over the physical face and time. The net outward volume is their difference. Each donor's composition and density determine material transfer. In the limiting case of material moving exactly with the face, this relative flux vanishes.

### When geometry can rule out a transfer

Ordered-grid masks conservatively screen regions and moving fans. Without space for the masks the search visits the full list. Exact tests decide the survivors. Pressure integration can reuse wall geometry across subdivisions and evaluates a fixed shell midpoint with scalar bounds only when the rounding decision is settled.

After chart certification, the [sector exclusion](SHARED_ENGINEERING.md) bounds the projection of the entire moving arc over time and shell radius, including possible interior minima. A lower bound strictly above a wall limit proves zero transfer in both directions. Tangency or uncertainty leaves the remaining calculation in place. Interface checkpoints use contract v2. Earlier v1 records are for offline analysis.

For fixed walls, [rolling lookahead](../tectonics/src/atlas_tectonics/integration/parallel/selection.py) can establish zero flux or zero area before the parent reaches a request. Pending proofs share an 8 MiB cap on the pass budget. The issuing query can reuse a matching proof when the budget admits the work. Unresolved requests follow the ordinary proof and integration path. Near the memory limit, retaining a proof can affect which other work fits.

**Direction and area are separate decisions.** On a rigid rectangular wall the normal velocity is affine in the two wall coordinates. Its extrema occur at corners. If the minimum is nonnegative or the maximum nonpositive, [the wall calculation](../tectonics/src/atlas_tectonics/integration/geometry/wall_measures.py) can omit the impossible direction and the velocity clip for the remaining direction. Geometric coverage still matters. Opposite signs at different corners require both directions. A boundary common to two sides of a paired moving interface needs one cut in the geometric leaf. The Taylor calculation retains its own ordered inputs.

### From candidate contact to accepted volume

| Operation | Mechanism and scope | Source |
| --- | --- | --- |
| Partition | Work box by box. Exclude boxes outside all radial layers. Where a plate needs fresh support, reuse its selected ownership fans within that box. | [Partition and physical enclosures](../tectonics/src/atlas_tectonics/integration/geometry/differential_geometry.py) |
| Route | Distinguish endpoint occupancy, fixed walls and moving interfaces. Keep the physical sign and neighbour identity even when evaluation is delegated. | [Differential ALE](../tectonics/src/atlas_tectonics/integration/geometry/differential_ale.py) |
| Exclude | Prove that retained cuts leave at most a lower-dimensional intersection for the time span. Two generators both lying in a plane do not alone prove zero area. | [Zero-area predicates](../tectonics/src/atlas_tectonics/integration/geometry/interface_exclusion.py) |
| Integrate | Start with geometric bounds for both streams. For an unresolved radial face, use moving coordinates, linear cuts, circular boundaries and first moments. | [Moving moments](../tectonics/src/atlas_tectonics/integration/geometry/moving_interface_moments.py#L934) |
| Refine | Intersect valid Taylor and geometric bounds. A certified event can split the span into two sides with known signs and a narrow interval retaining the geometric method. Otherwise subdivide within the leaf budget. | [Time subdivision](../tectonics/src/atlas_tectonics/integration/geometry/moving_interface_moments.py#L1937) |
| Deliver | Keep physical enclosures distinct from the selected conservative amounts and the mesh used for heat. The selected amount alone cannot reproduce a physical witness. | [Mesh construction](../tectonics/src/atlas_tectonics/integration/geometry/differential_mesh.py), [transport limits](../tectonics/docs/how-it-works/06-physical-integration.md#moving-geometry-transport-and-heat-limitations) |

Here ALE means arbitrary Lagrangian–Eulerian. Material can move relative to the calculation grid. The calculation must reconcile the occupied volume at both endpoints with the transfers during the step. A valid balance does not uniquely determine which of several admissible paths carried the material. See the [implicit chain measurements](../tectonics/docs/how-it-works/06-physical-integration.md#measure-implicit-transport-on-a-chain) and [tie handling](../tectonics/docs/how-it-works/06-physical-integration.md#when-physical-ordering-leaves-a-choice).

**Component volumes.** A partition that only needs non-emptiness can avoid a volume sum for a non-degenerate clipped box. For a requested enclosure, a root already meeting the stop rule stays out of the refinement queue. The [component query](../tectonics/src/atlas_tectonics/integration/geometry/differential_geometry.py) can bound the outer polyhedron in local coordinates, rounding the limits outwards on a dyadic grid. It trims when at least one side falls to at most three quarters of its length and splits the longest side when refinement is needed. The collar shell calculation also splits the longest side but omits this trim. Different subdivisions can give different valid bounds at the same requested width. Compare enclosures and downstream acceptance separately from byte equality.

### Reusing exact geometry

The [dual geometry route](../tectonics/src/atlas_tectonics/integration/geometry/dual_geometry.py) passes the selected edge volumes to [graph assembly](../tectonics/src/atlas_tectonics/integration/coupling/spatial_ale.py). Once those values are fixed, another circulation solve would repeat the selection. The geometric graph owns its copied bounds. This reuse keeps the material and geometric accounts distinct.

For a directed quadratic flux, [native projection](../tectonics/src/atlas_tectonics/integration/geometry/native_projection.py) maps the requested rectangle to the unit square. Along each axis the quadratic power coefficients `(a,b,c)` become Bernstein coefficients `(a, a+b/2, a+b+c)`. The minimum and maximum of the nine resulting coefficients enclose the polynomial because the basis weights are non-negative and sum to one. The GMP route uses exact rationals and returns reduced fractions. The Python route remains available. [Taylor arithmetic](../tectonics/src/atlas_tectonics/integration/coupling/q2_directed.py) skips known zero coefficients while still evaluating the leading division or square root to determine whether the branch is valid.

## Heat from equations to stored values

For a fixed cell during a conduction substep with constant capacity C, write `E = C T`. With source power P and integrated face energy F positive out of the first owner, `E_new = E_old + P Δt − Σ s F`, where s is +1 at the first owner and −1 at the other. This accounts for a shared face once with opposite signs. External flux remains in the domain budget. An advective or phase-change step needs its own transported enthalpy and latent heat terms.

**Select the correct experiment.** [Vertical columns](../tectonics/docs/W03_THERMAL_COLUMNS.md), [moving column heat](../tectonics/docs/I01_COLUMN_HEAT.md), [lateral exchange](../tectonics/docs/I01_LATERAL_HEAT.md), [oceanic plate cooling](../tectonics/docs/W06_COOLING.md) and the composed spatial solve have different domains and assumptions. Their accuracy results are not interchangeable.

### Composed spatial solve

1. **Dispatch.** [The forward kernel](../tectonics/src/atlas_tectonics/_private/integration/heat/forward_kernel.py#L643) first considers a completed issue, a saved predictor pair and a saved low-order predictor. A fresh step with insulated or prescribed-temperature faces can use the degree-two hybrid high-order (HHO) route. Nonzero prescribed outward power and restored predictors use the older route. The word *direct* in the route name does not imply a global direct factorisation.
2. **Local equations.** The high-order operator represents variation within cells and on faces. Its geometry uses directed rounding where both enclosing values imply the same working value, with exact arithmetic for ambiguous cases and simple dyadic boxes. Compatible translated interior cells can share read-only local matrices. Equal volume alone is insufficient.
3. **Elimination.** In a block system with cell block A, couplings B and C and face block D, eliminating cell unknowns gives `(D − C A⁻¹ B) f = b_face − C A⁻¹ b_cell`. This is a description of elimination, not a requirement to form an inverse. Each internal face keeps six modes. Distinct faces between the same cells retain their own unknowns.
4. **Solve and recover.** The [regional solver](../tectonics/src/atlas_tectonics/_private/integration/heat/hho_k2_solver.py#L1569) groups faces by cell pair. A generalised eigenproblem chooses coarse modes. Local pair solves and a coarse correction precondition the iterative face solve. Recover cell values and assess the original equations. See the [solver limits and residual criteria](../tectonics/docs/how-it-works/06-physical-integration.md#solve-the-composed-heat-step).
5. **Transfer.** [The two face actions](../tectonics/src/atlas_tectonics/_private/integration/heat/hho_k2_solver.py#L2045) enter one signed transfer, `Δt (a₀ − a₁)/2`, in 288-bit working precision before conversion to a stored floating-point value. This convention assumes outward actions on both sides. A boundary face uses its single action.
6. **Correct.** The [inward correction](../tectonics/src/atlas_tectonics/_private/integration/heat/hho_k2_finish.py#L462) tries to keep the high-order answer. The low-order calculation supplies a fixed admissible temperature range. Active constraints drive a weighted graph solve. Differences in potentials adjust a shared transfer, changing the two stocks in opposite directions.
7. **Represent.** When necessary, an eligible internal transfer can move to an adjacent floating-point value. In local units each choice has a power-of-two weight. [The row calculation](../tectonics/src/atlas_tectonics/_private/integration/heat/hho_k2_finish.py#L40) includes the temperature recovered from the rounded stock. A tree propagates feasible alternatives to a root and recovers one assignment. Cyclic components use a search capped at 100,000 nodes. Reaching the cap leaves feasibility unresolved.
8. **Issue.** A discrete assignment still has to meet the physical acceptance conditions. Closed source-free steps require a non-increasing quadratic measure for the exact account, rounded stocks and exposed temperatures. A refusal can occur after a satisfactory linear solve. The [rounding fixtures](../tectonics/tests/integration/test_heat_inward_finish.py) include parallel faces and incompatible choices. [Core solver cases](../tectonics/tests/integration/test_heat_hho_k2_core.py) exercise the upstream calculation.

### Material changes and surface response

| System | Quantities that must cross the boundary | Detailed reference |
| --- | --- | --- |
| Phase equilibrium | Material basis, composition, pressure, temperature and valid provider domain. Account for phase energy when the assemblage changes. | [Thermodynamic provider](../tectonics/docs/I01_THERMO_PROVIDER_CONTRACT.md), [pressure](../tectonics/docs/I01_PHASE_PRESSURE.md), [partition](../tectonics/docs/I01_PHASE_PARTITION.md), [energy](../tectonics/docs/I01_PHASE_ENERGY.md) |
| Melt pathway | Melt produced, retained, segregated, routed and delivered. Receiver increments require corresponding donor withdrawals. | [Segregation](../tectonics/docs/I01_MELT_SEGREGATION.md), [routing](../tectonics/docs/I01_MELT_ROUTE.md), [receiver](../tectonics/docs/I01_MAGMA_RECEIVER.md) |
| Faults and topology | Geometry, slip, connectivity and available rock. A strength threshold alone cannot establish material separation. | [Faults](../tectonics/docs/I01_FAULT2D.md), [separation](../tectonics/docs/I01_SEPARATION_LAW.md), [junctions](../tectonics/docs/I01_JUNCTION_REORGANISATION.md), [joined boundaries](../tectonics/docs/W08_JOINED.md) |
| Vertical response | Temperature and density affect support. Convert loads to common units and reference before combining thermal, water and sediment effects. Count each load once. | [Thermal support](../tectonics/docs/W03_THERMAL_SUPPORT.md), [loads](../tectonics/docs/W04_COLUMN_LOADS.md), [water and flexure](../tectonics/docs/I01_WATER_FLEXURE.md) |
| Water and sediment | Available storage, actual liquid stock, spill connection, entrainment, deposition and export. Routing geometry and physical beds serve different purposes. | [Water](../tectonics/docs/W09_WATER.md), [surface process design](../tectonics/docs/W09_SURFACE_PROCESSES.md), [surface workflow](../tectonics/docs/how-it-works/03-coupling-and-reliability.md) |

## Execution and resources

**Who owns what?** The parent decides which result to use in physical order. A worker evaluates a request. [Hardware admission](../shared/docs/machine.md) determines which widths fit. The [rolling scheduler](../shared/src/atlas_shared/execution/schedule.py) uses the admitted session, estimates of serial work and worker overhead, and a bounded view of later requests. Its [integration caller](../tectonics/src/atlas_tectonics/integration/parallel/selection.py) supplies domain-specific estimates. Time, item count and transport capacity all matter.

A worker that completes a prefix can return an unfinished suffix. The suffix may appear in later submissions. Count unique adopted requests separately from offers, dispatch entries and returns. Parent waiting is part of elapsed time. Adding that wait to the duration of calls that already include it double counts the same seconds. Compare a complete critical path at matched workload and resources before crediting a speedup. Both fixed-wall and moving-interface workers can return work when the planned batch time is spent. The cutoff acts between requests. A single expensive request can overrun the estimate.

**Arithmetic and memory.** A filtered predicate can take a fast path when its bounds settle the required sign. An inconclusive filter must leave the decision to the appropriate fallback. Different operations need different guarantees. A close numerical temperature and an exact topological decision are distinct requirements. [Arithmetic contracts](../shared/docs/exact.md) and [shared operations](SHARED_ENGINEERING.md) identify the appropriate helper. Compiled paths have their own eligibility and equivalence limits. The compiled wall clip follows the selected exact backend. With `ATLAS_EXACT_ARITHMETIC=python` the compiled module is unavailable. For Fraction inputs exceeding the combined 2^27-bit ceiling, the ordinary implementation takes the call. The wall route enforces the GMP operand limit through its lease. Calling the raw GMP kernel directly bypasses that lease.

[Budget and lifetime machinery](../shared/docs/execution.md) accounts for live allocations and work. A borrowed record depends on its owner. Streaming permits release of earlier items only once consumers no longer need them. Logical reservations, process private commit and resident memory answer different questions. A return to zero reservations says nothing about the largest working set during a solve.

### Heat solver memory and time

**Coarse correction.** By default, if predicted factor storage exceeds half the root memory budget, the [algebraic hierarchy](../tectonics/src/atlas_tectonics/_private/integration/heat/hho_k2_coarse.py) groups strongly coupled pairs and factors only the last level. With one mode per pair the correction uses a V-cycle. Wider pairs retain multiple low-energy modes and automatically allow up to four inner iterations. A changed route can prevent live restore. Older algebraic records lacking the pair count, mode selection or effective inner limit cannot establish compatibility. The [policy and convergence limits](../tectonics/docs/how-it-works/06-physical-integration.md#solve-the-composed-heat-step) matter even when the hierarchy fits. If a coarse matrix has more stored entries than its parent, the hierarchy switches to unsmoothed transfers and retains that choice at deeper levels. Fewer unknowns alone need not reduce storage.

**Assembly.** Flat cell, face-group and factor tables share local layouts. Sparse coarse products count distinct reachable columns before allocation. Fixed-temperature wall stencils find nearby cells on demand and reserve space as the fit grows. Temporary pair storage ends before coarse assembly. The direct route sizes the stiffness store once at an upper bound or writes it to disk. This avoids holding successive in-memory copies as the table grows.

**Iteration.** For [flexible GMRES](../tectonics/src/atlas_tectonics/_private/integration/heat/hho_k2_solver.py#L1760), let `n` be the number of unknowns and `r = 40` the restart length. The preconditioned vectors Z require `8rn` bytes when resident. Atlas compares that size with the spill threshold, then prices the Arnoldi basis V at `8(r+1)n` bytes alongside the chosen Z storage and live workspace. If that combination exceeds available memory, the default route spills V too. Disk replay shares one strip sized for the larger of the two transfers. The forward diagnostic `krylov_basis` reports V and Z separately. Chunked reductions can change rounding, so compare residuals and physical acceptance before drawing conclusions from byte differences.

**Recovery.** Both coarse routes can run the two per-pair preconditioning passes as compiled loops. Non-finite output triggers the earlier loops. Floating-point order can change the last digits, so the original acceptance criteria still apply. During recovery, fixed neighbour and wall contributions seed each pass with their exact partial sum. Rounding the seed to a single working value before adding the changing terms would lose that property.

The solver chooses storage separately for stiffness blocks, sparse row indices and Schur values. The default spill threshold is the larger of 16 MiB and a quarter of available bytes. [Bounded mappings](../shared/docs/execution.md) limit the active file range. Sparse traversal preserves column order and the 512-column grouping used for backward error even when a window splits a column. Shared-face corrections can be retained across loads.

In the [dev358 regional C3 comparison](https://github.com/Atlantispy/atlas/commit/4a75e356d5ca5ba2ac1784754fbbfa33974f85d5), forced 64 MiB file windows reduced peak working set from 2,238 to 841 MiB against dev356. Preparation and solve time rose from 153 to 333 seconds. Retaining corrections added about 82 MiB of committed memory. Forced RAM timings were 158 and 156 seconds respectively. These measurements cover forced storage choices on C3. Automatic selection and whole-interval performance remain unmeasured in that comparison.

**Reading overlapping times.** The [low-order predictor](../tectonics/src/atlas_tectonics/_private/integration/heat/functionals_parallel.py#L2797) can run beside high-order assembly on a metered call with multiple heat workers configured, sufficient memory and no assembly observer. The provisional threshold is 2,048 cells **or** 8,192 faces. The child ends before solver preparation. Check `low_beside` even when `workers` is 1. With a child result, the low-predictor stage times its retrieval. The child record gives start, run and wait times. Adding its run time to assembly would count concurrent work twice.

In the [dev405 experiment](../CHANGELOG.md#010dev405---2026-12-19), a 9,261-cell cube took 40.23 and 40.43 seconds sequentially versus 37.72 and 37.14 seconds with overlap. The predictor took about 6.9 seconds, but assembly rose from roughly 12 to 16 seconds. The cause of that increase is unresolved. The largest sampled memory figure rose from 945 to 1,015 MB. These are measurements of the earlier file-transfer implementation. The later Interval 2 measurement below used a different mesh and transfer path.

The [dev531 diagnostic continuation](https://github.com/Atlantispy/atlas/issues/123#issuecomment-7901376318) reused steps 1–8 from dev529. The second interval took 577.1 seconds through adoption, including 488.8 seconds in the producer and 84.0 seconds in the independent reader. Predictor work took 152.86 seconds with zero recorded parent join wait. This establishes overlap on that input. A paired serial run would be needed to quantify the saving. Later changes to transfers and coarse correction are outside this measurement.

**Worker memory.** The LOW estimate includes 48 KiB per cell or face. Limited memory can move the work back into the parent. The writer estimates row sizes before encoding, reserves parent write buffers and splits oversized multi-row frames. High-precision assembly polls between blocks of 16 rows. After the child solves with exact conductances it sends the binary64 values the parent consumes, retaining the original value on conversion overflow.

**Coarse work.** Sparse indices widen where needed. Cell counts, pair ranks and direct leaf solves still have 32-bit limits. In a K-cycle, a second recursive correction becomes eligible when the next level has at most 40% of the rows at the previous branching point, initially the root. This limits repeated visits when coarsening is slow. It does not guarantee a reduction in total iterations.

**Arithmetic order.** [Multiple right-hand sides](../tectonics/src/atlas_tectonics/_private/integration/heat/mpfr_lu.py) share ordered triangular rows and pivot swaps within a basis solve. Each column retains its own ordered arithmetic. During recovery an exactly zero face residual permits exit at `k=0` only when the convergence criteria already pass. The [inward correction](../tectonics/src/atlas_tectonics/_private/integration/heat/hho_k2_finish.py) applies nonzero signed transfers before adding each exact residual once. This avoids carrying large residual denominators through every face update.

### Persistence and continuation

Adjacent historical rotations with equal angular velocity vectors and positive durations can share a single summed duration. The current interval stays separate. [Endpoint saves](../tectonics/src/atlas_tectonics/integration/endpoint_checkpoints.py) use the same convention as [carried geometry](../tectonics/src/atlas_tectonics/integration/geometry/differential_geometry.py). On the first continuation from a pre-dev532 save, `chart_containment_mismatch` can trigger recomputation for an older, uncollapsed chart.

[Compact mesh tables](../tectonics/src/atlas_tectonics/_private/codecs/mesh_tables.py) can transfer support bytes without decoding an object. An eligible in-memory support can use the compiled emitter when workspace fits. Published in-memory meshes can format their canonical rational pairs directly. Reopened segments still normalise pairs. A spatial recipe reader collects identities and widths when a proof collector is present.

**Reusing an endpoint.** Within one root query the cone and plane proofs can share vertices and ordered rigid planes while their temporary reservations live. Across intervals, [EndCarry](../tectonics/src/atlas_tectonics/integration/endpoint_checkpoints.py) can supply a certified END volume before START dispatch. The instant, ordered posed region, limits and ledger must match. For ALE and endpoint scheduling, an enclosure meeting its requested width must have a strictly positive lower bound or be exactly `[0, 0]`. An interval `[0, ε]` with ε positive leaves occupancy unresolved. Chart filtering separately requires a positive, contained signed cell. Initial partition bounds have a separate contract.

Count carried STARTs in end-carry statistics alongside ordinary query frames. A carried START has no new queries.log frame. A fresh subdivided solve can prove different valid bounds and produce a different identifier. The [single-leaf example](https://github.com/Atlantispy/atlas/commit/19e5f548d9f3f667a9f7600805f88e49fc612689) matched byte for byte. Net savings across intervals remain open. During measurement, saving and lookup share derived constraints for one support until its budget lease ends. Lookahead remains uncached. Since dev402 the writer omits unmet and ambiguous zero-lower-bound frames. Their absence appears as `missing_frame`, so comparing miss reasons across versions can be misleading. Use the save and lookup times alongside hit counts.

| Granularity | Reusable information | Boundary |
| --- | --- | --- |
| Pure computation | A result for compatible typed inputs, resolved settings and execution identity | [Kernel cache](../tectonics/src/atlas_tectonics/integration/reuse.py) |
| Root measurements | Selected physical measurements with eligible source, receipt and store relationships | [Initial seeding](../tectonics/src/atlas_tectonics/_private/integration/run_fresh_interval.py#L747). An earlier profile can be recorded. Individual lookup keys still govern hits. |
| Unfinished producer | Committed queries, stage data or compatible thermal results | [Recovery matrix](DIAGNOSTIC_RESTART.md#what-survives-a-stop). A save written, a save accepted and a calculation actually skipped are three different observations. |
| Adopted interval | A state and the history needed to read its dependencies | [Restart and extension](DIAGNOSTIC_RESTART.md), [chain restart](../tools/runs/chain_restart.py) |
| Portable report | A selected summary of an adopted endpoint | [Result interpretation](INTERVAL_RESULTS.md). Earlier stores and the launch environment cannot be reconstructed from this summary. |

A producer creates a candidate. An independent reader assesses the required records. Finalisation and adoption make the selected state available for continuation. The extent of the read depends on the requested proof. An ordinary records-only result cannot be represented as a [full fresh proof](../tectonics/docs/how-it-works/06-physical-integration.md#request-a-full-fresh-reader-proof). A failed later attempt does not erase an earlier adopted interval.

### Continuing across builds

To identify who computed a value, start with the output that contains it. The creator of the project, the runtime that advanced it and the program that wrote the report can all differ.

| Workflow | Where computation resumes | How to interpret the records |
| --- | --- | --- |
| New World | First uncommitted output. New motion can use an existing structure. | The request retains its original sources. Look for `continued_sources` on later outputs. A new motion records its own execution identity and the existing `structure_id`. Saving again preserves both records. |
| [I02 columns](../tectonics/docs/I02_WORKFLOW.md) | Committed ledger head | Read the project’s `continuations` by `from_step`. Each entry identifies the source and runtime that began committing at that step. Loading a project alone creates no new step. |
| [W12 assembly](../tectonics/docs/W12_ASSEMBLY.md) | First unfinished output, subject to completed markers and native dependencies | Compare the case’s `example_sources` with the report writer’s sources and inspect the product’s `execution_id`. The native state can inherit an older identity. |
| [Diagnostic chain](DIAGNOSTIC_RESTART.md#stage-an-unfinished-diagnostic) | First unfinished step on a journal-only import | Use `--no-launch` to see `predicted_first_step`. Compare with `actual_rerun_from` after launch. A `data-only-import` uses local Atlas and Python and leaves delivery and layout checks unassessed. |

For example, a W12 package upgrade can change `provenance.runtime_match` while `provenance.source_match` stays true. The report then has no reason to add `continued_sources`. Managed job status summarises the last computing build and cannot reconstruct the history of every product. Use the individual products for that comparison.

Reserve `--trust-owner-runtime` for the owner’s unchanged diagnostic save in its original location with the original package and interpreter. For direct calls to `atlas_runtime.py`, spell out `--profile`, `--profile-sha256` and, where supported, `--save-root`. The `prepared` command refuses `--save-root`.

For W12, a completed report and the selected commit marker identify the stored output. The viewer can pass the marker metadata to the reader. The compatibility field `selected_output_full_verification` should not be treated as evidence that the reader reloaded and independently verified every array. See the [reader changes](../CHANGELOG.md#010dev518---2026-12-20).

## What the evidence measures

| Question | Quantity to inspect | Remaining uncertainty |
| --- | --- | --- |
| Were the discrete equations solved? | Residual and backward error in the stated equations, including recovery | Discretisation, geometry and reference error |
| Did the state balance? | Signed boundary exchanges, source increments, projection changes and final minus initial inventories | Opposing local errors can cancel. See [retained balances](../tectonics/docs/how-it-works/06-physical-integration.md#read-the-retained-balance-of-adopted-intervals). |
| Was heat delivered accurately? | Compare cell energy divided by capacity with reference cell means. Compare transferred joules divided by area and time with reference mean flux. | A small temperature error can coexist with a large local flux error. Separate operator versions, wall types, RMS and maxima. |
| Is the result stable under refinement? | Compare matched physical times, laws and boundary data as grid spacing or step changes. | A better linear solve cannot fix a biased physical law. [Pressure and time measurements](../tectonics/docs/how-it-works/06-physical-integration.md#measure-wall-pressure-and-time-integration) |
| Is a real world credible? | Independent geological observations, uncertainty, comparable scale and alternatives | A manufactured exact solution tests a numerical method. Plausibility and prediction need independent evidence. [Validation scope](../tectonics/docs/W10_VALIDATION.md) |
| Can the experiment be repeated? | Method and input versions, initial state, changes across restart, settings, output evidence and actual environment | The [environment specification](TECTONICS_ENVIRONMENT.md) alone cannot supply private cases or historical dependencies. |

### Maintaining and extending Atlas

Use the [source layout](REPOSITORY_LAYOUT.md) to find the owning package, then follow the [shared engineering index](SHARED_ENGINEERING.md) to existing implementations and callers. The [development guide](DEVELOPMENT_TOOLS.md) covers commands, profiling, impact selection, test tiers and candidate preparation. [Coding safety](CODING_SAFETY.md) separates numerical checks from repository checks. [Landing tooling](LANDING_TOOLING.md) covers packaging and reference cases. [Retirements](RETIRED.md) distinguish historical records from active dependencies. [Optimisation evidence](../tectonics/docs/OPTIMISATION_REFERENCE.md) is specific to its recorded workloads. The [module contracts](MODULE_SCOPES.md) define future consumers and what information they need.

For the worked coastal example, return to [Atlas from the ground up](ATLAS_GUIDE.md). For the detailed equations and research basis, continue with [the six science chapters](../tectonics/docs/HOW_TECTONICS_IS_MADE.md).

### Find relocated sources in older method records

Some verification tools include the original method document in their input fingerprint. Those documents retain earlier paths. In the [source move register](SOURCE_MOVES.tsv), look up the old repository-relative path in the first column and follow the second column. The [retirement register](RETIRED.md) distinguishes removed components from moved ones.
