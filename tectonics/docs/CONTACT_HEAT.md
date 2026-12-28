# Heat at a plate contact

[Plain-English guide](../../docs/ATLAS_GUIDE.md#why-keep-a-temperature-profile-at-a-plate-boundary) · [Heat solver](../../docs/SYSTEMS_REFERENCE.md#composed-spatial-solve) · [Moving material](I05_MOVING_STATE.md)

**Experimental, opt-in.** Two plates can have the right total energy and the wrong temperature at their meeting surface. This matters when only the rock next to that surface moves away. The private contact layer records where the energy sits within a narrow strip of rock. The [dev801 publication record](https://github.com/Atlantispy/atlas/issues/138#issuecomment-8132192025) leaves both moving contacts unresolved. Ordinary intervals do not enable this coupled experiment.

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

For interval number `n`, compare with `Q(n Δt) − Q((n−1) Δt)`. With equal initial temperatures the transfer vanishes. With a fixed initial contrast the second interval transfers only about 41% as much as the first. Starting a new calculation from the original jump at every restart would miss this decay. The reference requires the same pair of half-spaces. A mixed pair has a different history. For an unmixed pair, the [error account](../src/atlas_tectonics/_private/integration/heat/contact_history.py#L256) includes inherited departures from the initial temperatures on both sides. It compares both the current error and the accumulated error with 0.1% of the corresponding lower bound on absolute reference transfer. A zero reference gives no relative allowance.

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
2. **Allocate transfers.** [CollarWorkflow.advance_spatial](../src/atlas_tectonics/integration/coupling/regional_workflow.py) shares its index of directed transfers between [moving group construction](../src/atlas_tectonics/_private/integration/heat/contact_build.py) and the [transport decision](../src/atlas_tectonics/_private/integration/coupling/s8_layer.py). The active route uses implicit upwind transport. Both piecewise-linear transport options retire the separate layer. A missing wall solution leaves the affected moving group unresolved. Groups sharing affected material can retire together while independent groups continue.
3. **Conduct once.** Remove the layer energy from the combined enthalpy. For a moving group use the post-transport, pre-conduction share `Hmid`. Close the relevant faces to background conduction. The [direct heat route](../src/atlas_tectonics/_private/integration/heat/forward_kernel.py) requires insulated outer walls for this calculation. The contact supplies its own signed transfers across the closed faces.
4. **Recombine.** Start from the original combined energy, add the change in the background and apply the layer transfers once with opposite signs on the two owners. The [finish operation](../src/atlas_tectonics/_private/integration/heat/hho_k2_finish.py) preserves the background residual. The final layer share `Hfinal` updates thermal cells. Transport already settled the signed amounts in finite reservoirs. The [allocation of carried heat](../src/atlas_tectonics/_private/integration/heat/contact_carry.py) balances the stocks. Individual allocations need separate evidence before they can be interpreted as physical face fluxes.
5. **Continue or roll back.** A local failure can return the affected contact's energy to the ordinary calculation and record the reason for retirement. If the step itself is refused, the last accepted state remains the starting point. On a restart the [driver](../src/atlas_tectonics/_private/integration/fresh_interval_driver.py) uses the saved exterior owner for a layer-enabled root. Reconstructing fresh contact temperatures would discard the accumulated anomaly.

## What the comparisons establish

| Evidence | Scope and limit |
| --- | --- |
| [Stationary and moving layer tests](../tests/integration/test_contact_layer.py) | For the stationary 100 K contrast, the test requires relative transfer error below 0.1% in each of twelve intervals and in the total. The constant-speed examples compare seventeen intervals with reference enclosures for crossing heat and, at a trench, heat lost into the sink. Their relative threshold is 0.01%. |
| [Transport tests](../tests/integration/test_s8_layer_p3.py) | Cover signed sources and sinks, interacting groups, material limits and return to ordinary transport. A successful fallback does not demonstrate a resolved contact. |
| [Two-interval restart and refusal tests](../tests/integration/test_s8_resource_restart.py) | The fixture compares uninterrupted and disk-reopened results, changes restored enthalpy to show that it affects the answer, and exercises refusal in interval two. It covers wall heat, shares and origins. It does not establish continuation of the coupled wall temperature field. |

When speed changes, the live layer loses its constant-speed reference. Its reported transfer estimate of `10⁻⁴ |Q_interval|` is an estimate only. The separate [offline assessment](../src/atlas_tectonics/_private/integration/heat/contact_score.py) builds a polynomial approximation and bounds the residual of the advection–diffusion equation. It tracks uncertainty over the interval and since birth. Missing terms, estimates without bounds and missing history can each leave a result unresolved. [Matching scores to a later mesh](../src/atlas_tectonics/_private/integration/heat/contact_remap.py) requires a unique correspondence.

The [wall profile format](../src/atlas_tectonics/_private/integration/heat/contact_profile.py) can encode a field on the same mesh. The remaining questions include wall heat at slow inflow, writing the first coupled interval and continuing it from the saved wall state. [Issue 138](https://github.com/Atlantispy/atlas/issues/138) tracks scientific qualification.
