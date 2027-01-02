<a id="connecting-the-physical-processes-i01"></a>

# Connecting the physical processes: I01–I05

[Guide contents](../HOW_TECTONICS_IS_MADE.md) · [Physical methods](02-tectonic-processes.md) · [Workflow and delivery](03-coupling-and-reliability.md)

Tectonic processes affect one another. Temperature changes rock strength; strength affects motion; motion changes thickness, heating and the forces driving the next interval. I01 establishes the physical rules needed to connect these effects without losing material, inventing heat or counting a force twice. I02–I05 develop bounded shared-state, spherical-history and coupled-motion routes under those rules.

**I01's method choices, contracts and bounded feasibility are complete; full physical integration remains work for later increments.** I02 connects one real finite-strain column through shared state, coupled advancement, atomic state-and-exchange commits, one accepted clock, and saved-state continuation (section 8). I04 Part A (reviewed and locally integrated) adds a declared starting family on the shared network ([New World chapter §2](04-new-worlds.md#2-supply-crust-materials-and-inherited-structure)) and a force balance that calculates plate rotations from gravitational driving, slab pull and resistance on it (sections 2 and 4 here). I03 places one closed spherical network beside that history and moves it under supplied plate rotations, carrying its rock (sections 1 and 5). Its regional bridges return results only to the support and forcing for which they were calculated. Supplied plate splits, merges and ridge jumps commit with their interval, and explicitly supplied compatible junction paths can generate curved boundary ends. New rock that crosses from ridge to trench within one interval is supplied and consumed without inventing rock at the endpoint. These are joined prescribed-history mechanisms, not a physical motion/event producer. The sections below follow physical dependencies, not implementation dates. Source-bound controls and their successors were archived in [current evidence at `1542b8d7`](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/docs/CURRENT_EVIDENCE.md) (retired with `tectonics/evidence/` in #111); completion and platform coverage live in [current status](../../../docs/CURRENT_STATE.md). The [integration architecture](../INTEGRATION_PLAN.md#4-architecture-one-evolving-physical-state) distinguishes this joined route from later physical-event work. The [experimental dynamics route](05-experimental-dynamics.md) remains separate.

The [I01 closure matrix](../I01_CLOSURE_MATRIX.md) binds these physical choices to the promised user routes and owners. The research links below come from the existing method records. They explain the chosen methods; this chapter adds no research campaign, numerical run or scientific acceptance.

## 1. Start from one declared physical state

The [physical contract](../I01_PHYSICAL_CONTRACT.md) identifies the world, time, geometry, material inventories, temperature, deformation history and physical assumptions. Each exchanged quantity also needs units, a reference level and the area or volume it represents. Matching array sizes is insufficient: two arrays may describe different rocks or thicknesses.

Plate identity and material identity remain separate. A rock parcel can change plate without losing its formation age, temperature or deformation history. Likewise, reheating ocean crust changes its thermal history without making it newly formed crust.

The intended accepted-time loop reserves finite material and heat transfers, checks the coupled result, then commits geometry and accounts together. Its design distinguishes supplied histories from generated evolution. A prescribed movement or event can test a transfer without demonstrating that Atlas predicts it.

### The first shared state: the finite-strain column

Before anything advances, Atlas records one declared starting state in a single
unchangeable [common-state record](../I02_COMMON_STATE.md). The first case is the
finite-strain column described in section 5: a closed strip of layered rock that
can widen, thin and heat. The record names the bounded case and scenario, the time
base, the strip's own frame and the surface that depths are measured from. It also
keeps the equations, rock and forcing parameters, numerical limits, and the source
and runtime that produced the starting values.

Two references matter. The mechanical reference fixes the unstretched layer
thicknesses, depths, pressures and densities; the thermal reference fixes the steady
temperature profile, heat capacity and heat sources. Both are kept exactly as
prepared, together with the inputs that reproduce them, so a later continuation can
rebuild its solvers instead of saving opaque solver objects. The changing state is
recorded separately: how far the strip has stretched, how far each rock parcel's
temperature departs from the steady profile, and how much plastic deformation it has
accumulated. Stretch and current geometry always refer back to the original shape;
a deformed strip never becomes a new starting shape.

Each quantity has one owner, a unit and the volume or area it describes. Rock
identity comes from the existing material records, with its origin and unknown
formation date preserved. Optional finite stores keep their own energy convention
and cannot duplicate rock that the column already owns. Physics this column does
not represent, such as elastic stress, melt, absolute elevation or a position on a
globe, is marked unknown rather than filled with zeros. The pieces are checked
against each other: heat capacity must equal density times specific heat times the
rock volume, for example. Mismatched time, units, support, references or ownership
are refused.

The record itself is not a calculation. It creates no rock and grants no permission:
the finite-admission check in section 7 requires a state issued by its retained
evolution or restored through the matching trusted I02 ledger. Focused checks preserve the actual starting case, rebuild its
reference values exactly and deliberately try wrong inputs and caller mutations. They
pass after correcting an exposed array-descriptor alias and enforcing the existing
duration limit.

**Continuing from the record.** A continuation first
rebuilds the column's solvers from the recorded inputs and checks that they reproduce
every stored reference value exactly, not just a matching label. A changed runtime or
edited reference therefore stops the history instead of silently continuing it. It
then advances whole steps of the original timetable; a later piece never recalculates
its own step length or gains a fresh step budget. Each accepted piece produces a new
record that names its parent and the original starting record. It carries the
stretch, temperatures, plastic history, heat and work accounts, and step count
forward from exactly where the previous piece stopped. The unstretched reference, the
rules and the original rock records are shared unchanged; the rock records keep their
original date, and the current shape is always worked out from the original shape and
the accepted stretch. If a step is refused, the last accepted record is returned
unchanged with the reason. Splitting a history into uneven pieces is designed to give
exactly the same numbers as one uninterrupted run, and to agree within the existing
solver tolerance when a new session rebuilds the solvers. Review ran the focused
checks for this, and they passed. It also found that inspecting the prepared solver
handed out the solver's own working objects: changing the shape of one of their
arrays crashed the next piece or made it wrongly report that the rock-strength
calculation had failed, although no accepted record changed. The solver now keeps
private copies of its prepared column and heat-flow operators, and inspection hands
out a fresh copy each time, so editing that copy, or the objects originally supplied,
cannot affect later pieces. This protection recomputes nothing. The correction and its
mutation and continuation regressions have passed review and execution. Committing
exchanges, one accepted clock, and saving and reopening a record now exist as an
integrated workflow, described in section 8.

### The shared spherical network: one owner for every point of the sphere

The column above is one strip of rock. A planet also needs to know where its plates
are. The [spherical network](../I03_SPHERICAL_NETWORK.md) is that map, kept beside
the column in the same saved history. It divides the whole sphere into faces. Each
face belongs to exactly one plate, so every point has one owner and the faces
together cover the sphere once.

A boundary between two plates is stored once, as a line with a direction, a plate on
its left and a plate on its right. It also says what kind of boundary it is and the
one rule that kind needs: a ridge states what share of its opening each side
receives, and a trench states which side goes down. Nothing is assumed when a rule
is missing. Points where boundary lines end are junctions; Atlas works these out
from the lines rather than accepting them as given. Each plate carries one rotation
describing how far it has turned since a stated reference time, and each boundary
records where it came from: the declared starting condition or a named event.

The differential-support route names an ordered edge pair without confusing a
separator inside either vertex label with the separator between the two labels.
Ordinary keys keep their exact old spelling; a pair containing `>` receives an
explicit marker and the first label's separator count. The order and multiplicity
of the physical directed rays remain; nothing sorts edges or bans punctuation.
Current/moving writers and the interval/END readers use the same pair rule,
with their exact source bindings retained.

Legacy readers can recognise the old spelling, but that cannot recover a
constraint already overwritten by an ambiguous old map. Source/static evidence
does not supply a final-volume, admission, unchanged-search-order or historic
repair result. The selected consumer qualification separately compares each
issued fan literal with its actual independently derived directed plane; missing
setup/consumer coverage and later support errors cannot count as that result.

The geometry is the closed spherical atlas of the
[foundations chapter](01-foundations.md#geological-geometry-and-shared-plate-boundaries),
checked by that atlas's own tests. A gap, an overlap, a face claimed twice, a
boundary line that stops part-way along an edge or a pinched face is refused. Atlas
does not close gaps, merge near-identical points or tidy a declaration to make it
valid. The lines that separate plates are also kept apart from the mesh used for
bookkeeping: an edge between two faces of the same plate is only a seam of that
mesh, and it can later be redrawn without touching a plate boundary.

Before building each face's chart, the builder checks cancellation and
requires tuple rings for the outer boundary and holes. It tests their
vertex names against the existing lookup's keys and refuses an unregistered
name before chart construction.

Construction and issued-state verification share the boundary-ownership
check. Each call reuses one view of the vertex registry's keys across all
boundaries. It checks that both plates are declared before checking the
names in the boundary's vertex chain. The shared check verifies edge
ownership and side agreement and rejects seams within one plate.
Construction then derives junctions. Verification compares the network's
junctions with the issued records.

The separate [declared starting family](../I04_CAUSAL_START.md#3-the-starting-family-i041)
keeps its target-area priority when offering province anchors; equal targets use
the stored centroid and chart centre. On a face, rounded outline contributions
are summed once per cohort. If maximum shares tie exactly, independent least
vertex/centre positions over all positive contributing outlines choose the exact
remainder's recipient. First-suture order and exact footprints stay unchanged.
The retained face shows the same physical recipient for a nonzero residual,
but establishes no generated-world frequency or evolved-world qualification.

Rock is recorded separately from plates. Each face holds one or more pieces, and
each piece belongs to a cohort: rock with one origin, one formation interval and
one reference to its history. A piece has four kinds of account, never merged: the
area it occupies, a reference mass and a volume for each declared rock phase, and
its heat content measured against a stated baseline, which can be negative. A plate
name never appears in a rock record, so regrouping faces into different plates
changes no rock. An account that was not declared is reported as unknown, not as
zero, and so is a formation date that was not given. The pieces of a face must fill
it: this is checked for every face when a world is declared, after every interval and
whenever a saved state is reopened. All the pieces together must always cover the
sphere once. A fresh declaration takes its exact opening totals from the
stocks it has just issued. On restore, the saved starting totals, supplies
and rounding must reconcile with the restored stocks.

The totals are also kept as exact fractions, so "what is stored equals what was
declared plus what has since been supplied" can be checked exactly rather than
approximately. Every network, material record and state has an identity derived
from its complete contents. A saved history that includes a network binds that
identity into its own, and reopening rebuilds the network through the same checks
that created it; a record or array edited in the file no longer matches and is
refused.

`rotate_frame` expresses the network in a new coordinate frame. The call
checks the network and rotation, then validates the requested name and
refuses the current frame. It issues the new frame with that checked name and
the source network's validated radius. The standalone frame constructor
validates both its inputs.

The transform applies the same rotation matrix in a fixed order of products
and sums to every vertex direction and to the vector part of each plate's
quaternion. The scalar part
goes with the rotated vector to the existing rotation constructor. The
transform reads the issued atlas's immutable vertex view and each local
three-component quaternion vector directly. These finite binary64 arrays
come from the validated atlas and rotations. The transform works in batches
of at most 65,536 rows and freezes the result under the existing allowance.

The rotated declaration takes the frozen moved directions and their issued
vertex IDs in order. It applies the existing direction normalisation and
signed-zero handling inside the network reservation. Raw vertex mappings
and independently supplied or restored layouts retain their own validation.

For a fresh declaration, the layout checker constructs the homes and required
copies before the common checks and uses those derived relations directly.
Temporary carrier and vertex-use data stays within construction. The checker
independently verifies eligible home carriers and required copy keys for
supplied and restored layouts. The registry, frame and ridge records, unit
directions and copy placement are checked on either path.

Network construction uses the directions from that checked placement.
The material declaration counts its pieces once and uses face order to find
their supports. On a mixed face the declared footprints must cover it.
A starting family writes a face's background as the face less its provinces,
one province wedge at a time: within each fan triangle's wedge about the
province centre, the part of the face beyond the outline edge. The region is
the exact complement, and its cells grow with the triangles that reach the face.
On a shared face the largest cohort takes the area the others leave, so the
pieces add up to the face's measured area. A smaller province keeps the area
of its clipped triangles; a smaller background is booked at the area of its
own cells, so a thin background sliver closes against its geometry.
The initial differential partition groups funded patches and components by
face while keeping their declared traversal order.

For an initial component crossing a radial boundary, the angular planes
already cut the box into a convex polyhedron. With exact planes and a
positive witness, a request with positive relative and absolute tolerances
can measure the curved layer from the edges of that polyhedron.

For radius R, the vector field x min(1, R³/|x|³)/3 has divergence one inside
the ball and zero outside. Its normal flux is continuous at the sphere.
Subtracting the inner field from the outer field therefore measures just the
layer. A face through the origin contributes zero. On an offset face, a
second application of the divergence theorem in the face plane reduces the
flux to integrals along its oriented straight edges. The calculation orders
the sphere crossings exactly and bounds the square roots and arctangents
outwards. It needs no count of connected patches on either sphere.

An integral cannot supply a material point. The original inner polyhedron
still supplies one when available. Otherwise the solver starts at the
vertex mean. If the mean lies below the layer, it uses the farthest vertex.
If the mean and all vertices lie at or above the outer radius, it finds
the closest point to the origin, including edge and face interiors and
the origin itself when contained. An exact radial range that only touches
or misses the layer proves zero volume. For a crossing the solver seeks a
strictly interior point along the segment from the mean towards the chosen
endpoint. It bounds a cube about that point against the box, every relevant
plane and both radii. Only that physical subset supplies the witness.
A missed point leaves the component undecided. The existing subdivision
and stopping rules resolve outstanding width or witness requirements.
The package version separates measurement cache entries across methods.

The end thermal mesh can bound a component's volume with the same shell formula
once its witness point is settled. Where the pose rounds, Atlas measures one
solid just inside the planes and one just outside. It intersects their volume
bounds with the range found so far and rounds outwards. If the range is too
wide, subdivision continues. Either endpoint can differ from where subdivision
alone would have stopped. The point stays fixed, but the stored
`positive_witness_m3` can differ if subdivision alone missed the width limit
and the two routes therefore shorten the witness differently.

Both initial and moving partitions process boxes in grid order. On ordered
axes the squared distance to the origin separates into three terms in the
common orthonormal frame. The walk adds the exact minima and maxima for
each axis interval. An interval crossing zero contributes a minimum of zero.
The walk skips ordinary boxes outside all radial layers, including boxes
that only touch a layer. A box crossing several layers is visited once.
Irregular axes retain the full walk.

On ordered grids the walk can reserve row masks for regions and ownership
fans. It projects each plane onto the local axes and includes the origin
once. While searching an axis it bounds the pose error over that whole
axis, tightening the bound only after fixing an interval. This keeps the
searched term monotone even across uneven negative coordinates. Surviving
regions still pass the exact shell and vertex tests in their original order.
If the optional reservation fails, the walk tests the full list. When
admitted, masks share the live budget with subsequent support calculations.

In a moving partition, the walk first checks the radial layer, carried
constraints and any saved support. Only a request for fresh support tests
that plate's ownership fans against the box. Later requests for the same
plate in that box reuse the surviving fan indices in their original order.
Even an empty selection goes through the support calculation so that the
producer can save an empty row. The walk charges the plate's plane tests
once when it makes the selection.

A support is cut into pieces along the plate's ownership fans. A piece is
dropped only when its cuts are proved to leave no volume at any time in the
interval. That proof uses a frame that moves with the plate, including the
turns it made about the same axis in earlier intervals. Turns about one axis add up
exactly, so planes that have only moved with the plate return to their stored
form without rounding, and two pieces that share just a corner or a side are
seen to have no overlap. An edge gets a single motion only when that motion is
right for both its corners. A corner that moves differently from the plate keeps
its rounded bounds, so a piece it might sweep into is kept.

When many of those rows are missing, worker processes can compute them. From
the first missing row the walk reads ahead, and once 768 missing rows are
queued it sends them out in blocks of 64. The assembly computes the first 256
itself while the workers start. A worker makes the same support calculation
from the same regions and returns the row's saved form. The assembly still
takes, saves and issues every row in grid order. It computes any row that a
worker didn't answer, and all remaining rows if a worker is lost. Work done
while reading ahead is charged when the assembly reaches the entry, and an
error found ahead is raised there. Too few missing rows, too little free
memory, a policy with one worker or, in adaptive mode, too little free
processor time keeps the walk serial.

The proof that a carried chart is empty visits its parent boxes first. After a
moving interval it then needs only the collar box and the excluded cells,
because the parent partition already proved every other box empty for that
whole interval. It also skips a parent box whose saved end measure is exactly
zero, if one proof of the whole box found it and no cut has been merged since.
That proof is the one it would repeat, so a missing save costs time but never
changes which charts remain. After an initial state it visits every remaining
candidate in grid order. It builds boxes on demand.
The cone proof can reuse the same voxel's axes and vertices across charts
within this grid. Its memory still depends on the number of entries admitted.

Before the walk, the grid lines and native cell bounds identify which boxes
can touch a native face. The walk keeps neighbour details for those contacts
and records each native box's owner. It can discard each temporary box after
processing it, even when its native neighbour comes later in the walk.
An excluded subface keeps the subdivided box's identity. An empty neighbour
inside the grid leaves the contact list empty. A native face beyond the grid
still stops construction. Memory use still grows with the issued supports,
native boxes, contacts and moving cell identities.

Fresh coordinates may round differently from the earlier matrix path and give
the newly rotated network a different identity. Stored networks retain exact
recovery from their saved records. The existing physical tolerances and
topology checks apply.

[These checks](../../tests/history/test_i03_network.py) build small declared worlds of six
or eight pole-to-pole sectors, confirm their coverage and boundaries, and
deliberately try each kind of invalid declaration. They repeat the world about a
tilted axis, so that nothing depends on where the coordinate poles are, and confirm
that expressing it in rotated axes changes no area, neighbour or junction. Further
[checks through the saved history](../../tests/history/test_i03_ledger.py) reopen it in a
new process. They establish that the bookkeeping and geometry are consistent. They
do not show that any such plate layout is geologically plausible.

## 2. Calculate support and gravitational driving from the columns

In the [columns-to-GPE control](../I01_GPE.md), layer thickness, density and temperature determine both dry surface support and gravitational potential energy: effectively, how high the column's weight sits. Differences between neighbouring columns produce sideways traction, which feeds the spherical torque calculation. Thermal buoyancy changes support while reference material mass remains intact.

The common depth and pressure reference matters. A different arbitrary reference for every column would corrupt the force comparison. Nor may Atlas add a separate ridge-push force where the same gravitational contribution is already included. The method draws on [Ghosh, Holt and Flesch](https://ceas.iisc.ac.in/~aghosh/Ghosh_gji09.pdf) for integrated column pressure and [Clennett et al.](https://adamfholt.github.io/documents/papers/clennett_et_al_scirep2023.pdf) for reduced gravitational traction; forward motion is Atlas's extension. Analytical columns, reference shifts and known spherical torques check this connection.

Water introduces another feedback. The [water–flexure control](../I01_WATER_FLEXURE.md) repeatedly redistributes one finite water volume and bends the supporting crust until shoreline, depth and deflection agree. [Wickert's gFlex paper](https://gmd.copernicus.org/articles/9/997/2016/) and [software theory](https://gflex.readthedocs.io/en/latest/theory_and_numerics.html) inform the elastic response and boundary assumptions. Independent flat-plate and wave solutions check volume, mean subsidence and bending.

The [water-loaded driving connection](../I01_WATER_GPE.md) now uses that same
loaded bed and water inventory to calculate sideways gravitational forces. It
adds the water's weight once and does not float the already-bent bed again.
When rock carries some load sideways by bending, the vertical stress is not
simply the weight above it: the depth of the load-carrying layer also matters.
The connection therefore needs a declared shear-transfer depth for nonuniform
finite-rigidity cases. No water, no rigidity and exactly uniform loading are
separate structural limits; a numerically small bending effect is not silently
treated as absent.

The [single-core producer](../I01_ELASTIC_CORE.md) supplies this missing depth
from one declared load-bearing rock layer. Its thickness and elastic properties
set bending stiffness; its position sets the midpoint at which it transfers load
sideways. Moving the same layer deeper therefore changes the driving force even
though its stiffness is unchanged. That is a physical change, unlike moving an
arbitrary height reference. Atlas does not guess this layer from a temperature
profile or an effective elastic thickness alone.

[Kelly's plate-theory derivation](https://pkel015.connect.amazon.auckland.ac.nz/SolidMechanicsBooks/Part_II/06_PlateTheory/06_PlateTheory_Complete.pdf)
provides the assumed smooth shear profile; Wickert/gFlex supplies the retained
linear plate framework. [Independent pressure and Fourier controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-elastic-core-r1.json)
check that integrating that profile gives the same force correction, with the
right signs and reference behaviour. The selected branch is one homogeneous
core in a flat-reference, constant-stiffness model. Curved-plate coupling and
weak/broken boundaries still need I04/I08 assembly and admission.

The pressure-balance reasoning uses the Ghosh and Clennett papers above, with
the flexural extension derived explicitly in Atlas. A known wave-shaped plate
solution and an independent integration through the pressure profile check the
result. Shifting or deepening the common reference must preserve the force,
without erasing a real pressure difference. Tests also reject negative water,
double loading and a second isostatic correction. The [reviewed controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-water-gpe-r1.json)
cover this periodic planar connection, not yet spherical torque or weak/broken
plate-boundary assembly.

### Gravitational driving on the shared network (I04)

[I04's driving balance](../I04_CAUSAL_START.md#r4-2-gpe-on-the-sphere) evaluates
the same column kernel on the shared spherical network. It uses one shared datum
and adds no separate ridge push.

**The boundary is all that matters for a rigid plate.** The sideways gravitational
force pushes from high to low potential energy. Summed over a plate that moves as
one rigid piece, its turning effect depends only on the potential energy along the
plate's edge. Atlas therefore samples columns at the midpoint of every
plate-boundary edge, on both sides, and integrates the edge geometry exactly.

**A jump across a plate boundary is split evenly.** Where neighbouring plates' columns
differ, each edge carries the mean of the two sides. That keeps the lithosphere's
internal forces summing to zero. Atlas also reports how much turning force would move
between the two plates if that split were different. The even split is a declared
choice, not a measured interface law.

**Checks.** On a two-plate sphere whose equator is cut into 32, 64 and 128 edges, the
manufactured column field of the I01 control gives the I01 control's own error
sequence, to rounding (within the existing 1e-12 tolerance; observed about 1e-15). So
the existing accuracy and refinement gates apply unchanged.

**Water.** Water loading is admitted only where rock bends without stiffness, as water
added on top. Bending-plate cases wait for a declared load-bearing layer and a
spherical bending solver.

**Sources.** This builds on the column kernel of the [GPE control](../I01_GPE.md),
which is reproduced exactly and compared bitwise. Its boundary form and
error formula are derived in the [I04 method](../I04_CAUSAL_START.md#r4-2-gpe-on-the-sphere).

## 3. Calculate resistance and where deformation concentrates

The [column law](../I01_COLUMN.md) calculates how each material creeps or yields, then integrates resistance through depth. Simultaneous creep mechanisms share stress and contribute different deformation rates. The [pressure/temperature control](../I01_STRENGTH.md) also recalculates frictional strength as deformation changes pressure: confinement strengthens the frictional response, while pore pressure reduces effective confinement.

These choices use explicit stress conventions and material laws informed by [ASPECT's continental-extension example](https://aspect-documentation.readthedocs.io/en/latest/user/cookbooks/cookbooks/continental_extension/doc/continental_extension.html). Independent conversions and analytical stress solutions check that laboratory coefficients have not acquired the wrong units or numerical factors. Example parameters are not universal planetary defaults.

The [weakening adapter](../I01_WEAKENING.md) carries accumulated plastic deformation and uses it to reduce cohesion and friction. A uniform column cannot locate a rift. The separate [two-dimensional localisation probe](../I01_FAULT2D.md) tests how deformation concentrates using a declared physical length, informed by [Duretz et al.'s regularisation study](https://agupubs.onlinelibrary.wiley.com/doi/full/10.1029/2022GC010675). Refining the grid should resolve that length rather than make a fault arbitrarily narrower. Spatial and timestep refinement, orientation controls and force/work balance support this numerical claim; they do not establish calibrated faults or rupture.

## 4. Solve motion against the calculated resistance

Rock can store part of its deformation elastically, like a very stiff spring.
Resetting its stress at every step would lose that stored force and energy. The
[elastic-memory choice](../I01_ELASTIC_MEMORY.md) therefore retains stress for
the future rift. Mechanical work can either change stored energy or become heat;
these are separate accounts, and releasing stored energy can produce heat even
without further loading. [ASPECT's viscoelastic source](https://github.com/geodynamics/aspect/blob/main/source/material_model/viscoelastic.cc)
shows how geological models carry old stress, while
[Schrank et al. (2017)](https://doi.org/10.1093/gji/ggx297) explain why a common
rotation rule can give misleading results under large shear. Atlas selects the
logarithmic-objective direction, but first implements an exact control restricted
to stretching along common axes plus rigid rotation. General shear is refused.
Independent high-precision integrals, stress relaxation, rotation, subdivision
and heat/work checks test this [local update](../../tools/check/check_i01_elastic_memory.py).
Prepared coefficients are reusable without dropping the initial stress.
The [receipt](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-elastic-memory-r1.json) is for that control, not
elasticity already coupled into the existing motion/heat columns below. Their
viscoplastic accounts stay unchanged; the future elastic solver must include
stored-energy change in its internal-work account.

The [motion connection](../I01_MOTION_COUPLING.md) balances external driving force against drag and the actual layered column's resistance. Speed is an output. As plastic history weakens the column, the same force can drive faster extension. The drag represents a separate process, so its resistance must not duplicate deformation already resolved inside the column.

At each stage, driving work must equal drag dissipation plus column work. Exact linear examples and an independent [SciPy Brent root solver](https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.brentq.html) check the nonlinear solution; evolving cases then test time and depth refinement. The [implementation](../../tools/check/check_i01_motion_coupling.py), [focused tests](../../tests/integration/test_i01_motion_coupling.py) and [historical control result](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-motion-coupling-r4.json) make that reasoning inspectable. Qualification on the regrouped sources is open. This is a regional force balance with supplied drive, not an assembled moving sphere.

### Balance the plates of the shared network

[I04's D1 balance](../I04_CAUSAL_START.md#r4-1-d1-on-changing-spherical-geometry)
solves for every plate's rotation at once
([`integration_driving.py`](../../src/atlas_tectonics/integration/coupling/driving.py)).

**Inputs.** Each plate's resistance comes from basal drag over its cells, evaluated
exactly for curved spherical cells with no sampling rule. The other inputs are:
- the gravitational driving above;
- slab pull from a declared slab, or an explicit declared omission;
- a declared rigid mantle rotation;
- labelled authored torques for controls.

A missing force refuses; it is never read as zero.

**Keep names out of the arithmetic order.** The same rounded edge, face and force
terms are summed once per component. A prepared geometric order gathers both
matrix axes and the matching torques for the solve, then returns rates to the
network's original slots. Partition sensitivities reuse the accepted matrix and
solve each new RHS separately. Solver gates, force signs and the original work-residual
grouping are unchanged; these coordinate keys do not claim bit equality across
arbitrary rotations of the declared frame.

**Reporting.** Every term is reported separately, as are the torque residual and the
power account, together with the net rotation. The power account is
driving power = drag dissipation + interface dissipation + power delivered to the
moving mantle.

**Interfaces.** A boundary may carry a simple interface resistance or a regional
model's reaction, never both.

**Checks.** The retained I01 two-hemisphere control is repeated on the network's cells,
covering:
- the exact rotations;
- rotated axes;
- doubled drag;
- zero drive;
- power.

Doubling a driving coefficient changes the rotation by the predicted amount, to rounding.
A driven plate between fixed neighbours advances through the shared network. A general
rotation at a triple junction is refused by I03, because Atlas has no junction law to
invent. These checks verify the balance, not realistic Earth plate speeds.

**Sources.** The torque law is the I01 contract's (`atlas.plate-torque-resistance.v1`),
and its solver gates are reproduced from the retained I01 control. The slab-pull,
GPE and mantle-drag methods of
[Clennett et al. (2023)](https://www.nature.com/articles/s41598-023-37117-w) were
consulted, but none of their fitted coefficients is adopted. Method:
[I04 D1 on the sphere](../I04_CAUSAL_START.md#r4-1-d1-on-changing-spherical-geometry).

An earlier route let declared line belts resist the plates and solved motion and rock state together over an interval.
Nothing used it outside its own tests, so it is [retired](../../../docs/RETIRED.md). The solved three-dimensional region
below now returns the resistance at the boundary it replaces.

### Solve a three-dimensional region and return its resistance

The new [finite-region solver](../REGIONAL_MECHANICS_3D.md) lets rock move in both
horizontal directions and vertically. Each part of the box has its supplied
viscosity, and the equations balance pressure, internal stress, body forces and
forces at the boundaries. This is important around competing faults or junctions:
a vertical slice alone cannot let two horizontal directions compete.

Velocity and pressure are solved together. The method uses smooth quadratic
velocity fields and linear pressure fields within small connected boxes, known
as Taylor-Hood elements. The full stress connects the movement directions; it
does not treat them as three unrelated flow problems. A pressure reference is
kept distinct from actual confinement, and prescribed flow that would accumulate
incompressible rock inside a closed box is rejected.
These acceptance checks are relative to the problem's own magnitudes, so the
internal units chosen for a calculation cannot make an inaccurate or empty answer
pass; before 30 September 2026 a problem posed in SI units with unit scales could
return zero velocity while reporting a tiny residual. Each equation is judged
against its own terms, so a weak layer beside strong rock, or a small density
anomaly riding on the full weight of rock balanced by pressure, is checked at its
own scale. When a first answer falls short, the solver refines it and still
refuses if it cannot meet the same checks. A separate energy balance confirms
that the published stresses agree with the equations; it cannot see an error in
the rotational part of the flow or in the published pressure's scaling, which the
exact test solutions cover instead.

The connection can also calculate how fast declared boundary motions should be.
It measures the region's resistance to each independent motion, then balances
that resistance and separately declared exterior drag against the driving force.
Changing viscosity therefore changes the calculated speed. The boundary reactions
come from the same equations as the flow, so force and mechanical work can be
checked without inventing a second resistance estimate.

Exact shearing, stretching, gravity-pressure and layered-material examples test
the equations. A genuinely three-dimensional example varies viscosity across
the box, and a smooth non-polynomial example checks refinement. Stored extra
stress can be supplied without being erased; its work is recorded separately
from viscous heating. That interface does not itself update elastic history.
The solver prepares its sparse matrix once, reuses factors for changed loads,
and keeps only one latest result and one motion-response cache.

The assembled matrix and its approximate factor grow quickly with resolution.
Admission depends on the mesh, boundary conditions, solver and current resource
model; there is no universal six- or seven-cell-per-axis limit. The
[mechanics method](../REGIONAL_MECHANICS_3D.md) owns the current bounds
and their retained measurements. The allocation check counts the factorisation
library's working storage without copying both factors merely to measure them.
These checks protect admission and leave the equations unchanged. A second solver avoids
the large assembled velocity matrix. It is integrated locally with the
automatic choice described below. It applies the same
equations directly from one shared table for
a standard box-shaped cell, without storing the big matrix. It speeds up the
iteration with a hierarchy of coarser versions of the same problem: first simpler
functions on the same cells, then larger cells. It finishes with the same checks,
tolerances and outputs as before. Viscosity is sampled at the same points on the
coarser levels, so strong and weak rock stay distinct there. When only the
viscosity changes, the box layout, boundary pattern and coarse-level connections
are reused rather than rebuilt. The
[method section](../REGIONAL_MECHANICS_3D.md#matrix-free-multigrid-candidate-i072-solver-scaling)
lists the papers and programs consulted
([May, Brown and Le Pourhiet](https://jedbrown.org/files/MayBrownLePourhiet-ScalableMatrixFreeMultigridPreconditionerFEHeterogeneousStokes-2015.pdf),
[Clevenger and Heister](https://arxiv.org/abs/1907.06696), ASPECT, PETSc and
MFEM) and what the scratch measurements found.

Which solver runs is now decided per prepared problem, unless the caller names
one. Before anything is reserved, Atlas works out how much memory each solver
would need, and measures how varied the viscosity is, the shape of the cells and
how many cells there are. Workload features select the new solver inside its
selection range:
- viscosity varying by up to a factor of 100,000 in near-cubic cells, or up to
  1,000 in cells as flat as 4:1;
- at least 4 cells along every axis.

Outside that range, features select the original solver. If the selected
solver does not fit the admitted memory, the problem is refused even if the
other solver fits. The rule solves nothing to decide. Each result records which
solver ran and why. Keep the same selection policy when continuing a saved run,
because reopening it doesn't check. Too little
memory refuses work rather than silently switching solver. Changed viscosity can still change the choice under the recorded rule.

The retained external [selected-method refusal controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#refuse-an-unadmitted-selected-method)
applied to the earlier policy v2 and distinguish a changed admission mask from different byte
limits with the same mask. They do not establish a new whole-interval result.
The following timing comparison describes the earlier measured source.

On 29 measured problems, the new solver was faster or about equal in 27 and
passed every check in all of them. Choosing it everywhere took about a quarter
of the original solver's time; an earlier, more cautious rule took about half.
That aggregate does not include the separate range-edge probes. Some small,
rough-viscosity cases lose more: one took 2.37 seconds instead of 0.97 seconds
(1.40 seconds, or 144%, longer). Easy problems solved many times over can also
be slower. Multigrid-first deliberately accepts these exceptions; it is not a
promise to choose the fastest solver for every workload.
Above the stated range each solver fails some cases the other solves, so the
original stays the choice there. The
[method section](../REGIONAL_MECHANICS_3D.md#automatic-choice-between-gmres-and-multigrid-methodauto)
gives the rule, its measurements and its limits.

[FEniCSx](https://docs.fenicsproject.org/dolfinx/main/python/demos/demo_stokes.html)
and [ASPECT](https://aspect-documentation.readthedocs.io/en/latest/user/methods/numerical-methods.html)
informed the mixed-element and block-solver choices. The actual
[PETSc 3D Stokes example](https://petsc.org/release/src/dm/impls/stag/tutorials/ex4.c.html)
was checked for variable-viscosity and pressure handling; the
[consistent-reaction example](https://bleyerj.github.io/comet-fenicsx/tips/computing_reactions/computing_reactions.html)
explains why forces should come from the original equations. These are method
references, not claims of an executed comparison against those programs.

The [plate connection](../REGIONAL_MECHANICS_3D.md#planet-centred-plate-motion-and-returned-torques)
now translates actual planet-centred plate rotations into movement at the edges
of this box. It keeps all three movement directions and uses the actual distance
from the planet's centre, not a convenient local lever arm. The rock's resistance
returns as a torque on each plate, with equal and opposite torque on the region.
The two sides exchange exactly the same mechanical work. Fixed supports and
unowned boundaries are kept separate, so their resistance is not wrongly charged
to a plate. The calculation can either use supplied rotations or solve rotations
from full driving torques and the region's calculated resistance.
In a closed box without a declared mean pressure, the pressure is known only up
to a constant, and that constant would shift each plate's torque unless its
boundary motion carries no net volume flux. Such per-plate torques are therefore
refused rather than published; totals remain available.

At the regional plate connection, physical row correspondence also follows
exterior elimination, constrained/global mode projections and reconstruction.
Mode columns stay authored; published matrices, forces, rates, residuals and work
bounds return to their declared axes. Temporary gather storage uses the existing
budget. The retained one-exterior oracle and an eight-iteration, 96-piece
Strength twin cover their original cases. Three later retained cases also pass
their positive oracles and mapped outputs on the frozen plate successor:
global A/B-linked authored modes, a single exterior A-z constraint, and separated
datum reconstruction at 0, 5 and 1,000,000 Pa with four corruption rejections.
The actual executed control remains distinct from its unexecuted maintenance
successor. The cases contain no negative-zero witness and do not qualify a
two-exterior reversal, current-pose/owned heat, stored two-interval or real
product/bulge behaviour, or the actual combined package.

An analytical twisting column checks the rotation, returned torque and work
independently. The mapping is prepared once and reuses the existing solver's
matrix and motion response. [pyGPlates' velocity documentation](https://www.gplates.org/docs/pygplates/generated/pygplates.calculate_velocities)
informed the global/local distinction; the consistent-reaction example above
informed the torque calculation. Neither program was installed or benchmarked.

This is a same-time connection in a declared flat box, not a curved planetary
mesh. The material/heat connection below advances a solved region; joining many
evolving regions and plate motions into one world state remains separate work.

## 5. Advance heat, history and geometry together

### Move the plates of the shared network and carry their rock

Over each accepted interval, the [network of section 1](#the-shared-spherical-network-one-owner-for-every-point-of-the-sphere)
is moved by one supplied rotation per plate. In this mode the rotations, and what
ridges supply and trenches remove, are given to Atlas. The separate I04 balance
in section 4 calculates rotations from forces within its reduced scope. A plate that does not move must be told so. Leaving a plate out is
refused, because unknown motion is not the same as no motion.

**Faces ride with their plate.** A face away from any plate boundary keeps its
shape, and its rock records are not touched at all: afterwards they are the same
bytes. Each plate keeps its corners in its own frame of reference, turned once to
place them on the sphere. A ridge keeps its corners the same way, in a frame of its
own. So a face that only rides keeps exactly the same numbers and the same measured
area, however far it travels. An earlier version re-rounded every corner each
interval, and over many intervals a narrow strip's area drifted from the rock it
held. Only what happens at the boundaries changes anything. Where a plate's face uses
a corner kept by another plate or by a ridge, the plate keeps its own copy of it, and
that copy may lie no further from the corner than 64 times the spacing of the stored
numbers; this is checked again whenever a state is saved or reopened. Two plates
moving apart more slowly than that each interval therefore still open a ridge once
their motion adds up, instead of leaving a gap that no account records.

**Each boundary moves by its declared rule.** A boundary between two plates that
turn together is locked and moves with them. A ridge moves with a blend of its two
plates' motions set by its declared share; with equal shares it travels at their
average. A trench moves with the plate that stays at the surface. A boundary where
plates only slide past each other moves with the plate it names as carrying it; the
other plate's cells beside it are sheared and their rock passed along between them,
never across the boundary. It is accepted only when the slip runs exactly along the
boundary's great circle; a boundary with any opening or closing must be declared a
ridge or a trench.

On a straight sliding trace with an unchanged far-side face layout, the overlap
calculation clips material on the original donor plane while keeping the endpoint's
motion along the trace. The same projected corner is used by every adjoining face
on that plate. Atlas maps each clipped fragment onto the stored endpoint under the
existing displacement and area bounds, preserving its material accounts. The
boundary driving calculation still requires complete, unique material coverage on
each side of every open trace segment.

**New crust is made as new faces.** When a ridge opens, each plate keeps the edge it
had, and the strip between that old edge and the ridge's new position becomes new
faces of that plate. They hold a new cohort whose formation interval is exactly the
accepted interval, and whose mass, volume and heat are the declared amounts per
unit area from a named source. Older faces are never stretched to fill the space.
This is what keeps ages honest. In the staged test from the
[physical contract](../I01_PHYSICAL_CONTRACT.md), where the ridge and plate speeds
change part-way, crust born in the first stage reports a mean age of 4.0 million
years from its own record. Dividing its present distance from the ridge by the
present spreading rate would wrongly give 4.2.

**Consumed crust leaves through the trench.** The down-going plate's cells that
touch the trench are shortened to end at the trench's new position. The part that
has passed the trench is removed, with every cohort it held, and its mass, volume
and heat are booked to declared destinations in declared shares. A cell cannot give
more than it holds: a movement larger than the cells at the trench is refused, not
trimmed.

**Amounts move by measured overlap.** Wherever a cell changed shape, Atlas
intersects its old outline, carried with its plate, with the new cells and with the
strip the trench swept. The areas are measured on the sphere itself. Each account
is divided in proportion to those areas, and the parts add up to the original
exactly, so nothing is created, lost or counted twice. A cohort's dates and history
reference travel with each part unchanged, and no average age is ever formed. The
overlaps must add up to each cell's own area to about one part in a million million,
or the interval is refused. A cell roughly a kilometre across or less on an
Earth-sized sphere cannot always be measured that precisely, because its corners
are stored as rounded numbers. When a cell lies wholly inside another, Atlas decides
that exactly, without rounding, and moves its rock whole. So renaming a narrow strip,
merging it into its neighbouring cell or splitting it off again always balances. When a
redraw merges two very thin strips, their balance is held to the largest error that
rounding their measured areas could produce. That bound grows with a strip's length,
not its width. For strips a few metres wide it is about five parts in a thousand
million of the strip's area; for strips a fraction of a micrometre wide it reaches a
few per cent. The cell keeps an allowance of up to twice that, which governs every
later check of its rock against its area. A rename keeps the allowance unchanged, and
a later redraw replaces it rather than adding to it. When a trench cuts a very thin
cell, the interval can still be refused.
The [working snapshot](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#source-fixes-after-the-reference) accurately sums each target allowance from the same rounded donor-share, retained-source and receiver-bound terms before applying the existing rename replacement and cap. Its focused issuer/store/restore control covers a constructed rounding edge, not full remapping or real-mesh frequency.
If a
source or destination is one of the saved history's
finite stores, the amount is taken from or added to that store in the same save,
and an empty store refuses the whole interval.

**Choose a split's physical recipient.** Rounded shares retain their original
rounding and the exact remainder goes to the maximum-area recipient selected by
physical geometry, rather than its name. Only actual ties need physical keys.
Heat and its forward error bound use the same selected recipient and booked
shares, including material sent to a sink. In the retained earlier external
qualification package, reversing the old selector changed 19 physical allocations,
while all 648 original-order amount vectors remained unchanged. The later accepted
source-only correction has no new numerical run. These are permutation observations,
not a renamed-world or tied-I05-advance proof. The
[specialist split description](../I03_SPHERICAL_NETWORK.md#r3-1-conservative-transfer-exact-intersection-first-order)
keeps the unqualified cache, carried-chart and numerical-consumer routes explicit.

**Junctions must stay closed.** Where three or more boundaries meet, each boundary's
rule says where the meeting point should go. If they agree, it goes there. If one
straight boundary runs through the point and a third ends on it, the point slides
along the straight one, to where the third one's new position crosses it. The plate
carrying the straight boundary keeps its old corner as a new point on it, so its own
faces do not change. Three independently rotated, rigid boundary ends generally stop
meeting exactly. That does not by itself mean the plates must physically rearrange:
the boundary ends may need new segments as the junction advances. For an
outward-growing ridge junction, the supplied-history route now accepts an explicit
path for that meeting point and constructs the ends left behind it. The path is an
input because plate speeds alone do not uniquely choose future oblique ridge
directions. Atlas does not smooth the map until it looks plausible.

Curved ends are represented by short great-circle segments. A declared error bound
controls their spacing, while the actual analytic tangent controls velocity closure.
The supplied path must match the inherited tangent, and a conservative bound checks
that the meeting directions stay distinguishable throughout the interval, not just
at a few sampled times. An inconclusive bound refuses; it does not prove physical
instability. Accuracy must lie above coordinate roundoff and below the declared
90-degree representation cap. Neither changes the physical closure tolerance.

More stringent accuracy adds segments by repeated halving: one, two, four and so
on. A ceiling of three therefore allows at most two segments. Exact great-circle
ends stay sparse, but still split if one nearly antipodal segment would violate the
existing chart limits. The declared memory ceiling remains charged until geometry
and material transfer finish. The
[path-contract controls](../../tests/history/test_i03_path_contract.py) exercise these rules;
[moving-history controls](../../tests/history/test_i03_junction_paths.py) cover rotated
coordinates, refinement, saving and nonzero continuation.

Ordinary sampling vertices can also be passed without treating them as physical
collisions: along a carried transform line, by a carried ridge ending on that line,
and by a ridge ending on a trench line. A strict pass, an exact landing and several
passed vertices must leave the new strip and trench accounts on the updated chains.
These are the [vertex-traversal controls](../../tests/history/test_i03_vertex_traversal.py).
Passing a sampling vertex is not built where the vertex would subdivide a
same-interval ridge-to-trench triangle at the junction. Such a step is refused,
and the refusal says so rather than blaming the geometry; a pass outside the
triangle is admitted.
A material seam is different: its endpoint must follow its carried interior edge's
intersection with the trench. Unconstructed seam changes still refuse. A real
encounter with another junction needs an admitted reorganisation.

The I04 staircase repair extends that accounting to a ridge ending on a sliding
transform. The rock keeps its old ridge corner as it moves; the physical junction
has a separate position, and the strip between them is explicitly new crust.
Shared edges use the same subdivision on both sides. A later step carries the
old corner with its rock instead of dragging it back with the fault. The first
control uses an exact equatorial transform joining two offset meridian ridges,
including half-and-half spreading and tilted axes. Material checks pass over three
steps. General small-circle boundaries remain separate.
If the caller explicitly redraws the mesh, ordinary conservative remapping may mix
material in a cell. Its age and inventory survive, but that is not an exact preserved
sub-cell interface; the existing unresolved-column check still applies.

Some crust can be born at a ridge and swallowed by the adjacent trench before the
interval ends. Atlas now records both transfers from the actual swept geometry,
preserving the new crust's formation interval, source and heat even though it has
no surviving cell. The finite source and destination stocks commit together, or
neither changes. Restart checks cover that short-lived material as well as the
visible endpoint map.
At a ridge fraction of exactly zero or one, a side with no opening receives no new
rock. It may still lose old rock at the trench; no zero-area birth is manufactured.

**The mesh can be redrawn.** Cells may be merged or split between intervals, for
example to merge the narrow strips that many small openings leave behind. Rock is
transferred by the same measured overlaps. A redraw cannot move a plate boundary,
give a cell to another plate or change any formation date.
For a redraw, a temporary index groups changed cells by plate and searches loose
boxes around their already calculated spherical caps. The original cap comparison
still decides which pairs are measured, in the same order. Large or unconditioned
caps use the original scan, as does the whole operation when the extra index cannot
fit its optional memory reservation. The boxes introduce no area cutoff or new
physical tolerance. Motion and redraw share classifications, sweep measures,
donor totals and patch facts; a transfer given no mesh change works it out as before.
On a fresh redraw the transfer audit does not repeat the cap and angle test for rows
that test has just made; stored and prepared rows keep it, and the closure sums, plate
and membership checks and whole-face bounds run on every path. In each transfer step
a carried patch that is the very object admitted at issue or restore skips the checks
of its own cells, and a fragment on an imprecise receiver reuses the area just
measured on the same cells with the same radius. Every check that reads the network
still runs: area closure, the sampling-face test, stock joins and overlap between
patches. A patch made again gets the full check.
When a saved mesh is rebuilt, replay keeps every other field of the original motion,
including the supplied junction paths, events, returns, sources and destinations.
Replacing the mesh is not permission to reconstruct an older, shorter version of
the proposal. The combined path/mesh/event record and its identities must reproduce
before a reopened history can continue.

**The same memory limit follows the work.** Moving geometry, transferring rock and
restoring a saved step all charge the budget supplied by the caller. Reusing saved
overlaps saves calculation, but does not remove the memory needed to reconstruct
the state. Focused checks deliberately exhaust that budget and confirm that Atlas
refuses without publishing a partial result or leaking temporary reservations.

[The checks](../../tests/history/test_i03_transfer.py) use exact geometry: the area between
two meridians a known angle apart. A state that does not move, and a whole sphere
turned as one piece, transfer nothing and change no rock record. One plate turning
between fixed neighbours gains and loses exactly the predicted areas, and its
mass, volume and heat balance exactly. The same histories about a tilted axis give
the same accounts. Very slow boundaries, down to a ten-thousand-millionth of a
degree per interval, still balance at the precision the cells can be measured to,
and the strips a few metres wide that they leave ride on through later intervals.
A state holding a 55-metre strip, turned twenty times as one piece, keeps every
cell's rock equal to its area after every turn; the strip can then be renamed,
merged into its neighbour and split off again, with every account exact.
Cells at the poles only a kilometre and eleven metres tall are either moved with the
right balances or refused as unresolved, never moved wrongly. A square about a metre
across, far from the middle of a cell thousands of kilometres wide, is measured to
the precision the foundations already require of small areas. Each refusal above is
provoked deliberately. These checks show that the bookkeeping
follows the supplied motion; they say nothing about whether such motion would
arise physically. Two effects are approximate and recorded as limits in the
[method document](../I03_SPHERICAL_NETWORK.md#12-limits-and-what-remains): cells
along a trench exchange a small amount with their neighbours each interval, so the
mix of cohorts within those cells is not exact, and a cell holds its cohorts
uniformly rather than recording where in the cell each one lies. The same section
gives the [measured cost](../I03_SPHERICAL_NETWORK.md#11-measured-cost) of a step and
how it grows with the number of cells.

**Sources reused here.** This connection uses the existing W01 shared spherical
atlas and finite rotations, the [I01 transition contract](../I01_TRANSITIONS.md)
and I02's exact accounts and replay. The supplied path's exponential/logarithm
convention uses the previously consulted
[Modern Robotics section 3.2.3 transcript](https://modernrobotics.northwestern.edu/nu-gm-book-resource/3-2-3-exponential-coordinates-of-rotation-part-2-of-2/).
The curve-error and conditioning bounds are derived for Atlas's stated trace;
that source supplies no tectonic path-selection law. The later review repairs
reuse these sources and derivations, without a new literature or physical-validation
claim. The [specialist source list](../I03_SPHERICAL_NETWORK.md#14-sources) records
what was actually consulted.

The [spatial producer and consumer](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#keep-geometric-choice-and-transported-fields-physically-paired)
keep each exterior cell's own canonical bounding half-spaces and sides in a
stored shape key. Names only retrieve geometry. Equal items are deduplicated
and encoded in sorted order; the key is local to one graph record and is not
an identity across intervals. The graph's directed-volume and measure-receipt
copies omit effort counts, and the mesh header omits its witness-round count.
Physical integrals, refined lines and the refinement ceiling remain. Some
effort history is no longer stored, so exports cannot establish equal work.
Because the mesh header reaches the initial state, the combined joined reference
starts from its own step 1, even though the interval graph field alone begins
at step 5.

At the end of the interval the provider still compares the live closed graph and
partition with its two issued identifiers, but no longer requires the stored
successor grid and correspondence proof to name the same identifiers. Each
identifier hashes its record together with the code identity and the names of
upstream records, so a change of code alone moves it. The two pins can then be
issued again without rebuilding the grid and the proof: the run driver, which is
not part of this snapshot, accepts a new issue before launch only when a digest of
each record's own content equals the reference's. So the two pins bind the closed
graph's own record and the partition's own record, with the code identity and the
names of upstream records taken out. They no longer bind which funding, flow,
mechanical solution, start state, finite inventory and parent partition the graph
came from. No reader at the end of the interval reads those upstream records: what
they did to the end mesh is in the graph's own values, which stay bound, and every
stored step keeps its own identity.

Persistent row positions are preserved while actual physical cells, faces and
their fields map into solver order and back. Geometric choice dispatches as a
whole; unresolved rows keep the complete parent method and its validations.
Only fully matched incoming-terminal symmetries receive the exact
per-corresponding-flow lift. Missing surfaces do not establish symmetry. The
public transport constructor keeps every stock in its coupled solve and uses
prescribed full-state reductions when no unique physical row order exists.
Native borrows, typed issuer conditions, shared surface/port caches and compulsory
workspace admission through final cancellation retain their ownership contracts.

External numerical qualification includes 25 bounded controls and one retained
889-cell, 1,059-face, 44-field comparison. All 985 required observations pass
across three position permutations at unchanged source identifiers; all four
stages select the exceptional route with 153 iterations. Historical outputs
remain observational, with 27 differing fields and 17 matching fields. Those
fixtures and retained input are external to the public checkout. The whole
reader/control's observed time and reservations do not supply an isolated
transport peak, speed-up or zero-ledger claim. Joined qualification, general
physical uncertainty and scientific acceptance remain separate. Joined sizing
is one normal post-endpoint-validation transport call with the thermal mesh
resident; no isolated transport call is added.

### Carry each cohort's history and heat with the shared network (I05)

**What happens.** Every interval, the network's step carries the extensive amounts of each piece of rock. I05 carries
everything else the rock holds, in a moving state beside the network. The I05a route does this in
three parts:
- **Transport.** What a cohort's rock carries travels with that cohort: its layering and original profile, its dates,
  its raw plastic history, whether its bonds ever broke, and any compaction or elastic memory. Each piece's heat,
  layer by layer, is divided along exactly the same overlaps the network uses for its mass.
  - A piece that rides with its plate keeps every number unchanged.
  - New crust at a ridge takes the heat its declared birth column gives it.
  - Rock consumed at a trench takes its heat with it to the trench's destination.
  - Two different cohorts in one cell stay two pieces, never one averaged one.
- **Heat.** Each column conducts heat downwards exactly over the interval.
  - **Lateral exchange.** Heat between neighbouring columns is used only where the geometry supports a simple two-point
    flux across their whole shared boundary, and otherwise refused. It is taken in small explicit steps, each
    followed by the exact downward conduction.

     The working snapshot reduces each row's rounded losses and powers before
     the stability or energy step. The piece path derives both workspace
     allowances from one count of pieces, layers and contact incidences.
     Each flux substep books a fresh workspace on the current budget. The
     patch stability check sizes its own loss workspace. The
     [moving-state heat method](../I05_MOVING_STATE.md#6-heat-i052) describes
     the final projection and the scoped refusal for non-finite power.
     A physical column with fixed substeps reuses its modal increment factor
     and the modal projection of an unchanged issued source. Within one
     patch flux update, the layers share the column's exact capacity calculation.
     Radiogenic contributions are added in the original order.
  - **No new extremes.** Each of these two operations keeps every temperature between the coldest and hottest of the
    starting and boundary temperatures, so together they do too. Without internal heat sources, a step that would
    leave that range is refused.
  - **Omission.** Lateral exchange can be declared omitted only under a certified error bound, while the geometry
    stays fixed.
    - The bound is computed on the state's own columns, with the contacts and conductances a solve would use.
    - The declared limits on temperature differences may not contradict the state's own temperatures at the start
      or end. Because only those two moments are sampled, a certificate covers its interval in exactly one window.
    - The bound carries over from one interval to the next. After an interval with no conduction it is unknown, and
      no omission may follow.
- **Properties.** Heating rock makes it lighter and its surface higher, while its reference mass stays exactly the same.

**Inputs and outputs.**
- **In:**
  - the network's accepted step, with its rows, births, consumption and splits;
  - each cohort's declared record: its layers, their densities and thermal properties, and its original temperature
    profile;
  - a declared reference temperature for heat;
  - for each interval, how heat is conducted. That means the column nodes for lateral exchange, or an omission
    certificate.
- **Out:**
  - the next moving state, with exact heat accounts.

The spatial heat connection first adds each cell's exact represented component
masses, projects that total once to binary64, then multiplies by the existing
binary64 heat capacity per kilogram. Public and private issuer/restore/compact
readers retain this same order. The collar adopter repeats it from the actual
transported stocks, compares the issued input capacity and enthalpy, and records
the exact capacity-projection residual. It does not substitute a sum of already
rounded component masses; the caloric-rule metadata changes even for pure cells.

Agreement at that adoption boundary does not make every endpoint temperature
bitwise identical. Collar and native mechanics derive temperature separately
from the projected binary64 component stocks, using the represented reduction
below. Represented pressure consumes that endpoint mass and temperature; the
spatial and differential exact-pressure routes have their own rational-density
calculations.

For an arithmetic illustration, take masses `[1, 1 + 2^-52, 1 + 2^-52]` kg,
unit specific heat and enthalpy 3 J. The exact-stock capacity projects once to
`3 + 2^-51` J/K; sorted binary64 addition gives 3 J/K. Their rounded temperatures
are 0.9999999999999999 K and 1.0 K, one ULP apart. The exact-stock issuer and
adopter still agree. This example does not qualify a mixed endpoint near a
material limit; the existing mixed collar/pressure qualification remains open.
No arithmetic or tolerance is changed here.

Prospective arithmetic storage uses one order-independent per-cell numerator/
denominator envelope before decoding the exact stocks. The existing memory cap
is retained. Scratch tables, output arrays and encoded residuals keep their
accounting owners while a failed call's traceback retains them, then release
when that error is dropped. The selected late-refusal/cancellation and reordered
tight-budget controls exercise these lifetimes and admission values at isolated
method boundaries. They do not qualify actual issuer/adopter/restore inputs,
mixed funding, a complete pressure/collar route or a joined scientific run.

**One history per cohort.** Each cohort holds one raw history, so history is never averaged.
- When the plastic strain added to a cohort differs from place to place, the cohort is first split, in the same
  interval, into sub-cohorts that each have one history.
- The split relabels pieces and changes no amount, so every account stays exact. It keeps every formation date.
- The number of cohorts can grow at most to the number of pieces, but the pieces themselves can multiply.
  - On a test world turned rigidly as a whole, with only five strain values per interval, cohorts reached nearly one
    per piece (315 of 319) after four intervals and one per piece after six.
  - Under real relative motion between plates, pieces of different history pile up in the faces near a trench: their
    number per face grew quadratically with the number of intervals.
  - Such mixed cells are refused by lateral conduction.
  - Only trench consumption and the existing work and memory limits bound the growth, and later checks report it
    every interval.
  - The lasting fix is an open owner decision: tracking material points, adding geometry within a face, or faces that
    follow material contacts.

**Saved and continued.** The moving state is saved with each accepted commit. Reopening rebuilds it by running each
step again; a stored state that does not reproduce is refused. A moving test world saved partway and continued by a
fresh process ends with exactly the same state as the uninterrupted run.

**What the checks establish, and what they do not.** The checks include:
- exact accounts of heat and material;
- unchanged rock under rigid motion;
- conduction that closes its energy;
- the mixture of two ocean ages averaged at each piece's own age, never at the mean age;
- refusal wherever the geometry or inputs are not supported.

Adversarial verifications of the first build, and then the coordinator's review, found faults in the heat steps,
certificates, saved records, property checks and basal transfers. Each was repaired with a test that failed first,
and their claims were corrected.

These component checks do not show whole-world convergence or melting. The [method document](../I05_MOVING_STATE.md)
records the equations, inputs, checks, limits and sources.

New undirected line poles use physical conditioning ties and a fixed sign/zero
representation in the declared frame. Original segment data is retained once
while selecting a shared same-carrier line. Directed suture and material-edge
operations, old stored frames and declared side roles keep their meanings.
Retained external qualification accepts 20 formation/stored-pole comparisons
and 12 reached group/row/RHS/matrix/solve comparisons; eight persisting/tilted
comparisons remain partial because they reach no advanced reader. Frame
transport, full-step/event, paths and mixed generation remain unqualified.

Proposal selection and advanced-junction arithmetic use numeric positions and
velocities in the declared axes, with a deterministic representation only for an
exact-zero tie. The same adjacent-end order keeps groups, least-squares rows/RHS
and crossings aligned. Seam and analytic-path exceptions retain their own targets.
All 20 selected retained external endpoint/diagnostic comparisons pass through
the six complete issued endpoint sections. This supplies that bounded result,
with carrier-frame/full-step/analytic/event and mixed-generation scope open.

For a face with holes, the C7 rounding calculation reduces the original edge
terms across all rings once for reach and once for spread. It keeps each ring's
successors separate and every existing coefficient/domain test. The reviewed
source adds no tolerance. Retained external constructor/mesh comparisons agree
in both physical hole orders through actual support allowance and occupancy;
old-original differs while old-swapped survives. The event control fails before
support/material issue, qualifying only its earlier observations. No admission
crossing, general temporary-memory bound or joined/scientific result is claimed.

In the separate differential/ALE source, an angular pair's physical positive
side supplies the measure, with its observer, wall keys and inward/outward donors
kept together. Adjacent fixed voxels use the lower voxel's upper face. Scheduling
still begins at the original first encounter, retaining ownership and pair
multiplicity. This reviewed source convention has no new directed-measure
qualification from the historical visit counts alone.

### Hand part of the network to a regional model and take it back

A regional model, such as the three-dimensional solver of section 4, works on a box
or a slice, not on the whole sphere. A
[bridge](../I03_SPHERICAL_NETWORK.md#8-regional-bridges-i033) hands it a declared set
of whole cells of the network and takes its result back, without either side owning
the rock twice.

**Going out.** Each cell's rock records travel exactly as stored, with the cell's area
measured on the sphere: the area every amount is counted against.
- **Positions.** The region also receives the cells' corner positions in its own flat
  frame of east, north and up. That frame is an exact rotation of the sphere's
  coordinates, not a map projection, so a model that keeps all three directions loses
  nothing.
- **Fewer directions.** A map model that drops the vertical must declare how much
  shortening of lengths it accepts, because the curved surface falls away below a flat
  plane. It is also told how far its cells' flat areas depart from their true areas,
  and the largest share of the motion it drops by ignoring the vertical. A section model
  that drops one horizontal direction is accepted only where no motion runs across the
  section.
- **Motion.** The plates' turning speeds and the velocity at every corner travel as
  complete three-dimensional vectors. This port currently represents constant
  turning rates. It refuses every motion with supplied junction paths, including
  special cases with a constant spatial rate. The current port does not inspect
  those cases to admit exceptions or substitute a final rotation for a different
  forcing history. Omitting motion still permits material-only reading for a map
  or three-dimensional region; a section requires motion. The forcing preparation
  records each plate's relative angular rate and, for a planar section, its
  translation at the section origin. When laying out cells, the workflow compares
  these accepted coefficients from the sample record. A single planar field
  requires equality of the full translation and angular rate, including the
  translation due to an offset pivot. A spherical field compares the angular
  rates.
- **Forces and work** are not calculated here. They are passed as unknown, never as
  zero.

**Coming back.** The region's result replaces the rock in those cells only. Every
amount must come back exactly, with no rock appearing or disappearing. Each kind of
rock must come back in the same amounts too: a region may move rock between its cells,
but may not relabel it as rock of another age or origin. Anything a region exchanges
with the world outside must go through a named source or sink. Rock outside the region
keeps its exact bytes. Refused:
- a result for a state that has since moved on;
- two regions claiming one cell;
- a result that drops a direction its region kept.

A result is saved with the interval it belongs to: it travels with that interval's
motion and is applied at its end, only to cells the interval carried unchanged.
Its calculation must use the same plate motion and elapsed time as the committed
interval. Checking the starting state alone would let a result calculated for one
motion be used under another. For three-dimensional regions, maps and sections
alike, Atlas makes a fresh extract from the actual parent, motion and duration and
checks that its identity matches. This reapplies all admission rules, including
finite velocities and any omitted direction, rather than checking projection
metadata alone. Changed sources, sinks, mesh or events are part of a changed
forcing declaration too. Atlas also checks the cells' actual spatial support:
two equally full cells in different places are not interchangeable. A rigid ride
with the plate is allowed; a mesh change that relocates the cell is not. These
checks also run when the saved history is reopened, or the interval is refused.

[The checks](../../tests/history/test_i03_bridges.py):
- return a region unchanged and get back the very same state;
- move rock between two cells of different plates with every account exact;
- compare the velocities across four orientations of the frame;
- provoke each refusal, including attempts to alter what was handed out.

The limits on how much a map may distort were approved before their checks first
counted. A map model declares the distortion it accepts, and anything beyond it is
refused. Nothing here shows that a regional model's answer is right: a bridge only
checks that the bookkeeping is.

**The same case seen two ways.** The same history in tilted axes, and the same motion
on a coarse mesh, a finer one and a differently drawn one, give the same plate totals,
the same rock born and consumed, and the same amounts handed to each source and sink.
- **Ordinary motion.** Where the motion is not tiny against the cells, they agree to
  about one part in a hundred million million.
- **Very slow motion.** The new strips are only metres wide and are measured less
  precisely. The original comparison counted uncertainty in the remaining strips
  but missed the thin regions swept away by trenches. Those old checks remain
  visible as expected failures. A separately declared comparison now includes the
  actual swept regions and the density of their rock and heat. The retained
  comparison reported agreement in rotated axes and on both alternative meshes, using at most
  1.192% of its uncertainty bound. That newer comparison uses a turn of `0.0002°`
  per interval, twice the historical control's `0.0001°`, and checks that the swept
  regions really lie in the thin range. The reported bound uses the existing size
  rule: full for thin rings, capped in the transition range and zero beyond it.
  This does not loosen conservation or let a trench consume more than it swept.
  Where ordinary arithmetic cannot meet that strict area check, Atlas recalculates
  only the affected overlaps with exact geometric predicates and higher-precision
  area arithmetic.
  If an ordinary planar intersection wrongly contains only lines or points despite
  a significant overlap detected by its union, the same bounded exact method handles
  the original spherical polygons. Unresolved geometry still refuses. A conservative
  reach check and reuse of each donor's triangulation avoid unnecessary exact work;
  the [bounded timing comparison](../I03_SPHERICAL_NETWORK.md#11-measured-cost) is
  not a claim of whole-planet performance or final combined acceptance.

The way one kind of rock is spread within a plate depends on the mesh, and is not
compared. Where a trench consumes cells holding only one kind of rock, as here, the
amount of each kind is compared too. Where it consumes cells mixing rock of different
weight per area, only the consumed area can be compared.

### Change which plate owns which cells: supplied splits, merges and ridge jumps

Plates are not permanent. A plate can break in two, two plates can join, and a
spreading ridge can jump to a new position. In this mode such changes are supplied as
history, not calculated. Atlas commits them at the end of the interval that carries
them, together with that interval's motion, in one save, or not at all. The
[method](../I03_SPHERICAL_NETWORK.md#9-joint-geometry-commits-i034) describes the
records.

**A change of plate moves no rock.** Each change declares its time and takes effect
only at the end of the interval that ends then, never in the middle of one.
- **Split.** It names, cell by cell, which new plate each cell of the old one joins.
  The new boundary follows existing cell edges and ends on existing boundaries.
  Boundaries it meets are cut there, and the cut pieces get new names.
- **Merge.** Two plates that moved together and shared a boundary are joined, and
  that boundary retires.
- **Ridge jump.** The plate the ridge jumps into is split, and the slice left behind
  merges with the plate across the old ridge, whose boundary retires.

Every cell keeps its place and its rock records, so every amount is unchanged exactly. A merged plate continues
one of the two: for a ridge jump the plate across the old ridge, otherwise the larger. The other's cells are then
described in that plate's frame and measured again there. For a very thin strip that can change its measured area
by more than the usual one part in a million million, though no rock moves. Atlas admits such a change only within
the largest error that rounding can produce there, derived from the existing measurement bounds, and books the exact
change against that cell. A larger change would be a real displacement, and is refused.
Names of retired plates and boundaries stay reserved, and a plate cannot simply vanish
on its own.

**Several changes at once.**
- Changes that touch different plates in one interval give the same result in either
  order, and this is checked.
- Two changes that touch one plate must be proposed together.
- A later change is judged against the state after the earlier one is saved: once
  two plates have merged, a proposed split of one of them is refused.
- If the interval's demands on a finite store exceed it, the whole interval is
  refused, change included, rather than serving whichever came first.

[The checks](../../tests/history/test_i03_events.py):
- commit each kind of change, save it and reopen it in a new process;
- run a closed sphere through a ridge jump, with every source, sink and heat account
  matching exact geometry;
- provoke every refusal.

Generating such changes from the rock's own physics is later work (section 7). These
checks show only that supplied changes are committed consistently.

### Solve the three-dimensional region at the start of a step

The [regional solve](../REGIONAL_EVOLUTION_3D.md) calculates the flow at
the start of a step, together with its heating and strain. The
[joined route](#moving-geometry-transport-and-heat-limitations) then moves the
rock, its heat and its scalar history, and conducts heat. All three move
together: a parcel cannot leave its heat behind or arrive with its earlier
weakening forgotten. Atlas records the changed rock as the carried state.
The next step solves it with updated driving. A run's final interval has no
endpoint force solve.

Where a strength law depends on depth, depth is counted down from the top of
the box. The box is therefore treated as starting at the surface; the height
reference recorded with it is a label and does not shift that zero.

There is a numerical distinction worth making. A flow can satisfy the mechanical
equations without balancing the tiny inflow and outflow of every individual
transport cell exactly. Atlas therefore constructs shared cell-face flows with
a bounded, reported correction inside the box. The exterior driving is unchanged;
an incompatible exterior flow is rejected. This follows the issue explained by
[ASPECT](https://aspect-documentation.readthedocs.io/en/stable/parameters/Discretization.html)
and the conservative correction idea of
[Odsæter and colleagues](https://arxiv.org/html/1605.04076v2). Opposite streams
through one face are retained rather than cancelled.

Atlas applies its existing temperature and weakening laws. The next step
solves the mechanics of the changed rock. A synthetic fixture demonstrates
that heating lowers resistance and increases force-driven motion on that
next solve.

Rock that weakens as it deforms faster cannot be solved in one pass. Atlas
guesses the resistance, solves the flow, corrects the resistance from that flow
and repeats until the two agree, with at most 32 corrections—or up to 96 with
Anderson mixing for radial non-plastic power-law creep, and for radial sources
with plasticity one fresh 32-correction Anderson fallback from the original
plan viscosity (64 total) if plain iteration exhausts 32. Every such
calculation now begins from the same declared starting resistance (rock at rest,
or the declared reference viscosity for radial regional evolution). It
used to begin from whatever the previous calculation on the same prepared
region had left behind, which was neither an input nor recorded. The same state
and driving therefore gave slightly different numbers and a different recorded
identity depending on what had been calculated before, and a run stopped and
continued from its saved state did not reproduce one that never stopped. Close
to the limit of 32 corrections, that leftover even decided whether an interval
was accepted. Since 1 October 2026 the answer depends only on the declared
state and driving. In the historical R7 synthetic fixture a continued run
matched the uninterrupted one exactly. In that historical R7 measurement,
where the rock changed slowly between intervals, the mechanical work roughly
doubled because each calculation repeated corrections the leftover start used
to skip. An interval that only met the limit thanks to that leftover was
refused. That synthetic fixture cannot establish production restart or new
cost. Production now has no end solve and may evaluate multiple start
proposals per interval. The old starting guess made no difference to rock
whose resistance is independent of how fast it deforms. A recorded, caller-supplied starting point could
win the speed back; it is not built. Focused checks repeat one yielding
interval after other work on the same region, and on a freshly prepared region
continuing from the saved state, with each of the four solver choices, and
require identical results. The
[method description](../REGIONAL_EVOLUTION_3D.md#heat-and-reuse) gives the counts.

Represented regional component totals use a complete component vector at each
cell. A private tile copies its original rounded values, or the original rounded
weighted products, orders them by numeric value and adds them in that fixed
binary64 order. Original component fields stay paired to their materials. The
same total supplies mass, temperature and composition readers, native/collar
quadrature and the assigned pressure inputs; subsequent density divisions,
constitutive laws and gates remain. This is not an exact-rational sum or `fsum`.

The sort workspace and constructor overlap retain an accounting owner when an
existing material-temperature refusal leaves their arrays in a traceback. The
selected constructor and bare-workspace failures now keep the charge until the
error is dropped. Constructor scratch now appears in `record-workspace` rather
than `regional-initial-construction` in the existing per-category statistics;
the total charge and admission stay unchanged. Primitive/native reader
comparisons distinguish the old sum;
the old returned limiter slopes and advanced state already agree on that fixture,
so those outputs are not sensitive negatives. Issued mixed collar/pressure and
the separate fraction-threshold ordering boundary remain outside these controls.

Solved translations in every direction, a force-driven flow, a yielding example
and one box with 25 cells along one side check the start solve and the
carried-state solve via the synthetic two-stage fixture. These tests
leave material and heat in place. The joined route has its own checks. Reference mass
density stays fixed while temperature and composition change buoyancy, as
required by this Boussinesq approximation. An earlier transport and heat step
for a fixed box was used only by tests and has been
[retired](../../../docs/RETIRED.md).

### Moving geometry, transport and heat limitations

On a sphere turning about one axis, the same pair of plates can meet at
a ridge on one side and a trench on the other. The [contact calculation](../CONTACT_HEAT.md#contacts-sharing-plates)
distinguishes those faces by their direction from the axis. When two ridges
feed one plate, each supplies heat at its own new-rock temperature. This
assumes unobstructed sectors up to 270 degrees. Estimates for groups with
more than two contacts still lack a bound on the shares.

For a moving contact, the second interval inherits the rock already carried
through the first. Tile estimates use inflow profiles near the base. Stream
estimates distinguish a strip average from a local edge peak and allow for
the weight of quadrature points where flow reverses. At corners the heat is
relative to the giving plate, so a change to the signed booking requires a
fresh first interval before comparing totals since birth.

Far-wall estimates weight each stage's heating separately. At low normal
speeds the calculation uses a numerical envelope for the interval. Earlier
arrivals can still conduct heat, so first arrival alone cannot establish a
rigorous bound. Above the envelope's speed range the calculation retains
the full time history. At the base edge, continuation allows for plate velocity changes over 2,500 metres times the square root of the number of intervals since contact began. Birth uses 2,000 metres. These estimates do not settle near-wall accuracy.

Beside the trench, a change in speed or heating can produce a new transient
even when the saved temperature is smooth. The second interval starts with
a step of 1/256 of its duration and doubles the elapsed time at each step.
The wall calculation follows the moving strip from its position at the end
of the first interval. The error estimate distinguishes heat leaving in the
second interval from all heat leaving since birth. Both estimates use the
same wall and edge solutions. The calculation bounds each stage’s heating
error before adding contributions that can have opposite signs.

Atlas works through each wall in time order. It keeps the endpoint values
needed for the next step and releases the earlier solutions. Independent
walls can run in separate processes when there is room for them. The parent
uses the same calculation for any remaining walls and collects the results
in wall order.

The later published optimisation source contains a moving-control-volume route
alongside the fixed-box and W07 methods described above. The following statements
refer to that named source snapshot. They do not silently change the method of
every Atlas solver or assert that the final installed runtime is qualified.

- **Exact geometry does not make transported fields exact.** The
  [space-time transport operator](https://github.com/Atlantispy/atlas/blob/8dcff0167877439f8dffefad3b1f86dc7d1d210d/tectonics/optimisation/composed-r2/src/atlas_tectonics/integration_spatial_transport.py)
  checks exact discrete geometric conservation but advances the fields with
  backward-Euler upwinding, a first-order method. Conservation of totals can
  coexist with numerical smoothing of sharp material, thermal and history fronts.
  W07's separate higher-order thermal route must not be used as evidence that
  this operator is already higher order. A sharper replacement needs matched
  spatial/time-error and cost evidence; none is adopted by this documentation.
- **The regional heat closure shares a cell temperature.** All components in
  a cell have the same density, heat capacity and temperature, so each one's
  share of the energy follows its share of the mass. Atlas doesn't resolve
  separate constituent temperatures inside one cell. This is a declared model
  limitation, not permission to discard resolved material history.
- **Heating.** The regional advance requires viscous heating and the material-labelled heat records account for heat
  already added.

These limitations require local as well as global balance checks, front-shape
and position checks, and mesh/time/coupling convergence for the claimed setting.
The [coupled-model research mapping](../INTEGRATION_PLAN.md#coupled-simulation-research-carried-into-the-remaining-stages-20-october-2026)
explains relevant external precedents and their limits. Research comparisons
and source inspection are not an Atlas physical-validation result. Current
integration and installed-runtime status remain in
[CURRENT_STATE.md](../../../docs/CURRENT_STATE.md).

### Other supported thermal and moving-column connections

Deformation produces heat, conduction redistributes it, and temperature changes creep resistance. The [thermal cell](../I01_THERMAL.md) tests that feedback in a periodic material cell; the [column-heat model](../I01_COLUMN_HEAT.md) uses layered depth geometry with surface and basal temperatures. Their different spatial assumptions prevent simply stacking the two solvers.

Heat must be deposited in the same rock whose work produced it. A corrected column check rejects thermal cells representing 101 km of rock inside a declared 100 km column: an apparently closed energy balance alone had not exposed the extra heat capacity. [ASPECT's heating conventions](https://aspect-documentation.readthedocs.io/en/latest/parameters/Heating_20model.html) inform once-only dissipation accounting, while [Kassam and Trefethen](https://people.maths.ox.ac.uk/trefethen/publication/PDF/2005_111.pdf) support the exponential treatment of conduction.

The coupled column also compares actual reference densities, not just matching identity labels. Otherwise a denser thermal copy can change heat capacity and warming while its own energy account still closes. A preparation digest now checks derived capacities, conductances and reference temperatures before use, rejecting changed arrays carrying old identities. Deliberate property changes require a new preparation and compatible heat operator. Supplied-pressure analytical columns, which have no mechanical density, retain their separately declared thermal density. The [historical column-heat controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-column-heat-r6.json) exercised these guards at their recorded source bindings.

The [thermomechanical motion connection](../I01_THERMOMECHANICAL_MOTION.md) solves force, temperature and weakening at shared integration stages, including the final accepted state. Each moving stage uses the stress and deformation rates that balanced the force to calculate how much work heats each depth interval. Solving again from the rounded log stress could change how much strain goes into plastic flow at slow speeds. External drag dissipation is recorded separately from column heating. Feedback-on/off comparisons and independent high-accuracy solutions distinguish physical response from integration error; the [historical thermomechanical controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-thermomechanical-motion-r5.json) exercised those checks with the corrected thermal admission at their recorded source bindings.

The [finite-strain control](../I01_FINITE_STRAIN.md) also lets a closed strip widen and thin while material carries its temperature and history. Thickness changes pressure, resistance and conduction; total rock mass and whole-strip heat capacity stay fixed. [ASPECT's finite-strain formulation](https://aspect-documentation.readthedocs.io/en/latest/user/cookbooks/cookbooks/finite_strain/doc/finite_strain.html) helps distinguish changing geometry from accumulated plastic memory. Its [tests](../../tests/integration/test_i01_finite_strain.py) check material transport, geometry scaling, independent solutions and refusal of unsupported steps. The [historical finite-strain controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-finite-strain-r6.json) record those checks at their original source bindings. The strip has no lateral necking, mantle inflow or rupture.

These equations now have one owner. The finite-strain calculation and everything it
runs—rock-strength laws, weakening response, heat conduction and deposition, the
force balance and one combined step—moved unchanged into a reusable
[package solver](../../src/atlas_tectonics/integration/evolution.py) and its
supporting package modules. The earlier control tools call that same code rather than
keeping their own copies, so every existing check now exercises the one
implementation that later I02 steps will extend. Case files, campaigns, reports and
the independent comparison solutions stay with the tools. A separate check prepares
and runs the real layered column from the package alone, with no control tool
available. The physics, tolerances and refusals are unchanged; this change creates no
new physical result. The same solver is now split into starting a history, advancing
it by whole steps and reporting the result, so the original uninterrupted run and a
history continued in pieces from the shared record (section 1) use one step loop.
Shared transactions, the accepted clock and saving follow in section 8 as an integrated
[workflow](../I02_WORKFLOW.md); the continuation itself is described with the
[I02 steps](../I02_COMMON_STATE.md#9-the-package-owned-solver-i022a-and-its-continuation-i022b).

That closed strip holds its base at a fixed temperature, so nothing enters or leaves it. When a rift thins the lithosphere, the hot mantle beneath rises into the space. [ASPECT's continental-extension example](https://aspect-documentation.readthedocs.io/en/latest/user/cookbooks/cookbooks/continental_extension/doc/continental_extension.html) states that without such an upwelling layer its box cannot represent breakup. The [basal closure](../I01_BASAL_CLOSURE.md) therefore opens the bottom of the regional rifting box. Named asthenosphere enters through a fixed base 150 km down, below the 100 km lithosphere, at a prescribed, uniform upward speed. It brings its actual temperature and composition and no deformation history. Rock leaves through the sides at its own actual state, never reset to a boundary value. The top is a free surface: it rises and falls, but no rock crosses it.

This changes the accounts. Constant volume is not constant mass, because dense mantle replaces lighter crust leaving through the sides. Basal inflow equals side outflow only when the surface's net movement is zero. Heat carried by moving rock, heat conducted through each boundary and mechanical work are booked separately, so the pressure work of entering rock is not counted again as heat. The settings follow the example's parameter file and ASPECT's boundary documentation. [Brune et al.](https://www.earthbyte.org/Resources/Pdf/Brune_etal_2014_Rift_migration.pdf) supply the deeper domain, with asthenosphere below the lithosphere. Exact arithmetic and closed-form geometry check the balances, finite supplies, reversed flow and refusals. These are bookkeeping checks on supplied flows, not a solved flow field. The resolved rift (I07) must still test how the neck responds to this boundary and to its depth, and any melting of the rising mantle waits for a melt law. Transport through the strip and chain (I05) then uses the same inflow records.

The [reviewed controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-basal-closure-r1.json) now connect the rock inventory to the box volume, insulating conditions to booked heat, and endpoint records to their source accounts. A shortening strip is refused if its lithosphere would cross the fixed base. For the work signs, a simple exact flow supplies boundary work, gravity work and internal dissipation independently; deliberately reversing signs or counting pressure work twice fails. This checks the boundary specification and accounts, not a simulated rift. I05/I07 must still connect the actual transported states and solved fluxes to one boundary configuration.

Neighbouring columns also exchange heat sideways. The [lateral-heat criterion](../I01_LATERAL_HEAT.md) asks how much temperature error ignoring those connections could accumulate. For a supplied whole-interval temperature contrast, it sums each contact's possible heat flow, divides by the cell's heat capacity and accumulates the result over time. It uses the conservative contact law described by [NIST FiPy](https://pages.nist.gov/fipy/en/stable/numerical/discret.html), with the mesh and monotonicity restrictions discussed by [Droniou](https://arxiv.org/html/1407.1567v1). The error inequality is derived in the Atlas method, not a published tectonic calibration. A two-cell exact solution and a small independent matrix solution check the calculation. Endpoint snapshots alone cannot supply the required bound. This selects the thermal criterion, while moving geometry and feedback from changed temperature into rock strength still need the later coupled implementation.

The nondefault snapshot's [mimetic caloric reference](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#choose-the-caloric-reference-from-the-exact-physical-anchor)
uses the minimum exact physical anchor class. A tie takes exact totals of the
represented energies and capacities and one half-even binary64 projection;
a singleton retains native division. Both public methods and fallback targets
share that datum. Active native IEEE signalling and position ownership through
failure are preserved in the accepted successor's ordinary/boundary scope.
The tiny tests cover the producer and early public errors, not downstream
tiny-temperature solving or general ordering.

Its [power-plane trace successor](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#reconstruct-power-plane-traces-without-choosing-a-twin)
preserves each exact-class member's own power relation, while a fixed third
observer receives one Decimal80 contribution from the exact mean power and
original coefficient. Every face's energy is still booked separately. Static
class membership belongs to the prepared stencil; a cached stencil keeps its
single charge through an escaping failed-work frame until the last reference
dies. The accepted trace and lifetime scope reuses ordinary arithmetic evidence;
arbitrary support/mirror ordering, exhaustive resource recovery and
joined/scientific acceptance remain open.

The nondefault snapshot's [Gamma representation correction](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#preserve-the-returned-gamma-representation-at-its-readers)
preserves the exact Decimal80 division's returned tuple at the public KSS
producer and actual span/minimum readers. A sufficient unique-representation
condition keeps the accelerated return; other singleton results use the
existing funded exact path. Inherited exponent limits and trap settings remain.
Independent acceptance covers the returned representation and selected public
producer/explicit-reader evidence. The documented pre-existing `Rounded`
example leaves broader signal/trap/refusal parity open; no corresponding full
public geometry/trap case was qualified. General replay cost, whole-solver
ordering and scientific acceptance remain open.

The [exact-remainder support cache](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#key-cached-heat-supports-by-the-exact-remainder)
uses each cell's current Decimal remainder tuple as its key. Distinct tuples no
longer share an entry solely because normalisation and binary64 rounding give
the same direction. Existing certification, decomposition, fallback and funded
lifetime remain. A retained external 100 K equilibrium fixture observes one
original cached reuse versus two exact-key decompositions through complete
preparation and public issuance. All nine arrays, four rational accounts and
five report scalars agree, including all eight faces and zero transfers,
residuals and nonlinear iterations. This tests cache behaviour and issued binding;
it supplies no nonuniform accuracy, performance, global support or general
ordering result. The retained fixture is external to the public checkout.

## 6. Produce melt, then account for extraction and delivery

The [common-provider connection](../I01_THERMO_PROVIDER_CONTRACT.md) identifies the ingredients, units, energy reference and conditions supported by a melt calculation. It carries actual mass and energy rather than just a percentage melted. An experimental connection now uses MAGEMin's corrected Green et al. (2025) igneous model. Its composition and phase-equilibrium calculations supply a single energy basis for melt and solid rock; the independent analytical controls below remain separate references.

Heating rock changes which minerals are stable and how much liquid can exist. Removing some liquid also removes its particular ingredients and heat, leaving chemically different rock behind. The connection calculates those heat accounts from the same chemical potentials used to determine equilibrium. This matters because copying the external software's raw heat fields would mix incompatible conventions. Nested temperature and pressure checks test each phase, including small ones, and reject unresolved changes of phase rather than smoothing through them. Exact two-component mixtures independently test the heat, entropy, volume, extraction and receiving calculations. Installed-model numerical tests and geological calibration remain distinct; see the [method and current results](../I01_THERMO_PROVIDER_CONTRACT.md#8-implemented-common-gibbs-connection).

Recovering temperature from energy or entropy now requires an explicit assumption that one continuous phase branch covers the requested interval. That declaration is bound to the provider, numerical controls, actual ingredients and amounts, pressure, temperature range and expected phases, with its supporting provenance. Both interval endpoints and every sampled intermediate state must retain those phases; matching endpoints alone cannot certify an unsampled interval. Receiving magma needs support for the combined composition. The [corrected native G25 controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-gibbs-provider-r3.json) pass on their declared short branch. This protects a restricted calculation; it neither proves that no narrow transition lies between samples nor implements a moving freezing front.

The [melting control](../I01_MELTING.md) follows a dry mantle parcel through falling pressure. Melting consumes heat, which feeds back into the amount produced. It uses [Katz, Spiegelman and Langmuir's parameterisation](https://doi.org/10.1029/2002GC000433), with the existing method record explaining the ASPECT and pyMelt source comparisons. Exact limiting cases and a tighter independent integration check the thermal path. The result is retained melt mass, not a supply rate or transported magma.

Extraction changes composition. The [phase-partition control](../I01_PHASE_PARTITION.md), informed by [Keller and Katz](https://eprints.gla.ac.uk/195948/1/195948.pdf), tracks ingredients in solid and liquid separately. Otherwise, reusing the original composition after extraction can recreate melt that has already left.

Near complete melting, subtracting nearly all the liquid from the starting rock can lose the tiny remaining solid in numerical rounding. Atlas now calculates each ingredient's smaller phase amount directly and obtains the larger amount by subtraction. The physics and tolerances are unchanged. Independent known mixtures, extreme partition coefficients and heat/entropy recovery just inside both melting boundaries check the fix. The [Chemicals numerical notes](https://chemicals.readthedocs.io/chemicals.rachford_rice.html#numerical-notes) informed the stability review; its gas/liquid software was not used as a mantle model.

The new [composition-aware energy law](../I01_PHASE_ENERGY.md) now derives phase proportions and heat content together for an explicitly ideal mixture. Supplying energy lets it solve temperature and phase amounts, including melting at constant temperature. Removing liquid takes that liquid's ingredients and energy; the residue retains its changed composition. An analytical 10,000 kg source carries 5.8 GJ. Extracting 1,000 kg removes 0.9 GJ; cooling that extracted material releases the same heat to the surroundings. Thermodynamic derivative checks, signed energy references and latent-heat plateaux test more than conservation alone. Its basis includes the phase/energy treatment in [Keller and Katz, section 2.1.1 and Appendix A.2.2](https://eprints.gla.ac.uk/195948/1/195948.pdf), checked alongside the [R_DMC implementation](https://github.com/richard-katz/R_DMC/blob/master/src/R_DMC_Equilibrium.m).

The [pressure-change connection](../I01_PHASE_PRESSURE.md) then lets material move to a different pressure while retaining its ingredients and entropy. Melting uses sensible heat; freezing releases it. The code solves the new equilibrium directly rather than storing a long pressure-step history. It distinguishes the change in heat content (enthalpy) from mechanical work on the expanding or contracting material. An analytical half-molten parcel decompresses from 1 GPa and 1720 K to zero pressure and 1600 K; its molten fraction rises from 0.5 to 0.789283. Independent work integrals, a refined binary pressure integral and a receiver-connection check test those accounts. [Cantera's entropy/pressure equilibrium interface](https://cantera.org/stable/python/thermo.html), [pyMelt's mantle source](https://pymelt.readthedocs.io/en/latest/_modules/pyMelt/mantle_class.html) and [Keller-Katz's thermal equations](https://eprints.gla.ac.uk/195948/1/195948.pdf) were checked. The retained constant-volume law does not include single-phase thermal expansion.

The [compatible receiver](../I01_MAGMA_RECEIVER.md) now takes that extracted liquid into a finite body using exactly the same material law and pressure. Adding component masses and enthalpy determines how much crystallises or melts and the resulting temperature. Latent heat is already included, so it is not added a second time. Mixing can produce entropy and change volume: the method also checks the associated pressure-volume work. Independent pure and binary examples give exact reference answers. Parcels arriving together can share one equilibrium solve; the [receiver controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-magma-receiver-r3.json) measure its matched performance. [Cantera's H/P mixing example](https://cantera.org/stable/examples/python/thermo/mixing.html) and the Keller-Katz component/energy equations informed the account structure, not the analytical material calibration.

The separate [delivery interface](../I01_DELIVERY.md) carries sensible and latent energy into W08 emplacement under its different, common-melting-temperature law. The new ideal-mixture receiver does not silently replace either that law or Katz's mantle parameterisation. See the [phase-energy controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-phase-energy-r4.json) and [pressure-work controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-phase-pressure-r3.json) for the underlying bounded law and solver improvements. Numerical transfer proposals do not provide persisted material identity or once-only delivery; those belong to the integration state/transaction layer.

The [selected focusing and cooling route](../I01_MELT_ROUTE.md) connects this material accounting to porous flow, matrix compaction and heat transport. Pressure gradients and buoyancy move liquid through the calculated permeability field. Cooling and crystallisation can reduce that permeability, redirecting or retaining liquid beneath colder rock. Thus a collecting region and its axial depth must follow the evolving material and temperature, rather than a universal depth looked up from spreading speed. Grain size, permeability, rheology, thermal boundaries and finite receiver capacity remain declared case inputs. The method uses the coupled equations in [ASPECT's melt-transport documentation](https://aspect-documentation.readthedocs.io/en/latest/user/methods/melt-transport.html); it does not adopt the simpler approximate-Darcy shortcut that omits matrix mass accommodation.

The first chemical approximation carries liquid without reaction with the host rock it passes through. Its ingredients and heat still travel with it; source melting and receiver crystallisation remain separately accounted operations. Mixing it with every traversed host and recalculating equilibrium would be reactive transport, a different model. Present common-Gibbs calculations support only admitted continuous phase branches: they refuse phase appearance or disappearance. Transporting existing liquid on such a branch therefore cannot yet demonstrate a moving freezing front, a generated thermal barrier or ocean-crust birth. I05 must connect evolving heat, phase and material state; I06 must connect actual extraction, ridge receivers and birth history.

The [implemented segregation control](../I01_MELT_SEGREGATION.md) solves a small
vertical column: pressure and buoyancy drive liquid between solid grains, while
the surrounding rock compacts or expands to accommodate it. It does not choose
an arbitrary extraction percentage. Known mathematical solutions, finer meshes,
reversed gravity and independent balance checks test the equations. The liquid's
speed relative to the rock is distinguished from the amount crossing a fixed or
moving receiver; confusing those would transfer the wrong mass. Truly dry cells
stay dry, and the phase-fraction conversion preserves very small positive liquid
fractions rather than silently discarding them. Reusing an unchanged pressure
operator avoids rebuilding its factor for changed loads; no measured saving is
claimed for that design alone. These checks
support the method; connecting it to evolving chemistry, heat and receivers is
the later integration work, not something this column test already performs.

The [corrected G25 model's published calibration](https://hpxeosandthermocalc.org/2025/01/06/correction-to-the-holland-et-al-2018-and-tomlinson-holland-2021-models/) supports selecting its material model. Atlas's native checks establish interface behaviour within their tested scope. Neither establishes that all source, depleted-residue and receiver compositions, route coefficients or thermal fronts are physically validated. The selected route requires independently supported material properties and withheld phase, thermal and delivery observations for the claimed domain. Those physical acceptance conditions remain distinct from completing I01's model choice and bounded feasibility.

## 7. Admit a transition only when its physics and transfers are supported

The [local separation candidate](../I01_SEPARATION_LAW.md) distinguishes rock
becoming weaker from losing its bond. A weakened but still cohesive band remains
connected; an explicitly cohesionless failed band can still carry friction when
its sides touch. The small control tracks stored elastic stress and plastic
history together, so even a tiny positive drive at yield cannot be silently
discarded. Cooling, changing the mesh or inspecting today's temperature is not
proof that a broken bond has healed or its earlier history was valid.

Closed-form local solutions and focused tests check those distinctions and the
energy spent weakening the band. A final numerical guard refuses positive energy
that is too small to represent instead of reporting free breakage. The
[historical controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-separation-law-r1.json) exercised that local
calculation. Qualification on the regrouped sources is open. The spatial rupture law, physical inputs and whole-section event
still require their separately specified checks. The method records its PyLith,
Fei–Choo and Aagaard research basis and exactly which sources were consulted.

The [new bond-history and spatial-strip method](../I01_SEPARATION_FEASIBILITY.md)
makes the missing history choice explicit. Once the declared material law has
broken a cohort's bond, an irreversible record travels with that material.
Recovering friction or strength, cooling, filtering history or changing cells
cannot silently weld it. Bonded and broken material sharing a cell retain their
separate identities; unresolved bridges stay unresolved. This follows the
distinction between residual contact and bonding discussed in the method's
[Fei–Choo comparison](https://arxiv.org/html/2003.04779v3) and
[PyLith interface documentation](https://pylith.readthedocs.io/en/stable/user/physics/faults/),
without implementing either external solver.

Its bounded mechanical problem resolves nonuniform plastic flow across a shear
strip at a fixed physical width. It reconstructs the fixed-length weakening
field from raw material history and accounts separately for elastic storage,
creep, cohesion breakdown, friction and overstress dissipation. Exact uniform
limits, spatial/time refinement, physical sensitivities and negative controls
passed in the [historical bounded campaign](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-separation-feasibility-r4.json). Qualification on the regrouped sources is open.
The first run refused an overly large numerical creep timestep; halving that
step preserved the same physical inputs and acceptance limits. The strip retains
contact while losing a bond, so it is neither a free-surface lithosphere neck
nor a plate-splitting event. Conservative moving-history transport, the full
mixed-material geometry and whole-window mechanical handoff remain required.

The displacement reported here is imposed shear displacement, not normal opening of a rift. The fixed Helmholtz filter now reuses one Cholesky factor for its changing history inputs instead of decomposing the same matrix repeatedly. A matched [64-cell, 4,000-step measurement](https://github.com/Atlantispy/atlas/blob/00b999430240365ba35af5640da940620ad8edc1/tectonics/evidence/i01-separation-performance-r1.json) fell from 0.4640 to 0.3708 seconds, about 20.1%, with identical event brackets and numerical differences no larger than 7.11e-15 in the compared fields. This is a saving for that control, not a whole-generator forecast; the physical law, refinement gates and event limits are unchanged.

The [transition contract](../I01_TRANSITIONS.md) covers separation, new sea floor, boundary migration, subduction initiation, collision and junction changes. A proposed event must be located in time, transfer finite inventories once, preserve history and resolve competing demands together. Root-finding limitations documented by [SUNDIALS](https://sundials.readthedocs.io/en/latest/cvode/Mathematics_link.html) inform checks for missed crossings; balance, replay and simultaneous-event controls check transfers.

Two junctions can each move consistently yet run into one another. The [contact helper](../I01_JUNCTION_EVENTS.md) now finds that meeting exactly for declared straight-line, constant-speed paths. Simply looking for distance to change sign cannot work: distance reaches zero and grows again. Independent algebraic controls check the meeting time, tiny near misses, moving frames and extreme numbers. The helper reports a candidate, not permission to invent a ridge, trench or fault. McKenzie-Morgan's stability definition (abstract inspected), Kleinrock-Morgan's stress-controlled reorganisation discussion and pyGPlates' shared-boundary representation informed that distinction. The selected physical reorganisation route below still needs its evolving-material and spherical-boundary integration.

After contact, the [outgoing ridge check](../I01_RIDGE_JUNCTION.md) asks whether a proposed new ridge can move consistently at both ends and actually grow in the direction allowed by plate ownership. Merely measuring a positive length can miss backwards growth. An exactly soluble four-plate example, moving-frame checks and deliberately incompatible candidates test this calculation. It is a small reused calculation, not another simulation. Gerya and Burov's oceanic-junction research and Koptev and colleagues' thermomechanical experiments reinforce why compatible movement is only part of the answer: creating the boundary also needs the rock's mechanical/thermal state and a supported propagation mechanism. The inaccessible Gerya-Burov steady-state formula has not been guessed or implemented.

The [decoupling control](../I01_DECOUPLING.md) asks whether replacing a deforming belt by a simpler boundary would change motion beyond a declared allowance throughout an interval. [Column admission](../I01_COLUMN_ADMISSION.md) supplies a conservative bound from the actual mixed-creep column, without replacing its rock laws. Failure means the bound cannot certify the switch. Passing establishes a conditional numerical error allowance; it does not establish physical rupture.

The [physical junction-reorganisation rule](../I01_JUNCTION_REORGANISATION.md) now chooses how to connect those prerequisites to the rock model: keep a small deforming region around the junction, allow competing directions to evolve, then simplify it to plate boundaries only when the physical interfaces and their motion support that change. Existing stress, heat and weakness stay with the rock. A ridge needs actual material supply; a trench needs an admitted sinking mechanism; an unresolved region need not become three neat lines immediately. Kleinrock and Phipps Morgan's local-stress analysis, Gerya and Burov's distinction between rifting and mature spreading, and Koptev and colleagues' three-dimensional experiments support this direction. ASPECT's actual 3D yield implementation fixes the proposed stress convention; it cannot silently reuse a 2D strength number. This is a selected method and coding sequence, not an implemented junction simulation. The completed contact/movement helpers remain useful without being rerun or mistaken for the full physical rule.

The [junction feasibility control](../I01_JUNCTION_FEASIBILITY.md) now exercises
that route through eight actual three-dimensional regional solves. Two plates
drive a small box containing intersecting regions of different viscosity.
Changing either the forcing direction or the material orientation changes the
solved motion. Rotating the whole problem, changing the global frame and
reordering plate identities preserve the corresponding physical answer; the
symmetric case acquires no artificial preferred direction. Independent force,
torque and power calculations check the returned plate reactions, following the
work principle in [Bleyer's consistent-reaction example](https://bleyerj.github.io/comet-fenicsx/tips/computing_reactions/computing_reactions.html).
The focused checks pass, but the result is instantaneous synthetic mechanics.
The existing feasible ridge candidate still explicitly lacks physical permission
to create a boundary. Real separation/initiation mechanisms, compatible finite
magma where needed, evolving history, joint timing/transfers and the full
mechanical handoff remain conditions for physical reorganisation.

The [finite-strain admission](../I01_FINITE_ADMISSION.md) now extends that reasoning to the widening, thinning, heating strip. It bounds resistance using the carried geometry and weakening history, then checks a future interval on the strip's actual cumulative clock. Only states issued by the retained evolution, or restored by the engine from a saved entry of it, can pass, so editing a state's clock in memory cannot recover time already used. Internally owned heat operators also prevent a changed calculation masquerading as the same evolution. Independent closed-form cases, genuine evolved endpoints, aggregate work/displacement and deliberate invalid-state tests check this connection. The mathematical bound covers intermediate stages conditionally; endpoint samples alone do not prove that. [The retained controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-finite-admission-r12.json) retain non-admission for the strong layered column rather than loosen the tolerance. Goldberg's [floating-point analysis](https://docs.oracle.com/cd/E19957-01/806-3568/ncg_goldberg.html) and Python's [dataclass semantics](https://docs.python.org/3.12/library/dataclasses.html), inspected for the specialist method, inform numerical bounds and state ownership. Reusing a prepared bound saves repeated calculation. In the integrated route of section 8, a saved and reopened accepted state can also be admitted, but only through the engine's own restoration of that saved entry; holding its identity or fingerprint admits nothing. The saved file is trusted rather than authenticated: an entry written into it by other means that satisfies the engine's relations, even one recording later physics under an earlier clock, would be restored and admitted like a calculated one. Physical breakup remains a separate responsibility.

The [breakup control](../I01_BREAKUP_CLOSURE.md) examines whether a narrowing neck can reach zero thickness in finite time, rather than declaring breakup at an arbitrary thickness. For its precisely stated creep law and quadratic weakness, an exact continuum solution shows when this is possible. The discrete columns agree at the first thinning level; they do not resolve every later, much narrower neck. The [reviewed checks](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-breakup-closure-r5.json) therefore establish analytical feasibility, not a generated split. They also show why weak resistance alone does not prove separation and why a finite set of gentle slopes cannot justify a law whose limiting neck becomes too steep. The method documents the Hutchinson-Neale and Audoly-Hutchinson necking sources and the Brune/ASPECT rifting comparisons; no new geological calibration is implied. The mixed-creep/plastic lithosphere still needs resolved neck mechanics before an event can be issued.

The [separation decision](../I01_SEPARATION_DECISION.md) defines the checks the future resolved model must report. Crust breaking apart, deeper mantle rock disconnecting, and a simpler boundary reproducing the same motion are different questions. It tracks actual material, including bridges that pass from crust into mantle and back, rather than declaring a split when a coloured cell disappears. Motion must remain close over a declared interval, not just its endpoints. An exact worked example shows why an apparently converging sequence of thinning measurements can still leave unbroken rock. Brune's rift-migration results and ASPECT's material-tracking example inform the distinction; the norm and refusal rules are Atlas design choices, not a new simulated breakup result.

For subduction, [the selected initiation method](../I01_INITIATION_DECISION.md) asks the regional model to calculate how bending, friction and flowing rock resist sinking, instead of supplying a convenient resistance number. It keeps stored elastic stress and plastic weakening as different histories. Water pressure is an explicit scenario input, not an invented drainage simulation. Weakening has a physical length, so smaller mesh cells do not automatically make the plate easier to break. The future test will remove the driving force without clamping the plate, and distinguish continued gravity-driven sinking from a short elastic rebound. Gurnis, Hall and Lavier's original force/convergence experiments and ASPECT's pressure, material-history and analytic load comparisons informed the specification. The research also exposed missing benchmark inputs: these must be fixed before testing, not selected to fit the answer. No new sinking simulation has passed yet.

An [independent analytical verification route](../I01_INITIATION_VERIFICATION.md)
now checks the missing numerical conventions without inventing the published
case's inputs. A resolved inclined viscous layer has independently derived
constant- and varying-viscosity solutions. Removing its driving traction permits
motion under gravity; clamping its velocity instead creates a resisting reaction.
The control distinguishes those outcomes, checks spatial refinement and matches
external work to independently calculated dissipation. A separate retained
elastic calculation shows why unloaded relaxation can dissipate stored energy
without proving gravity-driven sinking. Its sixteen controls and eight focused
tests pass. Following [ASPECT's verification/validation distinction](https://aspect-documentation.readthedocs.io/en/latest/user/benchmarks/index.html),
these are bounded equation and boundary checks, not a subduction event or
experimental validation. They allow I01's method/feasibility choice to proceed;
I07 still owes the declared resolved plate, history, exterior-sensitivity and
finite-window force-release experiment. Published reproduction remains an
optional independent comparison once its missing source definitions are resolved.

The [initiation method](../I01_INITIATION_DECISION.md#4-predeclared-comparison-without-claiming-missing-data)
owns the archival comparison: reproducible graph-reading bands for Gurnis et al.
(2004), and a separately reconstructed numerical row from Li and Gurnis (2023).
The [comparison tool](../../tools/check/check_i01_initiation_inputs.py) checks sourced
definitions, units, predeclared allowances and complete curves before comparing
forces and work. Those tool checks are not subduction validation. Missing input
files, source-case mapping, constitutive conventions and uncertainty remain
explicit; matching a speed or a figure does not fill them. Published reproduction
and Atlas's force-release test remain separate. The specialist record retains
the complete findings, extracted values and reading/execution provenance.

Generated breakup, complete melt-derived supply and crust birth, resolved initiation and physically generated global geometry still require their later implementation and physical acceptance. The unresolved published benchmark remains separate from the new analytical verification route. The [reviewed transition evidence](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i01-transitions-r2.json) supports bounded event machinery, not generated-world acceptance. Existing receipts and source-bound method documents retain their original meaning; explaining their connections does not renew or extend their evidence.

## 8. Accept, save and continue one evolving state

I02 also records [how a replaced plate motion is judged](../I02_WORKFLOW.md#replacing-a-coupled-plate-motion). Before a later stage replaces a detailed coupled calculation with a simpler one,
it must bound the largest velocity difference over the same region and time
window relative to an established reference speed. There is no separate allowance:
the difference counts as error in each affected result. I06/I07 use this comparison
and I09 applies it; I03 does not need it. The later replacement is not implemented.

**The I02.3–I02.8 route is integrated locally; current verification and platform
coverage are recorded in [current status](../../../docs/CURRENT_STATE.md).** Sections 1–7 describe what is calculated
within an interval. This section follows one history of the finite-strain column of
section 5 through the loop that accepts, stores and continues it. The method detail,
its design choices and its checks are in the [I02 workflow method](../I02_WORKFLOW.md).

On a compact restart, differential pressure reads the adopted exterior cells one
owned row at a time. It uses the same cell order and exact support and density
calculations as for inline rows. Both the pressure header check and the region
calculation use the same carried state record.

**Bind a restart to its source generation.** Before constructing a restart
profile, the retained assembler authenticates the selected source copies and
transform outputs, then emits an immutable source manifest. The prepared writer
binds that manifest, the policy, complete native/helper identities and an explicit
historical root. Missing store declarations, foreign or linked roots and changed
pins refuse before output; the selected completed-query store remains `files`.

The [prepared-construction method](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan02/prepared-construction-v2-r3/PREPARED_CONSTRUCTION_V2.md)
keeps a fresh-v1 primary profile and a separate prepared-v2 companion when both
entry points are needed. Profiles precede their downstream receipts, avoiding a
hash cycle. Both construction records bind the companion explicitly; the producer
and independent reader use the same prepared profile. The operational receiving
API checks those actual records, complete source/module maps, driver differences
and per-leg destinations before any exclusive output. A rehearsal or any purpose
key refuses even if an otherwise permitted status is present.

These source/profile/API checks establish construction compatibility at their
declared boundary. The component does not require a duplicate per-plan check after
full assembly. Separately held native publication and cold reopening are not
supplied by source checks, nor does publication of the completed component
authorise an interval or accept its science.

**Start from the declared record.** The starting record of section 1 becomes the first
entry, the root, of a ledger kept in Atlas's existing storage file. The unstretched
reference, the starting temperatures and plastic history, and the rock records are
stored there once. Finite stores attached to the record keep their starting amounts
there too; the ledger carries their current amounts from then on.

**Take one coupled step.** Each step is exactly the package calculation of section 5:
current geometry from the original shape, rock strength from temperature and history,
motion from the force balance, heat from that motion, then conduction. The step length
comes from the original timetable. Asking for "five more steps" or "continue until this
time" never recalculates it, and the step count keeps running towards the same
declared limit, whatever is asked.

**Check, then commit everything at once.** A step counts only if the existing checks
pass: stretch and temperatures stay inside their windows, no temperature changes by more
than the per-step guard, the rock-strength calculation succeeds and the time budget
holds. Accepted steps are saved at chosen points as one database transaction containing
the new temperatures and history, every heat and work account, any attached finite stores
and transfers between them, and the move of the "latest accepted" position. SQLite's
rollback journal makes that transaction all-or-nothing inside the one file. There is no
separate pointer to the latest entry: each entry can be followed only by one entry,
written in a slot reserved for it, so if two writers try to extend the same entry, the
first succeeds and the second is refused with nothing written. Transfers between declared
stores move stated amounts of each ingredient and of heat content, which may be negative,
exactly once. Nothing is created; a store cannot give more than it holds, an emptied
store cannot keep heat, and anything leaving or entering the represented stores is booked
against a named outside source or sink. Amounts are kept exactly; a stored amount is
rounded to the computer's number format once per save, and that rounding, which at a very
large store can be comparable to a small transfer, is reported rather than hidden (a
transfer too small to change the stored number is refused). The column itself exchanges
no rock. Only steps
the package has just calculated can be saved as new entries: a reloaded or hand-made
record, however well-formed, cannot be appended as new physics. Events are declared once,
with the history, and events this route cannot represent stop the history just before
them rather than being invented. Each transfer names the run of steps it was produced
for, and that run is saved in one entry together with its transfers or not at all: a
refused transfer, or a stop part-way through its run, leaves the history at the run's
start and says so. Otherwise a stop or an interruption still saves the steps already
accepted; a save that fails is tried once more, and the report of an interruption says
whether, and as which entry, the steps were saved.

**Checkpoint and continue.** Every saved entry is a checkpoint. Reopening rebuilds the
starting record through the same checks that created it, and refuses a different program
or runtime identity rather than quietly relabelling old results. Later entries are rebuilt
from their stored values, which must reproduce every recorded identity exactly, stay
inside the history's limits and obey the step's own relations (for example, the recorded
displacement must equal the change of width, and the work accounts must balance). Solvers
are rebuilt from the recorded inputs, never read back as opaque objects, and a new process
continues from the last entry without recalculating the earlier steps. Each
entry stores the last accepted predictor, which is the solver's starting point for that
entry's final stage. It doesn't store a later refused trial or a complete solved stage.
A new process solves that stage once more from the stored values and predictor. On one
build, with identical prepared inputs and runtime, it gets the stage an uninterrupted run
would hold. An older record without a predictor is refused, and nothing is migrated or
deleted. Evaluation and iteration counts are recorded, but aren't part of a state's identity.
Reopening also exposed a numerical precision bug:
on very stiff rock branches, two neighbouring log-stress values could lie either
side of the answer but neither was accurate enough. Refining directly in stress
when that happens now meets the same tolerance, without changing the rock law or
loosening its checks. Tests repeat the previously failing saved histories and
compare their complete heat/work accounts with uninterrupted runs.
Each entry records a
fingerprint of the one before it, and every read first confirms that the chain from the
start to the latest entry is unchanged, checking it again whenever the file may have
changed, so an entry edited in the file without also editing every later one is refused.
The file itself is trusted: these checks show that its contents are consistent, not who
wrote them, so a consistent entry added to it by other means would be continued like a
calculated one. A process killed while saving leaves either the previous entry or the new
one, never a mixture; the checks deliberately kill writers in the middle of a save to show
this. The finite-admission check of section 7 issues a starting state from a reopened entry
only through this restoration, and only for the same retained evolution.

**Inspect the results.** A small command tool creates the declared case, advances it,
reports status, cancels a running advance while keeping every accepted step, saves a copy,
loads it into a new project and continues it. A request is checked completely before
anything starts, so a mistaken one changes nothing, and a stray or damaged cancellation
file can neither cancel nor stop a run. Inspection works on a read-only copy of the file:
it re-checks the chain of short descriptions, rebuilds and checks only the requested entry
and answers from it (for example, each rock parcel's temperature in kelvin at the accepted
time, with its source and runtime identity). It never re-runs physics or writes the
project. Loading a saved copy checks every entry, not only the latest, again for
consistency: a saved copy is trusted input.

**With a spherical network attached.** When the history carries the network of
section 1, each saved entry also holds the network's move for that run of steps
(section 5): the new cell outlines, the rock pieces, the measured overlaps and any
transfers to or from finite stores, in the same all-or-nothing transaction. Every
run of steps must then name its plate motion; a request without one saves nothing.
Reopening does not trust the stored result. It repeats the recorded motion to
rebuild the outlines, checks the stored overlaps against them, applies them to the
previous entry's rock again and requires every stored value and identity to match.
The stored overlaps are tested against conditions they must satisfy; they are not
measured a second time, which the method document records as a limit.
[These checks](../../tests/history/test_i03_clock.py) save a history after three intervals,
continue it in a new process and reach exactly the state of an uninterrupted run;
they also edit stored values, including in the latest entry, and confirm each edit
is refused.

**What the checks establish.** Splitting the history into several requests and save
points within one process gives exactly the same numbers and accounts as one uninterrupted
run. The new-process checks, including time-budget stops, agree with it within
the existing solver tolerance, with the conservation identities closed. Injected failures and killed writers never expose a
partial save, competing writers cannot both extend the history, and on Windows a program
polling the status while a run saves no longer makes the run fail. The
[workflow method](../I02_WORKFLOW.md#7-checks-coverage-and-measured-overhead)
owns its scoped verification and measured storage/recovery overhead; the
[current-state page](../../../docs/CURRENT_STATE.md) owns delivery and platform
coverage. These results complete I02 for its declared bounded case, rather than
the whole-planet lifecycle. Source integration, current byte-bound evidence,
installed delivery and scientific acceptance remain separate.

### Prepare an independent reader while a private producer runs

This and the remaining subsections of section 8 describe engineering of the interval
runtime, not physical methods; the general methods they build on are in
[W11: spend work on changed science](03-coupling-and-reliability.md#w11-spend-work-on-changed-science).
A reader can prepare while a private producer works, but adoption waits for the
producer's clean exit, authentication, resource checks and independent verification.
The [interval-chain method](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/drivers/INTERVAL_CHAIN.md#serial-reader-admission-overlap)
sets those gates and the measured time/RAM trade-off. A producer-only smoke or
preparation overlap does not establish full-interval performance or physical acceptance.

### Solve the composed heat step

The opening's `wall_restart` carries the preceding field, limits and stock
into the next solve. Each scored contact's `score_ref` carries its reference
solution, and `top_history` lists only the travels since. The group keeps its score prefix and `unscored_mesh_k`
for cells outside that prefix. The next interval consumes both before
recording its own scores.

For a worked example of why equal heat transfers produce unequal changes in
temperature, see [Following the heat](../../../docs/ATLAS_GUIDE.md#following-the-heat).
For the equations and the discrete rounding choices after the solve, see
[Heat from equations to stored values](../../../docs/SYSTEMS_REFERENCE.md#heat-from-equations-to-stored-values).

The [forward kernel](../../src/atlas_tectonics/_private/integration/heat/forward_kernel.py)
first looks for a complete issue, then a predictor pair, then a low-order
predictor in the selected restart folder. These saves retain their original
method. Nonzero prescribed outward power also uses the earlier reconstruction
below. Fresh insulated and prescribed-temperature steps keep the issued cell
and face order.

The low-order predictor reads nothing the high-order operator produces. On a
mesh of at least 2,048 cells or 8,192 faces (provisional cutoffs, not a
measured crossover), when the call is metered, more
than one heat worker is set and memory allows, one child process computes
the predictor while the caller assembles the high-order operator. The child
receives the cell faces, normals, distances and the step inputs in a file,
returns the predictor in another, and is ended before the caller prepares
and solves. The values are the ones the caller would have computed. A call
that is not eligible computes the predictor itself and records why, also
with strict heat workers set. If a started child fails, the caller computes
the predictor itself and records why; with strict heat workers set, that is
an error instead. A cancellation or a memory refusal, the caller's or the
child's, ends the call. The step still records an effective
width of one, with a separate `low_beside` record of what the child did. It also
records the number of correction steps, the coarse solver used and whether
the solver's working vectors, if any, were held in memory or on disk.

1. The [degree-two hybrid high-order method](../../src/atlas_tectonics/_private/integration/heat/hho_k2_solver.py)
   builds local cell and face operators. It bounds polygon and cell moments
   with directed rounding at 256 bits. It uses a rounded value only when both
   bounds agree at the required precision, including the sign of zero.
   Ambiguous cases and simple dyadic boxes use exact rational arithmetic.
   One zero needs neither. A triangle's three residuals sum to zero because
   they are measured from its centroid, and the fit also makes them orthogonal
   to the first chart coordinate. So if two corners share that coordinate, the
   third corner's residual is exactly zero.
   Within one assembly, six-face interior cells can share a read-only stiffness
   matrix and mean weights when their ordered quadrature inputs, effective
   frame, precision and conductivity match exactly. Each cell retains its own
   centre, face identifiers and neighbours.
   A bent cell's volume centroid can lie on or behind one of its faces. The
   volume integrals still start from that centroid, with signed contributions.
   The terms that tie the cell to its faces need positive distances, so for such
   a cell they are measured from the mesh's own point, which every face can see.
   Their integrals and weights use 160-bit arithmetic, and they don't share
   matrices.
   For a bent cell, interval arithmetic can establish the signs of the
   centroid contributions and the rounded values needed for assembly.
   If the bounds leave a sign or rounding decision uncertain, Atlas uses
   exact fractions for the cell. Small six-face cells with simple inputs
   already take the exact route directly.
   Each matrix is symmetric, so Atlas keeps half of it, 16 rows at a time, and
   rebuilds the whole matrix each time it is read. In ordinary arithmetic the
   two halves round differently by a few units in the last place, and the
   upper half is used for both. When the stored halves need more than about a
   quarter of the free memory, they go to a temporary file instead.
   Each prepared operator stores the projected first row and column per cell
   for the binary64 equations. Recovery and residual checks insert these
   values into the rows they use. The two-word matrix action still reads
   the original stiffness matrix.
   The [wall closure](../../src/atlas_tectonics/_private/integration/heat/hho_k2_closure.py)
   reconstructs boundary modes from specified face values. Eliminating local
   unknowns leaves a sparse system on interior faces. The [ordering routine](../../src/atlas_tectonics/_private/integration/heat/hho_k2_order.py)
   splits each connected set of cells by breadth-first distance, then moves
   cells to reduce the number of modes crossing the split while maintaining
   balance. It numbers faces within the two regions before those between them.
   Each face retains all six modes, including when several faces join the same
   cell pair. The regional solver groups all faces shared by a pair. It
   estimates which modes are easy to excite by letting the other interior
   faces respond freely. A generalised eigenproblem selects those modes
   for the coarse system, keeping at least one per pair. A pair needing
   more than twelve modes stops the solve.

   The fine matrix stores columns directly. Each column uses the sorted
   union of the modes in its two incident cells. Contributions retain cell
   order even when opposite entries differ. The fine matrix uses 64-bit
   indices if its dimension or stored entry count exceeds the signed 32-bit
   limit. Physical face counts and both the dimension and stored entry count
   of the coarse system must still fit in signed 32 bits.

   Each GMRES iteration combines independent pair solves with a correction
   from the coarse system. Normally SuperLU factors that system once per
   prepared operator, in the nested-dissection order that the faces already
   have. The factor's size in that order is counted first, so its memory is
   booked before SuperLU claims any. The system is symmetric positive definite,
   so the factorisation is stable without swapping rows. SuperLU also merges no
   small columns, which would store extra zeros, so the count is exact. When the factor and the solve after it wouldn't fit in the memory
   free at that moment, or a direct call requests it, the [algebraic solver](../../src/atlas_tectonics/_private/integration/heat/hho_k2_coarse.py)
   groups strongly coupled pairs, smooths their constant modes and factors
   only the last level. With one mode per pair, flexible GMRES uses a
   V-cycle with one Jacobi step on each side. Multilevel systems with
   wider pairs retain local low-energy modes and use a K-cycle with
   forward and backward Gauss–Seidel sweeps. A positive inner iteration
   limit selects flexible conjugate gradients on that symmetric hierarchy.
   Automatic routing allows up to four inner iterations for multilevel
   systems with wider pairs and zero otherwise. An empty policy or
   `direct_coarse_policy(inner_maxiter=0)` resolves to the automatic
   default. A non-default policy (for example, `force_l2=True`) retains
   its requested limit, including zero, which may fail to converge.
   The hierarchy must shrink below 85% at each step
   and reach the leaf limit within 16 levels. The count selects a route
   without guaranteeing admission or convergence.

   Live restore compares explicit direct policies before lookup and the
   saved solver route against the current root budget after lookup. Older
   default records lack dimensions for that comparison. Algebraic saves
   now record pair count, multivector selection and the effective inner
   limit. Live restore checks these together and rejects older algebraic
   records missing these fields. This changes algebraic result identifiers.
   Direct factorisation and empty records keep the same fields.
   The iteration restarts every 40 steps. It checks the unscaled
   face equations after each pass and uses the remaining residual for the
   next pass. Failure to reach a backward error of at most `1e-11` within
   four passes and 300 iterations in total stops that face solve.
   Refinement checks the recovered equations and paired fluxes. During local
   recovery, each unknown has a high word and a low correction. For each
   matrix row, compiled code forms the products and their rounding errors for
   both words and adds them all in pairs, keeping the rounding error of every
   addition. It then adds those errors in the same way. After three or more
   passes, it stops once the total size of the errors left cannot change the
   rounded sum or the rounded remainder. These are the values that the two
   `math.fsum` steps give, without building four product matrices. If
   compilation is unavailable, an operand or
   error mode is unsupported, or arithmetic exceeds the compiled path's
   limits, the original calculation handles the whole call. Each interior
   transfer is a single energy in joules, positive out of the first owner.
   The step reserves space for a copy and releases the factor and operator.
2. The low-order solve supplies conductances, neighbouring temperatures,
   face orientation and the exact retained residual. A refused memory estimate
   stops the step before issue.
3. The [inward correction](../../src/atlas_tectonics/_private/integration/heat/hho_k2_finish.py)
   tries the high-order transfers first. If necessary it adjusts transfers
   against the fixed low-order temperature box, checking exact energy limits
   and the projected public bounds of the live `r2` `public_float.enclosed`
   contract. A quick search picks the cells to hold at a limit. If it repeats
   itself or holds every cell of an isolated group, a slower search takes over
   from where it stopped. The slower search lowers one convex function at every
   step, so it always ends. The active cells are ordered to keep the matrix narrow, and their
   band of half-width `b` is factored in place in an array of `8*m*(b+1)`
   bytes for `m` cells. That array is booked while the factor is in use. The
   288-bit pivoted solver books its own estimate only when it runs. The saved
   heat record gives the arm, active cells, solves, largest factor and any
   use of the slower solver under `inward`.
   `self.floor` and `self.ceiling` still clamp `self.lo` and
   `self.hi`; only their direct final rejection was removed from `admissible`
   and `_row`, while they remain in the iteration stopping test (`converged`).
   In `hho_k2_finish.py`, `admissible` compares `self.projected`, while the
   snapshot reader calls `public_float.enclosed`. With an unchanged active set,
   an arm reaching its inner iteration limit can still issue when `admissible`
   passes finite projection, exact energy limits, projected public bounds,
   active-cell error envelopes, and closed decay. A cell more than `1e-9` K
   outside the range of its own old temperature and its neighbours' new ones is
   counted in `moving_misses`, for corrected and uncorrected steps alike, and
   doesn't stop the step. A changed active set still exits the inner loop without that test. The
   correction uses one step (h = 1). Closed source-free steps require
   non-increase of the quadratic measure for exact, rounded-stock and exposed
   values. After the primary searches fail, a closed step is tried once more if
   the last corrected candidate tested for admissibility passed exact decay but
   failed rounded and exposed decay (`[True, False, False]`). That candidate
   need not explain why every earlier search failed. The second try starts
   from the slower convex search with `exact_Q_flux`, reusing the same
   Laplacian and holding active cells at `ulp(bound) / 16` inside their bounds
   (capped by half the box width and `cap * EPS / 2`); primary and non-closed
   steps keep `ulp(bound)`, and no admissibility, conservation or decay
   tolerance is relaxed. When adjacent flips on that second try still leave the
   last tested candidate failing only rounded and exposed decay
   (`[True, False, False]`), one deterministic pass walks the opposite-rounding
   face choices in ascending face index order, keeping every flip that stays
   within `self.limits` and strictly lowers both rounded two-cell quadratic
   energy terms (`Phi_1` and `Phi_2`), and calls `admissible` once at the end if
   any flip was kept; `adjacent` updates each flipped face's stored choice to
   its exact inverse so toggling a face back keeps per-cell conservation intact.
   Failure to find an admissible ledger (including an exact
   consecutive-float lattice gap) stops the solve. The issuer seals the selected
   paired transfers, stocks and retained residual for projection and checkpoint
   storage.

With a save folder, direct heat writes the LOW ledger, weights, wall conditions, solver details and high-order transfers after zeroing uniform parts. It stores exact fractions as integer pairs and binary64 values as hexadecimal text.
If interrupted after that file commits, the same call can repeat the conservative finish, projection and checkpoint without either solve. An absent file means unfinished work. A committed file that cannot be decoded or held stops the call. With proofs enabled
the reader checks the original inputs and balance equations. Physical accuracy
still needs independent temperature and flux references.

### Compile heat certificates and observe the conservative finish

The collar background calculation carries the largest return contrast and
its spatial extent forward. A nonzero contrast needs the enclosing
`collar_bg_taker_box` to localise the receiving cells. With zero contrast
there may be no receiving points and hence no saved box.

A snapshot carries both heat content and the temperature exposed to consumers. For capacity `c` and temperature bounds `low` and `high`, the reader first checks exact heat content against the inclusive interval `[c*low, c*high]`. An r2 snapshot stores a temperature obtained by rounding heat and capacity to binary64 before division. The contract is the projected endpoint formula in `public_float.enclosed`: `_rounded(public, c*low)/public(c) <= t <= _rounded(public, c*high)/public(c)`. The projection helper specifies monotonicity of round-to-nearest and division by a positive double, not a universal one-ulp bound; in supported fixed-wall cases this allows an exactly admissible stock to round to a temperature just outside an unprojected wall bound (such as up to `1 ulp(T_w)` beyond `T_w`). Since `0.1.0.dev630`, the inward correction (`hho_k2_finish.py`) removes the direct unprojected `floor`/`ceiling` rejection from `admissible` and `_row` (including on the `raw=True` `select` pass-through), while `self.floor` and `self.ceiling` still clamp `self.lo` and `self.hi`; `admissible` compares `self.projected`, while the snapshot reader calls `public_float.enclosed`. An r1 snapshot retains the strict temperature comparison under which it was issued. An unknown schema is refused. See the [projection](../../src/atlas_tectonics/_private/integration/heat/public_float.py#L27) and [per-cell reader](../../src/atlas_tectonics/_private/integration/heat/checkpoint_consumer.py#L55).

The legacy reconstruction route reuses certificate work and retains the original rounding,
precision and heat accounts. The [Plan13/14 record](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plans13-14/README.md)
owns the comparisons. [Plan40 heat](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan40/heat/FINDINGS.md)
selects C3 and forward-only C8 while excluding C13; its
[receiving integration](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan40/heat/integration-r2/README.md)
does not establish runtime admission, old-checkpoint migration or whole-interval benefit.

The first heat certificate takes the matrix sizes, column support and observation
keys that reconstruction has already computed. On issued inputs, the native issuer
passes sizing, stable owner facts and the first original-row maximum to the next
consumer, and the sparse solve takes the operator already ordered and checked for
finite entries and unique rows, with its factor limits and conversion sizes. Cold
entries, mutable callbacks and later refinement groups keep their own checks. Owner
points are reused only where a call has no cancellation hook, and a face without a
saved digest is hashed again. The finisher encodes the canonical bytes once. During
refinement, a face row from the last complete pass is reused when the whole decimal
context equals that pass's, so the row and its rounding are those the pass would
compute again. This applies to an issued, unobserved call whose cancellation hook
is absent or is the run's own continuation guard, recognised by its exact type;
any other hook, a cold call or an observed call recomputes every row.
On the owned route the assembly does not check again the input rows that the owned
derivation has already refused, and it builds its stage labels only when a step fails.
The decimal core converts a boundary value once for each weight, and the pinned source
hashes of the heat files are read once per process, while each pin is
still compared on every call.

When an incompatible heat stencil expands, the owned reconstruction keeps the
same polynomial basis and appends observations. Each new row can raise the
previous exact rank by at most one. If that upper bound is still below the
number of columns, the Gram matrix is singular at every precision. Removing
literal zero columns preserves the bound. The exact singleton screen runs first.
On the callback-free route, the solver retains each rung's memory admission.
It omits the arithmetic only for standard precisions where the already-sized
operands also prove sufficient MPFR exponent range through the inverse-defect
test. Other rungs execute normally. The original rank and target-compatibility
calculation still decides whether to expand again.

The later [small-cell finite-volume heat rule](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#blend-high-order-heat-rows-by-cell-capacity)
uses two-point rows where a cell cannot support its fitted row. A capacity-to-low-
conductance ratio blends between 100 and 10,000; a capacity guard of 1,000 further
limits the fitted share. Both owners use the same final face flux. The original
signwise finish is retained. The heat step guarantees its energy exactly and keeps
every temperature within the field's two bounds: exactly for each cell's heat
content, and for the stored temperature, which is the rounded heat content
divided by the rounded capacity, within what that same rounding makes of the two
bounds for that cell. A cell exactly at the coldest temperature can therefore
store a value one rounding step below it. It does not certify how close a
cell's temperature is to the solution of the heat equation. Where two admissible
fits differ, a cell's temperature can differ by up to about a five-hundredth of the
temperature spread over the cells its fitted rows reach; on the stored step that is
at most `5e-4 K`. Whether that difference comes from the geometric choice of fit
points or from the conditioning of the fit is being measured. Heat results are
compared between packages by a declared size, not bit for bit. In one retained
external 855-cell replay, stored final heat
and temperature match exactly, while the HIGH predictor has a measured nonzero
input-range excursion of about `3.56325e-6 K`. Predictor behaviour, final-output
parity and exact closed-case ledger conservation are separate observations.
The limited size reader reports a maximum positional corrected-enthalpy
difference of about `8.46888e-6 J`, without proving physical cell pairing or a
maximum temperature difference; opaque/blanking and retained diagnostic-failure
limits remain. The isolated measurement handoff is accepted. Mixed-interface
accuracy, composed-pool/reference/recovery and scientific acceptance remain open;
the overlapped chain is not an isolated speed benchmark.

During thermal mesh assembly the same triangle cross products give the
directed face area and the cell volume contributions. Each face keeps its
exact plane through aggregation. A cell made of several pieces sums
the exact volumes and moments kept from assembly. The strict kernel test
uses the kept face centroids and area vectors. A cell with one piece, or one
that needs a separate metric point, still reads some values from its records.
The kept values count against the memory budget while they are held.
The builder compares planes without regard
to sign when identifying boundaries, giving Cartesian faces priority over
radial facets. Clipping still uses oriented planes. The matching tables
count against the memory budget until classification finishes.

After the witness grid is ready, the mesh builder can send supports with
booked material to workers. Each worker uses the same grid, poses and
certified volumes as the parent. The parent handles supports with no
booked material and processes replies in support order. It computes any
missing reply itself and closes the workers before matching faces.
For aggregate meshes using GMP, workers send exact volumes, first moments
and projected faces. The parent decodes one support at a time during
assembly and computes centroids from the moments. It still matches faces
across supports and combines the pieces into thermal cells.
Most faces in one plane that come up for comparison share no area. The
parent first looks for an edge of one face with every corner of the other
beyond it, using floating-point bounds and a margin for rounding. Corners
that end that edge lie on its line. If it finds one, it skips the exact clip.
Otherwise the exact clip decides. Floating point can only rule a pair out.
The separate endpoint geometry provider keeps its own route.

The END thermal mesh uses flat facets. A smaller `max_thermal_span_m` can refine
the witness grid without adding thermal cells. On a stored 934-cell
Interval 1 mesh, skew between centre lines and face normals gave LOW median
absolute relative flux errors of 14.5–24.9% per neighbouring cell pair across
three uniform gradients. On 11,386 fitted interior facets, HIGH reproduced
those gradients and the field `T = xy` with relative RMS flux errors of
`4.9e-14` to `7.0e-13` before rounding and blending. The other 4,302 interior
facets had no fitted row. The small-cell rule gives such facets the two-point
row. In a [separate 855-cell comparison](https://github.com/Atlantispy/atlas/issues/112),
substituting curved areas and distances changed LOW increments by about 5–8%
in capacity-weighted RMS on non-thin cells. That measures sensitivity. The
substitution required special treatment on 1,339 of 4,745 interior faces and
cannot correct skew in general. Accuracy after blending and limiting remains
[open](https://github.com/Atlantispy/atlas/issues/123).

The interval solve of a heat certificate forms each approximate-inverse row's
dot products against the same right-hand columns. Those columns are read by
address and classified once for the whole loop. A batch uses the prepared rows
only when they are the very rows passed, with the same length and precision;
otherwise it refuses them and the original per-call read runs. The approximate
inverse updates only the columns right of each pivot, the only ones read again,
and the physical bounds reuse the solve's converted matrix when it is the same
matrix. Rounding, directed bounds and accounts are unchanged; only repeated
reads and conversions are removed.

#### Measure delivered heat on small grids

Direct reports identify the unmodified high-order solution as `direct_hho_k2`
and any inward correction as `inward`, with the selected arm and number of
edited faces. The two-point cosine control and earlier comparison tables below
describe the prior operator. Their decomposition applies only to its unfitted mode.

Run `python -m integration.test_heat_accuracy` from `tectonics/tests` with the
source packages on the Python path. The [offline comparison](../../tests/integration/test_heat_accuracy.py)
prints one JSON record per case, including worst physical IDs, then exits 1 if
any global RMS or boundary maximum misses its allowance. The separate
`python -m unittest integration.test_heat_accuracy` tests the comparison itself.
Passing those controls does not qualify the method.

Each step uses the interval solver’s [absolute energy residual target](../../src/atlas_tectonics/_private/integration/heat/heat_interval_spec.py#L7)
(about 4.917 × 10⁻⁴⁰ J). Each JSON record includes the full decimal string
in `absolute_residual_target_j`. The table below replaces the dev326
measurements at 10⁻¹² J. The separate cosine reference uncertainty is unchanged.

Both grids divide a unit cube into equal cells, with conductivity 1 W/(m K),
volumetric heat capacity 1 J/(m³ K) and no source. Each step goes through
`forward_kernel.advance` including correction and public rounding. Compare
stored E/C to the exact end cell mean and the first owner's outward face
energy summed over the horizon to the analytic transfer. Divide the energy
difference by area and duration for the space-time mean flux error. Weight
temperature RMS by capacity and flux RMS by area, counting each face once.
Also take maxima on wall-adjacent cells and boundary faces. Each discrepancy
plus reference uncertainty must be at most 0.001 of its own scale, 1 K or
1 W/m², including at zeros.

* Affine case. Map `(x,y,z)` to `(x+y/4,y,z)` in metres and impose steady
  `T = 300+y` K at wall centroids. Exact rational means and integrated
  transfers use the mapped area vectors and gradient (zero reference
  uncertainty). Even with equal temperatures across an x-index face, its
  positive area vector has a negative y component. The two-point row misses
  this transfer. Opposing errors can cancel in the cell balance.
* Cosine case. Insulate the unsheared cube and use
  `T = 300 + cos(πx) exp(−π²t)` K. Integrate the cosine over each cell
  and use `sin(πx) (1−exp(−π²t))/π` J/m² through positive x faces.
  At these grid lines the sine is 0, 1 or √½. Use 200-bit MPFR arithmetic
  with a conservative allowance of 1e−12 in each reported unit. Fewer
  than 20 rounded operations per value have magnitudes below 512 and
  absolute rounding errors below 1e−56 each. Divisors are at least one,
  the exponential has slope below one here, and even a factor of 16 per
  operation plus the final area-time conversion (at most 1024) fits this
  allowance. Initial binary projection (below 3e−14 K) is part of the
  delivered error. The zero wall flux is prescribed.

| Field | Cells | Horizon (s) | Steps | Range on non-power faces | T RMS (K) | T wall max (K) | Flux RMS (W/m²) | Wall flux max (W/m²) |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| Affine | 8 | 2⁻²² | 1 | Full | 0 | 0 | 4.28e−77 | 9.20e−77 |
| Affine | 8 | 2⁻¹⁵ | 1 | Partial | 0 | 0 | 0.13013 | 0.22314 |
| Affine | 8 | 1/64 | 1 | Unfitted | 0 | 0 | 0.14144 | 0.24254 |
| Affine | 64 | 2⁻²² | 1 | Full | 0 | 0 | 7.48e−77 | 2.17e−76 |
| Affine | 64 | 1/64 | 1 | Unfitted | 0 | 0 | 0.14144 | 0.24254 |
| Cosine | 8 | 1/64 | 1 | Unfitted | 0.02024 | 0.02024 | 0.21594 | 0 |
| Cosine | 8 | 1/64 | 2 | Unfitted | 0.01829 | 0.01829 | 0.19505 | 0 |
| Cosine | 64 | 1/64 | 1 | Unfitted | 0.01045 | 0.01366 | 0.11285 | 0 |
| Cosine | 64 | 1/64 | 2 | Unfitted | 0.00766 | 0.01000 | 0.08265 | 0 |

Only the two fully fitted affine cases met all four allowances. The misses
have two distinct explanations.

* On the sheared grid the unfitted two-point flux has an order-one error.
  Its missing normal component is `1/√17` W/m² on x-index faces regardless
  of spacing. RMS stayed at 0.141 W/m² and the wall maximum at 0.243 W/m²
  on both grids. Opposite errors cancel in the symmetric cell balances,
  leaving all stored temperatures equal to the affine reference. A general
  mesh lacks this guarantee.
* On the orthogonal cosine grid the errors are consistent with spatial and
  temporal truncation. One-step temperature RMS fell from 0.020 to 0.010 K
  with refinement and fell further with two half steps. All interior faces
  were unfitted in both schedules. Flux RMS includes insulated walls with
  zero error. The JSON also reports interior-only RMS.

In each step the reported counts determine a single range class for all eligible
faces (36 or 240 affine, 12 or 144 cosine). The remaining 24 or 96 cosine
faces have prescribed power. Guard cuts and limited nonzero corrections were
unexercised. The closed guard scalar was one. Mixed classes or active cuts
would require individual labels before attribution. All capacities are equal
and areas are uniform within each axis. Shear changes area across axes,
but the controls do not distinguish weighted from unweighted RMS. These
grids lack isolated thin cells. No convergence order, real interval accuracy,
curved-facet comparison or coupled qualification follows from this test.

#### Compare spatial and temporal refinement on a cosine field

For the [heat accuracy investigation](https://github.com/Atlantispy/atlas/issues/123),
add `--convergence` to the offline command above. This selects a separate
study on the insulated cube. It prints one JSON object with `cases`,
`discrete_checks`, `temporal_rates` and `spatial_rates`. Run it once with
`--convergence --fitted-n8` to include the more expensive fitted 512-cell case.
The study requests serial reconstruction and keeps the 1 GiB fixture budget.

Here `n` is the number of cells along **each** axis, `H` is the elapsed time
in seconds and `M` is the number of equal steps. The schedule is fixed.

| H | n | M | Question |
| --- | --- | --- | --- |
| 1/64 | 2 | 1, 2, 4, 8, 16, 32 | How does the solution change as the step shrinks and the range selection changes? |
| 1/64 | 4 | 1, 2, 4, 8, 16, 32, 64 | How close does time refinement get to the fixed-grid spatial limit? |
| 1/64 | 8 | 16, 32 | How does the error change at the same step counts as the coarser grids? |
| 2⁻²² | 2, 4 and optionally 8 | 1 | How accurate is the fitted flux during a small temperature change? |
| 2⁻¹³ | 4 | 1 | Can the report retain global errors when fitted and unfitted faces coexist? |

**Reference and allowances.** The reference remains the exact cell mean.
The [fit](../../src/atlas_tectonics/_private/integration/heat/functionals_kernel_owned.py#L96)
uses cell centroids. The cell mean of this cosine differs from its centre
value by a factor of `sin(z)/z` on the deviation from 300 K, with
`z = π/(2n)`. The study keeps that spatial difference in the error.
For the new grids evaluate interior sines at 200 bits and set both endpoints
to zero. On this schedule each value uses fewer than 24 operations below
512 in magnitude, with absolute rounding below 1e−56 per operation.
Sine and the decaying exponential have slope at most one in magnitude.
Even allowing amplification by 16 at every operation and a final
area-time conversion of up to 2²⁸, the reference error stays below 1e−12
in each reported physical unit. Solver rounding remains in the measured error.

At 2⁻²² s the mode decays by only about 2.35 parts per million.
`relative_temperature_change` divides temperature RMS error by the RMS
exact temperature change. Temperature is diagnostic here. Flux still
has a peak near π W/m². The study exits 1 on a missed or unverified
flux RMS or wall flux maximum at any horizon, or either temperature
allowance at the other horizons. A decreasing error can still miss its target.

**Discrete prediction.** In the unfitted two-point scheme the cell averages
of the cosine form an eigenvector with eigenvalue `λ = 4 n² sin²(z)`.
Define `a = exp(−π²H)`, `b = (1 + Hλ/M)^(−M)` and `c = exp(−Hλ)`.
The initial temperature deviation from 300 K is multiplied by `b` under
backward Euler. Summing cell losses from the insulated left wall gives
`(1−b) sin(πj/n)/(πn²)` joules through one positive x face at `j/n`.
Compare every stored temperature and signed mean flux to this prediction.
The attribution remains unresolved outside pure unfitted steps, on
unverified inputs or if either maximum difference exceeds 1e−12 K or
1e−12 W/m² respectively. This comparison threshold is separate from
the physical allowances.

For a match, the report splits the decay error `b−a` into `c−a` from
space and `b−c` from time. For each component `d`, temperature RMS is
`|d| sin(z)/(z√2)` and the wall-adjacent maximum is `|d| sin(z) cos(z)/z`.
Interior flux peaks at `|d|/(πH)` on these even grids. Multiply that peak
by `√(n/(6(n+1)))` for all-face RMS or `√(n/(6(n−1)))` for interior RMS.
For example, at n = 16 and M = 32 over 1/64 s the **prediction** is
0.000522 K temperature RMS and 0.00597 W/m² all-face flux RMS.
This case is outside the study. The [factor reservation](../../src/atlas_tectonics/_private/integration/heat/mpfr_lu_resources.py#L118)
alone exceeds 4.625 GiB for 4,096 cells. That figure describes accounting,
not measured memory use.

**Reading the rates.** Temporal rates use the base-two logarithm of the
ratio of successive RMS differences on a fixed grid at M, 2M and 4M.
Compare temperatures in K and signed mean fluxes in W/m². Each field has
uniform weights here. Spatial rates use the corresponding error ratio
at n and 2n for fixed H and M. They include temporal error. Mixed,
changing, partial, guarded, limited or unverified results cannot supply
a fixed-operator rate. The report also suppresses ratios at zero or the
noise floor (1e−12 W/m² for flux and the largest of 1e−13 K, projection
and reference uncertainty for temperature, before normalisation).

**Measured results for dev329.** The combined command finished all 19
cases and exited 1. All missed the 0.001 W/m² all-face flux RMS allowance.
Every wall flux error was zero. Both temperature measures exceeded 0.001 K
in all 15 long cases. Both were within the allowance in the mixed case.
Over 2⁻¹³ s the exact temperature change was only 0.000830 K RMS, below
the 0.001 K allowance, so the 0.0000422 K RMS error was still 5.09% of that change.
The three short cases use the diagnostic temperature rule above.

| H (s) | n | M | Fit | T RMS (K) | Wall-adjacent T max (K) | All faces RMS (W/m²) | Interior RMS (W/m²) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1/64 | 2 | 1 | unfitted | 0.020244 | 0.020244 | 0.21594 | 0.37401 |
| 1/64 | 2 | 2 | unfitted | 0.018286 | 0.018286 | 0.19505 | 0.33783 |
| 1/64 | 2 | 4 | unfitted | 0.017251 | 0.017251 | 0.18401 | 0.31871 |
| 1/64 | 2 | 8 | unfitted | 0.016718 | 0.016718 | 0.17832 | 0.30887 |
| 1/64 | 2 | 16 | unfitted | 0.016448 | 0.016448 | 0.17544 | 0.30387 |
| 1/64 | 2 | 32 | partial | 0.016266 | 0.016266 | 0.17350 | 0.30052 |
| 2⁻²² | 2 | 1 | full | 1.7339e-7 | 1.7339e-7 | 0.12121 | 0.20993 |
| 1/64 | 4 | 1 | unfitted | 0.010454 | 0.013658 | 0.11285 | 0.14569 |
| 1/64 | 4 | 2 | unfitted | 0.0076558 | 0.010003 | 0.082646 | 0.10670 |
| 1/64 | 4 | 4 | unfitted | 0.0061642 | 0.0080539 | 0.066544 | 0.085908 |
| 1/64 | 4 | 8 | unfitted | 0.0053931 | 0.0070465 | 0.058221 | 0.075162 |
| 1/64 | 4 | 16 | unfitted | 0.0050010 | 0.0065342 | 0.053988 | 0.069698 |
| 1/64 | 4 | 32 | unfitted | 0.0048033 | 0.0062758 | 0.051853 | 0.066942 |
| 1/64 | 4 | 64 | unfitted | 0.0047040 | 0.0061461 | 0.050781 | 0.065558 |
| 2⁻²² | 4 | 1 | full | 4.5255e-8 | 5.5449e-8 | 0.031770 | 0.041015 |
| 2⁻¹³ | 4 | 1 | mixed | 0.000042193 | 0.000055148 | 0.058302 | 0.075268 |
| 1/64 | 8 | 16 | unfitted | 0.0016228 | 0.0022509 | 0.018112 | 0.020537 |
| 1/64 | 8 | 32 | unfitted | 0.0014063 | 0.0019506 | 0.015695 | 0.017796 |
| 2⁻²² | 8 | 1 | full | 1.1344e-8 | 1.7333e-8 | 0.0080988 | 0.0091832 |

All 14 unfitted cases agreed with the discrete prediction to within
1.14e−13 K and 7.63e−13 W/m² at every cell and face. At n = 8 and M = 32,
the spatial and temporal contributions to flux RMS were 0.013264 and
0.002431 W/m². Time refinement alone cannot meet the allowance on that
grid with the same two-point operator. For n = 4, temporal rates for
both fields rose from 0.907 to 0.994. At M = 32 the apparent spatial
rates from n = 4 to 8 were 1.77 for temperature RMS and 1.72 for flux RMS.

For the short fitted cases, the relative temperature errors were 11.57%,
2.79% and 0.686% of the exact change. Apparent flux RMS rates were 1.93
and 1.97. The mixed case had 36 unfitted and 108 partially fitted
interior faces. At n = 2 and M = 32 all 12 interior faces switched to
partial fitting, so the affected rates were suppressed. No case recorded
a guard cut or limiting. The single serial invocation on a shared host
took 267.77 s with a peak process working set of 296.83 MiB. Other work
ran concurrently, so these figures describe this invocation only.

The field varies only in x. Its exact transverse flux is zero, so it
cannot establish accuracy for varying transverse gradients. A product
of cosines in all three coordinates would exercise those directions.
The skewed affine cases above remain separate. Neither study qualifies
irregular geometry, coupled transport or a full interval.

#### Measure shell geometry and heat on cut cells

Direct steps report the actual correction arm and edited face count. The
earlier contraction and combined shift fields belong to the legacy operator.

Run these modules from `tectonics/tests` with the source packages on the
Python path. Each prints one JSON record per case. Exit 1 after a complete
set means at least one applicable comparison failed or remained unverified.
A traceback or missing rows indicate an incomplete measurement.

* `python -m integration.geometry.test_enclosure_known_answers` compares
  [17 enclosure and facet cases](../../tests/integration/geometry/test_enclosure_known_answers.py)
  with analytic volumes. Width, containment and sign are distinct results.
* `python -m integration.test_heat_curved_sliver_accuracy` prints the mesh
  description and [17 heat cases](../../tests/integration/test_heat_curved_sliver_accuracy.py).
  Use `--split` for the plane 3x − 4y = 0. The default grid has 50 m cells.
  With `--refine 25` the cells are 25 m across. Smaller arguments
  (12.5, 10, 5 or 2.5 m) cap the facet span **on that same 25 m grid**.
  Run one size at a time. The number of Cartesian subboxes can grow
  cubically before witness knots are added. Changing the facet span alone
  does not measure spatial convergence of the heat solver.
* `python -m unittest integration.geometry.test_enclosure_known_answers integration.test_heat_curved_sliver_accuracy`
  runs the small sign, containment, affine and radial orientation controls.

**Geometry.** Two perpendicular planes through the axis divide the
7–10 m shell into quarters of 219π m³. Each of the fixed and co-rotating
poses has 16 positive and 16 empty voxel fragments. For a separate
0.1–0.9 m octant, each half has volume 91π/1500 m³. The comparisons use
outward bounds at 200 bits for π and for the angles. Width requests are
absolute in m³, with an additional relative limit in the tighter octant
case. The signed wall cases include a box with flow in both directions,
a wedge that crosses between endpoint observations, and a moving
interface whose volume uses the relative angular speed.

On the octant the linear interpolant of squared radius removes material
at the outer sphere and adds it at the inner sphere. Integrating the
outward position vector divided by three over the facets separates
those effects. A small signed difference can hide both. The physical
volume enclosure and the flat mesh's deviation bound answer different
questions.

**Heat.** The exterior octant spans radii 70–100 m. Conductivity and
volumetric heat capacity are one in SI units. The compact mesh enters
the same forward step and uses the same absolute energy residual target
as the manufactured grids above. Each oriented transfer uses the first
issued owner and its face ID. The reported flux is the signed sum of
step energies divided by area and elapsed time. Errors use flat-volume
weights for temperature and flat-area weights for flux. The four
allowances above use 0.001 times 1 K for temperature, 0.01 W/m² for the
polynomial flux scale and (700/3)/85² W/m² for the radial flux scale.

For X, Y, Z equal to the coordinates divided by 100 m, the stationary
fields in kelvin are 300 + X + 2Y − Z and
300 + X² − Y² + (XY + YZ − 2XZ)/2. The reference uses exact polynomial
means on the cells and boundary faces. The mean gradient of the
quadratic equals its gradient at the face centroid. Input rounding,
the difference between the metric point and the volume mean, and
the error against the solution are reported separately.

The radial solution in kelvin is 893/3 + (700/3)/r, with r in metres.
Only the coordinate planes are insulated. Compare fixed spherical
boundary values, facet means and centroid samples separately.
The transient adds 85 sin(π(r − 70)/30) exp(−λt)/r with λ = π²/900 s⁻¹.
Its flux integral uses (1 − exp(−λH))/λ over H = 9 s. The physical
octant totals use areas πr²/2 and the inward radial normal at 70 m.
Per-face references instead integrate over the actual flat facets.
These can extend below 70 m, so the physical wall temperatures need
not match the analytic field there. The two comparisons include
different geometric effects.

The steady face integral uses signed solid angles. Each cell must
close and the inner and outer surfaces must each cover π/2 steradians
with opposite signs. For the transient, edge and planar divergence
identities give moments of s = r/100. Expand sin(10πs/3 − 7π/3)/s,
integrate the singular term by solid angle and differentiate terms
through order 64. On 0 < s ≤ 1, the remaining series for the negative
derivative divided by s is bounded by 130 × 11⁶⁵ / 65! since successive
absolute majorants have ratio below 1/4. The outward intervals include
this tail. The volume mean follows from the mode equation by summing
the face powers and dividing by λ and volume. Reported uncertainty
covers the analytic references. Binary64 input projection and metric
rounding are separate.

Each time ladder uses the same initial temperature means, face set
and error weights with either flat volumes or physical enclosure
midpoints as capacities. This is a sensitivity comparison. The coupled
chain uses projected transported mass times specific heat. The step
record identifies range blending, guard cuts and limiting. A mixed
count cannot locate affected faces. The maximum combined shift compares
delivered temperature with the low stock plus permitted face corrections
divided by capacity, including the low residual. It includes any flux
limiting, public or closed contraction and final rounding on that step.
It cannot reconstruct a separate unlimited trajectory. Doubling ratios
compare RMS errors at fixed horizon and can reflect spatial error.

**Measured cases.** All 17 geometry comparisons met their stated
bounds. At the tightest setting for each case, the widest interval
as a fraction of its nonzero reference was 4.64% for fixed quarters,
18.31% for rotating quarters, 5.20% for octant halves, 2.28% for the
wall, 18.26% for the full wall and 91.12% for the thin wedge, which
tests detection of the crossing. The box, component, reverse and
interface sweeps gave exact bounds.

On the small octant, reducing the maximum span from 0.5 to
0.25 to 0.125 m changed the signed flat-volume difference from
−0.08454 to −0.02135 to −0.004997 m³. At the finest of those three
spans the outer deficit was 0.005435 m³ and the inner gain 0.0004383 m³.

Each heat invocation completed 39 steps across 17 cases. Only the
affine step at 2⁻²² s met all four allowances on each mesh. Even at
that step the fully fitted quadratic missed the flux RMS allowance
of 0.00001 W/m². The table gives flux RMS in W/m². The three radial
columns compare the steady solution at 1/64 s.

| Grid | Cells | Faces | Fitted quadratic | Spherical wall | Facet mean | Centroid |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 50 m | 8 | 35 | 0.0008740 | 0.03078 | 0.008123 | 0.006814 |
| 50 m split | 14 | 74 | 0.001062 | 0.02817 | 0.006652 | 0.005740 |
| 25 m split | 63 | 238 | 0.0003211 | 0.01090 | 0.003968 | 0.003517 |

For the decaying mode over 9 s in eight steps with flat capacities,
`sphere_totals_j` on the 25 m split grid gave 16,600.5 J against
15,281.4 J at the outer wall and 1,798.5 J against 5,089.2 J at the
inner wall. A 50 m cell spans more than the 30 m shell thickness.
Both 50 m grids gave the wrong inner sign (−361 J and −428 J).

No case triggered flux limiting or a final contraction. On the 25 m
split grid all transient steps used two-point rows. At eight steps
the midpoint capacity reduced temperature RMS from 0.04128 to
0.03595 K but increased flux RMS from 0.02201 to 0.02261 W/m².
The smaller meshes used mixed rows at eight steps. These measurements
do not establish a capacity choice or accuracy on the coupled chain.

The steady case was later solved at two facet spans on the 25 m split grid, for
1/64 s with spherical wall values. The 25 m row was run before bent cells were
measured from the mesh's own point, and none of its cells needed that. The
12.5 m row was run afterwards, because the earlier solver refused that mesh:

| Largest facet span | Faces | Interior flux RMS (W/m²) | Boundary flux RMS (W/m²) | Outer total | Inner total | Flat volume against the exact octant |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 25 m | 238 | 0.002262 | 0.01747 | +42.6% | −62.9% | −2.12% |
| 12.5 m | 737 | 0.0006904 | 0.004736 | +10.5% | −17.1% | −0.54% |

The two totals compare the energy through each sphere with the exact value.
Both runs kept the same 63 cells and solved directly, and the interior RMS error
was 69% lower with 12.5 m facets. Neither run met the flux allowances.
Smaller facets change the mesh's volume and the position of its walls, and give
the solver more face unknowns. The runs do not separate those effects.

### Reduce repeated pressure arithmetic while preserving certified bounds

For each interval Atlas selects the current plate boundary and builds the
angular bases once. The first interval uses the initial sphere and the next
uses the preceding endpoint network. Both use the same pressure, boundary
trace and driving preparation. The refreshed material pressure acts alongside
the prescribed reservoir pressure and tangential loads. The trace and pressure
calculation share one decoded geometry record, released before the driver
passes to the interval calculation.

The [Plan40 pressure route](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan40/pressure/FINDINGS.md)
reuses bounded worker-local calculations where admitted and retains the original
fallback, directed bounds and resource controls. Its
[runtime selection](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan40/pressure/implementation/runtime/README.md)
does not establish a changed default, whole-interval benefit or scientific acceptance.
The force-trace, traction, pressure and balance steps reuse geometry, projections,
the pressure product of the same iterate, residuals and response facts. On the
multigrid path, or where the memory reservation for retained magnitudes is refused,
they are recomputed as before.

The radial donor pressure calculation carries eligible interval endpoints as integers on a
common binary grid. Exact fractional constants can stay on this route even when they lie off
the grid. The calculation rounds outward at the same points and restarts with the original
endpoints in the exact-fraction calculation when a nonconstant input or intermediate needs
off-grid representation. Seeded endpoint tests compare exact values, types, ordering flags and returned
operands. The four synthetic integration fixtures also compare the bounds, leaves and work budgets.

At a wall-worker midpoint, the donor calculation needs only the value interval.
It multiplies eligible bounds as grid integers, rounds each product outward and
uses the rounded cube again for the fourth power. Off-grid products use exact
fractions. Scaling takes the lower floor and upper ceiling directly from the
exact rational product. Radial tags and constant flags still determine the
shortcuts. Each retained intermediate is a fraction pair in a worker-owned
value wrapper. The scratch ledger charges the pair and wrapper at creation and
releases them together after the attempt. A capacity miss uses the existing
full-jet fallback.

### Choose rolling geometry workers from an authenticated parent

The [Plan16 selection](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan16/README.md) sets a successor's
worker ceiling from authenticated parent measurements and resource limits. Its sampled
geometry proof and timing are component evidence, not whole-interval performance.

In adaptive mode the ceiling also falls when other work keeps processor cores busy. In
set mode (`ATLAS_RESOURCES=manual,...`) it doesn't: the set cores less one for the parent,
or the width set for the stage, holds whatever the processor load. Free memory and the
ledger can still reduce it in either mode. In set mode the pass then records the number
asked for, the number admitted and what stopped the rest. One set core starts no worker.

In the [working snapshot](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#attribute-kept-worker-rss-to-the-batch-it-served), a kept worker stamps its post-collection memory report with the batch it served. The parent uses RSS only from that batch; an older report leaves RSS unknown and invokes the existing recycle rule. Live monitoring and thresholds are unchanged. The stale-report and serve controls cover this route with its timing marks retained.

When no report for the batch can be read, the parent now measures the verified, live worker directly and applies the same threshold. RSS stays unknown only if that worker has gone or cannot be measured. The batch's other reported figures stay missing.

While batches run, the parent measures every process it owns on each check. Every quarter
of a second it also looks for new processes under each worker. Workers due at about the
same time share one read of the system's process list, and the full search with its
ownership checks runs only when that list shows a process the parent does not own yet.

A cold root computes its initial component measurements in serial order, with optional
batches running ahead. A finished worker can take another batch once the parent has
funded that batch's full one-shot envelope, predicate allowance and 496 MiB process
booking. Once the new batch is registered, the previous batch returns its own process
booking and keeps its 128 MiB envelope until it is claimed or retired. A launch that
fails earlier leaves the previous booking in place. Finished batches waiting for the
parent therefore take little room, and later batches can start while a slow early one
runs. The waiting and running batches may book no more bytes than three unfinished
batches per worker. Beyond that number of batches, a full budget makes the launch wait.
When the parent receives a result without an admitted successor, it stops the worker
before adopting the result. Unknown or over-baseline worker RSS requires recycling.
Every interval after the root skips initial measurements.

### Look ahead across supports to keep endpoint workers busy

[Plan18](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan18/README.md) allows bounded endpoint
lookahead while retaining serial adoption order, resource admission and refusal on
mismatched inputs. Its timing comes from a detached endpoint replay, not a run of
the integrated successor or a whole interval.

The maintained package uses `atlas_shared.execution.schedule` for rolling endpoint,
wall and interface batches. A restored endpoint advances the same serial position
as a newly measured endpoint. If that query was already in a speculative batch,
the scheduler keeps the batch funded until its remaining queries are consumed
and excludes the affected batch from timing estimates.

Many interface contacts have a known exact answer, found from their two supports without
the full integration. When a worker returns one, the parent skips that work too. The
estimate for a class of contacts therefore includes its share of these shortcuts at the
parent's average time for one. This affects only which contacts go to a worker, never
their results.

The wall pass can try an exact zero proof on an eligible queued wall once its
class has a time estimate. A class needs five timed full calculations by
default, so the earliest walls are queued without that check. When the
estimate arrives, the pass returns to the waiting walls of that class, nearest
first, and checks up to 32 queued positions before each wall the parent
handles. The scheduler then prices the undecided walls as full calculations
and leaves the zero ones out. After 512 checks, a class stops being screened if
the checks have cost at least as much time as the zero walls they removed and
the full walls they found are worth. Using a stored zero proof later returns
time to its class, so a stopped class can start being screened again.

In automatic end-only passes, which only the first-interval qualification provider still opens, kept workers use a 4-second batch target
and an 8-second minimum projected workload in place of the standard
20 and 120 seconds. Each nonstandard setting is honoured independently.
The target applies to time spent measuring volumes. A worker finishes the query in progress
even if it takes longer. It then returns the unstarted queries. The parent
keeps its current place until it collects the answer or takes that query
back. Other workers can take later queries when the scheduler predicts a
saving. Initial, start-only and combined start and end volume measurements
keep their existing scheduling targets without a worker time limit.

On the other kept rolling passes (walls, interfaces, and initial, start-only or
combined volume passes), the standard 120-second `minimum_seconds` starts
workers when the saving expected exceeds the cost of a worker start and a
hand-over. If either cost has not been measured for a pass, the scheduler uses
the largest figure measured for another pass with the same kind of worker. If
there is none, it uses 3 seconds for a new worker, 0.5 for a waiting one and
0.05 for a hand-over. It does not save these stand-ins as measurements. Wall
and interface passes also count workers already waiting. A custom minimum,
including 0, and one-shot workers keep the fixed minimum. One slow early
sample can still make a pass start workers too soon.

The same module also chooses individual contacts for automatic interface
and non-rolling wall dispatch. The cost model selects eligible serial
positions whose estimated saving pays for the workers. The dispatcher
owns admission and adoption.

When every support holds one job, the parent can drain its lookahead before any
timing evidence exists. `AutomaticEndpoints` then probes the schedule again as soon
as a new endpoint class is timed (`Schedule.wake` clears the backoff), and again
each time a deferred first open's retry falls due, so the first worker batch opens
instead of the whole pass running serially. The thermal end mesh measures its
volumes in the parent process. Support cells can still use workers, as can the
combined start and end volume pass when admission allows. While the geometry
observer's monitoring tool is registered, the instrumentation gate keeps a pass serial.

### Retain only plain support headers on the compact route

[Plan18](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan18/README.md) retains charged plain headers
instead of live field exports and records the carrier accounting and its limitations.
The later [combined selection](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/combined-runtime-r1/README.md)
adds a separate per-partition carrier allowance while keeping transient reads and
exports in the fixed budget. Whole-run and machine guards still apply; a capacity
projection does not prove that a larger interval will complete.

Scratch and routing owners carry the support facts and sizes already issued.
Scheduling, endpoint and checkpoint lookups reuse existing indices and allowances.
Wall, collar and moving-interface paths reuse parent identities, adjacent geometry
and signed wall pairs; walls keep the original member route. A compact support
rebuilt from the store's stream is hashed once per sealed view to identify the
rebuilt bytes. Each issue checks cancellation and the lifetime of the backing
writer. Older views without a proof slot hash every time.

### Choose heat reconstruction workers and prepare exact geometry proofs

The configured launch width describes the reconstruction pool. A direct heat
step records an effective width of one and makes no pool calls; its one
low-order child is not a pool call. The chain
distinguishes that record from a restored pair or complete issue. A live
legacy reconstruction still requires the strict worker evidence below.

Fresh intervals and migrated restarts share the [interval advance](../../src/atlas_tectonics/_private/integration/runtime_joined_control.py). The [fresh control](../../src/atlas_tectonics/_private/integration/heat/fresh_joined_control.py#L6) also handles fresh successors launched by the prepared driver. It selects the END provider where applicable, compact mesh handling, recorded rereads and scoped transport. The [prepared control](../../src/atlas_tectonics/_private/integration/heat/prepared_joined_control.py#L6) binds the migrated route. These controls pass their choices explicitly. The restart report identifies the selected interfaces.

The [successor driver](../../src/atlas_tectonics/_private/integration/fresh_interval_driver.py#L475)
restores only its own starting state. For interval 1 that is the root. The drivers reuse the published root identity and keep separate head summaries before and after publication. The fresh launches select pressure workers once before dispatch. Live pool limits still apply. The [pressure trace](../../src/atlas_tectonics/integration/geometry/differential_trace.py#L1187)
keeps the same encoded moment records that determine its identity. Force proposals read the
partition and geometry identifiers directly. The boundary lift and final audit still read the full records.

[Plan15](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan15/README.md) records the bounded worker
comparison and its time/RAM trade-off; the global default remains six.
[Plan17](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan17/README.md) records exact geometry
proofs and their resource and identity boundaries. Neither establishes a
whole-interval speed-up or new physical acceptance.

The native and compact-record heat meshes share the geometric order. Cells
follow their exact interior points. Faces follow centroid and area vector,
with positive incidence first in the owner list. Each cell lists its faces
in the shared face order. Oriented rings rotate to their least vertex. The
mesh rejects duplicate cell or face ordering keys.

Witness preparation collects candidates and orders them by physical point,
layer radii and chart point before the existing greedy insertion. The END
provider route bypasses this witness construction when it supplies the mesh.

A component without a cell can still fill the space between the inner sphere and
the facet surface, which lies outside the sphere except where three grid lines
cross. After the witnesses, the same pass finds such components whose corners
all lie on or inside the inner sphere and adds grid lines at those corners until
the facet surface no longer passes outside them. The interpolated squared radius
is convex, so closing the corners closes the whole piece. A component with any
corner outside the sphere is left alone. With `max_witness_refinements` at zero
neither step runs. The builder does not look for remaining gaps.

The indexed heat solve authenticates the support rows and orders its scratch
cells by exact interior point. It maps the result back to the issued order
before the existing finish. Both the initial support shell and the full
ranking break equal squared distances by exact point, then by input position.

In the [later r5 reconstruction](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#blend-high-order-heat-rows-by-cell-capacity),
each face requiring a moment goes through the polygon checks in the shared
face routine. This includes prescribed-power faces. Workers and their local
fallback keep the validation and moment counts. The completed reconstruction
omits the extra assertion over its own validated face set.

For compact thermal geometry, the encoded rational widths, ID widths and
face incidence feed the same capacity calculation as the dictionary route.
Once admitted, the scan calculates the fixed face ID width once. It reuses
each exact integer storage size in the adjacent capacity calculations that
need it. The scan, retained geometry and validation allocations keep their
original amounts and lifetimes.

For a reopened mesh backed by sealed segment columns, both profile loops
and deferred incidence reads use the admitted scan workspace. Column reads
retain cancellation, writer lifetime checks, locks and owned ranges. Atlas
checks for an unfinished SQLite write when opening each sealed file. It trusts
that file for the lifetime of the handle. The scan releases its workspace
before admission of retained geometry and typed-row validation.

The capacity scan and the heat constructor use the same compact view.
Once the budget covers the geometry and scratch space, the constructor
reads one owned row per face and cell in source order. It uses the face
centres, area vectors and signed links to compute offsets and distances.
Each face must have one incidence or two with opposite signs.

A distance is the area vector's product with the offset from cell centre to
face centre. The constructor writes each vector as whole numbers over one
denominator, subtracts the two products and reduces the result once. The area
vector's product with the face centre serves both cells of the face. Offsets
stay ordinary exact fractions, because the short denominator of the face
centre makes their subtraction cheap. The values are the same exact fractions
as before. The whole numbers stay in memory until the last cell, and the
capacity scan books them as scratch space.

For an exact convex cell the outward area vectors sum to zero, and their
first moments give the cell volume times the identity matrix. Splitting
a face into disjoint pieces preserves both sums. When Atlas joins pieces,
each internal face contributes equal and opposite terms that cancel.
Assembly rejects same-side coplanar overlaps. The compact reader relies
on both identities and checks signed incidence. The separate JSON
constructor still checks closure before the first moments. The result
keeps the compact mesh's logical identity and its scoped view ownership
for heat preparation and restore. A failed read keeps the charges
for any row and workspace held by the original traceback.

In diagnostic trees the heat reconstruction pool can save each accepted face
result to a file, and a later run of the same call can take it. A saved face
is taken only when the header's shared inputs, runtime and settings, every file
the workers loaded, and the face's own inputs all compare equal; it then passes
the same acceptance as a newly arrived result. Each record carries its lengths
and a SHA-256, and a cut-off last record is dropped. The runner sets the folder
only for a diagnostic, uncertified installation and never in a Release step, so
proof and real runs neither save nor take faces. On a guarded chain the
driver's face count does not admit a taken face, so the read path is not
exercised there. This route supplies no measured speed-up.

### Set Decimal rounding for shared inputs and heat reconstruction

The support-area, perimeter and transfer-triangle calculations start their
Decimal work at 80 digits with half-even rounding. The area enclosure keeps
directed floor and ceiling for its endpoints. Regional readers scale those
bounds by radius squared for area, then by shell volume per unit area for
volume. Perimeter in radians still supplies the re-expression allowance.
Triangle solid angles in steradians still feed spherical overlap and stock
transfer. The printed material midpoint and conversion of reported values
and bounds to SI use a local 40-digit half-even context before binary64
conversion.

Parallel heat reconstruction chooses a local Decimal context before packing
the shared operands. It uses the caller's precision and half-even rounding.
Each child installs that context and reports the settings it observes before
admission. The parent independently derives the expected settings and
refuses a mismatch before the existing native and resource admissions.
Serial fallback uses the caller's arithmetic. Assembly and recovery retain
the caller's actual settings.

The external LOW comparison calculates the stock-scaled residual target in
joules in a fresh 80-digit half-even context. The forward heat solve takes
the target already supplied by its caller.

### Measure wall pressure and time integration

Each corner of a box selects the lower or upper end of three local axes.
Changing one choice gives a neighbour even when the box is rotated or
reflected. The wall cut keeps corners on the plane and intersects only
edges whose ends lie strictly on opposite sides. It takes the convex hull
in wall coordinates and clips it to the sector between the two rays.

When a carved box ends on a plate wall, it removes half the pressure from
its own side. A box that crosses the wall removes half from each side.
Two boxes meeting on the wall therefore give the same result as one box
spanning it, even with unequal pressure profiles. The density update is
independent of this partition. When a moving wall's contact is uncertain,
the bounds include every possible side and the torque width limit still applies.

The [wall tests](../../tests/integration/test_wall_pressure_accuracy.py)
compare signed moments on a unit rectangle in the plane y = 0. With x and z
between 1 and 2 and normal along positive y, uniform unit pressure gives
(−1.5, 0, 1.5) N m for the whole rectangle. The tests also move the seam,
vary donor densities and exercise uncertain poses. New correction and forcing
records carry `owned_wall_coplanar_rule=side-half-weight`. Both the wall log
and the differential pressure save use v2 contracts to exclude v1 results.
Set `PYTHONHASHSEED=0` before starting Python to run the
[save isolation test](../../tests/integration/test_pressure_transport_saves.py) directly.

In the stored dev319 case, only wall index 7 contributed to the removal
inside the reservoir boxes. Its z torque was −44,467.0 N m in IV1 and
−22,281.6 N m in IV2. The shared face counted twice in IV1. Halving that
term suggests a 12.6% drop from the stored IV1 rate. For heating proportional
to rate squared, the stored value would exceed the corrected one by about
31%. Roughly 0.1% separates the estimated IV1 rate from the old
IV2 rate. Only a fresh chain can establish the corrected rates and heating.
For each interval record wall contributions and count exposed cut faces
lying on wall planes. The separate imposed cut load still needs assessment
for such coincidences.

The [rotation comparison](../../tests/regional/test_time_integration_accuracy.py)
freezes the rate at the start of each step. Constant-rate error stayed below
3 × 10⁻¹⁷ rad. With feedback, the error fell from 0.0595 to 0.00982 rad between
1 and 8 steps. This tests kinematics alone.
The seeded chain used one 0.001 s step per interval. Its coupled time error
still requires a refinement study.

### Measure regional Stokes accuracy

From `tectonics`, with its `src` and `../shared/src` on the Python path, run
`python -B -m tests.regional.test_stokes3d_accuracy --convergence`.
The [comparison](../../tests/regional/test_stokes3d_accuracy.py) writes one
JSON record per case. A missed target or refusal gives a nonzero exit
after the remaining cases. The smaller unit tests exercise smooth error
decrease, rate guards, an injected velocity error, the material tangent,
yielding, pressure feedback and refusal after one iteration.

The dev332 study produced 36 records and exited 1. It used one numerical
thread, a 2 GiB budget per case and about 85 s of measured case time.
The largest reservation was 606.3 MiB and the process peak working set
was 307.3 MiB. Process peaks accumulate across cases. The separately
admitted `--n16` extension was excluded. The runs used direct solves at
2 and 4 cells per axis and GMRES at 8. The smooth high-contrast series
used GMRES throughout. None of these measurements establishes interval cost.

**Smooth fields.** Compare velocity and pressure at physical quadrature
points on a unit cube. For a closed box remove the weighted mean from
the reference pressure. The open box has bottom traction and an absolute
pressure datum. At viscosity contrast 10, both pressure spaces and both
boundaries gave orders of 3.01–3.02 in velocity, 2.32–2.41 in pressure
and 1.97–1.98 in divergence from 4 to 8. In the open enriched case the
largest absolute cell outflow, including the omitted pressure indicator,
was 4.0e-15 m³/s at 4 and 1.21e-9 m³/s at 8. The 1e-12 m³/s comparison
applies to direct enriched solves. Continuous Q1 alone has no such local
constraint.

**Opposing rotations.** On a 10 m cube, prescribe opposite rates of
0.001 rad/s or solve for their amplitude with driving torque 0.02 N m
and resistance 0.002 J s. The torque is conjugate to that amplitude.
Integrate the five prescribed faces with shared Q2 nodes and constrain
each face's normal integral. Split quadrature at both ends of the 2.5 m
linear ramp. The bottom has zero traction.

| Boundary | Cells per axis | Fixed torque (N m) | Fixed dissipation (W) | Solved rate jump (1/s) | Solved dissipation (W) |
| --- | --- | --- | --- | --- | --- |
| Sharp | 2 / 4 / 8 | 1817 / 2352 / 2992 | 1.817 / 2.352 / 2.992 | 2.201 / 1.701 / 1.337 × 10⁻⁸ | 2.201 / 1.701 / 1.337 × 10⁻¹⁰ |
| Ramp | 2 / 4 / 8 | 1291 / 1385 / 1459 | 1.291 / 1.385 / 1.459 | 3.099 / 2.888 / 2.743 × 10⁻⁸ | 3.099 / 2.888 / 2.743 × 10⁻¹⁰ |

The sharp fixed-rate trend is consistent with logarithmic growth near
a discontinuity. Three grids cannot establish an asymptotic law. The
ramp has yet to converge on these grids. Its fixed-rate torque still
rose by about 5% when the cell width halved from 4 to 8 cells. At 8,
the divergence to deviatoric strain invariant RMS ratio was 0.361 for
the sharp boundary and 0.0885 for the ramp. Volumetric work accounted
for 2.13% and 0.130% of viscous dissipation respectively. The interior
comparison uses common coarse cell centres outside a one-coarse-cell
band on each side of the jump. No centres remain for 2 to 4. For 4 to 8
the solved RMS velocity differences were 1.75e-7 and 7.23e-8 m/s.

The actual seeded two-plate endpoint audit at 2 gave 0.28263 m⁴/s²
squared trace error and a discrete reaction work bound of 1.182 W at
the fixed rates. The synthetic sharp projection reproduced these figures.
Its solved-rate estimates were 3.42e-11 m⁴/s² and 1.43e-10 W. These
endpoint quantities differ from interval integrals in m⁴/s and J.
The estimates do not certify continuum traction.

A run records these two quantities and does not refuse a trace because of
their size. Four fixed limits of 10,000 used to do that. No derivation of
the number was found in the code that used it, and one number cannot serve
every world: the squared error grows with face area, plate speed and
duration. The same fixed bound could admit errors far above plate speed on
short steps yet reject the boundary trace in a million-year Earth-sized test
case. Each record now also gives the squared rigid plate velocity over the
same faces, in the same units, so a reader can judge the error against the
motion. That scale depends on the reference frame, because adding one
rotation to both plates changes it and leaves the error alone. If its lower
bound is zero, it gives no scale. Nothing now caps the discrete reaction
work of a current-state or interval trace; the torque balance is a separate
check. A caller that has a real physical budget can still pass it, and a
trace that exceeds it is refused.

For Stage 1 of [#138](https://github.com/Atlantispy/atlas/issues/138),
`PreparedDifferentialTrace` accepts an opt-in `boundary_width_profile`
declaring a linear ramp `s(t) = t` across `both`, `left` or `right` of a
stationary two-plate endpoint seam (`width_m`, `width_source`,
`seam_normal`, `seam_origin_m`, `plate_minus`, `plate_plus`). It computes
exact split-rectangle moments along the seam axis while leaving the
undeclared sharp path and its trace identity unchanged. Stage 1 refuses
non-stationary or non-endpoint traces, `component_partition`,
`endpoint_checkpoints` and strip extents outside the box. No production
callers are connected yet. The caller must supply the seam axis/coordinate
and plate order from the plate network and ensure the strip's box lies
physically inside the sphere; Stage 1 neither infers nor validates either
requirement, and both must be settled before connecting production callers.
In `test_boundary_width_stage1_linear_strip`, the aligned symmetric `2.5` m
strip reaches both bulk Stokes solves (opposing and common rotation),
whereas the one-sided `2.0` m `right` split-cell strip is tested in trace
projection and flux only, not in a full bulk flow solve. Bulk convergence,
Stages 2–3, moving boundaries and scientific acceptance remain open.

The physical projector selects independent constraints in the original
degree-of-freedom order. Each face normal concerns one velocity component,
so each component needs only its own dense solve. The largest and smallest
singular values across all blocks still set the overall condition number.
The mass equations grow with face area and duration, while the constraint
rows of a partitioned boundary are normalised to one. On an Earth-size face
that difference in units alone put the condition number above 10²¹, and the
10¹² limit refused a sound solve. A partitioned solve now multiplies the mass
equations of all three components by one power of two that brings their
largest entry between one half and one. This changes the units of the
constraint multipliers, which are not kept. The velocities keep theirs, and
a real mismatch between components is still refused. Unpartitioned
boundaries keep face area and duration in their constraint rows, so they
are not scaled.
Equal boundary masks share a scalar mass matrix for the three reaction
components. The exact work audit includes every active component. A change
in rounding can change the trace digest and invalidate dependent solution
saves while leaving the underlying face moments reusable.

**Hydrostatic balance.** In the seeded 100 m radius example the earlier
lift read the decimal origin coordinate 80 as hexadecimal 128 m. The
pressure error reached 52.80 Pa. At 2 and 4 cells per axis the lifted
peak speeds were 0.01280 and 0.01045 m/s against a 1e-12 target.
With decimal decoding and unchanged physical loads, both grids gave zero
measured error in nodal pressure, quadrature pressure and bottom traction.
The lifted peak speed and final quadrature pressure error also measured
zero on both grids. Without the lift the speeds were 0.00835 and 0.00157 m/s.

The v2 lift record distinguishes the corrected calculation even when
the decoded values coincide. The mechanical result identifies its lift.
The source stage and audit feed the force proposal that keys the saved
interval solution. A changed proposal requires fresh certification even
with the same parent. Recalculate from the start for a corrected chain.
All earlier stored runs predate the fix. These grids do not measure the
effect on the stored dev319 chain.

**Outstanding failures.**

At contrast 100 both smooth spaces completed. At 1000 on the open
4 × 4 × 4 grid, the reference pressure L2 norm was 0.677 Pa on the
unit cube. The enriched error was 0.585 Pa (86.4%) and the Q1 error
was 0.317 Pa (46.8%). At 1000 and 8, enriched
GMRES previously refused the block residual; with the shared exact
eliminated `1/eta`-weighted pressure mass (`PressureMass`) it completes and
meets the solver gates (Q1 solved, with weak divergence maximum 2.17e-8 against
a test limit of 2e-8). For a 10000-fold
viscosity jump aligned with the grid, velocity and traction are continuous
while pressure jumps. On 4 × 2 × 4 cells the reference pressure L2 norm
was 7069.65 Pa. The enriched error was 1836 Pa (26.0%) against 4119 Pa
(58.3%) for Q1. Enriched outflow reached 1.55e-12 m³/s against the
1e-12 study target. From 2 to 4
cells in x and z, the velocity and pressure orders were 2.48 and 1.25
with enrichment and 1.21 and 0.64 with Q1. From 4 to 8 the Q1 orders
were 1.16 and 0.56.
At 8 × 2 × 8, 16 × 2 × 16, and 20 × 2 × 20 enriched GMRES completes with the
shared exact eliminated pressure mass without changing the discrete equations,
direct solver results, or acceptance gates (matching the direct solve on
8 × 2 × 8), while continuous Q1 tangential pressure continuity across the
aligned jump still leaves first-order locking (`4.35%` whole-box / `6.15%`
stiff-side pressure RMS over RMS deviatoric stress `S = 9,998 Pa` at
`16 × 2 × 16`, and `0.966%` stiff-side integrated interface traction error at
`8 × 2 × 8`). Opt-in discontinuous linear pressure (`pressure_space='p1-disc'`)
removes that tangential locking on aligned jumps: on the same `S = 9,998 Pa`
deviatoric scale with face-sampled maxima across `4 × 2 × 4 → 8 × 2 × 8 →
16 × 2 × 16 → 24 × 2 × 24` (`10,000×` contrast), whole-box `p_rms / S` drops
`4.29% → 1.08% → 0.269% → 0.120%` (stiff side `6.07% → 1.52% → 0.380% → 0.169%`),
pressure max drops `28.9% → 7.60% → 1.92% → 0.856%`, stiff-side deviatoric
stress `RMS / S` drops `4.02% → 0.935% → 0.225% → 0.099%`, and stiff-side
deviatoric max drops `19.4% → 4.49% → 1.22% → 0.553%` (`15.7%` closed at
`4 × 2 × 4`). At `16 × 2 × 16`, interface traction errors are `0.0177%` total
and `0.0626%` worst face (inside `0.5%`), while peak pressure (`1.92%`) and peak
deviatoric stress (`1.22%`) still exceed `1%` and meet it at `24 × 2 × 24`
(`188` open / `317` closed iterations at `16 × 2 × 16` and `268` open / `516`
closed at `24 × 2 × 24`). On smooth high-contrast problems where pressure is
comparable to stress, `q1-p0` retains roughly `2.5×` lower relative pressure
error (`0.511%` vs `1.26%`), so active interval runs stay on `q1-p0` while
`p1-disc` is available opt-in.

The mixed creep and plasticity example reached 2.94e-12 relative error
against the study target of 1e-12. The unit test checks stress, creep
rate, plastic rate and dissipation against the known solution to 4e-11.
The stress solver itself limits the relative residual in total rate to 2e-11.
The separate coupled iteration reached a constitutive
log residual of 6.94e-10 against 1e-8. The study targets and solver
tolerances remain unchanged.

### Measure implicit transport on a chain

From `tectonics/tests` with both source packages on the Python path, run
`python -B -m integration.test_spatial_transport_accuracy --refine`.
Omit `--refine` to skip the 160 and 320 cell cases. The
[comparison](../../tests/integration/test_spatial_transport_accuracy.py)
writes one JSON record per case. It reports refusals, deviations from the
discrete solution and errors against continuous translation separately.

A unit-length chain has cubic cells of side 1/n. Each step moves a volume
of ν times one cell volume across each face. The source shrinks and the
sink grows. Interior volumes and connectivity stay fixed. For each field,
sweep from the inlet using
`new[i] = (old[i] + ν new[i-1]) / (1 + ν)`.
Compare the delivered concentrations at every step with that recurrence.
Check each local stock change exactly against signed transfers and the
recorded projection account. A nonzero account can balance exactly.
Track prescribed and numerical inlet amounts, and compare export with
both the recurrence and the translated profile.

At dev331 all 24 cases agreed with the recurrence to within 2.01e-13
(allowance 1e-12). The 16-cell two-step comparisons include the ordered,
equivariant and finite-inventory routes. At ν = 1 the initially empty
first cell reached 0.75 after two steps. The cosine and step stayed in
[0, 1]. The sign-reversed enthalpy ramp exceeded one in nine cases,
by at most 4.5e-15 in the reported profiles. No values were clipped.
The small route cases used zero componentwise refinements. At 40 cells
and eight steps each field used eight.

The continuous reference translates exact cell averages through 0.2 of
the chain at ν = 1. The cosine starts on [0.1, 0.5] and the ramp falls
from one to zero on [0.1, 0.4]. The step enters at the inlet. Widths
interpolate the 90% and 10% crossings between cell centres in chain
lengths. A missing crossing gives `null`. The ideal widths are zero
for the step and 0.24 for the ramp.

| Cells | Steps | Cosine mean absolute error | Cosine RMS | Step width | Ramp width |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 20 | 4 | 0.13517 | 0.19260 | 0.35148 | 0.42341 |
| 40 | 8 | 0.09431 | 0.13960 | 0.25203 | 0.34280 |
| 80 | 16 | 0.05882 | 0.09096 | 0.17964 | 0.29277 |
| 160 | 32 | 0.03372 | 0.05389 | 0.12759 | 0.26463 |
| 320 | 64 | 0.01818 | 0.02979 | 0.09045 | 0.24995 |

Halving the cell size reduced the step width by factors of 1.39–1.41
(about half order) and the mean absolute errors by factors rising from
1.43 to 1.86 for the cosine and 1.79 to 2.00 for the ramp (approaching
first order). At 20 cells the sharp front spread over about seven cells
after travelling a fifth of the chain.

At fixed travel, increasing the step count from one to 32 reduced cosine
RMS from 0.26114 to 0.11859 at 32 cells and from 0.25623 to 0.08294
at 64 cells. Spatial diffusion remains. A separate 16-cell single step
at ν = 0.0001, 0.0035, 1 or 250 travels ν/16. These cases sample the
range of outflow divided by end volume in a dev319 diagnostic. The
largest ratios occurred in tiny appearing cells, where inflow divided by
end volume equals 1 + ν. This fixed chain cannot measure their behaviour
or transverse diffusion on an irregular mesh.

The owner explicitly selects implicit first-order transport. The geometry
producer establishes discrete geometric conservation before transport.
The legacy wording in [snapshot metadata](../../src/atlas_tectonics/regional/collar3d.py#L366)
is bound into result identity and remains for the next identity revision.
Docstring changes can still affect source fingerprints.

An opt-in Stage 1 `method='conservative-plm'` operator
(`atlas.spatial-conservative-transport.v2`) is implemented in
[spatial_transport.py](../../src/atlas_tectonics/integration/coupling/spatial_transport.py).
It performs explicit conservative limited-slope FFSL-PLM reconstruction with
distance-weighted constrained least-squares gradients, exact dyadic
quantisation before recentering, eligible-only zero-sum recentering when
`V_rem = 0`, donor-included specific bounds (including constant extensive
fields), Option A `B - G` sign preservation, `B = 53` floor-down limiting,
topological transit ordering (refusing cyclic transit outflow above start
volume) and exact coplanar polygon containment for directed-moment face
centres. `v1` remains the default in `spatial_owner.py`. Stage 2 live wiring adds an
opt-in `conservative-plm` path from `CollarWorkflow.advance_spatial` through
`PreparedSpatialOwner.transport` (forwarding `differential_partition`) and
through `runtime_spatial_fixture.initial_spatial_owner` at root creation.
In `fresh_interval_driver.py`, only `admission` and `create_root` forward `transport_method`.
Subsequent processes use the saved owner's method. The transport reads packed `CompactMesh`
(`c.*`/`f.*`) columns directly without `iter_legacy_json()`, passes
`start_mesh_id` through without representation flags, shares one pre-booked
`ReceiptSpan.spans` union scan across `surface_fields` and `receipt_fields`
(dispatching `normal_polynomial` and `kind` before decoding fixed-face fields),
looks up `support_id` via `supports.view.support_index` on compact partitions
(funded map only for plain tuples), and streams per-face midpoint specs with
donor-order limiter accumulation and `fallback_subcounts` mapped into the five
existing fallback categories.

For fixed voxel walls (`component-fixed-voxel-face`), the
`midpoint-annular-clip-v1` provider checks the saved receipt's oriented
one-way flux bounds once (`o_hi == 0`, `d_lo > 0`), clips the face at
`t = dt / 2`, evaluates `(M_0, M_x, M_y, M_xx, M_xy, M_yy)` with
`circular_moments.disk_annular_moments_scalar` in 80-digit `Decimal` (avoiding
Earth-radius `float64` cancellation without jets or `_Branch`), guards
`M_0 <= 0` and `F_mid <= 0` before dividing, normalises `(u_c, v_c)` by
`F_mid`, and computes `displacement_m` via `wall_measures._rotated_normal` with
componentwise-negated `omega` and unpacked `(x_start, rot_radius)` (`level=10`
targets `tail <= ||x_f||_inf / 2**52`, about `1.4 nm` at Earth radius; exact
zero holds when `omega × x_f = 0`, though the loop can also stop before the
first nonzero term). Exact receipt fluxes are reused unchanged for
conservation. Two counted first-order fallback heuristics (`midpoint_empty` and
`midpoint_flux_mismatch` at the run's `max_relative_rebase` plus receipt half-width) are recorded; this
is a midpoint approximation, not a certified time-integral moment enclosure,
and a moving cut with zero tangential velocity on the face (for example `y >= x
sin(t)` on `x in [1, 2], y in [-1, 1], |t| <= 1/2, omega = (0, -1, 0)`) leaves
flux matched while shifting the flux-weighted `y` centre from `0.5` to about
`0.401`. On an isolated 160- and 320-cell cosine-wave chain (measured on Stage 1
build r1, not repeated), the observed order was `1.7051` (`N=160 -> 320`,
`L2 = 0.095%`). Full two-step continue-or-reopen, live interval comparison,
fallback volume shares, `normal_polynomial` moments, `run_fresh_interval.py`
CLI plumbing and swept-polytope overlap remain deferred; no coupled interval,
timing, production or scientific acceptance claim follows.

The opt-in method `conservative-plm-gl3` uses the same reconstruction and
receipt volumes. For a moving cut on a fixed voxel wall it samples the
clipped area at three Gauss–Legendre times. A stationary cut needs only the
midpoint. The integrated flux weights both the face position and the time
used to rotate that position back to the start. The estimated flux does
not replace the recorded transfer volume. A cut that enters or leaves a
face during the step bends its flow in time, and three times can then miss
it. The run's `max_relative_rebase` says how far two calculations of the same
volume may differ (0.1% in the standard cases). An estimate further than that
beyond the receipt bounds is taken again over 4, then 16, equal parts of the
step. A face that still
disagrees falls back to first order and is counted as
`midpoint_flux_mismatch` or `midpoint_empty`. Agreement in volume doesn't
bound the error in the face position.

The opt-in method `conservative-plm-gl3-mi` also covers a moving interface between
two cells of the same plate, with flow in one direction. Both cells must share the
same interval, layer and voxel. The interface must be a `moving-ray-edge`. Atlas
samples the crossing in the interface's own moving coordinates, at the same three
times and with the same 1, 4 and 16 parts. `disk_annular_moments_scalar` supplies the
area moments in 80-digit `Decimal`. The rock's motion relative to the interface sets
the weight of each sample. Each sampled crossing is then rotated back by the donor
plate's own motion, and those start positions are averaged with the same weights.
The recorded displacement is the full distance from mean start to mean crossing. These
estimates are labelled `gl3-moving-interface-v1`. The usual check that the crossing
lies inside the face doesn't apply, because a moving interface has no single
stationary outline. The receipt still sets the volume, and agreement in volume
doesn't bound the error in either position.

For a nonuniform heat field this method rounds outgoing heat density (or
specific enthalpy when component masses are present) to binary64 where
representable. Transit cells send every field at one volume mixture in the
single transit loop and round `H / V` when uniform temperature does not hold.
A neighbour used only for a slope keeps its exact value. The local signed balance includes the initial or mixing error and the
end error. The absolute allowance charges their magnitudes separately, plus the
binary stock error, so opposite errors cannot cancel. When component masses and
`enthalpy_j` are both supplied, `conservative-plm-gl3` limits mass, tracers and
material quadrature in a first pass without `enthalpy_j` (fixing exact moved
face mass `M_f`), then reconstructs and limits specific enthalpy `h = H / M` in
a second pass with `M_f`-weighted recentering at `V_rem = 0`, `M_f` donor
remainder bounds, and face enthalpy `H_f = M_f * (h_i + theta_h * dh_f)`. Under
uniform constant specific heat and a shared reference temperature, uniform
`h = h_0` is preserved across density jumps and `B = 1` boundaries (skipping
heat rounding globally when exact cross-multiplied `H_j * M_r == H_r * M_j`
holds; final binary64 end-concentration projection and transfer shortening
leave at most `O(2^-52 * h_0)`). Where `enthalpy_j` previously set the
tightest shared limit, removing it from the first pass lets mass, tracers and
material quadrature take larger second-order corrections while still satisfying
their own bounds and the dual-measure audit. Without component masses, the
original single-pass volumetric heat limiter applies unchanged.

The saved owner identifies the method on every reopen, including an
overlapping reader. Existing `conservative-plm` owners retain
midpoint geometry, half displacement and end-only rounding. The ordinary
launcher still creates `implicit-upwind` roots.

### When physical ordering leaves a choice

Two transfers can satisfy every cell balance yet move material along different
edges. Where physical keys cannot order the free choices, the solver examines
the remaining capacity on each edge. A cycle that can change the flow gives
a second solution. Traversing one edge out and back makes no change.

[Spatial closure](../../src/atlas_tectonics/integration/coupling/spatial_ale.py#L262)
requires a unique feasible circulation on this fallback. For the
[minimum-L1 calculation](../../src/atlas_tectonics/integration/geometry/dual_geometry.py#L246)
only equally optimal alternatives matter. The solver uses the final dual
potentials to restrict the search to edges that can change without raising
the objective. An ambiguous fallback stops before graph issue. The ordinary
physically ordered route keeps its existing selection.

The [ordered fork](../../tests/integration/geometry/test_closure_uniqueness_and_dual_measure.py)
starts with volumes (2, 1, 1). The donor must end at one and either
receiver can take the entire spare unit. Every split costs zero. Swapping
the receivers' physical ranks swaps the selected recipient. Reversing the
input lists preserves the choice. Requiring uniqueness on the same
expanded minimum-cost problem rejects it. With two units of mass at
the donor, the selected recipient gains one and ends at density 0.5.
The other receives none.

The same solve carries material quadrature B alongside mass q. Geometric
volume G gives physical density q/G. For positive q, G and B the relative
difference of q/B from q/G is (G − B)/B. The synthetic starting ratios
B/G of 1.00999 and 0.99002 approach opposite ends of the 1% allowance.
The audit accepts the separate prior, rebase, input, output and contraction
comparisons. With exact positive upwinding and geometric conservation,
each positive end volume mixes the starting ratios with nonnegative
weights summing to one. The numerical audit includes projection accounts.
A constructed change from G = 1 to 1000/1001 at B = 1.01 passes the
rebase allowance but fails the input limit. Zero G with nonzero B also
fails locally.

In the two stored dev319 intervals, joining end stocks by cell ID gave
B = G exactly on all 926 and 1,222 positive-volume exterior cells
respectively. All eight collar cells in each interval had (B − G)/G
near −1.11e-16. The 18 disappearing cells in interval two had zero end
volume and zero B, so they contribute no ratio. The stored minimum
objectives were zero and 2.871e-40 m³. The records omit the algebraic
port rows and final dual potentials. They cannot establish uniqueness
of either stored selection or supply a complete fixed-start witness.
Where minimum-cost flows tie, the chain result can therefore depend on
physical cell rank, an open limitation until uniqueness is assessed for
each interval.

Exact checks show that minimum-L1 geometry closure can have
positive-dimensional ties across equally optimal positive
geometric-conservation (GCL) closures (demonstrated synthetically on the
ordered fork and related fixtures), broken deterministically by physical rank
(including `chart` and geometry ordering). Swapping physical rank or
`chart` order on constructed sister cells shifts the selected recipient,
which demonstrates ordering sensitivity only rather than a physical misroute
on a saved interval. Equal physical keys can trigger the fallback route,
which refuses only when the residual test finds a flow-changing optimal
cycle; ordinary out-and-back pairs on a single edge do not suffice.
`dual_measures.transport_audit` checks local and total discrepancy and L1
contraction of B − G (which holds for every exact positive GCL closure), so
passing contraction establishes neither routing uniqueness nor physical
destination.

On the two saved fixed regional interval problems inspected (IV1 and IV2),
each contains one tied group of residual cycles. Because the face flows are
nonnegative, summing the exact solver interval widths across the face edges
in the tied group (not all of which can move independently) gives
conservative upper bounds on the summed absolute face-flow change between
equally optimal solutions of `< 7e-17 m³` in IV1 (946 face edges carrying
about 328.5 m³) and `< 4e-16 m³` in IV2 (1,193 face edges carrying about
326.4 m³). The 17 start-volume entries in the IV2 tied group are expanded
arcs rather than full start stocks. Under the solver's physical base key,
neither interval has active or free sister cells sharing a `shape_key` (all
552 duplicated keys in IV2 are inactive pairs with distinct `chart` values).
These bounds apply strictly to those two fixed problems—wider face bounds
would allow larger redistribution—and imply no physical-destination,
relative-accuracy, or global tie-policy claim.

#### Keeping exact numbers short from one interval to the next

Chosen volumes start the next interval, so long fractions in the certified
ranges used to make every later interval longer. Four values are now rounded to a power
of two. For the first three it is 2^-128 of the range's own width or less
(`wall_measures._own_step`):

- **Measured face and interface ranges, with their moments,** are rounded
  outwards as they are recorded (`_outward_own`). The rounded range contains
  the measured one. An exact range stays exact, rounding is skipped if it
  would push the range past the requested width, and a near-zero end
  (`0 < low < step`, or symmetrically `-step < high < 0`) stays unshortened so
  no nonzero end rounds to zero or flips sign.
- **The volume error carried to the next interval** (true volume minus chosen
  volume) is rounded outwards too.
- **A carried start volume** is rounded down before the solver aims for it,
  unless it is so small that rounding could move it by more than 2^-64 of
  itself. Rounding down means a cell that could empty still can. The recorded
  objective is measured from this rounded start, and each cell's recorded rebase from the
  exact one.
- **A cell's proven minimum volume** is rounded down by at most 2^-128 of itself.

The choice itself, its balances and its tie rule don't change. Material stocks
follow, because each is an end volume times a double. Finite stocks, and cells
on the older `_close_record` route, carry an exact volume into the next
interval, so shares of a tie can still add digits to those.

The running rounding accounts add up what each interval's transport moved between
a finite stock and a cell. Each moved amount is booked rounded to
a power-of-two step of at most 2^-128 of itself (`spatial_transport._short`). The
same rounded amount leaves one cell and enters the other, and the accounts take up
the difference, so every balance stays exact. New cell contents don't depend on it.
The direction protects the check that transport never moves material further from
its geometry, which has no tolerance:

- **`implicit-upwind`:** most amounts go to the nearest step. Material volume goes up
  if the donor's concentration is at least 1 and down if it is below.
- **`conservative-plm`, `conservative-plm-gl3` and `conservative-plm-gl3-mi`:** the new
  contents are worked out from the exact amounts first. Each booked amount then goes up if the receiver's
  residual is at least the donor's, and down if not. That never lowers the sum of the
  residuals' sizes, so a step that passed the check still passes.

The net rounding left in each cell counts towards the field's allowed projection
error, so an allowance of exactly zero can refuse a step whose amounts need rounding.

#### Order-independent tie resolution on the optimal face

When physical ordering succeeds (`problem is not None` in `select_geometry` or
`ordered is not None` in `_close_record`), the solver now applies a secondary
preference and an exact symmetric tie-breaker instead of relying on traversal
or `chart` order:

1. **Undecided zero-lower-bound ends.** Non-port cells whose end enclosure has
   `lo_end == 0 < hi_end` and is locally reachable receive a `+1` Stage-1 cost
   on the end edge. When preferred starts are supplied, start deviation arcs
   receive `±3` so that the starts-only minimum-L1 objective strictly dominates
   on any simple cycle (`objective_m3` remains starts-only). Minimising these
   ends is a numerical preference, not proof that the true volume is zero;
   cells that still end positive with `lo_end == 0` are counted in
   `tie_resolution['positive_subset_uncertain_count']` and their widest end
   interval in `max_positive_subset_uncertain_width_m3` (attached with
   preferred starts).
2. **Exact lexicographic Chebyshev minimax sharing.** Stage 1 returns final
   dual potentials keyed by node ID and lifts merged twins back to original
   uncollapsed edge order before Stage 2. `_resolve_tied_circulation` freezes
   cross-SCC edges on the optimal face (sufficient-only), zeroes strictly
   isolated zero-volume components (Tier 0), splits slack cells into one `OUT`
   node, and resolves physical face streams (Tier 1) followed by remaining free
   start edges (Tier 2). A single unconstrained edge uses its midpoint; an
   all-objective single balance reuses `collar_geometry._partition`; coupled
   islands compute exact implied bounds `[L_e, U_e]` once per tier and run
   Newton/Dinkelbach cut-peeling with preserved `(mid, half)` until every free
   edge is fixed by balances. Sharing equally in proportion to each edge's
   admissible range is a neutral choice where geometry cannot decide, not
   evidence of the true physical flow.
3. **Unordered fallback unchanged.** When physical ordering fails
   (`problem is None`), neither undecided-end preference nor minimax sharing
   runs; the unique unordered fallback keeps refusing ambiguous circulations,
   and its graph metadata omits minimax and undecided-end wording.
4. **Transport ordering.** `PreparedSpatialTransport` calls
   `_physical_cell_keys(..., include_chart=False)` so retrieval `chart` tokens
   never order the solve. When chart-free keys collide, only colliding cells
   are refined uniformly with exact `(start, end, sorted inflows, sorted
   outflows)` (singletons use `()`); residual ties and `None` keys still fall
   back to `_equivariant_gmres`. Material fields and neighbour identities are
   absent from that secondary key.

The existing `dual_measures.transport_audit` bounds and implicit-transport
properties are unchanged; exact swept-face remap versus implicit diffusion
remains separate (methodological context: Vaccaro & Lipnikov, *Swept-face
remap*, <https://doi.org/10.1137/22M1518359>, not Atlas validation).

### Assign new material when several ridges supply one plate

A plate gains the part of its current footprint outside its own transported
starting footprint. All supplying ridges share that same complement. Counting
the whole gain for each ridge would debit several stocks for the same rock.

Atlas groups the plate's triangular fans by supplying edge or moving ridge
vertex. A moving vertex cannot belong to two ridges. Oppositely directed
interior edges cancel within each group. In the plate frame, every remaining
edge away from that group's ridge must stay fixed. The ridge itself may
expand the group or slide along it. The residual fans may shrink or slide,
so they cannot add volume.

For a moving edge the two rays must share a rigid turn about the common axis,
including prior rotations. A pole can follow either turn. The outward normal
is the second ray crossed with the first. Its dot product with the relative
velocity at each endpoint keeps its sign under that rotation. Each point of
the minor arc is a positive combination of the two directions, so these
endpoint signs bound the entire arc throughout the interval. Apart from
boundaries and tangencies of zero volume, new material in a group therefore
crosses its own ridge exactly once.

Separated branches between the same two plates can meet at a stationary
pole. Atlas refuses ambiguous moving ridge junctions, including unresolved
ridge–transform offsets, single-face bridges between moving ridges, groups
mixing ridge and moving trench edges, and unproved residual motion.
Standalone multi-ridge birth queries name the supplying boundary. Only the
affected birth rows use a new save key, so earlier duplicated rows cannot
supply a resumed partition. Workers receive the same selected fans as the
serial calculation.

### Order moving-face and interface proofs by their geometry

When single moving cuts, fixed walls, opposite cuts and paired cuts fail to
prove zero area, the query tries a common rotation axis before the radial cap.
It tests the signed projection of each generator onto a rigid normal with a
different starting phase, or the signed triple product with two moving cut
rays. Nested snapshots contribute their accumulated phases. Any tilt away
from the common axis rules out this calculation.

The query uses rational alternating series to bound the cosine and the sine
divided by its argument at both ends of the interval. A bound M on the
absolute second derivative adds at most M times the squared duration divided
by eight to the larger endpoint bound. Both generators must be nonpositive,
with at least one strictly negative throughout. Under these conditions the retained
face contains at most a line. An inconclusive bound leaves later proofs and
integration available. This applies in every interval, including the first.

After certifying a finite chart, the interface query reuses both whole-interval
ray boxes. It bounds each wall projection over the arc between unit rays,
including a possible interior minimum, then over the shell radii. A lower
bound strictly above the wall limit proves zero in both directions, even
with additional cuts. This includes origin walls when the inner radius is
positive. Tangency or an uncertain bound leaves the usual integrator in
place. The query charges work for each wall it examines. Interface save
contract v2 retires v1 results from live reuse.

After the offset-wall check declines, the query tests for opposite signed
copies of a moving cut. Together they confine the face to the cut plane.
The proof requires coaxial rotations and two cut rays with different
absolute projections onto the axis after normalisation. A face generator
with a transverse component rotating at a different rate from the plane
can lie in it only at isolated instants. At other times the face meets
the plane in at most a line, so both directed swept volumes are zero.
The test requires an `interface-exclusion-paths` reservation. It releases
that reservation before charging 256 work units for a proof or continuing
to integration on a miss. The scheduler counts a proof as a shortcut.

The [single-cut fallback](../../src/atlas_tectonics/integration/geometry/interface_exclusion.py)
can also exclude a face using a rigid cutting plane with a phase offset or
a plane spanned by two rays turning about the same axis. It bounds both
generators against one signed half-space throughout the interval. With
both outside or on its boundary and at least one strictly outside throughout,
the allowed part of the cone has zero area. A missed proof leaves the
ordinary calculation available. The [projection bound](../../../docs/SYSTEMS_REFERENCE.md#when-geometry-can-rule-out-a-transfer)
explains why matching signs at the two endpoints would be insufficient.

Interface save contract v4 supersedes v3 individual contact saves. Enclosure
and interval solution contracts v2 supersede v1, so upgrading during an
interval repeats those stages even for one ridge. Matching v1 endpoint
volume queries remain reusable.

The later [moving-moment prototype](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#order-moving-moment-and-zero-proofs-by-their-exact-geometry)
orders active edges, clipping planes and cone-proof candidates by their exact
constraint numbers and signs. Fixed planes, rotating normals, snapshot rotations
and fan-adjacent ray paths keep their stored physical meaning. Names and caller
traversal do not choose the arithmetic or proof search order. The prepared order
is shared by the moving-face and interface calculations; existing directed
streams, tolerances, enclosure requirements and resource ceilings remain.

Changing that order can change the last digits of swept-volume bounds and which
zero certificates are found within the same cap. A lost zero proof takes the
existing bounded route; a gained proof does not establish wider accuracy.
Retained component qualification and one isolated eight-step diagnostic completion
do not supply the outstanding stored-result sizing, lost/gained-proof counts,
selected large-scale proof coverage, joined/restart or scientific acceptance.
Per-call key cost and any runtime saving remain unmeasured.

The cone and plane proofs first check signs in floating point. Each rotated
normal or cone edge is computed once, with a bound on its total rounding error.
A group whose projection is certainly on the wrong side is dropped. Projections
too close to zero, and vectors outside 2^-450 to 2^450, go to the exact
enclosure, which also supplies every accepted proof.

At the root of an endpoint volume query, the cone proof can pass the voxel
vertices and the ordered rigid planes to the later plane proof. Each item
needs its own temporary reservation. A failed booking leaves the original
calculation in place. A successful booking can reduce headroom for other
proofs until the root tests finish. The plane proof skips 128 work units
for retained vertices and 64 per literal it would have visited for retained
planes. Nothing carries into clipping, subdivision or another query.

Several geometric steps remember work they would otherwise repeat, without
changing any bound or work charge. A component volume query retains point poses
for its own lifetime and charges the work a repeat would spend, excluding work
for rays already retained by that query. Components of the same support also
share each cutting plane's motion path, including the finding that a plane has
none. The path is kept only when the budget has room; otherwise it is worked out
again. Matching the shared boundary of two components in contact also reuses the
exact planes already found for that support, until another support is asked about.
When a plane certificate raises the series
order for the same vertex, endpoint and plane, the projection bound resumes the
cosine and sinc partial sums where the lower order stopped and keeps the dot and
cross products; the skipped terms are still charged at the same rate. One
partition remembers the ordered identity of each fan edge, reusing it only when
both ray records are the identical objects. Bernstein range bounds for a rotating
normal compute the interval's basis weights once per degree and apply them to
every coefficient, and a range scale multiplies by the factor directly. Truncated
moving-face jet products with only one nonzero coefficient on either side skip
pairs that are exactly zero, making the same two directed additions per result
coefficient. One spatial pressure correction rotates each voxel and the owned box
back into the pose frame once for a given radius, erosion and certified axis, and
reuses that box on every wall, since it does not depend on the wall's rays; the
box is keyed by the cell's bounds, origin, basis and the pose values. Rotation
results can also be shared by the jobs of one worker process: exact rotations
replay their work charges on a hit, and jet columns built on them are reused for
the two interval classes whose point and product read no budget. The lookup comes
before the exact rotation is converted to decimal bounds, so a stored result
costs no conversion. With GMP, the rotation series finds its number of terms first, then
builds them as whole numbers over shared denominators and reduces once at the end. Its
temporary memory is booked once, from a proved limit on the size of every term.
A conversion rounds the lower end only down and the upper
end only up. At the precision used for moving walls, each new rotated range is also
rounded outward to a short binary fraction. Each end moves by less than `2^-64` of the
error the rotation series already allows on that side. The length of the numbers then
depends on their size and no longer grows with every turn, although the range itself
still widens. A single exact value is never rounded. This can move a stored bound very
slightly, or send a test that was that close to zero to its next route. Every range
still contains the true value.
These process tables share one `256 MiB` cap and drop the least recently used entries first. Moving-interface evaluation keeps world-normal
construction and `t = 0` reduced-line admission in the original literal order,
while deferring pure chart-line projections and flow lines until a clipping or
incidence step needs them, and reuses per-pass incidence checks, active-edge
rearrangements and empty plane-factor lookups. Plain `_Jets` construction
settles plainness once while budgeted rational convolution and subclassed or
custom interval algebras keep the general dispatch; plain outward-rounded
`Decimal` jet addition, negation, subtraction, scaling and division operate
directly on the interval endpoints without intermediate wrappers, and
moving-face clipping skips zero-coefficient multiplications and ranks active
edges by precomputed geometric order for plain jets. Circular disk-moment loops
tighten rectangle-tagged coordinates in place without list churn and accumulate
line and arc moments directly. Apart from that rounding, each result, enclosure and
refusal is the same as before.

For leaves starting at $t = 0$, carried or snapshot-rotated constraints whose
initial pose returns an irrational trigonometric enclosure instead of exact
rationals inspect their exact authored `SO(3)` ray-pose histories through
`_rays_at_zero` and `_canonical_ray_turns`. Canonicalisation drops zero turns,
merges adjacent collinear turns (cancelling exact inverses) and strips only a
leading prefix collinear with the unrotated ray direction without reordering
noncommuting rotations. Using `_face_box0()` cross-bound certification to prove
the two interface rays span a nonzero face normal at $t = 0$ (`_face_rays`, with
failed lookups cached via `_UNCOMPUTED`), `_coincident_start` admits
homogeneous single-rate cuts whose two rays pair 1-to-1 with both face rays
(`_coincident_cut_scale`, `_ray_pose_ratio`) into the regularised
$(n - \text{scale}\cdot N)/t$ chart line without approximating trigonometric
poses, and `exact_start_zero` certifies exact $f(0) = 0$ coincidence or shared
boundary-ray incidence (with `_cross_bounds` verifying nondegeneracy) in
deterministic `ordered_rank` active-edge order. Once $f(0) = 0$ is proved, the
existing $[0, w]$ derivative enclosure and intersected midpoint Taylor slope
decide strictly monotone departure signs and return unresolved or tiny
near-parallel perturbations cleanly to bisection; focused unit checks,
three-engine parity comparisons across the native, compiled-limb and `Decimal`
routes, and contact replays establish exact rational enclosure containment,
deterministic ordering and clean `WorkBudget` release. At an authored chart
corner, `_corner_start_zero` decides $n\cdot x(0) = d$ for a cut or voxel plane
exactly, as $\alpha\sqrt{S} + \beta = d\sqrt{ST}$ in rationals by sign checks and
squaring, and a midpoint slope that straddles zero still bounds the leaf by the
same Taylor model's range, so constant residuals settle in one leaf. A residual
identically zero along a symmetry axis, or touching zero at an interior extremum,
still bisects.

Three limits were found when both directions of flow through a moving face are
enclosed in one step. A contact that opens and closes inside the step can get a
lower bound of zero if the split limit is reached first. In the tested cases
with a known volume, the bounds still contained it, but the requested width was
not met. Separately, a check before any splitting refuses a face on inability to
certify one radial chart over the step, with an error asking for a shorter time
step. On the tested contacts whose flow reverses on the symmetric line $u = v$,
the split at the event did not run, and the step was halved at its midpoint
instead.

The driver resolves any required compiled backend before the first physical
evaluation. When both directed bounds are points, it returns them without
allocating Taylor scratch or a native leaf arena. Otherwise the first Taylor
leaf reuses that physical result, even when its width already meets the target.
The live reservations therefore overlap differently. Tight budgets can admit
contacts that previously needed space for unused or simultaneous work.

An external compiled leaf route in `_private/integration/geometry/`
(`compiled_leaf_limbs.py` and `compiled_leaf_jets.py`) accelerates moving-interface
leaf arithmetic behind the single `moving_interface_moments.integrate` driver via
its `_compiled_leaf_factory` module switch (`None` on plain module import, enabled
by default for interval producers and eligible moving-interface worker sessions), while
keeping geometry setup, exact $t = 0$ rational closures, certified event splitting,
`WorkBudget` charges, fallback recursion, and exact `Decimal` / `_Jets` parity in
the core driver. When installed, `make_leaf_evaluator` returns `(eval_leaf,
enclose_leaf)` to replace only the per-leaf jet evaluation and interval enclosure
work inside `leaf()`, accelerating five leaf-interior operation groups over fixed
`11`-element little-endian base-$10^9$ `int64` limb vectors (`PREC = 80` digits
across `[ETINY, EMAX] = [-1000078, 999999]`, `EMIN = -999999`, directed
`ROUND_FLOOR`/`ROUND_CEILING` rounding, sticky-bit outward tie rounding in
`_finish_sticky_n`, and Knuth Algorithm D division): scalar/interval primitives
(`_iszero`, `_rec_eq`, `cmp`, `add_interval`, `sub_interval`, `neg_interval`,
`mul_interval`, `div_interval`), jet vector arithmetic (`_jet_is_zero`,
`_zero_jet`, `_copy_jet`, `jet_add`, `jet_sub`, `jet_neg`, `jet_mul`,
`jet_div`, `jet_scale_pair`), Taylor square-root tails (`_jet_sqrt_tail`), and
the batched rotated-jet transform (`rotated_limb_jets_kernel` with a bounded
`256 MiB` `_ROTATION_TABLE` cache, emptied when the joined heat solve starts). Fixed `int64[11]` arrays represent directed
`[lo, hi]` intervals without per-operand Python `Decimal` boxing inside Numba,
while unsupported inputs, non-finite values, exponents outside range, straddling
predicates, or unsupported `k = 1..12` square-root tails signal a clean per-leaf
fallback to `Decimal` / `_Jets` (no speculative host pre-conversion when an
operand overflows or falls outside the limb range).

Cache generation, provenance, and runtime activation stay separate:
build/qualification uses `prewarm_cache()`, `verify_cache_dir()`, and
`_self_test()` to populate `<cache_root>/<cache_key>` outside pinned/hashed
package trees and seal `.nbi`/`.nbc` `artifact_sha256` digests in
`cache-provenance.json`; producer setup (`_compiled_leaf_jets_route()`) and
eligible moving-interface sessions (`BatchParallelSession` with `kind == 'interface'`,
`InterfaceParallelSession`) use `ensure_warm_cache()` over the shared user cache root
(`default_cache_root()`) to warm a missing generation once per key in a clean
subprocess and activate `J-3` by default unless `ATLAS_J3_COMPILED_CACHE` is set
to `'off'`, `'0'`, or `'disabled'`. `BatchParallelSession` selects the immutable
cache generation once (`_select_leaf_cache_once()`), `worker_bootstrap.clean_child_env()`
strips ambient `NUMBA_*`/`ATLAS_J3_*` and forwards only explicit verified cache
variables into moving-interface workers (and already-configured or installed
cache generations into moving-face wall workers; pressure-wall and component-volume
workers never load it), and `compiled_leaf_jets.install()` validates only the cheap path, key, and `.nbi`/`.nbc`
load boundary via `cache_load_only()` before locking via `disable_compile()` — without
runtime file hashing, directory walks, or `_self_test()`. By owner decision, the
compiled generation is outside the run's source binding and is not re-verified after
build. If worker installation fails, `_compiled_leaf_factory` is cleared to
`None`, the worker reports a stable path-free fallback code (such as
`'unavailable:cache_miss'`) as `leaf_route` in `_resource_report`, and
`BatchParallelSession` records `row['leaf_route']` and increments
`stats['leaf_route_fallback']`.

Moving-face exterior wall integration (`moving_face_moments.integrate`) reuses
the same compiled base-$10^9$ limb evaluator (`compiled_leaf_jets.make_face_leaf_evaluator`
and `compiled_leaf_limbs`) through `moving_face_moments._compiled_leaf_factory`.
The factory is built lazily on the first non-exact leaf and bypassed for
`moments_only`, polynomial, and passive routes so stationary or exact leaves
avoid setup overhead. Rare `shared_rotation` and `rigid_intersection` predicates
bridge back to exact `Decimal` arithmetic. In wall workers,
`dispatch._installed_leaf_cache()` only forwards an already-configured or
installed cache generation in load-only mode without warming a new cache; if the
cache is absent, incomplete, or fails installation, the worker clears
`_compiled_leaf_factory` and falls back to pure `Decimal`.

When this route cuts a wall shape, it first works out only orders 0 and 1 of each
corner's series, because those settle which side of the line the corner is on. It
fills in the higher orders only when a later step reads them, such as finding a
crossing point. It values the last corner of each shape once, unless that used the
shared-rotation helper. The helper counts work on every call, and a second call can
give a wider value, so that corner is valued again.

To divide one range by another, the route uses the signs to pick the two pairs of
ends that give the smallest and largest answers, rounding the first down and the
second up (two singleton ranges still take two divisions even when the numerator
is zero). Otherwise, if an end of the range being divided is zero, it tries all
four pairs, which keeps the sign of a zero answer.

On the GMP wall-leaf clipping path (`exact_gmp._Chain2`), `clip` clears the
cutting line once from `Fraction` numerators and denominators onto `mpz`
coefficients over their least common positive denominator, evaluates each
vertex sign as an integer numerator and denominator while tracking `has_neg` and
`has_pos` (keeping an all-zero polygon intact), checks opposite signs without
multiplying signed numerators, forms crossing weights directly as
`mpq(na*db, na*db - nb*da)`, and drops every new native intermediate if
`_retain` refuses. `integral` accumulates unscaled triangle terms and divides
by `6` once after the loop. Accounting leases, `_Res` identity on no-op clips,
vertex order, and deduplication stay unchanged. In one matched pair on 5,058
moving-face walls (112 sampled supports), the results digest and booked memory
were unchanged (`2,195,867,408` B peak, `0` B left), with 0.531 s less CPU
(-3.4%, 15.562 -> 15.031 s) and 0.497 s less elapsed (-3.2%, 15.623 ->
15.126 s); that difference is smaller than run-to-run variation between
separate runs and is not added to other savings.

On the empty-cone certificate path (`cone_zero.certificate`), triple setup
delegates all-`Fraction` determinant and adjugate generation to
`exact_gmp._triple_generators` whenever the GMP backend is resident and `_dot`
and `_cross` are unpatched. After checking the `CEILING_BITS` bound, it clears
each normal once onto native `mpz` integers over its positive least common
denominator, computes the determinant and first generator, returns
`(Fraction(0), None)` immediately for coplanar triples, and otherwise converts
the determinant and nine generator entries back to canonical Python-`int`
`Fraction` values through `reduced_fraction` (`_exact`). For nonzero triples,
`_rotation_frame` computes the float rotation vector and Horner coefficients
once lazily per `theta` group and passes them into the unrolled `_rotated`
calls, while `_near` converts rational coordinates directly with
`numerator/denominator` against hoisted `2**-450` and `2**450` limits. Every
`G.V._work` lease, `arena.work(128)`, and `BoundsMemo` entry is unchanged. In
one instrumented A-then-B pair on 729 saved end volumes on `dev682` (includes
certificate hashing; `dev683`-`dev685` touch disjoint functions), the results
and certificate digests, aggregate `work_units` (`5,824,192`), peak booked
memory (`5,295,423` B), refusals (`0`), and leftover bookings (`0`) matched
exactly, with CPU time `3.188 -> 2.625 s` (-17.7%) and elapsed time
`3.182 -> 2.627 s` (-17.4%), and sampled guard peaks `135.3 -> 135.0 MB`
(`129.0 -> 128.8 MiB`); no repeatability, per-request work, or whole-interval
saving is claimed.

On the exact pose-rotation path (`wall_measures._rotated_normal`), the Taylor
loop evaluates in `gmpy2.mpq` via `_exact_runtime.selected()` when the GMP
backend is resident, `normal` and `omega` are 3-tuples of strict `int` or
`Fraction` values, `middle` and `half` are strict `Fraction` values, and
`level` is a non-negative `int` (leaving the `Fraction` fallback intact for
`ATLAS_EXACT_ARITHMETIC=python` and all other inputs). Zero-derivative early
returns, `order == 0` `int` versus `Fraction` bit-width accounting and element
types, `arena.work(64)`, and `i03-physical-volume` budget leases stay exact,
and nonzero outputs convert back through `reduced_fraction`. In one A-then-B
pair on 729 saved end volumes (`112` supports), digests, work, and booked
memory matched exactly (`2.703 -> 2.438 s` CPU, `2.702 -> 2.426 s` elapsed);
because that single-pair difference includes run-to-run variation and exceeds
the function's `6.3%` share in the `dev682` end-volume profile, `9.8%` is not
claimed as the stable saving, and nothing is claimed for compiled walls (which
do not call `_rotated_normal`), contacts (not run), or whole intervals.

In `differential_geometry.py`, `_corotating_plane_pair_zero_volume` and
`_common_ray_cone_zero_volume` run collinearity tests, cross products, dot
bounds, and determinant bounds on cleared integers via `exterior_mesh._cleared`
and reduce to rationals only when producing outputs.
`_common_ray_cone_zero_volume` reuses read-only `shared.planes` decoded keys
supplied by `_component_zero_proofs` and memoizes `canonical` prior-phase sums
(`prior_theta`), cleared interval boxes (`int_boxes`), and `edge_normals`,
while `_corotating_plane_pair_zero_volume` caches cleared entry crosses
(`crosses`). On `729` saved end volumes (`112` supports) in one A-then-B pair
on `dev686`, digests, aggregate work (`5,824,192`), and booked peak
(`5,295,423 B`) matched (`3.453 -> 2.297 s` CPU, `3.474 -> 2.310 s` elapsed),
with sampled guard peaks `134.4 -> 135.1 MB` (`128.2 -> 128.8 MiB`). Because
the baseline pass was unusually slow compared with `2.625-2.703 s` earlier and
the two functions were `179/1,119` (`16%`, `~0.43 s`) of the `dev682` end-volume
profile, `33%` is not claimed as the stable saving; `crosses`, `int_boxes`,
`edge_normals`, and `prior_theta` remain unbooked, aggregate work does not
prove per-request equality, and composition with `dev689` `_rotated_normal` or
whole intervals was not measured.

### Refine only the geometric bounds that need it

[Plan19](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan19/README.md) uses tighter bounds and an
alternate quadrature axis in supported cases, preserving directed enclosures,
resource refusals and ownership. Its comparisons are component results with
memory trade-offs, not full-interval measurements.

### Save diagnostic operands without changing their logical identity

[Plan20](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan20/README.md) stores bounded, lossless
captures while preserving raw-byte identity and supporting existing gzip records.
Its measurements and prepared-entry checks have narrower scope than full prepared
execution. The [combined selection](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/combined-runtime-r1/README.md)
records capture reservation and entry wiring; fold and installed delivery remain
separate. Historical captures and checkpoints are not silently rebound.

The optional [heat finish recorder](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#keep-the-heat-finish-inputs-for-diagnostic-replay)
keeps the original incidence values and order supplied by the finish inputs.
The geometry constructors establish the signs. Replay validates the saved inputs
before comparing the result with stored enthalpy and temperature.

### Read only the carried-start fields a spatial operation needs

[Plan21](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan21/README.md) selects lazy field reads
with bounded whole-row fallback, preserving the original physical values,
refusals and resource contracts. Component comparisons do not establish final
source parity or whole-interval performance.

### Keep read ownership and incomplete diagnostics correct

[S1A](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan30/s1a/README.md) owns reader-handle lifetime;
[Tier1](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan31/tier1/README.md) preserves incomplete
query classifications. The [combined gate](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan22/gate/README.md)
passed within its declared S3/L3/S1A scope and rejects missing test coverage or
failed child exits. It does not qualify the final private generation or authorise
an interval. [Plan21](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan21/README.md) records the
selected B route, the inherited SQLite text-length limitation and the uncertain,
not-enabled A1 result.

### Check identity at publication and worker boundaries

Record producers share canonical JSON encoding and hashing where their byte
contracts agree. A framed identity hashes its record and then a zero-byte
separator before each payload. Column loads update their unframed buffers in
order. The W04 record hashes its JSON concatenated with the single payload.
Array-bearing ports and the spherical network use the same ordered descriptors
and C-order payload bytes. The heat worker reaches clone selection with its
standalone encoder, then loads the selected package.

The separate [rigid-support identity rule](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#keep-funding-out-of-rigid-support-identifiers)
keeps funding as provenance while omitting it from the wall support hash.
The grid cells and trajectory still define that identifier. This leaves the spatial
owner's different recipe and mesh ordering unchanged. Earlier small-collar
controls contained no wall rows and used one funding per chain; full-chain and
mixed-funding cache coverage remain open.

An adopted interface member reuses the result receipt's proof of canonical encoding
and request when its immutable request token matches the funded claim. The claim
still decodes the payload for its work, result-shape and certificate checks. Other
sessions, and a receipt that fails the staging check, take the full validation.
Each side of the worker hop checks what crosses it once. A worker checks the inputs
it reads from disk on arrival, and the parent hashes each result where it arrives.
The parent does not hash again the inputs it has held since launch, the worker does
not repeat the parent's carry check, a one-job worker decodes its binding once, and
a request is compared through the token encoded at dispatch.

The [working snapshot](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#keep-the-loaded-heat-inventory-independent-of-recognised-home-paths) maps recognised package and interpreter path constants into their own relative namespaces when constructing the loaded heat inventory. File opening still uses the original constants; unknown absolute paths keep their spelling. Controlled two-home imports agree on the inventory. This affects loaded identities, and supplies no new physical or whole-chain result.

[Plan39](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan39/README.md) sets the selected Release
policy's publication, source-lifetime and worker-identity checks. Release remains
non-default; dependency promotion, runner/fold/desktop wiring, measured peaks and
packaged parity remain outstanding. The policy changes neither the physical model
nor its numerical tolerances.

### Request a full fresh reader proof

Set `"full_core": true` in the pinned chain configuration for independent
workflow proof. Direct callers pass `--full-core` at launch and finalisation
or once with the optional `--commit-interval` supervisor. Both routes run
the proof in a guarded child process.
Keep that choice on restart. The producer's `open_proofs` option is separate.

By default all profiles, including non-diagnostic runs, use a sequential
records-only reader for Root and for intervals with producer widths.
A new overlap configuration schedules overlapping work only with full proof
enabled. A direct `--overlap-spec` launch requires `--full-core`. An old
completed overlap pair can still finalise with its gate pin.

Older intervals without widths reopen to recover them and evaluate the gate.
This uses `open_proofs=False` and streams widths with `prove=False`. A
`reader_core: widths` receipt is valid only for such an interval without
`--full-core`, `--overlap-gate-sha256` or `--review`. A historical full
receipt still works there. Explicit proof and review require `reader_core: full`.

The full reader prepares plans and funding, restores the saved owner and
opens the pending head with proofs enabled. It records identities and widths
without comparing them with the producer's records. Finalisation of a full
read requires `reader_core: full`, a pass status and no errors. A review-only
interval records its compact identities for diagnosis and still requires
review approval for adoption. A reader pass alone cannot establish accuracy.

### Read the retained balance of adopted intervals

Both fresh readers now save `retained_balance` by default in the reader
receipt and its pinned verdict (the payload grows cumulatively across
intervals — observed 7.9, 49 and 131 KB at intervals 0–2). The root supplies the baseline. Each
successor adds an `interval_balance` for that step. The saved physical
and accounted totals include each component mass, their sum and enthalpy
as exact hexadecimal numerator and denominator pairs. The root owner
and geometry determine applicability. Other domains record
`not_applicable`. Missing inputs in an applicable fold stop the read.

The joined producer closes the balance before sealing. Its exterior fold
supplies exact component masses and solved enthalpy for positive cells.
It combines those totals with the two heat ledger energies, accepted volume
audit, live collar and source arrays, finite stocks and projection accounts.
The runner record carries the resulting `retained_balance`. The records-only
reader checks pending-file completion and evaluates the width gate without
opening state or arrays for this interval. It cannot independently detect a
difference between the carried totals and the cells or heat checkpoint.

Root still supplies its native baseline in the reader. Older runner records
with `balance_inputs` use saved exterior, ledger and audit values alongside
stored state and arrays. Without either payload the reader folds the records,
as do full proof, review and the offline report. Torn records cannot supply
a fallback. Failure to close in the reader leaves no core marker for adoption.

Each of the three sections has its own weak-referenceable `_BalanceInputs`
dictionary. `_retain_result` funds it until the last reference drops.
Publication transfers ownership to the workflow, which releases it on
replacement, consumption or close. The heat section overlaps the open
ledger during `grouped_account.calculate` until `ledger_access` exits.
It books 1,664 bytes plus the lengths of the four hexadecimal strings.
This can exhaust a tight budget even when the final payload fits.
The booking does not measure peak resident memory.

Interval 1 uses the root verdict and later intervals use the previous verdict.
If totals are missing, the producer funds a manifest reservation and folds
the adopted parent with cancellation polling. It tests applicability using
the first parent or a temporarily funded root metadata decode on later steps.
Scratch sizing accounts for rational widths separately per component and
for heat and total mass. It scales linearly with component and stock counts
at fixed input widths. A shared `_FailureOwner` keeps scratch funded through
an exception or retained traceback. The `_RetainedBalance` result stays
funded through publication. An accounted imbalance refuses before sealing
and keeps exact residuals through the last write of `run.json`. Its positive
`retained_balance_failure_retained_bytes` explains the corresponding
`final_reserved_bytes` and `RetainedReservations` until the report is freed.
Physical residuals, material L1 comparisons and unresolved R0 remain diagnostic.

To recalculate from the adopted files without using saved totals, use
the offline report below. It shares the arithmetic with the pending reader.

Run the following command in the Atlas Python environment to print canonical JSON.
Replace the catalogue path with the adopted store's path. The reader has a 1 GiB
work budget. The default report took 102–104 seconds on the saved two-interval
diagnostic case. Add `--recompute` for the optional transport audit.

```sh
python -B -m atlas_tectonics._private.integration.retained_balance interval-catalog.json
```

From Python, use [`report_catalog`](../../src/atlas_tectonics/_private/integration/retained_balance.py)
as a context manager with the adopted catalogue path and an existing retained
`scope`. Consume the report inside the context. The reader supports finite-stock differential chains with a native or
migrated compact root and compact successors. It reads each endpoint by its
catalogue reference and uses the key stored with that endpoint.
It reads the collar and source arrays, exterior cells, retained stocks and
two exact energy terms from the heat checkpoint. Missing inputs stop the read.

Each component has its own mass balance in kg. A transfer into a retained
sink stays inside this domain. The collar already includes the native cells.
For enthalpy in J, subtract the issued donor increase and joined source from
the endpoint change, then add outward heat. The report shows the requested
donor energy separately. The accounted residual includes the change in the
cumulative spatial, finite and admission projections. A zero accounted residual
can therefore coexist with a physical residual.

The stored material and geometric volume differences use cubic metres.
The default report compares stored L1 totals to policy limits and tests
contraction. Pass `recompute=True` to compare the audit against the saved
augmented graph, transported stocks and prior geometry, including local
limits. Neither mode supplies an independent reference or certifies accuracy.

### Run the IV1 → IV2 chain on a seeded world

In the chain driver, `experimental: true` means the calculation is a synthetic prototype
that still needs full-scale physical validation. For example, the seeded source prescribes
density 1.1, temperatures 1.25 and 1.75, conductivity 0.1 and a test creep law. These
inputs have no physical calibration. A clean `PASS` reports completion under the
selected checks. It leaves `production_acceptance` and `scientific_acceptance` false.

The driver writes all three fields in the journal, in its final chain JSON and in the
detail of `run_finished` or `run_stopped` when logging is available. A diagnostic
condition can still add `diagnostic_only` to the journal. Earlier journals can lack
the new fields. A refusal before the chain produces a result still has its own format.
Existing receipt readers require false production acceptance, so changing that flag
would require a separate decision about the readers.

A fresh-interval profile may carry a closed `world` block: `seeded-planetary-partition`
with radius, seed, two or three plates, `collar_cells` (even across the plate boundary)
and the required boundary classification rule. Without it, or with the explicit
`radial-differential-v1` fixture, the legacy fixture runs unchanged; omitting the block
also leaves the profile digest unchanged.
An optional `world_preset` of `'earth-scale-e1-d2-v1'` sets the Earth-scale test world
(Earth radius 6,371 km, 300 km box, 0–660 km depth, Option B material and pressure scales,
a 1e27 N m torque pair and a 3,000-year step) on a matching three-plate seeded profile; it
is a test world for memory and recovery checks, not a calibrated Earth model.

The private two-band funding fixture uses that geometry with a synthetic
temperature table. From the surface to 7 km depth the temperature rises by
1 K to 1473 K in the west and 1573 K elsewhere. Below that it stays constant
to 660 km. The radial volume integral sets one mean per band. The box and
its basal reserve draw from the deeper band. Each ridge side starts with
two separate stocks at 1523 K. With several ridges, each has its own. Their physical heat and admission rounding
are accounted for separately. Initial volume measurements resolve both bands.
The thermal mesh cannot combine all pieces of one thin component into a
single star-shaped cell. Three inner faces and one outer face require
incompatible positions for its centre. The fixture has no selectable run
profile and establishes no interval or restart result.

`world_preflight` checks a seeded world before any mechanics. It refuses
unsupported plate counts and collar geometry that cannot fit, and it reports the
observed partition attempt, spherical faces and box plates. The command-line
preflight exits 2 on a refused or unreadable `WORLD.json`. A seeded profile cannot run
under the q297 qualification route.

`differential_fixture_for_world` builds the seeded physical source and its force control.
The control is coaxial for three plates and transform for two. Error budgets scale with
the shell's exact lower volume: the ALE and thermal volume widths are shell/100, the
physical width shell/1000. Both thermal mesh endpoints cap facet spans at R/10, and the
seeded ridge stock is `finite_area_m2 = (R/10)^2`. The partition's candidate check
receives a read-only view of the sites. IV1 and later intervals use the native end
geometry; there is no end-geometry provider.

On a three-plate world (seed 42, R = 100 m, collar cells 2 × 2 × 2) Root and IV1 pass
independent reopen and adoption. The end thermal mesh's volume error is 58.67% of the
allowed bound. Its 934 cells carry 23,626 faces, about three times the faces of the legacy
fixture. In one pair of single-host diagnostic runs (`--run-profile stages,stacks`),
the span from geometry coverage complete to heat projection and endpoint publication
complete (transport included) took 349 s on the fixture and 1,074 s on the seeded world: 3.08 times
as long for 3.08 times as many faces. Two workloads do not establish a general scaling
law. With endpoint workers active, IV1 took 1,721 s from producer start to adoption,
against 2,082 s for the same world when the end mesh ran serially.

IV2 on the same world also passes independent reopen and adoption. That run resumed after a
package change (steps 1 to 8 reused from the earlier build, 9 to 12 run on the new one), so it is
branded not scientifically permissible; it is a diagnostic result, not a scientific one. Its end
thermal mesh has 1,230 cells and 28,214 faces, with a volume error of 55.63% of the allowed bound. The IV2
producer took about 2,400 s: face reconstruction 739 s, differential geometry 665 s, the heat
forward step 203 s and the finish correction 174 s are the largest parts. Five heat workers
collected all 11,260 faces with no fallback, each staying below the 384 MiB worker allowance
(largest working set 371 MiB). A two-plate full chain has not been verified.

The [optimisation reference](../OPTIMISATION_REFERENCE.md) brings the wider methods
and measurements together. Component selection, installed delivery, default
activation and scientific acceptance remain separate, and existing holds apply.
