# From a seed to a saved tectonic world

[Guide contents](../HOW_TECTONICS_IS_MADE.md) ·
[Foundations](01-foundations.md) · [Physical processes](02-tectonic-processes.md) ·
[Coupling and reliability](03-coupling-and-reliability.md)

This chapter describes the initial-world adapters in `tectonics/tools/` and their
connections to the native calculations. They are not another W-package and are
not interchangeable with W12's fixed column demonstration. A random starting
world provides initial conditions; supported regional evolution then calculates
changes to those conditions. It does not yet simulate an entire planet's history.

The composed command runs **request → starting crust and temperature → candidate
plate layout → compatible initial motion → saved world → admitted regional
evolution → saved results**. The current layout producer uses the resolved plan,
not the prepared crust. The later motion fit consumes both actual products.
Saving, inspection and assessment act across this sequence, not just at its end.

## 1. Make a reproducible request

**Purpose and data.** A request supplies a 128-bit seed, planet radius in metres,
gravity in m/s², plate count, continental-crust fraction, frame, epoch and finite
execution limits. Fixed settings remain fixed. Auto settings draw within declared
bounds. The output is a resolved *plan*, not geometry or a finished world.

The seed is stored as text so a browser cannot round away some of its bits. A new
world can obtain fresh operating-system randomness; loading a world must retain
its existing seed. Named deterministic streams separate draws for plate sizes,
layout, crust, temperature and motion. Adding a draw for one purpose therefore
does not accidentally shuffle all the others. This is organisational independence:
changing crust still invalidates motion that depends on that crust.

The scientific identity binds the physical settings and sampling support. A
separate complete identity also records implementation/runtime and execution
configuration. Giving a calculation more memory does not itself make a different
physical world, but changing a physical input does.

**Basis and checks.** This is software design, not a geological law. Python's
[secrets](https://docs.python.org/3.13/library/secrets.html) and
[hashlib](https://docs.python.org/3.13/library/hashlib.html) provide randomness and
digest primitives; Atlas defines the versioned stream and identity contracts.
The [contract tests](../../tests/integration/test_new_world_contract.py) include known-answer
stream checks, Fixed/Auto behaviour, replay, changed-input identities and malformed
requests. The [CLI tests](../../tests/integration/test_new_world_cli.py) exercise persistence
and refusal. They do not establish that the reference ranges describe plausible
planets. See [the implementation](../../tools/run/new_world_contract.py) and
[request contract](../NEW_WORLD_CONTRACT.md).

<a id="3-supply-crust-materials-and-inherited-structure"></a>

## 2. Supply crust, materials and inherited structure

**Purpose and data.** Continental-crust fraction and seeded scenario choices become
geological regions containing layered material columns, thicknesses, formation
dates and inherited traces. Continental crust does not mean dry land: that also
depends on elevation and water level.

The current recipe puts three irregular provinces of the minority crust type
inside a whole-sphere background of the other type. Their spherical areas honour
the requested fraction. Each province shares a layered column; a seeded rotation
avoids making the geographic pole special. This is an explicit initial-condition
template. It is also the source of a known limitation: three provinces are too
restrictive to represent the desired diversity of continental arrangements.

The declared scenario uses continental crust 30–45 km thick, oceanic crust
6.2–8.0 km thick and identified reference materials. These are scenario values,
not measurements of a generated planet. An inherited trace can have a location
and width while its strength stays unknown. A line on a map does not manufacture
active slip, accumulated damage or a subducting slab.

**Basis and checks.** [Fraters et al. (2019), Geodynamic World Builder](https://se.copernicus.org/articles/10/1785/2019/)
supports describing geological features independently of the numerical sampling
grid. Atlas implements its own precursor and uses its native sampler; it does
not execute World Builder here. [Structure tests](../../tests/integration/test_new_world_structure.py)
check requested spherical coverage, per-material mixed-cell accounts, reproducible
variation and independence from plate count/support resolution. Those checks
establish consistent construction, not realistic continental morphology. Code:
[starting structure](../../tools/run/new_world_structure.py); assumptions and material
references: [initial lithosphere](../NEW_WORLD_STRUCTURE.md).

The nondefault snapshot's precursor sampler totals each contiguous phase row with one `math.fsum`
of the original rounded phase volumes, then subtracts the original bulk volume.
Its residual preserves authored layer deficits or excesses; nothing is
renormalised. In the retained external arithmetic control, all 14 fixed
comparisons pass and the old sum changes four residuals. Actual interval-run reach
and universal extent remain unproved.
See the [phase-row method](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#accurately-total-each-authored-phase-row).

**A declared successor family (I04.1; not yet wired into New World).** A
package-owned producer
([`integration_family.py`](../../src/atlas_tectonics/integration/family.py)) builds
starting states directly on the shared spherical network
([I04 starting family](../I04_CAUSAL_START.md#3-the-starting-family-i041)).
- **Province layout.**
  - The number of provinces varies, and they have unequal sizes.
  - Shapes are elongated or lobed, and small fragments occur.
  - Each outline is a continuous spherical polygon with an exact area, placed
    without overlap.
- **The plate layout consumes that structure.** Provinces of the minority crust type
  anchor plates, and a continent with an inherited suture is split along it.
- **Exact controls.** The initial plate count and continental fraction hold
  exactly at the start, with no correction.
- **Resolution independence.** The sampling resolution changes how finely plates
  are sampled, not where their boundaries or continents lie.
- **A safe default range.** A wider range for less Earth-like worlds is available
  only when explicitly requested, and is recorded in the result.
- **Labelled prior.** All of this remains an initial-condition prior with origins,
  not mechanics.
- **Anchors and sutures.** The largest provinces of the minority crust type anchor
  plates: continents when continents are the minority. A continent with an inherited
  suture is split along it only while two plate slots remain.
- **The route above is unchanged.** It remains the New World recipe until I10
  connects a successor.

**What the checks establish, and their limits.**
- **Geometry.** The declared geometry is bitwise identical at two sampling
  resolutions.
- **Exact controls.** Plate and continental areas agree within derived rounding
  bounds, and the requested plate count and fraction hold exactly.
- **Structure matters.** Changing only the continental fraction moves the plate
  boundaries, so structure is an actual input.
- **Diversity.** Initial diversity on development seeds is described, not accepted
  (case H).
- **Supported plate counts:** 4 to 52 in v1.
- **Refusals.** The wide range can refuse when a continent does not fit the fixed
  shape envelope.
- **No evolution yet.** No family world is advanced with calculated motion: its
  three-plate junctions need supplied junction paths.
- **Inherited weakness now has a consumer (I04.3, candidate).** A declared belt
  reads the raw weakening history of the rock it crosses, so a weaker inherited
  zone lets the same force drive faster motion
  ([belts on the shared network](06-physical-integration.md#belts-that-resist-plate-motion-on-the-shared-network-i043)).
  The family is not yet that route's input: its controls use authored histories on
  small fixture worlds.

**Sources.**
- The New World structure, thermal and seed tools are reproduced exactly and
  compared bitwise.
- ASPECT's continental-extension example informs only the separation of inherited
  weakness from new strain.
- Method: [I04 starting family](../I04_CAUSAL_START.md#3-the-starting-family-i041).

<a id="4-assign-initial-temperature-without-inventing-thermal-history"></a>

## 3. Assign initial temperature without inventing thermal history

**Purpose and data.** Layer thicknesses, conductivity, heat production, boundary
temperatures and an explicitly selected thermal age produce depth/temperature
profiles in metres and kelvin.

Continental columns use a steady layered conduction model. Heat flux and temperature
match at interfaces; internal heat production affects the profile. Oceanic columns
reuse the W03 finite-plate cooling solution with a selected cooling age. A crustal
formation date and a cooling date coincide only under the stated no-reheating
assumption. Continental formation age is not silently used as a cooling clock.

Profiles are saved as shared compact tables. Their interpolation error is bounded
against the underlying analytical profile, and the sampler integrates them over
actual radial volume. A small interpolation error measures numerical representation,
not error in the chosen physical assumptions.

The material stack and thermal table use the same represented depth boundaries.
Adding layer widths back together can differ from a nominal drawn depth in the
last floating-point digit; constructing both from the same ordered sum prevents
a valid seed producing a table shorter than its rock column. No physical law,
interpolation tolerance or random draw is changed by this numerical correction.

**Basis and checks.** The [thermal foundations chapter](01-foundations.md) explains
the W03 cooling/conduction basis. [Thermal adapter tests](../../tests/integration/test_new_world_thermal.py)
compare with independent quadratic/Fourier solutions, test interface heat balance,
cooling with age and refusal when a profile cannot meet its bound. Code:
[thermal tables](../../tools/run/new_world_thermal.py).

The present ocean-majority recipe gives its oceanic background one cooling age.
That is not a spatially varying seafloor-age reconstruction. Making a convincing
age map requires an explicit spreading history; distance to the nearest current
ridge is not a general substitute. This remains a realism gap, not a hidden
capability of the existing W06 regional history solver.

The I04.1 successor family makes that gap explicit instead of filling it.
- **Unknown formation age.** Inherited ocean keeps an unknown formation age.
- **Assumed thermal state.** Its thermal state is a separate, declared assumption:
  one assumed thermal age per plate's ocean, never a single background age and
  never a nearest-ridge age.
- **Dependence is reported.** The family reports how much material rests on
  assumed histories.
- **Geotherms applied once.** Continental geotherms are applied once, at the start.
- **Ocean rows follow the temperature.** Each starting ocean column has 30 rows. They are thin where that ocean's
  temperature changes fast and thicker below, so a young ocean gets more rows near the top than an old one. Each row's
  average temperature is fitted to the cooling solution's own average. On 185 sampled columns this kept belt strength
  at a fixed slip rate within 0.05% of a much finer reference. The effect on a coupled result has not been measured.

**Temperature now changes resistance (I04.3, candidate).** A belt's strength is
evaluated from the rock's own temperatures, so a warmer belt creeps more easily and
the same force drives faster motion. The work the belt dissipates is not yet turned
into heat: each interval reports a bound on the warming that was left out.

<a id="2-choose-plate-sizes-and-construct-connected-regions"></a>

## 4. Choose plate sizes and construct connected regions

**Purpose and data.** Radius, plate count, seed and a spherical support mesh become
an atlas of plate-owned patches, shared boundaries, areas and adjacency. Support
cells help construct the geometry; they are neither tectonic plates nor pixels.

Atlas begins with ranked areas from the exposed part of the PB2002 reference,
perturbs the weights, then normalises them to the sphere. The default multiplier
is `exp(delta)`, with `delta` drawn from `[-0.35, 0.35)`. That width is an Atlas
engineering choice, not an uncertainty measured from Earth. Different seeds can
change relative plate sizes as well as rotate or relocate the outlines.

A recursive cutting procedure groups neighbouring support cells. Sparse
shortest-path distances help choose cuts, while checks require both resulting
groups to stay connected. Sharing actual edges prevents neighbouring plates
from defining contradictory copies of their boundary. Area/resolution failures
remain failures: the generator does not secretly remove a difficult small plate
or search seeds until it finds an attractive answer.

Morphology totals combine the same already-rounded patch areas with one
`math.fsum` per plate. Each crossing edge's original rounded length contributes
once to each side's physical owner, followed by one sum per plate. The final
boundary length is `fsum` of those rounded plate perimeters divided by two;
summing unique edges instead would change the rounding contract. Connectivity,
axes, ranking, compactness calculations and existing limits remain.

The retained external legal renames preserve all mapped operands and distinguish the old
area/perimeter reductions. A separate same-case plate order changes only the old
final boundary total by one unit in its last place; corrected totals and every
mapped output agree. These aggregation controls do not establish name-invariance
of upstream patch-area construction or the separate spatial index.

The nondefault snapshot's [small spherical-diagram centre](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#sum-the-same-small-face-vertex-vectors-before-normalising)
uses `math.fsum` for each Cartesian coordinate of its same three rounded vectors,
then applies the existing unit-direction calculation. Both local centre forms
have independent local source/consumer acceptance. The two-site control
distinguishes four old centres; the tilted three-site pair passes 27/27 with
ten old targets. The original seven upstream signed-zero words remain a
bitwise failure despite equal nonzero vectors, classifications and areas.
That failure is not cleared by the tilted result, and no universal
renamed-input or joined acceptance follows.

**Basis and checks.** [Bird (2003), PB2002](https://doi.org/10.1029/2001GC000252)
provides an Earth reference, not a recipe for creating every planet. The retained
implementation uses [SciPy's sparse Dijkstra routine](https://docs.scipy.org/doc/scipy/reference/generated/scipy.sparse.csgraph.dijkstra.html)
for graph distances. Neither source makes Atlas's chosen partition physically
generated by mantle forces. [Layout tests](../../tests/integration/test_new_world_layout.py)
and [morphology tests](../../tests/integration/test_new_world_layout_morphology.py) distinguish
coverage/connectivity, rotation invariance, seed replay and area variation from
geological realism. Code: [layout adapter](../../tools/run/new_world_layout.py);
details and reference-use restrictions: [candidate layouts](../NEW_WORLD_LAYOUT.md).
A qualified comparison with that reference records its split and purpose.
Observations already seen during development count as calibration only; only the
reserved, withheld part may be recorded as validation. Since the R7 repair of
1 October 2026 the
[audit record](../../src/atlas_tectonics/plates/reference_acceptance.py) refuses a
development comparison labelled as validation, which it previously accepted.

## 5. Fit initial plate motions to the crust and junctions

**Purpose and data.** Plate geometry, shared geological spans and seeded proposed
rotations produce an Euler vector for each plate, local boundary velocities and
junction diagnostics. An Euler vector specifies a rotation axis and angular speed
in rad/s; surface velocity in m/s follows from `velocity = omega × position`.

The small constrained fit balances three considerations. It stays near the
proposed rotations, favours less relative motion across shared continental
material, and requires a single junction velocity compatible with its incident
boundaries. The continental-affinity coefficient is currently 4: a dimensionless
scenario preference, not measured rock strength. Rank ambiguity or the loss of
all relative motion causes a refusal.

The fit removes the arbitrary shared rotation before choosing a display anchor.
Choosing a different stationary-looking plate must not change what neighbouring
plates do relative to each other. This is not a physical no-net-rotation reference
frame. Finally, boundary-length-weighted relative speed is scaled to a seeded
1–8 cm/year target. Matching that imposed target is a scaling check, not an
independent prediction of plate speed.

**Basis and checks.** [pyGPlates velocity conventions](https://www.gplates.org/docs/pygplates/generated/pygplates.calculate_velocities)
provide a reference for rotation-based velocities; pyGPlates is not run by this
adapter. Equality-constrained fitting is explained in
[Boyd and Vandenberghe, Convex Optimization](https://web.stanford.edu/~boyd/cvxbook/).
Atlas's particular geological preference remains its own uncalibrated recipe.
[Frame tests](../../tests/integration/test_new_world_motion_frame.py) compare an independent
augmented least-squares formulation and changes of anchor. The recorded correction
removes anchor-dependent relative motion, but its whole integration receipt is
now classified historical. Code: [motion fit](../../tools/run/new_world_motion.py);
method and evidence scope: [initial motion](../NEW_WORLD_LAYOUT.md#initial-plate-motion).

**A force balance instead of a fitted speed (I04.2; not yet wired into New World).**
The [D1 balance on the shared network](06-physical-integration.md#balance-the-plates-of-the-shared-network)
calculates each plate's rotation from declared forces and resistance:
- gravitational driving from the same columns that set support;
- slab pull from a declared slab, or an explicit omission;
- basal drag.

Speed is an output of those authored inputs; there is no target speed and no fitted
rotation. Net rotation is reported and never removed. This does not replace the fit
above until I10 connects it.

**Resistance and feedback at declared belts (I04.3 and I04.4; candidate, not wired
into New World).** A boundary may be declared to carry a deforming belt of a stated
width. The belt's rock then resists the plates' relative motion through its own
creep and yield strength, and that motion weakens the rock in turn. One interval is
solved at its end, so the motion and the rock's state agree there
([coupled interval](06-physical-integration.md#couple-motion-and-the-rocks-state-over-one-interval-i044)).
So far coupled intervals run only on a two-hemisphere world with a sliding
boundary. On a two-plate world, ridge belts run only the balance at the start of an
interval, and trench belts refuse even that. New World's starting worlds are not yet supported.

## 6. Interpret complete boundaries, not just two plate arrows

The velocity difference is evaluated at the same position on both sides of a
shared edge. It is separated into opening/shortening normal to the edge and sliding
along it. An oblique boundary can have both. Exact geological intersections and
normal-velocity zero crossings divide edges into meaningful spans; one midpoint
cannot reliably label the whole edge. Numerically unresolved tiny normal motion
stays unresolved rather than being promoted to a geological fault type.

The initial boundary law uses the average normal speed of the adjacent plates.
Its junction constraints describe compatibility at the initial instant. They do
not prove that the network can keep evolving without changing its topology.
[McKenzie and Morgan (1969), Evolution of Triple Junctions](https://www.nature.com/articles/224125a0)
is the relevant conceptual reference; this documentation uses its abstract-level
scope, not a claim that Atlas reproduces the full paper's stability analysis.

Outputs preserve normal and shear components, contacts, junction velocities and
age references. Opening at this initial epoch means *incipient* extension: no
new crust has yet been formed by that event. A converging span does not by itself
specify slab polarity or justify switching on subduction.

Checks include analytic arc integrals, normal sign changes, side reversal,
geological intersections and junction residuals in
[motion tests](../../tests/integration/test_new_world_motion.py),
[arc tests](../../tests/integration/test_new_world_arcs.py) and
[motion assessment](../../tests/integration/test_assess_new_world_motion.py). Code:
[arc geometry](../../tools/run/new_world_arcs.py) and
[read-only motion assessment](../../tools/check/assess_new_world_motion.py).

## 7. Admit a regional experiment from the saved world

**Purpose and data.** A selected boundary, footprint, forcing duration and saved
world supply a local computational region with actual sampled materials and
motion. The global world file remains unchanged.

Admission checks the whole footprint, not just its centre: it must fit the
supported geological column and selected plate pair without crossing an
unhandled boundary. The spherical-to-local chart has stated distortion and
velocity-variation bounds. Unsupported requests are refused, not silently shrunk.
The finite deformation may not thicken the sampled crust beyond its own
lithosphere, or beyond the 5% depth-to-radius limit that admitted flat columns:
a small footprint driven for long enough used to publish crust hundreds of
kilometres thick. The admitted bound is saved with the input and every output.
Native W01 sampling preserves spherical shell volumes; those volumes are converted
to equivalent planar thickness rather than treating spherical area × radial depth
as the same quantity without correction.

**Checks and connection.** The [native-input tests](../../tests/integration/test_new_world_native.py)
cover admission, sampled inventories, unknown-value masks and source changes.
[W01 sampling](01-foundations.md) supplies the scientific method; this adapter adds
the rules for its use on a generated world. Code:
[native input assembly](../../tools/run/new_world_native.py).

## 8. Calculate deformation and its vertical response

The local velocity gradient retains both across-boundary and along-boundary
motion. W08's finite affine map evolves material parcels; their reference volumes
remain conserved. Smaller horizontal area makes a fixed volume thicker, and
larger area makes it thinner. Shear changes shape but must not create area loss
or uplift by itself. Common translation is retained too.

The connected vertical response is explicitly **dry local Airy compensation**:
columns balance independently above a denser mantle, with no elastic bending.
For each layer's thickness change `dH`, its contribution to upward surface change
is `(1 - layer_density / mantle_density) × dH`. The corresponding base movement
closes the column-weight balance. This is one selected support model, not an
extra uplift term to add on top of W04 flexure.

The outputs include evolved footprints, thickness and reference-relative surface
and base changes. They are not absolute elevation, a coastline or a globally
evolved thermal field. Initial temperature retains its initial-state provenance;
unknown enthalpy is not replaced with zero. This route prescribes distributed
deformation, rather than calculating localisation from regional stress.

**Basis and checks.** [Physical-process methods](02-tectonic-processes.md) cover
the finite deformation; [support methods](01-foundations.md) explain local versus
elastic response and their sources. Independent area/thickness and column-weight
controls, pure shear/translation zero-relief cases and constant inventories are
in [evolution tests](../../tests/integration/test_new_world_evolution.py). Code:
[regional evolution](../../tools/run/new_world_evolution.py); exact assumptions:
[generated regional evolution](../NEW_WORLD_EVOLUTION.md).

## 9. Save the world and resume only compatible work

An initial `.atlas` project preserves the actual plan, atlas and available
geological/motion records. It restores these values rather than rerunning the
seed. Regional jobs save immutable requests, initial data and committed output
prefixes so a supported interruption can resume without recalculating completed
outputs. An incomplete preparation is not treated as a restartable checkpoint.
A job that stopped before its preparation began (cancelled that early, or its
worker could not start, or input loading failed) has sampled nothing, so resume
starts its first preparation from the frozen input. Its never-started marker is
retained through the worker claim and loading; released worker/root locks expose
an abandoned submission as interrupted. Immediately before preparation the
worker durably removes that marker. A stop after this conservative boundary
requires the saved initial map and prefix; it never silently resamples them.
Jobs are published complete: the frozen input, request and first status are staged
and renamed into place together, and a failed submission leaves no half-created
job. The saved output files are themselves the record of progress, so their number is
not fixed; the request, which lists the times, may hold about 64 MiB if free memory allows, or
64 KiB if the system doesn't report it. Whether the desktop application can show a
schedule that long hasn't been checked. Before creating anything, submission on
Windows refuses a jobs folder whose longest job path would reach the 260-character limit (roots of up to 175 characters
are admitted; [persistence and resources](../NEW_WORLD_EVOLUTION.md#persistence-resources-and-consumers)).

A portable bundle can contain one original world and selected regional jobs.
Already compressed world data is stored once, not recompressed for every job.
The bundle's total size and number of files have no fixed limit. The lists that
describe them must fit in free memory, or the bundle is refused with `MEMORY_LIMIT`.
Fixed limits still apply where the system doesn't report free memory.
Strict member and size checks, hashes and exclusive publication protect integrity.
A project's ZIP directory is size-checked from its end record before it is parsed,
and reopening a project applies the same title rule as saving it, because the
stored hashes are self-digests rather than signatures.
Unsupported ZIP versions, flags and invalid UTF-8 member names return structured
project/bundle refusals before destination publication. The title rule remains
nonblank, at most 160 characters and no C0 controls; its message now states that
range explicitly rather than implying a broader Unicode rule.
Hashes identify bytes; they are not a digital signature or scientific approval.

Read-only access and continuation have different admission rules. An otherwise
supported historical job can be inspected with its original identity retained,
while continuation is refused if the current execution binding differs. Native
world decoding still has to work; this is not a promise of arbitrary cross-platform
restart or permission to replace stored hashes.

**Basis and checks.** This reuses Atlas's lossless storage and transaction methods
in [the reliability chapter](03-coupling-and-reliability.md), not a new geology
model. See [project code](../../tools/run/new_world_project.py),
[job code](../../tools/run/new_world_job.py), [bundle code](../../tools/run/new_world_bundle.py),
and their [project](../../tests/integration/test_new_world_project.py),
[job](../../tests/integration/test_new_world_job.py), [bundle](../../tests/integration/test_new_world_bundle.py)
and [session](../../tests/integration/test_new_world_session.py) tests. The
[bundle contract](../NEW_WORLD_EVOLUTION.md#portable-world-projects) defines exact refusal/recovery behaviour.

## 10. Assess an actual generated world

Three different questions need different checks:

- **Valid geometry:** does the sphere have complete, non-overlapping ownership,
  connected plates, consistent shared edges and no longitude-seam artefact?
- **Physical and numerical consistency:** do sampled inventories, finite area
  changes, thickness and column-weight balance agree with independent controls?
- **Realistic morphology and kinematics:** do boundary turning, shapes, sizes,
  neighbours and motion alignment behave plausibly at matched observation scales?

The [combined acceptance tool](../../tools/check/check_new_world_acceptance.py) exercises
fixed cases through creation, saving, reopening, evolution and fresh-process
continuation. The [r2 record](https://github.com/Atlantispy/atlas/blob/00b999430240365ba35af5640da940620ad8edc1/tectonics/evidence/new-world-s7-r2.json) reports all nine
phases passing for its three-case repair snapshot. The native source inventory
then changed: the retired [current-evidence register at `1542b8d7`](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/docs/CURRENT_EVIDENCE.md)
correctly treats that numerical receipt as historical. Its current case matrix
is a test definition, not a current passing run. No simulations were rerun to
write this guide.

Visual inspection must use the actual saved geometry/arrays with a stated legend
and frame. It can expose grid zig-zags, implausibly uniform continents or a flat
ocean-age field; it cannot establish conservation or prove empirical accuracy.
An illustrative terrain image is not a rendered tectonics result.

The [morphology assessment](../../tools/check/assess_plate_layout_morphology.py) keeps
reference exclusions, observation scale and withheld samples explicit. The retired
[boundary coalescing/fairing helper (`9e7e9296`)](https://github.com/Atlantispy/atlas/blob/9e7e929692610f860b3cc61ff1429371aa1d8f54/tectonics/tools/run/new_world_boundary.py) was an
unintegrated diagnostic prototype, not the chosen realism repair (see [RETIRED](../../../docs/RETIRED.md)). B1's matched
measurement is implemented; the [causal-generation diagnosis](../NEW_WORLD_LAYOUT.md#causal-generation-diagnosis-and-replacement-design)
shows that the missing evolution layer links the boundary, starting-crust and
ocean-age defects. The replacement plan starts with coherent evolving state and
history, then a causal boundary producer, not post-generation smoothing. See
[Phase B](../../../docs/ATLAS_ROADMAP.md#5-phase-b--finish-tectonics-realism-and-the-usable-tectonics-module).
