# Heat at a plate contact

[Plain-English guide](../../docs/ATLAS_GUIDE.md#why-keep-a-temperature-profile-at-a-plate-boundary) · [Heat at a plate contact](../../docs/SYSTEMS_REFERENCE.md#heat-at-a-plate-contact) · [Moving material](I05_MOVING_STATE.md)

**Experimental, opt-in.** Two plates can have the right total energy and the wrong temperature at their meeting surface. This matters when only the rock next to that surface moves away. The private contact layer records where the energy sits within a narrow strip of rock. Ordinary intervals do not enable this coupled experiment.

## The length scale

For two stationary half-spaces of the same rock, let the initial temperature on each side be uniform. Write conductivity as `k`, volumetric heat capacity as `C` and thermal diffusivity as `D = k/C`. The distance scale of diffusion in time `t` is `sqrt(D t)`. The temperature has no sharp cut-off there.

| Input to the layer experiment | Value |
| --- | --- |
| Conductivity | 3.3 W/(m K) |
| Volumetric heat capacity | 3,960,000 J/(m³ K) |
| Interval length | 94,672,800,000 s (3,000 years) |
| Diffusion length scale in one interval | About 281 m |

A mesh cell several kilometres across can hide that variation in its mean. The [layer solver](../src/atlas_tectonics/_private/integration/heat/contact_layer.py) uses a finer coordinate normal to the contact. It admits the material constants and interval length above. These restrictions describe this experiment only.

For contact area `A`, the cumulative transfer in joules from left to right in the stationary reference problem is

`Q(t) = A C (T_L − T_R) sqrt(D t / π)`.

For interval number `n`, compare with `Q(n Δt) − Q((n−1) Δt)`. With equal initial temperatures the transfer vanishes. With a fixed initial contrast the second interval transfers only about 41% as much as the first. Starting a new calculation from the original jump at every restart would miss this decay. The reference requires the same pair of half-spaces. A mixed pair has a different history. For an unmixed pair, the [error account](../src/atlas_tectonics/_private/integration/heat/contact_history.py#L484) includes inherited departures from the initial temperatures on both sides. It compares both the current error and the accumulated error with 0.1% of the corresponding lower bound on absolute reference transfer. A zero reference prevents this relative comparison.

## What a layer stores

Each side starts with 40 elements. The nearest is 100 m wide and successive widths grow by a factor of 1.1. A temperature anomaly is the difference from the plate's temperature at birth. Each element carries its integrated anomaly in K m, three samples for a quadratic profile and a scale for its variation. The mean comes from the integral. Limiting the variation around that mean preserves the integral. Multiplying the integrated anomaly by area and volumetric heat capacity gives joules.

The discretisation uses a nominal substep of one thirty-second of the interval. Four backward Euler half-steps damp the initial jump. Thirty Crank–Nicolson steps complete the interval. The linear algebra uses floating point. The layer keeps exact rational accounts of the represented energy amounts. An exact balance alone cannot determine the error in the temperature profile.

## How moving rock changes the calculation

| Situation | What the calculation follows |
| --- | --- |
| Stationary contact | Facing rows carry a temperature profile. The signed transfer across their common face and transfers within each row must explain each cell's change. |
| Ridge | The two plates move away at half the relative speed each. New rock enters at a specified temperature. The calculation tracks the heat supplied to each side separately from the heat crossing the contact. |
| Trench | Rock on the left moves into the contact and sinks. The heat leaving with that rock and the heat crossing to the other plate have separate accounts. |

For the moving experiment, speed varies over a half-ring. The solver evolves twelve profiles at fractions of the maximum travel and integrates a polynomial in that fraction using moments of the contact area. An opening belonging to the detailed regional box is excluded from this integral. The tested domain limits the relative travel at the outer radius to 136.25 m per interval and the moving history to 333 intervals. The limits do not certify every history within them.

The **collar** is the region where the local flow calculation meets the surrounding plates. An opening in the contact needs a solution for those walls. The [wall field](../src/atlas_tectonics/_private/integration/heat/contact_field.py) corrects the mismatch between the inside and outside temperature and conductive flux. The [rock calculation](../src/atlas_tectonics/_private/integration/heat/contact_rock.py) estimates the additional heat carried with the moving rock relative to its origin temperature. These describe different processes. The base is insulated against conduction. [Rock crossing the base](../src/atlas_tectonics/_private/integration/heat/contact_streams.py) can still carry energy.

## From the regional step to a saved result

1. **Identify the contact.** The opt-in root receives contact footprints. [Contact history](../src/atlas_tectonics/_private/integration/heat/contact_history.py) records sources, active contacts and retired contacts under `s8-layer-v1`. For a mixture, [origin tracking](../src/atlas_tectonics/_private/integration/heat/contact_origins.py) follows the issued rock transfers and finite stocks to calculate the reference temperature. Successor means use a spacing of 2⁻⁶⁰ K. The recorded rounding shift is at most 2⁻⁶¹ K per rounding.
2. **Allocate transfers.** [CollarWorkflow.advance_spatial](../src/atlas_tectonics/integration/coupling/regional_workflow.py) shares its index of directed transfers between [moving group construction](../src/atlas_tectonics/_private/integration/heat/contact_build.py) and the [transport decision](../src/atlas_tectonics/_private/integration/coupling/s8_layer.py). The default route uses implicit upwind transport. The opt-in `conservative-plm-gl3` and `conservative-plm-gl3-mi` methods can also carry the layer. They follow each donor's rock through any cell it passes straight through, and track the error of each cell's origin temperature separately. That covers rounding, and mixing by volume where rock of different density carries heat by mass. It isn't yet a proven bound on the final heat, for two reasons. The layer converts temperature to heat with one fixed volumetric heat capacity, while transport uses each cell's mass. Scoring also uses the plate's birth temperature, while the saved origin follows the rock that arrived. Wall cells, cells that mix rock, and cells whose slope would use rock of a different origin temperature on their own side of the contact send rock at their average, so their face geometry isn't calculated. The midpoint method `conservative-plm` retires the separate layer. A missing wall solution leaves the affected moving group unresolved. Groups sharing affected material can retire together while independent groups continue.
3. **Conduct once.** Remove the layer energy from the combined enthalpy. For a moving group use the post-transport, pre-conduction share `Hmid`. Close the relevant faces to background conduction. The [direct heat route](../src/atlas_tectonics/_private/integration/heat/forward_kernel.py) requires insulated outer walls for this calculation. The contact supplies its own signed transfers across the closed faces.
4. **Recombine.** Start from the original combined energy, add the change in the background and apply the layer transfers once with opposite signs on the two owners. The [finish operation](../src/atlas_tectonics/_private/integration/heat/hho_k2_finish.py) preserves the background residual. The final layer share `Hfinal` updates thermal cells. Transport already settled the signed amounts in finite reservoirs. The [allocation of carried heat](../src/atlas_tectonics/_private/integration/heat/contact_carry.py) balances the stocks. Individual allocations need separate evidence before they can be interpreted as physical face fluxes.
5. **Continue or roll back.** A local failure can return the affected contact's energy to the ordinary calculation and record the reason for retirement. If the step itself is refused, the last accepted state remains the starting point. On a restart the [driver](../src/atlas_tectonics/_private/integration/fresh_interval_driver.py) uses the saved exterior owner for a layer-enabled root. Reconstructing fresh contact temperatures would discard the accumulated anomaly.

### Which neighbours can supply a heat gradient?

For an active layer the [GL3 reconstruction](../src/atlas_tectonics/integration/coupling/spatial_transport.py#L1259) distinguishes the neighbours used to estimate a heat gradient from those used for material. It excludes wall cells and neighbours across the contact from the heat estimate. With no neighbours left, the donor supplies no heat slope. This avoids fitting a smooth temperature variation through the very jump the layer represents.

There is a stronger restriction for donors carrying a wall correction, donors flagged for mixed receivers, or donors whose retained heat neighbours have different origin temperatures. These donors send **all fields** in proportion to volume. The [origin calculation](../src/atlas_tectonics/_private/integration/heat/contact_origins.py) and wall mixing reuse the same partition of donors and through-flow cells. A change in the directed transfers or starting stocks requires a new partition.

Read [`s8_bypassed_donors`](../src/atlas_tectonics/integration/coupling/spatial_transport.py#L1443) before interpreting a fall in geometry fallbacks. For each of `wall`, `mixed` and `origin`, it reports the donor cells, the number of outgoing faces and the share of total moved volume. These donors bypass the geometry calculation by design. Their faces never enter the fallback counts. Earlier saves keep their `s8_flat_donor_*` fields. A comparison across builds needs to account for the different populations.

### How wall history advances

The [wall calculation](../src/atlas_tectonics/_private/integration/heat/contact_wall_bound.py) advances time segments in order, carrying their endpoint values forward. It takes shorter initial steps after a change in motion or heating. Heat lost in the current interval and heat lost since contact formation have separate accounts. Counting the cumulative amount as a fresh loss would charge earlier transfers twice.

Independent walls can run concurrently when memory and cores permit. The parent collects them in wall order and handles remaining work locally. Within a wall, interpolation uses each element's own nodes. Straight cells can share a batch of heat calculations. Batching changes the order of floating-point operations, so the [dev809 changes](../../CHANGELOG.md#010dev809---2026-12-31) can change the last digits of shares and error estimates.

In interval 2, [early wall work](../src/atlas_tectonics/_private/integration/heat/contact_wall_bound.py#L2608) can overlap the layer solve. Required work takes precedence and can force the walls to start again later. The allowance of 1,789 MiB per wall process comes from the largest observed peak in [two two-interval runs](../../CHANGELOG.md#010dev817---2026-12-31), rounded up. The later [streaming changes](../../CHANGELOG.md#010dev832---2027-01-01) calculate some corner slopes on demand and release loads earlier. The allowance stays the same pending a matched interval comparison.

Distinguish repeatability from accuracy when comparing wall results. [Two processor dispatches](../../CHANGELOG.md#010dev823---2027-01-01) agreed on the tested strips after the calculation began summing rounded products with `math.fsum`. Relative to the earlier SkylakeX result the x+ transfer fell by 1/256 J for the interval and 2/256 J since birth. The error estimates were unchanged. These are fixture results. They do not establish agreement across all processors or the accuracy of an interval.

**Which work can overlap?** In interval 2, once all walls have assignments and enough temporary memory remains, the parent can evaluate the contact between polls for wall results. An eligible late worker starts before the far-wall reservation. If profile growth requires releasing field memory, booking comes first and the parent skips that early work. An overlap saves elapsed time only to the extent that useful calculation fits inside a wait.

**How deep is the error calculation?** The [later far-wall calculation](../src/atlas_tectonics/_private/integration/heat/contact_later_far_walls.py) uses a continuation depth of `2,500 × √N` metres for N intervals. At two intervals this is about 3,536 m. On patches touching the base, a change in plate velocity must be allowed for across that full depth. Using only the first 2,500 m could understate the error. The [correction](../../CHANGELOG.md#010dev852---2027-01-01) can increase the local bound without changing the calculated heat.

Separately, the interior and rim share the first-order term and its homogeneous Volterra solution. A successful split pair needs three solves instead of four. The drift integral visits stages overlapping the travel window, keeping adjacent stages where rounding could move a boundary. Jump integrals share displacement calculations at a given quadrature node. These operation counts alone give no whole-interval timing.

## Contacts sharing plates

Each supply of new rock names its ridge. Before transport, the heat calculation subtracts that ridge's temperature contrast on the receiving side from the ordinary heat per unit capacity. It uses the same assignment when booking the heat that moves with the rock. A second ridge can therefore supply the same plate at a different temperature. Each ridge still needs one temperature across its depth and equal accretion on both sides. An equal-temperature join contributes no separate layer. A positive supply from a retired ridge into an active ridge plate leaves the group unresolved.

A ridge and a trench can separate the same two plates on opposite meridians. At birth the collar opens only on the unique boundary crossed by its footprint. The [face partition](../src/atlas_tectonics/_private/integration/heat/contact_mesh.py#L100) uses every corner and requires at least one away from the axis. A collision leaves the pair unresolved at birth. Later steps turn each birth direction by the accumulated boundary motion and use the same partition, leaving room for an inactive branch. Two trenches cannot share a sinking plate.

## What survives a restart

The [moving fixture](../src/atlas_tectonics/_private/integration/heat/contact_history.py#L160) starts from recorded plate temperatures and a centred collar of 2 × 2 × 2 cells. The trench opens around that box and the blocks below it. The first interval needs an explicit wall solution. A contact's age counts from its birth.

For an opening with a solved field, [the regional handoff](../src/atlas_tectonics/_private/integration/heat/contact_build.py#L1462) writes the temperature profile. Each scored contact also saves its reference solution, and the next interval continues from it. At age one it also saves the interior solution, rotations, distance travelled, mixing limits, stock history and maximum face displacement due to projection. The incoming rock at the base has a separate birth record when available. A later successful step removes the birth-only records so they cannot masquerade as the latest history.

The [wall history reader](../src/atlas_tectonics/_private/integration/heat/contact_history.py#L59) supplies six inputs for a later trial. The caller supplies the previous profile and the basal entry separately. Recovering these values proves that the data survive storage. A coupled restart also has to use them, solve the next interval and retain the same contacts.

## What the error estimates cover

| Question | Evidence and limit |
| --- | --- |
| How much heat might a cell be missing? | The [cell calculation](../src/atlas_tectonics/_private/integration/heat/contact_score.py#L583) accounts for mixing, the allocation of heat and any supplied temperature error due to heat capacity. It uses the cell's heat capacity in J/K to express temperature errors in joules. |
| Did heat cross the trench or leave with sinking rock? | The [output calculation](../src/atlas_tectonics/_private/integration/heat/contact_score.py#L478) scores those amounts separately. For a supported trench opening, the [omitted heat estimate](../src/atlas_tectonics/_private/integration/heat/contact_build.py#L203) distinguishes the current crossing from the total since birth. It covers only the first two intervals. Missing motion history or a cut in several pieces can leave the estimate unavailable even then. |
| How much does the surrounding temperature affect a wall? | The [offline background calculation](../src/atlas_tectonics/_private/integration/heat/contact_background.py) needs pointwise temperature limits, a common material and motion model and separately accounted incoming heat. Cell averages alone cannot supply those limits. A bound on net heat through a lower wall can hide opposing local errors. |

The [scoring rule](../src/atlas_tectonics/_private/integration/heat/contact_score.py#L637) adds the magnitudes of error contributions. A provisional estimate marked `bound=False` leaves the row unresolved unless a bound replaces it. Missing history can leave the cumulative score unresolved even when the current interval succeeds. An unresolved score cannot establish that the physical solution is wrong.

Each row has its own scale. For a cell, the energy allowance is the cell's heat capacity times 0.001 times the smaller of the temperature contrast and 1,000 K. The corresponding temperature allowance is therefore at most 1 K. For an outlet, the cumulative score carries forward the worst error-to-scale ratio. Multiplying that ratio by today's scale gives a current equivalent in joules, not a sum of prior energy losses.

## What the comparisons establish

| Evidence | Scope and limit |
| --- | --- |
| [Stationary and moving layer tests](../tests/integration/test_contact_layer.py) | For the stationary 100 K contrast, the test requires relative transfer error below 0.1% in each of twelve intervals and in the total. The constant-speed examples compare seventeen intervals with reference enclosures for crossing heat and, at a trench, heat lost into the sink. Their relative threshold is 0.01%. |
| [Transport tests](../tests/integration/test_s8_layer_p3.py) | Cover signed sources and sinks, interacting groups, material limits and return to ordinary transport. A successful fallback does not demonstrate a resolved contact. |
| [Two-interval restart and refusal tests](../tests/integration/test_s8_resource_restart.py) | The fixture compares uninterrupted and disk-reopened results, changes restored enthalpy to show that it affects the answer, and exercises refusal in interval two. It covers wall heat, shares and origins. It does not establish continuation of the coupled wall temperature field. |
| [Profile handoff](../tests/integration/test_contact_build_restart.py) and [wall history tests](../tests/integration/test_contact_wall_restart.py) | The tests exercise storage at birth, removal of stale history and recovery of interior values. Three wall patches give identical warming results with original and restored history in the controlled example. |

Exact error totals can grow longer over successive intervals, so Atlas shortens long ones when it [saves them](../src/atlas_tectonics/_private/integration/heat/contact_prefix.py). Each one moves by at most one part in 2^128. Errors round up and the heat scales they are compared with round down, so rounding can never make a result look more accurate. Atlas judges the current interval before rounding for this save. Later intervals use the saved bounds and can therefore fail a check close to its limit.

When speed changes, the live layer loses its constant-speed reference. Its reported transfer estimate of `10⁻⁴ |Q_interval|` is an estimate only. The [reference solve](../src/atlas_tectonics/_private/integration/heat/contact_score.py) builds a polynomial approximation and bounds the residual of the advection–diffusion equation. Live scores use it, and it continues from the contact's saved state. It tracks uncertainty over the interval and since birth. Missing terms, estimates without bounds and missing history can each leave a result unresolved. [Matching scores to a later mesh](../src/atlas_tectonics/_private/integration/heat/contact_remap.py) requires a unique correspondence. On an interior or full basal face, one flow can stop while its counterflow continues on the same support. In interval 2 alone, a new direction can start with zero prior error if the opposite direction uniquely identifies the support at birth. This also covers a full reversal. It does not cover new wall directions.

### Two intervals with one ridge and one trench

In the [dev809 regional comparison](../../docs/CURRENT_STATE.md), both contacts stayed active with implicit upwind transport. Every row met the 0.1% limit. The table shows the largest assessed error divided by its row's scale for each time span. Different rows can lead the two columns.

| Interval | Rows passing | Largest ratio in this interval | Largest ratio since birth |
| --- | ---: | --- | --- |
| 1 | 454 of 454 | 0.09930% on a wall | 0.09930% on the same wall |
| 2 | 674 of 674 | 0.09724% at a crossing | 0.09480% in a cell |

Repeating the second interval in a new process reproduced the saved temperatures, heat and score records. That comparison reused a copy of the geometry query cache. A separate cancellation after checkpointing but before publication left the first interval adopted. Neither result measures the cost of recomputing every query from scratch.

In a separate run with the moving-interface GL3 method on the development build used for dev813, 454 of 454 rows passed in interval 1 and 731 of 731 in interval 2. The largest ratios were 0.09930% on a wall in interval 1, 0.09724% at a crossing in interval 2 and 0.09480% in a cell since birth at the end of interval 2. Reopening the first interval in a new process with the validated geometry cache reproduced the temperatures and scores. Cancellation before publication preserved the first interval. One flow stopped while its counterflow continued. No new direction started, so this run did not exercise the zero-prior rule.

The percentages compare modelled errors with the scales above. They do not measure differences from an independent temperature field. The comparison leaves slow inflow at walls, longer histories, changes in contact topology and plain GL3 open. [Issue 138](https://github.com/Atlantispy/atlas/issues/138) tracks scientific qualification.
