# Surface processes, validation and reliable execution

This chapter covers W09–W12 and the shared services that let supported tectonic
calculations exchange, retain and inspect results. It belongs to
[How tectonics is made](../HOW_TECTONICS_IS_MADE.md). Atlas remains experimental:
implemented equations, numerical verification, geological credibility and
practical integration are different achievements.

All numerical measurements below describe their recorded source/runtime snapshots.
The W01–W12 numerical receipts and the
[archived evidence register at `1542b8d7`](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/docs/CURRENT_EVIDENCE.md)
left this branch in #111; their existence or
recorded pass does not establish current-checkout acceptance. The
[current state](../../../docs/CURRENT_STATE.md) takes precedence over older
implementation documents' “next step” or “current” labels.

## W09: water and finite surface material

### Find drainage without filling the real landscape

Water needs connected routes, physical storage and explicit supply. Given bed
heights, cell areas, connections, distances and outlets,
[drainage preparation](../../src/atlas_tectonics/surface/drainage.py) selects each
cell's steepest downhill receiver. Flat ground receives a deterministic, acyclic
route. Depressions retain their pits, connecting saddles and possible escape
levels. A routing calculation must not turn a real basin into solid ground or
create the water needed to fill it.

[Priority-Flood](https://richard.science/sci/2014_depressions.pdf) supplies the
depression-preparation approach; the
[Fill–Spill–Merge paper](https://esurf.copernicus.org/articles/9/105/2021/)
explains the useful hierarchy of nested basins. Atlas implements its own bounded
graph and event balance. These references are methodological support, not
third-party simulators executed underneath Atlas.

Outputs include receivers and basin/saddle geometry. Supplied effective runoff
then accumulates downstream as discharge, stopping at pits and declared outlets.
This instantaneous network calculation does not model channel storage or a flood
wave. [Drainage tests](../../tests/surface/test_w09_drainage.py) check flats, closed pits,
alternative saddles, invalid geometry and changed beds; the
[water receipt](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/w09-water.json) records the frozen water controls.
Those establish routing and accounting on the selected supports, not a calibrated
catchment or a rainfall model.

### Fill, spill, merge and drain real lakes

[PreparedWater](../../src/atlas_tectonics/surface/water.py) takes that geometry,
initial water, duration and supplied runoff, precipitation, evaporation and
infiltration. A lake stores cubic metres. Its level is the height at which the
sum of each submerged cell's area times water depth equals that volume. More
water raises the level until a sill permits overflow; neighbouring full basins
can merge, then split again when drawdown exposes their saddle.

The calculation stops at shoreline, spill and dry-out events before continuing
the requested interval. Rain on wet ground and runoff from dry ground use
separate footprints. Evaporation goes to an atmospheric account; infiltration
goes to a named subsurface account. A dry lake can lose only water actually
available, shared between simultaneous demands. The ideal sill releases excess
water immediately: it is a reduced outlet law, not calibrated weir hydraulics.

Outputs retain surface and subsurface water, supplied volume and atmospheric and
boundary exports. Bed changes can relocate water conservatively on unchanged
indexed cells and areas; arbitrary moving-grid overlap is still unsupported.
[Water tests](../../tests/surface/test_w09_water.py) include two simultaneous shoreline
contacts, nested splitting, finite losses and exact checkpoint continuation.
The recorded four controls contain 41 numerical/account observations. Matching
totals alone was insufficient: the simultaneous-contact regression also checks
where the remaining water sits. The [implementation record](../W09_WATER.md)
states the 256-node and 2,048-connector limits.

### Incise finite rock beneath protective sediment

[PreparedErosion](../../src/atlas_tectonics/surface/erosion.py) consumes a fixed
single-receiver network, physical slopes, supplied discharge, an inundation mask,
finite rock layers and mobile alluvium. Its
[SPACE-family basis](https://gmd.copernicus.org/articles/10/4577/2017/) separates
bedrock erosion from sediment entrainment: thick cover shields rock, while
erodible sediment becomes more available as cover increases. Atlas selects
explicit thresholds and discharge/slope exponents, rather than importing
another program's defaults.

Cells are solved downstream first so an upstream cell uses its receiver's new
height. A bounded implicit solve finds rock lowering and cover removal together;
it therefore accounts for their effect on slope during the interval. The bare-rock
case has a direct solution, related to the ordered implicit approach documented
by [FastScape](https://fastscape.org/fastscapelib-fortran/). Rock interfaces trigger
an event search, after which the next layer supplies its own properties. Exhausting
the last supplied layer returns the valid endpoint and refuses further removal.
Dry or inundated cells do not incise through this operator.

The outputs are changed finite stocks and tagged releases carrying density,
origin, formation time and signed enthalpy relative to its declared reference.
A release has not yet travelled to the sea. The
[river tests](../../tests/surface/test_w09_erosion.py) check changing cover, updated
receiver heights, material interfaces, tiny releases and restart without paying
the same transfer twice. [Recorded controls](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/w09-erosion.json)
compare the discrete implicit answer and temporal refinement against independent
formulae. [Landlab's SPACE component](https://landlab.readthedocs.io/en/latest/generated/api/landlab.components.space.space_large_scale_eroder.html)
is a method/interface reference, not an Atlas dependency or executed comparator.

### Move available soil down a hillslope

[PreparedHillslope](../../src/atlas_tectonics/surface/hillslope.py) takes explicit
cell areas, distances, widths, mobile soil stocks, porosity, density and transport
parameters. It uses the
[Roering–Kirchner–Dietrich nonlinear law](https://seismo.berkeley.edu/~kirchner/reprints/1999_29_Roering_nonlinear.pdf):
transport rises rapidly as a soil-covered slope approaches its supplied critical
gradient. Sparse implicit iteration evolves the slopes; the same shared-face
transfers move tagged grains and enthalpy between cells.

This implementation supports a one-dimensional strip or periodic chain. Bare
rock remains immobile, including cliffs. Soil slopes at or beyond the critical
gradient refuse because their failure mechanism is missing. Donor exhaustion
returns a depletion time and valid state; the remaining duration is unadvanced.
No soil is created to keep the equation running. A completed advance, and a
prescribed river release that crosses layers, ends exactly at its requested time
under the shared interval rule.

[Hillslope tests](../../tests/surface/test_w09_hillslope.py) compare exact face flux,
finite depletion and a low-slope sinusoidal profile. The recorded spatial errors
fall from 0.0012812 to 0.00009824 over 8/16/32 cells; separate time refinement avoids
confusing the two errors. These support the discretisation, not landslide prediction
or general two-dimensional terrain smoothing. Persistent hillslope recovery and
full planar gradients remain outside this route.

### The unfinished source-to-sink connection

The [W09 design](../W09_SURFACE_PROCESSES.md) specifies subsequent sediment routing,
settling, deposition, stratigraphic insertion, drained compaction and shared
water/heat/load accounts. Those joined Steps 4–5 remain unfinished. Existing
erosion releases and mobile-soil transfers do not close a coupled river-to-basin
sediment budget.

A future compatible bridge must conserve grains and water as deposition changes
bed geometry, draw pore water from finite supply, preserve formation history and
apply each support effect once. W04 returns total displacement from a fixed
reference; repeated feedback must apply its change, not repeatedly add the total.
The [ownership decision](../TECTONICS_PLAN.md#current-module-boundaries-and-continuation-23-september-2026)
assigns hydrological expansion to hydrology, sediment processes to erosion and
sediment transport, stratigraphic/material development to geology, and terrain
representation to topography/topology. Tectonics owns its response to supplied
loads and forcing. This dependency boundary prevents an implementation location
from implying a finished coupled landscape model.

## W10: what the evidence establishes

### Mathematical correctness and numerical resolution

Mathematical tests ask whether implementation matches its equations: rotations
preserve lengths, material transfers conserve stock, and manufactured solutions
recover known velocity, temperature or displacement fields. Numerical tests ask
whether grid and timestep approximations are sufficiently resolved. Refining
space, time and coupled update intervals answers different questions; a small
linear-solver residual alone answers none of them completely. This follows
[NASA's code/calculation verification distinction](https://www.grc.nasa.gov/WWW/wind/valid/tutorial/verassess.html).

The [W10 coverage record](../W10_VALIDATION.md) maps those checks across W01–W09.
Its [free-surface receipt](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/w10-free-surface-r1.json) records 12
checks over ten small-amplitude trajectories and independent spatial/time
refinement. The [active-coupling receipt](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/w07-active-coupling-r3.json)
instead uses a 16×16 grid with 8/16/32 mechanical intervals and a separately
resolved heat step. Decreasing temperature, velocity and viscosity differences
support that time-splitting calculation; they do not establish a continuum or
field solution.

The retained comprehensive baseline ran 3,565 tests and recorded failures, errors
and skips. It is not a passing full-suite result. A
[137-check targeted successor](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/remap-v2-integration-r1.json)
addresses joint-material remapping and missing integration controls.
[Validation-gap tests](../../tests/integration/test_validation_gaps.py) include independent
changed-rigidity flexure and interruption after a committed snapshot but before
its adoption. Focused successors resolve their named failures, not every possible
claim attached to the baseline.

### Challenge a physical model with independent observations

The mature-ocean screen holds Atlas's cooling parameters fixed and compares
predicted surface heat flow with 50 published age bins between 40 and 165 Ma.
The observations come from the
[Richards et al. study and deposited dataset](https://www.repository.cam.ac.uk/items/76c2dd6c-0ea4-4886-9c48-f52f81561fa9).
They were not used to fit this synthetic case, although its methods paper had
already informed development: this was not a blind external assessment.

The recorded scaled RMS is 0.714587 against Atlas's declared threshold of 1;
the mean discrepancy is −8.782888 mW/m² and only 24/50 predictions lie inside
the observed interquartile ranges. Every prediction falls below its bin median.
The result supports limited consistency with observed dispersion while retaining
systematic underprediction. The threshold is a screening choice, not statistical
significance, and dispersion is not a confidence interval.

The same plate also makes old ocean floor over 1 km too shallow. A
[separate Earth case](../W10_VALIDATION.md#earth-reference-for-ocean-depth-and-heat-flow)
holds a published plate that matches both the observed depths and the heat flow.
It was fitted to those depths, so this shows that Atlas's equations can reproduce
them. It is not independent validation.

[Ocean-screen tests](../../tests/integration/test_w10_ocean.py) independently check the
surface derivative and statistic. Fixed parameter variations are sensitivity
cases, not calibrated uncertainty. Natural deformation, forcing, rheology,
effective rigidity, newborn-ocean cooling and independent age–depth behaviour
still lack the required field evidence. Published subduction comparisons provide
numerical corroboration of supplied cases, not validation of a natural subduction
zone. R4.4 remains held and incomplete.

### Integration and scale are further questions

Integration evidence asks whether compatible components exchange real fields,
retain units and recover consistently. W12 supplies bounded examples below.
Scale evidence asks whether changing resolution or workload preserves the
quantities of interest within resources. The
[W11 scale receipt](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/w11-scale-r2.json) compares 8×8, 16×16 and
24×24 steady affine-shear cases against an independent solution, with all 90
computed outputs checked. That supports this synthetic problem's transfer across
three grids; it cannot establish heterogeneous geological histories, adaptive
mesh exchange or planet-scale feasibility. Visual review helps expose missing
regions and misleading axes, but supplies neither numerical error estimates nor
geological acceptance.

### Compare optimised outputs under their actual source contracts

An optimisation comparison needs corresponding physical records and the sources
that produced and read them. Similar numbers do not establish the same quantity,
units, norm, time or mesh. The N9 comparison tools bind source inventories and
readers, trace reviewed producer calls and report individual field verdicts. A
bound source is one part of the proof, not numerical or scientific acceptance.
Missing or unresolved context requires review; malformed inventories fail.

Fields are exact unless a source-specific proof supports a bound. For example,
the reviewed exterior-mesh pose transformation has a rationally established
outward error radius and a bound on quaternion displacement. That proof depends
on its supporting sources and does not automatically extend to downstream
geometry, forces or heat. Diagnostic ULP and relative differences do not create
tolerances. Compact saved roots are decoded by the selected producers' pinned
decoders; a changed decoder or a shared writer/reader fault requires its own
attention. Per-record rules apply only when their declared preconditions hold.

A changed field-level refusal calls for review. The stage rule is stricter for
an attributed resource stop in the width arm or a width-gate flip: these fail.
The [N9 method and limits](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan04/README.md) own the
specific rules, source and decoder bindings, diagnostics, fault controls and
remaining proof requirements. Static and synthetic checks are not a scientific
replay or proof of every downstream field.

The guarded width successor reduces selected integer widths using outward
rounding and preserved axis and budget checks. Its [bounded results and
limits](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan04/BOUNDED-WIDTH.md) include increased
sampled memory and unchanged fixed heat inputs; they do not establish a heat
solution, full coupled propagation or a whole-run speedup. Runtime reader tables
and the continuation gate remain required.

The [working snapshot's graph and transport route](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#keep-geometric-choice-and-transported-fields-physically-paired)
gives each exterior row a shape key from its own bounding geometry. The
graph's measurement copies omit selected effort counts, and the initial mesh
record omits the count of witness refinement rounds. The retained geometry,
refinement limits and physical accounts continue to govern the outputs.
Compare corresponding cells and oriented faces using their actual geometry
and incidence, and check each declared field's presence before comparing its
value. The [source and runtime identity contract](../OPTIMISATION_REFERENCE.md#source-and-runtime-identity)
sets the separate boundaries for comparison across methods and recovery
within one issued package.

The working-snapshot driver settles the last interrupted step first. At steps
3 and 7, finalisation can reuse an identical persisted verdict. At steps 4 and
8, adoption can reuse its matching promoted catalogue entry or adoption
record. The saved records and the issued interpreter tree, reader and runtime
configuration must agree.

## W11: spend work on changed science

The optimisations of the coupled interval runtime (independent reader, heat certificates,
workers, compact headers and identity boundaries) are explained beside that interval in
[Connecting the physical processes, section 8](06-physical-integration.md#prepare-an-independent-reader-while-a-private-producer-runs).

### Prepare geometry, evaluate lazily and use suitable kernels

Preparation retains immutable geometry, spatial indices, drainage order,
thermal structures and mechanical setup across compatible requests. Compact
geological descriptions are sampled where requested, rather than expanded into
a universal object per voxel. Conservative spatial indices remove impossible
candidates before exact intersections; dense overlaps can still be expensive.
Pools and applicable backend setup are created when needed. These mechanisms
reduce repeated preparation, not the requested physical calculation.

For a fixed component wall, the exact polygon chain keeps eligible
rational vertices in GMP through the clips and integrals of one leaf and
returns exact rational bounds. Unsupported operands use the reference
operations. Each clip and integral admits its usual workspace. The extra
reservation for retained vertices can trigger an earlier refusal under a
tight budget. A successful leaf releases it at exit. On failure, it stays
charged while the error or its traceback holds the vertices. The wall
computes the difference between the outer and inner areas when the first
requested polynomial needs it and reuses that value. For an explicit
normal polynomial, the second sign's interval swaps and negates the
first interval's endpoints. Both signs keep their work admission and
each still evaluates its required integrals.

The moving-interface leaf uses the same chain for the lower and upper
bounds in both flow directions. Each of the four passes starts with the
original rectangle and admits its clips in order before integrating the
bound. The eligible GMP path reuses the original rectangle's coordinate
widths. Each pass still builds and admits its own native vertices. The
leaf computes only the world-space component needed for each bound and
prepares the coefficients once per flow direction. The radial bounds
reuse each corner and its squared norm within each evaluation. The same
rules apply to unsupported inputs and retained vertices.

In an interval producer, the convex clip under both leaves can run as a
compiled kernel. After the clip admits its workspace, a call whose polygon
holds integer or `Fraction` coordinates and whose line holds three
`Fraction` coefficients goes to a Numba function. That function calls
GMP's own rational routines, the ones gmpy2 loaded, so every sign test and
every new vertex is the same exact rational the reference statements
produce. Kept vertices are returned as the same objects, and new vertices
as `Fraction`s. Every other call runs the reference statements unchanged.
Because the kernel reads gmpy2's objects by memory layout, it is loaded
once per producer and checked once: nine fixed clips, including a
self-crossing polygon and an 80-bit coefficient, must match the reference
in value, type and hash. If the versions, the library, the layout or that
check differ, the kernel is not used. The run continues on the reference
statements and its record says the compiled route is unavailable. The
record includes the route label `compiled:numba-gmp` or a reason for
unavailability. Each thread keeps its own scratch rationals; these lie
outside the memory ledger. The test file compares 4,001 seeded clips with
the reference and exercises the wall clip through its calling modules.

Contiguous arrays support bulk operations and bounded batches. Safe immutable
buffers may be borrowed; mutable inputs are detached, and published slices are
compacted so a small result does not retain a large parent. SciPy supplies bulk
special functions and sparse solves; Numba compiles selected transport and
mechanical kernels. [Numba's arithmetic guidance](https://numba.readthedocs.io/en/stable/user/performance-tips.html)
explains why fast-math can change numerical behaviour: Atlas's exact transport
path disables reassociation and uses an independently tested accurate accumulator.
Missing required backends refuse rather than silently change the method.

See [precursor execution](../../src/atlas_tectonics/crust/precursor_execution.py),
[copy/ownership tests](../../tests/integration/test_copy_reuse.py) and
[kernel tests](../../tests/integration/test_kernel_batches.py). Their parity and mutation
guards check implementation equivalence, not geological quality.

### Reuse matrix work without solving stale equations

Prepared solvers retain FFT coefficients, banded or sparse factors and fixed
matrix structure where their defining geometry and coefficients permit it.
Changing a load can reuse an unchanged operator; changing stiffness or viscosity
requires the appropriate current operator. SciPy's
[SuperLU interface](https://docs.scipy.org/doc/scipy/reference/generated/scipy.sparse.linalg.splu.html)
provides factor-and-solve machinery; Atlas owns its invalidation rules.

The experimental mechanics route additionally contains compiled matrix-free
actions, sparse velocity templates, geometric multigrid, guarded preconditioner
reuse, warm starting guesses and Anderson acceleration. These are implemented
execution options within the held R4.4 route. A lagged approximate preconditioner
is distinguished from the current physical equations; final residuals and
constitutive checks still use the current state. Optional adaptive intermediate
accuracy ends with strict final certification. Seeds and policies are identified
in continuation records.

[Regional execution](../../src/atlas_tectonics/regional/execution.py),
[preconditioner tests](../../tests/integration/test_preconditioner_reuse_r4_4.py),
[multigrid tests](../../tests/integration/test_velocity_multigrid_r4_4.py) and
[adaptive-inner tests](../../tests/mechanics/test_adaptive_inner_r4_4.py) define these
different boundaries. Fewer iterations or factor builds are not themselves a
measured end-to-end improvement.

### Cache an identified request, not a plausible-looking file

[Reuse services](../../src/atlas_tectonics/integration/reuse.py) bind inputs, parameters,
backend, the selected runtime and the package version. The execution identity is
the digest of the backend, the runtime record (interpreter, numerical library
versions and mapped native files) and the package version; our own source files
are trusted and are not read or hashed to form it. Modules are found by plain
imports, with no list file of package sources. A new build carries a new version,
so its identity differs; an edit of the source within one version does not change
the identity. Prepared immutable inputs can retain their data digest.

Every run uses one execution: a checkout, a worker and the desktop start the same
way, and no marker or environment setting selects another checking policy. A
Debug run (`--run-profile`) only adds timing files or profiles and marks its
receipt `run_mode: debug`; the calculation and scientific identity are unchanged.
See the [execution policy](../../../docs/CODING_SAFETY.md#release-and-debug-runs).

No run checks its own code. Execution contexts, issued records and restarts do
not re-hash or compare Atlas source files or loaded functions, and records no
longer carry private source digests or a loaded-dependency identity. A run or
stored state started under other code therefore continues rather than stopping;
data, schema, input and stored-record checks are unchanged. Retained historical
evidence hashes and the inventory pins that admit external evidence are data
checks, not code checks.

The [explicit final source constructor](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan31/final/README.md#explicit-construction-and-data-boundary)
can select a manifest-bound fixture route. It authenticates the selected manifest
with its SHA-256 at context entry, then retains those exact immutable bytes. Each
subsequent fixture-identity lookup opens the manifest afresh and compares all its
bytes against that authenticated reference. Changed, truncated or appended data
refuses, even when the file size or modification time has been restored. Declared
fixture bindings, source checks and finder/root ownership keep their existing
checks, including verification when the context closes.

The retained reference is limited to 8 MiB per active fixture context. A lookup
reads at most the retained length plus one byte, in blocks of at most 1 MiB, so
late file growth cannot make that comparison unbounded. Focused disposable
controls exercise mutation, growth, binding changes and cleanup; an unavailable
OS symlink-creation control is recorded as skipped. These checks establish the
method's refusal and lifecycle behaviour. A changed implementation still needs
new source/profile identities and actual receiving and folded qualification;
earlier recordings do not prove the changed source. No speed gain is established.

Data-format constants are part of that check too. Changing a NumPy data type can
change how saved bytes are interpreted without changing a function: the same
bytes could become different numbers. The identity records byte order, field
names/order/offsets, alignment, subarray shape and inspectable metadata, rather
than relying on NumPy type equality. Focused tests change the actual checkpoint
type and require both rejection by an existing context and a different fresh
identity. They also cover metadata changes inside mutable containers. Cyclic or
unsupported opaque metadata is refused rather than identified only by its class.
The implementation follows NumPy's [dtype reference](https://numpy.org/doc/stable/reference/generated/numpy.dtype.html)
and [structured-array layout documentation](https://numpy.org/doc/stable/user/basics.rec.html);
this is an integrity repair, not a change to the physical equations.

Result caching is distinct from prepared setup. Automatic cache admission weighs
result size and observed calculation/write/restore cost; explicit always/off
policies remain available. Bounded same-request coordination lets concurrent
callers share one computation. Cancellation, corruption and a failed creator
remain visible, and a cancellation stays with the caller who asked for it: a
caller still waiting takes the computation over instead of inheriting someone
else's cancellation. Separate processes coordinate through 16 lock stripes per
store; the holder records which request it is computing, so an unrelated request
that happens to share its stripe proceeds instead of waiting behind it or timing
out (before the R4 repair it could fail after 30 s). The trade-off is a possible
duplicate: while an unrelated request holds the stripe, identical requests in
several processes each compute, and publication stays idempotent. Several prepared workflows
retain only their latest complete result, limiting growth. Changed physics
computes a new answer even when unchanged geometry remains reusable.

[Execution-reuse tests](../../tests/integration/test_execution_reuse.py) cover invalidation,
same-request coordination and failure paths. Hashes support identity and
corruption detection; they are not signatures against an attacker who controls
both code and stored records. Loaded binary identity also assumes those binaries
remain unchanged during the process.
Each one is therefore hashed once per process and its digest is reused. Until the
R7 repair of 1 October 2026 the digests were kept in a 16-entry cache, smaller
than the SciPy and Numba binary sets, so every new context of those backends read
its files from disk again (about 126 MB for Numba on the pinned Windows
environment).
The interpreter is a weaker entry than the extension modules. On Windows the
hashed file is only the small `python.exe` launcher; the interpreter itself lives
in `python312.dll`, which is not hashed, so there the interpreter is identified by
its recorded version and build string and not by its bytes.

### Check retained state before reopening

The [Plan26 component](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan26/README.md) checks
prepared and fresh producer/reader accounting independently, including capacity,
lifetime peaks and complete release. Its conservative multi-pool slack remains;
it does not increase the resource budget. The source constructor and protected
heat-helper exception have their own identity and coverage limits.

A source selection is not a qualified runtime. Folded construction, receiving,
original-record comparison and installed profile relocation require their actual
source-bound inputs and separate checks. The Plan26 record describes the private
contracts that are not supplied in this public snapshot; the
[final construction record](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan31/final/README.md#folded-runtime-construction)
and [Release policy](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan39/README.md) describe the
published boundaries and outstanding qualification. Packaging checks preserve
selected source and fixture bytes but do not establish scientific acceptance.

### Save losslessly, share unchanged chunks and publish atomically

Repeated saves retain the exact stored-byte total only while SQLite's data,
connection-change and schema versions match the last accepted publication.
New rows add their exact sizes. A different writer, schema change, rollback or
unrecognised schema forces the original full scan. The store and SQLite page
limits still apply; direct file tampering outside SQLite is outside this existing
local-store trust model. No approximate size estimate replaces the safety gate.

[ArrayStore](../../src/atlas_tectonics/codecs/storage.py) keeps typed arrays in SQLite
as independently identified chunks. Exact uniform values, packed categorical
indices, run-length records and Blosc2/Zstd compression reduce repetition without
quantising floating values. Signed zero and unknown-value masks keep their
meaning. Fast, balanced and compact profiles trade chunk granularity against
metadata and partial-read cost; opening a store does not migrate it.

Unchanged chunks can be referenced directly; replacing one complete chunk does
not rewrite the whole history. Manifests point to their payloads directly, avoiding
long decode chains. New chunks are encoded before the write transaction. The cold
reader verifies the stored payload, and codec tests cover the round trip. A bounded
spool uses memory then temporary disk. Publication checks dependencies and the
payload of any concurrently inserted chunk before committing one complete manifest.
[SQLite isolation](https://www.sqlite.org/isolation.html)
and [Blosc's compression API](https://blosc.org/python-blosc2/reference/autofiles/low_level/blosc2.compress2.html)
are actual software foundations here.

Reads verify metadata and payloads. Bounded decoded/verification caches are
invalidated by relevant database changes; chunk reads and streaming avoid loading
an entire snapshot. Consistent backup creates an independent database copy.

A store opens only a database whose schema is exactly its own three tables. A
view, trigger, generated column or extra index would run SQL the store never
wrote, and a shared file can contain one: before the R4 repair a 26 KB crafted
project made loading hang. SQLite's [security guidance](https://sqlite.org/security.html)
treats a database file from elsewhere as untrusted input; the store already set
its recommended `trusted_schema=OFF`, yet a trigger running a recursive query
still hung the open in Atlas's test. The store therefore compares the recorded
schema text ([`sqlite_schema`](https://www.sqlite.org/schematab.html)) with its own
before any statement touches the tables. SQLite parses that schema at the very first
statement, so the parse itself is bounded too: statement length and the opening's
[virtual-machine work](https://www.sqlite.org/c3ref/progress_handler.html) are
capped (an 8 MB view previously cost about 700 MiB before any check could run). A snapshot is also published only when a
full read under the same limits could load it back, and SQLite failures reach
callers as the store's own error, with lock contention reported separately from a
damaged file. Dated histories go one step further: a checkpoint is written only
after its complete restoration has been admitted under the same memory budget.
Resumption still requires the compatible producer, original schedule and an
adequate fresh-session budget ([dated histories](../EVOLVING_MECHANICS.md#recovery-and-optimisation)).
Reusing the latest output in memory also checks the store's change token. If
another writer has changed the database, the saved output is verified again;
matching output names alone cannot hide damaged data or justify continuing it.
[Storage-profile tests](../../tests/codecs/test_storage_profiles.py) exercise malformed
encodings, changed dependencies, staging, rollback and restoration. The
[recorded comparisons](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/storage-comparisons.json) include a slower
first-write path alongside faster repeated reads: compression and staging do
not guarantee every operation improves. Journals, spools and backups need space
in addition to the database allowance; referenced histories are dependencies.

A long run is saved as one file per interval and [one catalogue](../../src/atlas_tectonics/_private/codecs/interval_catalog.py)
naming them in order. Each catalogue entry says which earlier intervals it
depends on. A new run writes these as ranges, such as 0 to 729, and takes each
interval's seal from that interval's own entry. When each interval depends on
all earlier ones, the catalogue then grows in step with the run. Gaps in the
dependencies need more ranges, so it grows faster. A run whose catalogue already
lists every pair carries on that way, so its saved bytes and recorded digests do
not change. When each interval depends on all earlier ones, that catalogue grows
with the square of the run's length. Saving interval 0 afresh starts the new
form. An older Atlas refuses that form.

A block or record that an earlier interval already saved isn't saved again. Before
adding the first one, Atlas [lists the ids in every earlier file](../../src/atlas_tectonics/_private/codecs/interval_store_set.py)
and merges them into one sorted list, so each later search costs about the same
however long the run is. If memory for that list is refused, it searches each
file's own list, or asks the file itself.

Saved volumes and stocks are exact fractions, and they get wider with each
interval. After an interval, a [width check](../../src/atlas_tectonics/_private/integration/width_gate.py)
projects each field's growth and refuses to continue if a number is heading for
the largest size Atlas can save. The transport step's two totals of rounding
error are only reported, so each is rounded to the nearest double before saving,
in the same fraction format, and stays short. The solver has already compared the
exact error with its limit, and that comparison decides the outcome.

### Carry verified pages between read batches

The optional [L3 selection](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan22/README-r4.md)
reuses bounded verified pages only after read admission, while retaining
freshness, lifetime and resource checks. Its owner records nested-reader
boundaries, refusal behaviour and the component time/RAM comparison. The
comparison and component integration do not qualify the final assembled runtime:
individual post-assembly L3/L1 verification was cancelled, not passed, and
existing execution and scientific holds remain. The [13 November working snapshot](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#one-identity-check-per-read-batch)
checks a sealed file's identity once at the start and once at the end of a read
batch instead of around every read, and still verifies every chunk's checksum
and content hash. It is published for visibility only; it is not a selected
route and its checks establish nothing beyond their focused tests.

Five later updates of that snapshot (15 November) each remove repeated work or
make results independent of run identifiers, without changing what is
calculated. The [wired set](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#the-wired-set-15-november) schedules
admission in batches of 64, uses eight heat workers and four geometry workers,
runs the reader beside its producer and publishes held query and measurement
records in groups after one strict check each. The
[recheck removal](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#the-recheck-removal-15-november) and the
[step 6 open](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#the-step-6-open-15-november) stop later steps repeating
checks and proofs an earlier step made on the same bytes or objects. The
[order fix](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#the-order-fix-15-november) builds identifiers from content,
so results no longer move with the execution identity. [Unit A](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#unit-a-the-records-only-reader-15-november)
lets the independent reader of a non-review interval read the producer's
recorded widths instead of measuring again. Each was run only by a diagnostic
chain: the timings come from those runs, value comparisons found the stored
numbers unchanged, and none of this is review or scientific acceptance.

A later [batch 2](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#batch-2-15-november) of the same snapshot makes the next
producer's open of an adopted head load what the next interval reads without
proving it again, except in proof mode, in the reader's full core and in the
tests. It also adds eight root admission workers, keeps geometry workers between
batches, opens a successor's partition once, memoises geometry ids, checks each
strict source once per process and, on diagnostic trees only, lets a measurement
seed recorded under an earlier profile be reused with its differences recorded.
It too was run only by a diagnostic chain; it is not review or scientific
acceptance.

The [next private batch](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#the-next-private-batch-15-november) removes work the
heat steps repeated: compare-only residual checks in the heat finish and
correction leave ordinary runs (the one case the issue cannot see keeps its
check), the snapshot equations at save run only in proof mode, the native issuer
verifies once, and step 5 writes its bounds sidecar from bytes it already holds.
The low heat predictor now runs on its own thread beside the reconstruction, and
phases are marked only on the driver's thread. Its chain, compared value by value
with the run before it, moved no stored value; it is not review or scientific
acceptance.

The [first result-moving break](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/working-snapshot-20261113/README.md#the-first-result-moving-break-16-november)
of 16 November is the first update of that snapshot meant to change stored
numbers. A plate-network vertex shared by boundary records of equal rank no
longer takes its home from the smallest record name: the home is chosen once by
a geometric key and then kept. The heat limiter works to edges that already
pass the public rounding check, so the rounding guard has nothing left to
contract, and it records how much of the high-order correction survives.
Identifiers are hashed without counts of work, so they name a result and not the
effort spent reaching it. Its reference chain was repeated by a chain killed and
resumed at three points, which gave the same values. Against the previous
reference the heat differs by about three times the size measured for the
limiter change alone; the cause is explained (last-place input differences
amplified by the accurate heat scheme in cells with almost no heat capacity)
and the difference is recorded as explained, not equal. None of this is
scientific acceptance.

Version 0.1.0.dev44 of that snapshot names records by what they contain. The
graph, partition, owner, funding, bounds and geometry identifiers are each the
digest of the record's content form, no longer of its bytes or of the code that
wrote it, so a code change that moves no value moves no identifier. Two things
still tie a result to its code. A stored record's byte digest is checked against
its bytes on load, so a changed file is refused. A spatial record stored as a
recipe of shared segments takes its identity from the original record when it is
written, without being rebuilt and compared then; a proving read rebuilds it from
the stored segments and refuses it unless that identity matches. A continued state and a solver's
starting guess carry the code that made them, outside their identifiers, so a
run resumed or warm-started under changed code is refused. The identifiers move
once, at this version: the graph and partition identifiers and every identifier
hashed from them, while the stored graph keeps its byte digest. The reference
chain's decoded results equal the previous version's apart from those
identifiers and digests, and a build differing only by a comment gave the same
identifiers. A chain stopped after its first step and resumed under the same
code reused that step; a changed build was refused before it started, at its
pins and layout. A changed build with its own valid pins and layout was not
resumed against a stopped run, so the identity check itself was not reached by
a run; its guard tests cover it. Admission of a store written by an older
version is not proven by a run. None of this is scientific acceptance.

A diagnostic reader can reuse a previous run's sealed interval. The
[reuse plan](../../src/atlas_tectonics/_private/integration/reuse_previous_run.py)
requires two different profile SHA-256 digests. Both profiles must declare
`qualification_status` as `DIAGNOSTIC_UNCERTIFIED_NO_QUALIFICATION` and agree
on the workspace, historical inputs and completed-query store setting.
The reader refuses reuse if any of these conditions fails. The receipt's
`run_mode` reflects profiling. Neither a `release` label nor the producer's
`open_proofs` flag rules out reuse on its own. The reuse record carries
`adoptable: false` and the label `NOT SCIENTIFICALLY PERMISSIBLE`.

When the native roots differ, the reader compares the control case files.
A difference counts as a cache miss. A missing or mismatched execution
identity in the previous producer's receipt also counts as a miss unless
the caller supplies `--reuse-identity-override`. The override applies only
to that identity comparison. On a miss the reader reports
`REUSE_MISS_RECOMPUTE` and the reason, then exits with code 76. The caller
must run its own producer before retrying the ordinary read.

The frozen-code reuse tests (`test_reuse_previous_run_cases.py`,
`test_reuse_override_proof_r1.py` and `test_reuse_miss_r1.py`) were retired
in `825db245`, and no live run has exercised a miss.

An interrupted diagnostic root can reuse the component measurements SQLite has
committed. With `takes_resumed_measurements` enabled, the chain settles the
released attempt, selects its measurement store and passes the selection to the
guarded root producer. The producer copies any SQLite sidecars first and publishes
the copied database last. SQLite recovers the copy on open. Root admission uses
its ordinary keyed lookup for every component and computes the misses, including
measurements that were still in memory. A recorded execution error excludes the
unfinished producer's units. The existing capture, proof, package-change and
scientific branding rules still apply.

A failed or interrupted producer can leave usable completed queries, moving
interfaces and heat results. The stop reason is recorded. During settlement
the driver considers the resume key, torn outputs and the selected save
families. A single forward scan checks a growing interface log at both the
checkpoint and the current end. An ordinary query log must keep its recorded
size. A reader can reuse a verified frame while the folder lock has remained held.
Counting inactive log frames for storage quotas skips the payload and therefore
cannot establish that its contents are intact.

A restarted producer re-enters from the adopted state. It can reuse committed
pressure, partition, trace and transport work, a closed solution and a saved
thermal mesh where supported. The heat worker tries a complete FINISH issue
before the predictor pair. A pair supplies the original face order and avoids
preparing geometry and sorting cells again. The LOW-only route still needs
the inverse map for HIGH. A diagnostic prefinish record alone lacks the live
geometry and origin binding required for native projection. See [restart
choices and evidence](../../../docs/DIAGNOSTIC_RESTART.md).

On Windows, turning on Windows' long-path setting helps interval runs only: interval
runs past about 155 home-folder characters are intended to work with it enabled
(an unprefixed run with that host setting enabled has not been tested). With it off
(the Windows default), keep the run's home folder path to 155 characters or fewer,
because a run adds about 100 characters below home. The separate job tools keep their
own 260-character limit even with Windows' long-path setting on, so their users still
need shorter folders.

The interval-1 producer can likewise be seeded with run A's initial
measurements. In a diagnostic tree a seed that fails (another store pin, an
unreadable receipt, a failed copy) is also a miss: any measurement store and
its journal files already at the copy target are first renamed together under
a dated `.aside-` name (never deleted; if one rename fails, all are put back
and the run refuses), the partial copy is removed, and run B starts unseeded
and measures everything. `MISS_UNSEEDED` records the requested receipt pin and
root verdict and adoption digests, or `anchor_missing` if capture fails.
For a requested seed, the chain accepts this miss only on a diagnostic
interval 1 with the expected seal, no errors and zero final reservations.
A disagreement between reuse counts and bytes still stops the chain.

Interval 2 binds the pinned producer receipt to interval 1's runner and seal.
It requires `production_acceptance` to be false. A diagnostic tree can use
an earlier profile. The gate checks final reservations and, unless interval 1
was adopted by review, status and errors. Diagnostic runs configured to
record prior failures can record these failures and continue. The gate
does not inspect `reused_initial_cache` or reject `anchor_missing`.

Cancellation or a guard abort still stops the run. Outside a diagnostic
tree any seed failure stops the run before admission. The
[seed-miss tests](../../tests/integration/test_seed_miss_r1.py) cover moving
files aside, recording the miss, refusals and the gate. No interval run
has exercised a seed miss.

The runtime cleanup after dev44 moves repeated work within those existing
checks. Moving-face geometry reuses data already decoded or assembled
for the same support. Exact circulation carries each selected face's encoded
deviation into its positive transfer and gives each output its own list.
Coarse exterior transport reads the offer ID and duration from the checked
offer and uses the same immutable volume array for validation and parcel access.
The rigid workflow reads the wall measure ID once for its ordered flow,
geometry and thermal comparisons after the earlier wall admission. Stable cold
chunk reads select the bounded metadata and payload together, then apply the
existing type, length and checksum checks.
Transfer scratch allocations retain their charges through validation and issuance. Funded radial
evolution reuses the map's exact source binding and its admitted inventory. Flat and restore inputs
keep their own admission checks. Mechanical request setup reads each checked input descriptor once
for its kind, context and effects, and boundary projection uses the trace or network's geometry check.
The compact forward heat route passes its exact sealed result to the existing projection.
The projector checks that it received that same object before it reuses the issued temperature and
face-count facts. Independent results still go through both checks. The detached restore paths
verify the original scalar and rational input formats and keep column order and uniqueness.
The cold and two RAM heat restore entries use one implementation for their
shared checks and result ownership. The cold reader keeps the compact ledger
and its retained plan. The RAM entries keep their native snapshot and plan
checks, including the recovery entry's separate source verification and
checked collar coordinates.

The persisted shared-mesh heat ledger streams its checked cell IDs in the
original order as part of the canonical result hash. Its focused save and
reopen comparison matched the independently issued result ID and refused
incorrect order and missing or wrong mesh bindings. The paired geometry,
transport and storage checks cover those specific routes. The finite-arc timing
in the [changelog](../../../CHANGELOG.md) covers only the warmed
kernel. Whole-run timing and scientific acceptance remain open.

Both frozen joined intervals completed independent reopen and adoption. The stored forward heat
ledgers identify the actual issuers and match their heat result and call identities. The joined arms
use their existing scoped mesh seals. The independent unscoped disk and RAM receiver comparisons
each measured one full metric stream falling to zero.

### Keep physical correspondence separate from row names

The separate optimisation review route found that provenance-dependent cell
names could change row order while describing the same physical cells. Equal
floating-point output arrays did not guarantee equal exact residual accounts:
the private solver's finite-arithmetic work still depended on that order.
The bounded repair gives arithmetic scratch a common physical-key order, then
maps results back to public rows. It changes no equations or tolerances.

The observer retains funded owners through callbacks, finalisation and escaped
tracebacks. Its verifier first proves one complete cell correspondence and a
separate face/incidence/orientation correspondence, compares physical inputs,
then checks all arrays, exact cell accounts and paired-face energy. Remaining
provenance/resource differences require explicit dispositions.

[Plan05's method and implementation](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plan05/README.md)
record the actual source, checks and limitations. The corrected private pair is
exact; this is neither general physical validation nor a main-package overlay.
The scoped correctness decision was accepted and the separately authorised q22
successor execution completed; their [recorded boundaries](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/optimisation/workbench/plans10-12/README.md#q22-correctness-and-execution)
do not establish full-interval or scientific acceptance. This explanation derives from the retained code and exact replay; no new
external scientific literature was consulted for the repair.

### Bound parallel work and measure the complete workload

The working snapshot uses the shared machine monitor to read CPU load and physical
memory. The resource gate uses that reading with the existing limits to decide which
work can start. An issued process loads these two sources from the `atlas_shared`
package beside `atlas_tectonics`. The computation identity excludes the monitor and
gate because neither supplies a numerical input.

Tectonics chooses exact arithmetic when the first consumer requests it. The shared
selector uses the existing GMP version and loader checks. It keeps Fraction arithmetic
available through automatic fallback or an explicit Python selection. Geometry and heat
workers use the same selected library object in each process and compare the complete
runtime record across processes. The backend and the selected route bind the full
computation identity. The runtime record binds the mapped native files.

Modules are found by plain imports; no run-time list of Atlas's own source files
is read or hashed. The execution identity is the SHA-256 of a canonical record of
the schema (`atlas.kernel-execution.v7`), the backend, the runtime record and the
package version. A worker child started from the parent's `startup.json` computes
the same identity itself; the record does not carry it. The store keys the named
cooling, compaction, loading, flexure and transport operations by that identity,
the backend and the invocation inputs. A stored result is reused only when its
recorded identity equals the current one; otherwise it is recomputed.

A Debug restart can explicitly reuse a finished root after a reviewed shared
source edit. The driver checks the earlier live provider issue and grid, then
the workflow opener compares the stored collar and heat plan with the rebuilt
admission. A reviewed shared-home assignment adds exclusive
admission for protected moves. An interrupted move leaves a durable recovery
reference. The driver validates that reference, finishes the move and records
the active checkpoint before ordinary clients can enter again.

The diagnostic interval launcher leaves report-only profiling off by default.
Its `--run-profile` setting can select the existing stage checkpoints and
thread stack sampler. Checkpoint events record wall and parent-process CPU
durations, with memory observations at completed subsections. The stage reader
reconciles these events from the closed stream. Thread samples summarise stacks
in minute buckets. The external tree sampler records the guarded process and
its descendants. The launcher takes the exit from the outer guard after cleanup.
RAM admission, deadlines, scheduling and resource accounting
use the clocks already owned by those operations. Diagnostic launch words travel
alongside the compared command and leave its profile and execution identity intact.

The chain parent writes one timestamped `run.log` in each admitted journal
directory. It records launches, outcomes, reused steps, recorded conditions and
stops, with the guarded step's status where available. A resumed invocation
writes its own file. The journal, child streams and durable recovery records
remain the sources for resumption and investigation. A sidecar failure leaves
the reported journal and original exit available.

[KernelExecutor](../../src/atlas_tectonics/integration/parallel/execution.py) parallelises eligible
independent batches, preserving returned order. Small requests stay serial;
automatic execution normally uses at most two workers, four in-flight tasks and
one inner native thread. Process execution is explicit. Precursor point sampling
can share one plan's prepared indices and starting state among worker threads,
while its automatic cell route stays serial following measured overhead. Each
threaded precursor request builds its own bounded executor on the calling thread
and closes it before returning. A prepared plan therefore keeps no worker pool or
native-thread limit between requests, is not tied to the thread that first used
it, and can be closed from any thread once no call is active. Threaded requests on
one plan take turns: each uses several workers, but two never overlap. The
process-wide native-thread limit is set only while such a request runs, and a
request made while another live thread holds that limit is refused and leaves the plan
usable. The [execution contract](../OPTIMISATION_REFERENCE.md#3cr2-scaling-execution)
records this 1 October 2026 repair and its cost: the pool is rebuilt for each
threaded request. The prepared local-law evaluator
([PreparedRheology](../../src/atlas_tectonics/materials/constitutive_execution.py)) follows
the same rule when a caller selects threads; its normal route is serial. It differs
in one respect: an evaluation that overlaps another on the same plan is refused
instead of waiting its turn
([R3 execution notes](../OPTIMISATION_REFERENCE.md#3cr3-execution)).
The native-thread limit has one owning thread at a time, recorded as the thread
itself and not as its identifier, which the system reuses. Should that thread end
with an executor still open, any thread may close that executor, and the next
thread to take the limit reclaims it once every job the
ended thread had submitted is done; before the
same repair every other thread stayed refused for the rest of the process
([executor contract](../OPTIMISATION_REFERENCE.md#execution-reuse-delivery)).
Dependent physical timesteps are not independent jobs.

[WorkBudget](../../src/atlas_tectonics/integration/resources.py) admits estimated simultaneous
allocations before work and shares reservations between related owners.
Queue bounds, worker allowances, native-thread controls, cancellation and owner
closure prevent accidental unbounded execution. Accounted memory is not process
RSS: interpreters, libraries and caller-retained results require additional room.
[Combined-resource tests](../../tests/integration/test_combined_resources.py) and the
[recorded drill](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/comprehensive-resource-r1.json) distinguish the two.

The [module-wide W11 measurements](../OPTIMISATION_REFERENCE.md#w11-module-wide-linked-workflow-pass--24-september-2026)
compare complete matched requests: W01→W02 construction fell from 1.237829 to
0.928682 seconds; a three-output W05 sequence from 1.307060 to 0.970070 seconds.
W07 verifier reuse and checkpoint-copy removal have separate comparisons. The
protocol includes preparation, checks, output construction and closure, following
[PETSc's application-level profiling guidance](https://petsc.org/release/manual/profiling/);
PETSc itself is not required by these measurements. Different percentages cannot
be added or multiplied. GPU/MPI execution, general adaptive/distributed operators,
out-of-core solving and the six recorded advanced optimisation candidates remain
unestablished or deferred.

## W12: assemble, save and inspect supported results

### A real column workflow through Atlas's graph

[PreparedColumnAssembly](../../src/atlas_tectonics/mechanics/assembly.py) connects a
W01/W02-backed material state to W03 cooling/compaction and W04 elastic support.
Its inputs include the schedule, fixed reference, finite reservoir, allocation
and pressure policies, physical context and resource limits. Each interval uses
the current reservoir; support is the total response from the initial reference.
Initial surfaces inconsistent with the declared policies refuse.

[The W12 graph adapter](../../tools/run/w12_graph.py) registers this producer and a
read-only field consumer through the retained R11 contract, R24 executor and R12
cache. The consumer inspects actual arrays; it adds no downstream physics. W12
does not silently retarget R31's historical tectonics operation.

Exported fields keep their known/unknown meaning. When a regional snapshot has
no pressure datum, its normal stresses and the normal components of its boundary
tractions carry the same arbitrary pressure constant, so all of them are marked
`declared-gauge`; tangential tractions are unaffected. (Before 30 September 2026
the normal tractions were exported as ordinary known values.)

The native checkpoint is saved first, consumer arrays next, completion marker
last. Resume validates the committed prefix and computes missing outputs only;
gaps or missing dependencies refuse, including on graph-cache hits.
[Assembly](../../tests/integration/test_w12_assembly.py) and
[graph tests](../../tests/integration/test_w12_graph.py) compare complete direct, assembled,
clean and resumed results. The [assembly receipt](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/w12-assembly-r1.json)
records that historical integration evidence. The
[subsequent repair record](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/docs/CURRENT_EVIDENCE.md#historical-repair-qualification) separately covers
signed-zero export, initial-surface policy and ownership corrections.

### Export compatible fields without inventing a physical bridge

[Workflow ports](../../src/atlas_tectonics/integration/workflows/workflow_ports.py) describe 17 supported
output forms: regional material, columns, support, extension, three ocean/margin
forms, three W07 forms, joined W08, and three direct plus three dated-history
forms. Exports preserve arrays, units, support, owners, masks and provenance.
They require explicit world, snapshot, calendar, spatial frame, vertical reference
and scenario identities. Matching names do not transform coordinates or reconcile
incompatible physics. Ocean outputs additionally require their exact open native
owner for authentication.

Where a table lists its columns by name, it does so in one way on every route:
an ordered list with one name-and-unit row per column. Until the R7 repair
of 1 October 2026 the two ocean forms listed bare column names and kept the units
in a separate list, so a reader written for the support tables failed on them.
Their values did not change, but the published format did, so those two routes
are now named `w06-constant.v2` and `w06-history.v2`; a reader that selects by
route name must ask for the new names. The
[port tests](../../tests/integration/test_w12_ports.py) describe all 17 output forms and
check the row form wherever such a list appears.

[Publishing tests](../../tests/integration/test_w12_publishing.py) check full fields, native
bindings, frame refusal and value bits. A consumer export supports inspection and
exchange; native restart also requires original inputs, policies, schedule,
producer and checkpoint dependencies. The
[supported-route matrix](../W12_ASSEMBLY.md#supported-route-matrix) does not supply
the missing heterogeneous W06→W07 connection or W09 feedback.

### Manage jobs and view only saved physical states

[Managed jobs](../../tools/run/tectonics_job.py) wrap the same bounded column case
with immutable requests, process locks, cooperative cancellation and verified
resume. Repeating an ID cannot start duplicate work; altered inputs refuse.
A new job appears all at once: its request and first status are written into a
dot-named staging folder and renamed to the job ID, so a status or cancel call made
during submission finds no job or a complete one, never half of one (before the R4
repair a poll at that moment could make the ID permanently unusable). A poll holds
the job's lock only briefly, so the worker waits for it instead of refusing; until
the worker has the job, status shows it as submitted and a cancel made then is
kept. If the worker cannot take it, the job is recorded as interrupted and never
started, and resume starts it. A failed submission removes only the files it
created. Control files are compact JSON, refused before writing if they would
exceed the 64 KiB their own reader accepts
([managed-run rules](../W12_ASSEMBLY.md#managed-local-run-cancel-and-resume)).
A cancellation request is distinct from an acknowledged stop, and late
cancellation can arrive after verified completion. Committed outputs survive
interruption. [Worker tests](../../tests/integration/test_w12_job_worker.py) exercise these
boundaries; the [operational record](../W12_ASSEMBLY.md#managed-local-run-cancel-and-resume)
also preserves an actual Windows cancel/resume comparison. Its 5–64 columns,
three dates and finite budgets describe this example, not production capacity.

[Saved-result reading](../../tools/report/read_tectonics.py) and
[section viewing](../../tools/report/view_tectonics.py) use a temporary consistent store
snapshot without evolving the model. The catalogue reports saved/missing times;
selecting a time invokes full native verification. Ordered parcel grain volume
and void ratio reconstruct thickness and depth below the current sediment surface.
Signed support curves and their masks remain separate. This is neither absolute
topography nor interpolated history. [Section tests](../../tests/integration/test_w12_section_geometry.py)
check native ordering, reconstructed volume, units, slicing and unknowns. The
software basis is native checkpoint restoration and
[Python's SQLite backup interface](https://docs.python.org/3/library/sqlite3.html#sqlite3.Connection.backup),
not a new physical model. Browser presentation and whole-world generation retain
their own acceptance boundaries.
