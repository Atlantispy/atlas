# I04: a declared starting family and plate driving on the evolving sphere

**I04 reviewed, repaired and accepted for its declared reduced-model scope, 4 October 2026.**
- The coordinator's rulings on the decisions proposal (3 October 2026) are written in below. They approved the
  proposal with conditions and replaced the boundary-kind rule, first by F6 and then, after F6 proved degenerate
  on the development seeds, by F6′.
- **Part B (I04b) is retired.** Its reduced line belts (I04.3) and their endpoint feedback (I04.4) had no caller
  outside their own tests. The solved three-dimensional region now returns boundary resistance
  ([resolved region](how-it-works/06-physical-integration.md#solve-a-three-dimensional-region-and-return-its-resistance)).
  The method, controls and results, including the failed controls, are in the
  [last published version](https://github.com/Atlantispy/atlas/blob/c9e05349fada3dbd346dbc1e3b6b59897788b1ff/tectonics/docs/I04_CAUSAL_START.md). See [Retired code](../../docs/RETIRED.md).
- [Current state](../../docs/CURRENT_STATE.md) owns delivery status. This page explains the method and what its
  checks establish.

This document covers
[I04 in the integration plan](INTEGRATION_PLAN.md#i04--causal-starting-world-and-motionboundary-producer):
- the port record shared with I05 (P0, [I04_I05_PORTS.md](I04_I05_PORTS.md));
- a declared family of starting states on I03's network, independent of sampling resolution (I04.1);
- the D1 torque balance on that network, driven by gravitational potential energy (GPE) from the same columns and
  datum as support, with slab pull declared or explicitly omitted (I04.2).

**The route is `d1_reduced_known_forcing_v1`:** a reduced force balance under authored, labelled forcing.
- It is not the contract's `coupled_generated_candidate_v1`, which "must remain unavailable as a completed generator
  while D2/D6 … lack their required physical closure".
- A D1-driven interval enters I03 as an ordinary `prescribed_history_v1` motion. Its I04 balance record is the only
  D1 provenance.
- Prescribed rotations remain a separate reference mode (UR-01).
- A balanced torque does not validate a force law or show realistic Earth motion.

## 1. What this adds, in generation order

1. **Declare the starting family**
   ([`integration_family.py`](../src/atlas_tectonics/integration/family.py)). From a seed and a scenario (radius,
   initial plate count, initial continental fraction, range), it builds:
   - continental and oceanic provinces as continuous spherical polygons;
   - columns, and geotherms applied once;
   - inherited weaknesses, initial slabs and unknown ocean-history masks;
   - a plate layout that consumes that structure;
   - one I03 network, its material at a chosen sampling level, and an initial I03 state.
2. **Hand columns to the driving balance** ([`integration_ports.py`](../src/atlas_tectonics/integration/ports.py)).
   P1 columns are evaluated at the plate-boundary trace points. Those are the only columns the rigid-plate GPE torque
   needs.
3. **Solve the plate torque balance** ([`integration_driving.py`](../src/atlas_tectonics/integration/coupling/driving.py)).
   - One `3P` system combines each plate's basal resistance, its GPE torque, a declared slab pull or omission, a
     rigid mantle rotation, labelled authored torques, and an optional linear interface resistance.
   - Reported separately:
     - every term;
     - the residual;
     - the power account;
     - the net rotation;
     - the motion carried by the plate-boundary GPE partition.
4. **Return motion.** The result is a P5 value, issued only from the solved balance and bound to its parent state,
   interval, network, frame, forcing and datum. The finite stage rotations for an I03 `Motion` are taken from that P5
   value, so their duration is its interval. I03 advances the network only within its supported kinematic
   classes.
## 2. Research decisions

### R4-1. D1 on changing spherical geometry

The equations are the selected law `atlas.plate-torque-resistance.v1` (I01 contract §3), unchanged:

```text
M_i omega_i + interface reactions = b_i
M_i = int_A D (|r|^2 I - r r^T) dA                         [N m s]
b_i = int_A r x (t_drive + D v_m) dA + oint r x f_drive dl  [N m]
```

**Exact second moments, with no quadrature.** Take a region of the unit sphere bounded by great-circle arcs
`a -> b`, with the region on the left and every arc **strictly shorter than pi**. Then:

```text
int n n^T dA = (2 A I - sum_edges (c s^T + s c^T))/6,  s = a + b,  c = ((b - a) x a)/(1 + a.b)
```

- **Derivation.** On the unit sphere, `Laplacian_s(n_i n_j) = 2 delta_ij - 6 n_i n_j`. Integrate this over the
  region and apply the divergence theorem. On a great-circle arc the outward conormal `nu` is constant, and
  `int_arc n ds = (a + b) tan(theta/2)`.
- **The exact rewrite** `tan(theta/2) nu = ((b - a) x a)/(1 + a.b)` (ruling A1.1). Writing `b x a` as
  `(b - a) x a` avoids cancellation on short and thin edges. Evaluated directly, the relative error grows like
  eps/A: 2.7e-8 on a face 1e-5 rad wide.
- **Area.** `A` is I03's own measured area of the face (`_measure`). `trace(S) = A` holds identically, and a face that
  only rides with its plate keeps its moment bit for bit. Faces are measured in plate-local coordinates and rotated
  into the sphere's axes as `F S F^T`.
- **Orientation guard per ring** (ruling A1.3): `(1/2) sum_e theta_e p_e . c_anchor`, with
  `p_e = (a x b)/|a x b|`.
  - It must be positive for the outer ring and negative for each hole. I03 stores holes clockwise, and the formula
    then applies unchanged.
  - A reversed ring refuses. Neither `trace(S) = A`, nor the octant diagonal, nor an eigenvalue range detects a
    reversed ring. The octant off-diagonals (+1/3) do.
- **Plate resistance.** A face with basal drag `D_f` contributes `D_f R^4 (A_f I - S_f)`. A plate's `M_i` is the sum
  over its faces.

**Rounding bound** (ruling A1.4, derived for this kernel). The analytic shapes keep the 1e-11 relative gate: the
octant, lunes of arcs shorter than pi, a hemisphere of at least 3 arcs or 4 octants, and the sphere, each compared as
a full matrix. Per-face comparisons instead use an absolute elementwise bound, derived as follows. Take `u = eps/2`
and follow one edge to first order:
- `d = b - a` is correctly rounded: `u|d|`.
- The cross product adds `6u|d|`.
- `q = 1 + a.b` carries `3u + uq`.
- Then `|x| = |d| cos(theta/2)` and `q = 2 cos^2(theta/2)`.
- The quotient, `s = a + b` and the outer product each add first-order terms.
- Symmetrising doubles them.
- Edge accumulation adds `(n_e - 1)u` per unit edge term.

So the edge sum `E` satisfies

```text
|dE| <= eps [ sum_e (7/cos(theta_e/2) + 1.5/cos^2(theta_e/2) + 4) |b - a| + (n_e + 1) sum_e |b - a| ]
|dS| <= C7(face)/3 + (|dE| + eps sum_e |b - a|)/6
```

- `C7` is I03's measure bound. If it is undefined, the comparison fails closed.
- Comparisons between perturbed inputs add `3.4 n_e delta`, the Lipschitz term of the same derivation, for vertex
  displacements `delta`. That covers rotated inputs, and I03's C10 band of `68 eps` between plate copies and shared
  positions.
- A rotation of `S` adds `6 eps |S|`.
- The edge part is verified exactly, against rational arithmetic on the same binary64 inputs, on 200 random faces
  from 1e-7 to 0.5 rad, including slivers.

**Interfaces** (ruling A2).
- The optional linear interface (a verification option) is `B = k R^3 (theta I - N_arc)`, assembled as
  `[[B, -B], [-B, B]]`, as in the I01 control.
- The arc moment `N_arc = int_arc n n^T ds` is
  `a a^T (theta/2 + sin 2theta/4) + t t^T (theta/2 - sin 2theta/4) + (a t^T + t a^T) sin^2(theta)/2`, with
  `t = unit((a x b) x a)`.

**Reduction and solve coordinates.** Edge products, face tensors, weighted basal
entries and signed interface blocks retain their existing binary64 products, then
use one `math.fsum` per component. Pressure and GPE contributions are reduced
separately for each plate and each boundary jump; oriented slab and regional
reaction terms keep their original signs and force-kind order. Net rotation uses
the same rounded geometry/rate terms.

The prepared plate order is geometric: each plate is keyed by its least face key,
and a face key contains its sorted stored vertex-coordinate triples, including
holes. In that declared frame, both axes of the matrix and the matching force
rows are gathered together. Ordinary and complete Newton calculations use those
physical axes, then restore the published network slots. Native mode columns and directed pair rows retain their authored meaning;
a generic mode matrix is not mistaken for a plate matrix.

The partition sensitivity reuses the physical matrix already used by the accepted solve; each one still solves its own
RHS. Prepared maps and accepted residuals are reused; live gather scratch is charged to existing reservations without
raising a cap.

**Frame and nullspace.**
- Every plate needs `D > 0`, which makes `M` symmetric positive definite and anchors the declared mantle frame.
- The solve reproduces the retained gates:
  - symmetry within `1e-13`;
  - `lambda_min > 0`;
  - condition number at most `1e12`;
  - relative residual at most `1e-11`.
- An ill-conditioned or relative-only resistance refuses. Nothing removes a nullspace, and net rotation is never
  subtracted.

**Regional reduction and return.** The same physical plate rows follow free or
constrained exterior Schur elimination, authored global modes, reconstruction,
residuals, work and their error bounds. Exterior basis rows follow their physical
plates; basis columns remain the declared modes. Full matrix/force/mode arrays
and returned rates, torques, constraints and diagnostics retain their public
network/exterior axes. Separated pressure-datum operands are contracted as issued,
not recovered by subtracting two large rounded reactions.

The retained external three-plate matrix/rate/moment qualification fixtures and
numerical negatives pass.
The original one-exterior free-Schur oracle and affected Strength comparison also
pass within their own source scope: both outer outcomes return after eight
iterations with equal mapped histories, rates and 96 piece/layer records. The
earlier Strength failure and fixture-lease setup failure remain failures. This
original evidence is reused within its source scope; it is not rerun or relabelled
as execution of the operator-reuse successor.

Three later retained regional cases were actually executed on that frozen
successor and independently accepted: a global basis with physical A/B rates
linked in two authored modes; a single exterior A-z constrained Schur solve;
and separated pressure-datum reconstruction at means 0, 5 and 1,000,000 Pa.
Both positive within-arm oracles and complete mapped outputs pass. The datum
case preserves zero-mean absence, mean-invariant native velocity and all four
nonzero-mean corrupted-force rejections. Its initial balance names each sphere's
own parent, while native solve/reconstruct keeps the retained fixture's original
current-parent token. Separated forces and their bounds are compared directly.

Those runs use their original frozen external control. A separately
source-reviewed, unexecuted maintenance successor removes a duplicate datum-input
comparison and two repeated helper digest reads while retaining startup
verification, truthful observed origins and the existing origin comparisons.
This is external-control maintenance, with no production method change or new
numerical result. The encoding distinguishes signed zero, but the three cases
contain no negative-zero discriminator. They are not a two-exterior reversal,
current-pose or owned-heat replay, stored two-interval proof, real product/bulge
discriminator, actual combined package or scientific acceptance.

**Mantle forcing.** Part A admits only a declared rigid mantle rotation `omega_m`, whose term is `M_i omega_m`
exactly. A general mantle velocity field refuses as unsupported.

**Reported with every balance:**
- each force term per plate;
- the solve residual;
- the omitted terms, **per item**, each in its own list: every trench whose slab pull is the declared omission
  (`omitted_slabs`; with no slab term at all when every trench is omitted), every boundary without an interface
  coefficient or regional reaction (`omitted_interfaces`), and every plate without an authored torque
  (`unauthored_plates`). A missing force stays visible, never a silent zero;
- the label "explicit, single evaluation at the start of the interval; no temporal-accuracy or convergence claim";
- **power**, by the exact identity (ruling A5.3, form ii), evaluated per face and per interface edge, independently
  of the block matrix:
  `omega . tau_known = sum_f D_f int |v - v_m|^2 dA + sum_e k int |dv|^2 ds + sum_f D_f int (v - v_m) . v_m dA`.
  The last term is the power delivered into the mantle. `tau_known` is every applied torque except the mantle
  traction.
  - **Closure criterion (approved in rounds 1 and 2).** The reported closure is
    `|lhs - rhs| / max(|omega . tau_known|, basal + interface + |to mantle| + |omega . M omega_m|)`, held to the
    existing `1e-11`.
  - **Round 2** added the mantle-traction power `|omega . M omega_m|`, which the round-1 scale omitted. Exact balances
    with a mantle rotation and a small authored torque had reported closure up to 1e-2.
  - **Why this scale:** the rounding of a summed identity grows with the magnitudes of its terms, not with their net
    sum. An exact balance whose driving power is small next to the dissipation and mantle terms would otherwise
    appear to fail. Independent quadrature agrees to 3.1e-16.
  - **History:** this normalisation was introduced after a failing run. An independent verifier showed the earlier
    `|driving|` scale reporting up to 2e-8 for an exact balance. It is declared here as the criterion.
- **net rotation:** `omega_net = (sum_i J_i)^-1 sum_i J_i omega_i`, with `J_i = int_{P_i} (|r|^2 I - r r^T) dA`.
  This is the least-squares rotation of all plate motion; it is a diagnostic. It uses the sum, not `8 pi R^4/3`, so
  it is exact for any plate set (ruling A5.1).
- **the drag challenge:** `D -> 2D` halves `omega - omega_m` only when the interface coefficients double too, or when
  there are none (ruling A5.4).

**Ownership, frame and reuse.**
- A boundary receives a reduced interface resistance or a declared regional replacement, never both. Declaring both
  refuses (`double ownership`).
- The forcing is declared in the network's own axes.
  - A forcing that carries axis-dependent vectors (authored torques, a mantle rotation, regional reactions) must name
    the network's frame, or it refuses (round 2).
  - An axis-free forcing (drag, `L0/L`, slabs, `k`) may omit the frame. Any forcing that names another frame refuses.
- The mantle frame is those axes, kept only as a kinematic label, so P1 and P5 for one network carry the same frame.
- The assembled resistance is reused only under its full identity (the network, per-plate drag and interface
  coefficients). A mismatched one is refused (contract §9).

### R4-2. GPE on the sphere

The retained stencil ([I01_GPE.md](I01_GPE.md)) assumes "a smooth, resolved column field". This page uses an
equivalent boundary-integral form, which handles discontinuities explicitly.

**Identity.** For any field `U` on the sphere, `int_P r x grad_s U dA = oint_dP U (r x nu) ds`. Each `e_k x r` is a
divergence-free (Killing) field, so `(e_k x r).grad U = div(U e_k x r)`. The GPE torque on a rigid plate therefore
depends only on `U` along its boundary. Jumps inside the plate are included exactly, as distributions.

**Discretisation** (ruling A3.1).
- On a great-circle edge, `int (r x nu) ds = R^2 (b - a)` for an edge counter-clockwise about the plate, because
  `n x nu = dn/ds`. No `tan` or conormal is evaluated.
- With `U_e` the column anomaly at the edge midpoint, the traction `-(L0/L) grad_s U` gives
  `-(L0/L) R^2 U_e (b - a)` on the edge's left plate. It gives the opposite on the right plate, for which the edge
  runs clockwise.
- A uniform field gives zero torque on every plate up to rounding, because the sum telescopes.
- `U` is the anomaly from the reproduced I01 column kernel (`g[q - m^2/(2 rm)]`) at one shared datum, the D5 datum.
  There is no separate ridge push.

**Plate-boundary trace** (ruling A3.2).
- The trace is `U_L + w (U_R - U_L)` with `w = 1/2`: the **symmetric partition, a declared convention**.
- **Justification:** it is the limit of a regularisation that is even about the plate boundary itself. A
  regularisation centred off the boundary gives any `w` in (0, 1), so no stronger claim is made.
- A single-valued trace makes the two sides' contributions cancel exactly. The lithosphere's internal GPE torques
  then sum to zero, where one-sided traces would leave the jump unowned.

**Published sensitivity** (rulings A3.3 and A3.4). Each boundary reports
`J_b = dtau_L/dw = -(L0/L) R^2 sum_e (U_R - U_L)(b - a)`, with `nu_L` the left plate's outward conormal; `tau_R`
changes by `-J_b`. The exact half-unit partition response is
`delta_omega_b = M^-1 (J_b on L, -J_b on R)/2`, from one back-solve.
The peak speed is `max |delta_omega| R`.

In the reviewers' check, `|J_b|` reached twice a plate's whole GPE torque, so torque alone understates it. Rigid-plate
torques at weak or broken boundaries receive `V` through the same trace, which answers `I01_WATER_GPE.md` §11 and
`I01_ELASTIC_CORE.md` §11 for Part A. The boundary's reduced or regional mechanics owns only the deviatoric reaction.

**Order and the exact control** (ruling A4).
- With `N` equal edges on the equator and the I01 field `h^2 = h0^2 + A n_x`, the per-edge sums give
  `torque_y = -(L0/L) c pi R^2 sin(pi/N)/(pi/N)`. The constant part sums to zero.
- The relative error `1 - sin(pi/N)/(pi/N)` is the I01 stencil's own error formula with `delta = pi/(8 order)`.
- `N = 32, 64, 128` therefore reproduces the `i01-gpe-r1` errors, and the existing `<1e-3` and `(3.8, 4.2)` gates
  apply unchanged.
- The control keeps the I01 control's `alpha = 0` and uniform 1000 K, recorded in the case file.

**Water.**
- Dry columns come first.
- Water-loaded traces are admitted only in the zero-rigidity (Airy) regime, as the dry kernel with water appended as a
  top layer (`rho_w`, `alpha = 0`, `T_ref`). This is exactly `I01_WATER_GPE`'s structural limit.
- Water depths come only from a declared source: in Part A, a labelled test input. Rock lighter than water is refused.
- **Finite rigidity refuses:**
  - without a declared elastic core, by MC-07;
  - with one, because no spherical flexure producer exists yet (I08).

### R4-3. Slab pull and mantle forcing in the first controls

These are owner-level choices, decided by the coordinator for Part A.
- **Known-forcing controls** declare the slab-pull omission explicitly, as the reduced omission.
  - It is recorded per trench in the balance's `omitted_slabs`. When every trench is omitted there is no slab term,
    and `slab_pull` is not in the forcing's whole-term `omitted` list.
  - One convention applies to every omission. The forcing's `omitted` list names only terms omitted as a whole (a
    network with no trench declares `slab_pull` there). Each per-item omission is recorded in the balance in its own
    list: trenches in `omitted_slabs`, boundaries in `omitted_interfaces`, and plates without an authored torque in
    `unauthored_plates`.
- **One control includes attached-slab pull** from a declared initial slab (a labelled test input):
  - The line force is `f = C g S n` (N/m), with `S = int (rho_slab - rho_m) dA_section > 0` (kg/m) for a dense slab.
  - With each trench edge ordered counter-clockwise about the **subducting** plate (ruling A5.2), the torque per edge
    is exactly `C g S R^2 (b - a)`, and the plate moves toward the trench.
- **Refusals:**
  - A trench with neither a slab nor a declared omission refuses (`missing force`).
  - A slab on a boundary that is not a trench refuses.
- There is no universal slab length.

### R4-5. Material inputs versus scenario assumptions

| Coefficient | Class | Part A value and status |
| --- | --- | --- |
| Crust reference density | material input (library) | basalt 2650, gabbro 2950, granite 2650 kg/m³ (`material_library`) |
| Lithospheric-mantle reference density | **derived** (ruling P6.1) | `rho_ref = rho_m/(1 - alpha (T_base - T_ref)) = 3431.8 kg/m³`, with the datum's `rho_m = 3300 kg/m³` at `T_ref = 293.15 K` and `T_base = 1573.15 K`. This avoids a density jump at the base of the lithosphere: library peridotite at 3190 would flip the sign of thermal-root buoyancy and make slabs buoyant. A compositional jump is allowed only as an explicit, provenanced assumption |
| Thermal expansivity | material input with **no admissible library value** (the library has only 20–100 °C secants, none for peridotite) | `3.0e-5 /K`, labelled "scenario assumption; the library has no admissible instantaneous expansivity". Inherited citation: `i01_transitions_v1.json` attributes 3e-5 to Clennett et al. (2023) Table S1. It is a standard value, not newly read. The 0.1 anomaly cap still refuses beyond support |
| Conductivity, heat production (continental geotherm) | material inputs; heat production missing | the existing New World scenario values `k = (2.5, 2.5, 3.3)`, `H = (1e-6, .25e-6, .02e-6)` |
| Ocean thermal model | material and scenario | the existing `ocean_profile` (kappa 1e-6, k 3.3, 273.15 K to 1573.15 K) |
| Seed, radius, plate count, continental fraction, epoch | scenario (IN-01) | exact starting controls |
| Inherited ages, assumed thermal ages, weaknesses, initial slabs, `omega_m` | scenario (IN-02) | sampled by the family, or authored in controls, each with an origin |
| `D = eta_a/H_a`, `L0/L`, interface `k_ij` | scenario (IN-03) | the I01 control values: `D` 6.25e14 and 6e14 Pa s/m, `L0/L` 1, `k` 1e21 Pa s. Authored, not Earth calibration |
| Slab transmission `C` and section anomaly `S` | scenario (IN-02/IN-03) | **new authored values** for the slab control: `C = 1` (no reduction, the upper limit; its challenge moves it to 0.5) and `S = 2e12 kg/m` |
| Datum, water | scenario (IN-07) and the D5 owner | the I01 GPE case datum; water depths only as labelled test inputs |

**Declared v1 limitation: one datum for families** (round-2 decision).
- v1 starting families exist only on the 3300 kg/m³ / 293.15 K datum. Their slabs, columns and I03 material are all
  built on it.
- `family_columns` requires both `mantle_density_kg_m3 == 3300` and `reference_temperature_k == 293.15` exactly. Any
  other datum is refused (`stale identity`, `datum_id`), never rebuilt.
- So a twin datum with a different `T_ref`, whose derived mantle-lid density happens to agree, cannot silently
  reinterpret the crust densities.
- The D1 kernel itself takes any valid datum; only the family columns are limited. Adding a datum to the family
  request is a later follow-up.

**Source (newly consulted, 3 October 2026).** The relevant methods of
[Clennett et al. (2023)](https://www.nature.com/articles/s41598-023-37117-w) were consulted through the publisher page:
the slab pull, GPE, mantle drag and residual torque equations (Eqs. 1, 4–8). Supplementary Table S1 and the authors'
code were not obtained.
- **Not adopted:** their fitted Earth coefficients (C ≈ 0.2–0.25, D ≈ 6.4e14 Pa s/m, a 700 km slab length), and their
  present-day residual as a pass threshold. That residual follows from fitting to observed motion.
- **Contrast:** the paper reports no discretisation convergence check. Here, exact controls (section 4) bound the
  residual's numerical part, so an omitted force can be told apart from numerical imbalance.

### R4-6. The declared starting family

See section 3.

### R4-7. When the balance is evaluated

The balance is an explicit start-of-interval evaluation (port record D-P3).

### R4-8. Package ownership of the tool-resident I01 helpers

No tool was moved or edited in Part A; ten then-current receipts bound those tools.
- **Reproduced in the package**, each with the same equations and arithmetic order:
  - `Datum` and `columns` (from `check_i01_gpe.py`);
  - `solve_torque` (from `check_i01_closures.py`), which now also returns its residual;
  - `stream_seed`, the New World structure draw, `continental_profile` and `ocean_profile`.
- **Compared with the tools directly by tests:** outputs must be bitwise equal, with the same refusals. One type
  deviation is recorded: a floating-point overflow in `columns` refuses as `DrivingRefused`.
- **Closed-form moments** are checked against the tool's `drag_matrix` on its own exact point rules.
- **A later move** of the tool helpers into the package, with the tools re-exporting them and the ten receipts
  reclassified, is a proposal for Codex.

## 3. The starting family (I04.1)

`atlas.i04-starting-family.v1` is a labelled initial-condition prior with origins. It is not mechanics, and not an
appearance objective. A seed and the scenario determine it. The sampling level changes only how plate interiors and
boundary edges are sampled.

**Supported plate counts are 4 to 52 in v1** (ruling C2.1).
- N of 3 or fewer, and site sets on one great circle (antipodal Voronoi vertices, edges of pi), refuse by name.
- New World admits 2 to 52, so N = 2 and 3 are a recorded v1 gap.

**Streams.** The New World seed streams are reproduced (`stream_seed`).
- Geology reads `continental_structure`, `crustal_structure` and `thermal_structure`. It never reads the plate count
  or the sampling level.
- Plate sites read `plate_layout`.
- Every predicate that can change declared geometry is evaluated on the continuous polygons, never on the mesh or on
  pieces (ruling B1.2):
  - ocean-site rejection;
  - anchors;
  - sutures;
  - kinds;
  - slab columns;
  - trace columns.

**Provinces.**
- **Shape and placement.** The minority crust type forms provinces on the majority background.
  - f = 0.5 belongs to the oceanic-background branch, as in `_footprints`.
  - Each province is a star-shaped polygon of 64 vertices in a gnomonic chart at its centre, with lobes (harmonics
    2–5) and an aspect stretch.
- **Size.** Bisection fixes each province to its exact target area, within `2e-11`, inside an 80° cap. If the
  cap-limited area falls below the target, the province refuses by name: "outside the fixed shape envelope".
- **Area shares.**
  - The fragment-share parameter takes its share of the minority area for fragments, and the majors take the rest.
  - Within each group, `A_k = A_floor + (A_group - n A_floor) w_k/sum w`, with seeded weights.
  - Below the floor, fragments are dropped first, then majors. If a single province remains and the minority area is
    below `A_floor`, the world refuses (RD-05 option A).
- **Placement.**
  - Provinces are placed largest first, uniformly on the sphere.
  - A placement is rejected if it overlaps an earlier province. The test uses I03's exact spherical intersection on
    fan triangles.
  - At most 64 attempts are made, then the world refuses. There is never a seed retry.

| Parameter | `default` (declared prior) | `wide` (opt-in, recorded) |
| --- | --- | --- |
| major provinces | 3–7 | 1–12 |
| fragments | 0–6 | 0–16 |
| fragment share of the minority area | 0.02–0.10 | 0–0.30 |
| size weights | `exp(ln4 (2u-1))` | `exp(ln8 (2u-1))` |
| aspect | 1–3 | 1–6 |
| lobe amplitude | 0–0.30 | 0–0.45 |
| column-scale floor `k` | 1 | 0.5 |

**RD-05 floor** (ruling C1, a coordinator decision under the owner's delegation).
- **Definition.** `A_floor = pi (k H_max)^2`, where `H_max` is the declared scenario maximum column depth, 150 km. It
  is not the realised deepest column.
- **k = 0.5 is aspect ratio 1:** the province's equivalent diameter equals the deepest column depth.
- **What a 1-D column loses.** For a cylinder of radius `kH` in a slab of thickness `H`:
  - lateral relaxation time divided by vertical is `(pi k/2.405)^2`: 0.43 at k = 0.5 and 1.71 at k = 1;
  - in steady state the centre keeps `1/I0(pi k)` of the lateral contrast: 0.58 and 0.18.
- **Labels.** Every k < 1 province is labelled as one where the 1-D geotherm is not representative even at its centre.
- **Scope.** The floor bounds the equivalent radius only. Elongated or lobed provinces are narrower locally: the minor
  semi-axis is 0.41 kH at e = 6, and lobes reach a minimum radius factor of 0.0625.
- **No other effect.** The wide range never widens the requested fraction, which the family takes exactly. It is never
  used unless requested. Its name and parameters enter the family's identity and labels.

**Columns.** Continental columns reuse the existing New World scenario ranges (`NEW_WORLD_STRUCTURE`):
- crust 30–45 km;
- lithosphere 110–150 km;
- upper-crust share 0.45–0.60;
- inherited formation age 400–3000 Ma;
- the steady geotherm `k_i T'' + H_i = 0`, applied once.

**Densities.**
- Crust densities come from the library.
- The lithospheric-mantle density is derived from the shared datum (R4-5): `rho_ref = rho_m/(1 - alpha (T_base -
  T_ref))`.
- **A declared v1 limitation** (round-2 decision; R4-5). v1 families exist only on the 3300 kg/m³ / 293.15 K datum.
  - `family_columns` takes the shared Datum and requires both `mantle_density_kg_m3` and `reference_temperature_k` to
    match exactly. Otherwise it refuses (`stale identity`, `datum_id`).
  - A twin datum with another reference temperature, whose derived density happens to agree, is refused too.
  - It also checks each delivered mantle-lid density against the datum's derived one.
  - It refuses rather than rebuilds, because the slabs and the I03 material were built on the family's datum. A
    compositional jump at the base of the lithosphere is never silent.
  - Adding a datum to the family request is a later follow-up.

**Column bounds** (round 1). The table's 0.04 K bound belongs to the table only. Each delivered column records a
derived column-level bound, `max_l M_l h_l^2/8` plus the node error, with `M_l` the geotherm's curvature bound in
sublayer `l`.
- **Ocean sublayers follow the ocean's own geotherm** (0.1.0.dev702, #138). Within each rock layer, the sublayers
  take equal shares of `2 (T - T_surface)/(T_base - T_surface) + z/L`, so they are thin where the temperature changes
  fast. There are 30 in all. The basalt and gabbro get at least one each, and rock boundaries stay exact.
  - Two passes then move the interior boundary temperatures, so that each sublayer's linear mean comes close to the
    finite plate's own mean. The node error is the largest total move.
  - On 185 sampled columns (10–120 Ma, crust 6.2–8.0 km) the largest departure from the finite-plate geotherm is
    1.5 K, and the largest error in a sublayer's mean is 0.04 K. With ten equal sublayers per rock layer, the largest
    departure was 17.4 K.
  - Belt strength at fixed slip, with stand-in flow laws, is about 0.046% off at worst on those columns, against a
    reference of 320 mantle and 40 crust panels. It was up to 4.2% off. The effect on a coupled result has not been measured.

**Ocean history.**
- Formation age is **unknown** and masked. There is no single background age and no nearest-ridge age.
- The thermal state is a separate declared assumption: one assumed thermal age per plate's ocean, 10–120 Ma
  (`ocean_profile`).
- The family reports how much material rests on assumed histories (CM-02).

**Weaknesses, slabs and land.**
- **Weaknesses.** Up to two inherited sutures cross each major continental province, each with an origin and unknown
  strength (IN-04).
  - Each suture is a great-circle chord between two outline vertices `i` and `j`.
  - Its span `j − i` lies in `[K/4, 3K/4]` with `K = 64`, a declared scenario prior approved in round 1: neither
    side of the chord keeps less than a quarter of the outline, so no sliver part forms.
- **Initial slabs.** One initial slab per trench, with a seeded length (default 100–600 km; wide 0–1200 km).
  - `S = length × int rho_ref alpha (T_base - T(z)) dz` over the subducting column's lithospheric mantle. That equals
    the contract's `int (rho_slab - rho_m) dA` only under the derived-density rule.
  - The integral is evaluated as a trapezoid on the mantle-lid sublayer boundaries. Its derived offset bound,
    `sum_l rho alpha (M_l h_l^3/12 + e_node h_l)`, is recorded with each slab. The largest sampled offset from the
    continuous profile is 0.003%.
  - Crustal buoyancy is a declared omission.
- **Land.** Dry land is unknown. Crust type is never relabelled as land, because no D5 producer exists.

**Boundary-inheritance rule** (ruling F6′; a labelled prior; kinematic only; not mechanics).
1. **Sites in proportion to crust area.** `n_a = floor(N s + 1/2)` sites belong to the minority crust type, where
   `s` is its area share: f, or 1 − f under the swap.
   - It is evaluated exactly on the rational value of the binary64 f, rounding half up, so ties are exact on that
     binary value. The swap symmetry holds for every f whose complement 1 − f is exact in binary64. A tie test and a
     swap-symmetry test cover it (round 1).
   - When both types exist, `n_a` is clamped to [1, N − 1].
   - The other `N − n_a` sites are free, drawn in the background crust.
   - **Why:** sites drawn at a common density give Voronoi cells of equal expected area. Allocating sites by area
     share therefore keeps the expected plate size independent of crust type. The rule uses only N and f, the exact
     controls, and needs no new number.
2. **Anchors fill the minority slots first.** Provinces of the minority crust type, majors and fragments alike,
   in descending declared target-area order, anchor one site at their area centroid. Exact target-area ties compare the stored centroid, then the stored chart centre, in the declared sphere axes. The key is `(-target_area_sr, tuple(centroid), tuple(centre))`; it does not reorder upstream province or first-suture generation. That is continents when f <= 0.5 and oceanic provinces under
   the swap. The rule encodes the prior "strong continental lithosphere nucleates plates".
   - A sutured anchor gives two sites, but only while two of the `n_a` slots remain, and with no offset number (round
     1 ruling).
     - The suture's great circle divides the province into two sides. A side may be more than one piece, where the
       circle cuts the outline more than twice; "the larger side" is the union of the pieces on that side.
     - The first site is the area centroid of the larger side. The second is its mirror across the circle,
       `g − 2 (g.p) p`.
     - The boundary between the mirrored pair therefore lies on the suture.
     - **Both sites take the province's crust type**, wherever the mirror lands (round-2 ruling, option 1). This is
       the F6′ rule that an anchored site takes its province's type; the crust under the site does not decide it. A
       test covers mirrors that land in ocean.
   - Slots the anchors cannot fill get **minority-drawn** sites, uniform inside minority crust, which are not anchors.
3. **Free sites** are uniform on the sphere and rejected inside minority crust. Every site, including anchors, both
   mirrored suture sites and minority-drawn sites, must be at least `2 k H_max/R` from every other.
   - Each site has at most 64 attempts, and then the world refuses.
   - A suture whose mirrored pair would be too close is skipped as a site generator and recorded.
4. **The swap (f > 0.5).** The roles swap: oceanic provinces anchor, and free sites are drawn in continental
   crust.
5. **Plates** are the spherical Voronoi cells of the sites.
   - Every boundary is a great-circle arc with a declared origin.
   - The plate count is exact by construction.
   - Bit-equal Voronoi vertices refuse by name. v1 does not merge them into a junction of degree 4 or more. There is
     no minimum-edge-length policy, which would be a new underived number. Short-edge frequencies are reported
     instead.
6. **Kinds.** Each plate takes its site's crust type: anchored sites (both sites of a mirrored pair included) and
   minority-drawn sites take the minority type, free sites the background type.
   - continental against oceanic: trench, with the oceanic-site plate subducting;
   - the same type on both sides: ridge (f = 1/2). Between two continent-bearing plates this is an Atlantic-type
     ocean basin;
   - **except** the bisector edge of a mirrored suture pair: transform with no carrier, an inherited weakness.

**Rules this replaced.**
- **The proposal's midpoint rule** was rejected because the crust is the same on both sides of almost every edge:
  0 trenches in 2,533 edges.
- **F6, which classified sides by anchor type,** let anchors fill every slot. Three of eight wide development worlds
  then had only transforms, and three of eight default worlds had no ridge.

**Consequences, recorded** (rulings F6 and F6′):
1. A carrier-less transform locks its two plates in I03. Under F6′ it occurs only at suture bisectors.
2. A ridge needs a Supply for each opening side.
3. **No family world is advanced with D1 output in Part A.** Generic Voronoi vertices are junctions of three lines,
   which I03 refuses without a supplied `JunctionPath`. This is not worked around.
4. Slab pull exists only at these labelled continental|oceanic trenches.
5. A "ridge" between plates with assumed uniform ages has no young axis. Its GPE comes from per-plate contrasts in
   `U`, not from ridge push.

**Sampling.**
- **Edge points.** Edges up to 120° use `t = k/2^L` and one reversal-symmetric expression,
  `(sin((1-t) theta) a + sin(t theta) b)/sin theta`, with the stored Voronoi vertices as endpoints. Shared points are
  therefore bitwise equal across levels.
- **Longer edges** are generated by rotating the start vertex about the edge pole `unit(s_i - s_j)`, with an
  exactly verified off-plane bound. An edge whose point bound would exceed I03's 64 eps attachment band refuses by
  name.
- **Interior.** Each plate is fanned from its site in `2^L` rings.
- **Material pieces** come from exact intersections with the province fan triangles, with the background as the
  remainder.
  - A face wholly inside a province is assigned whole.
  - Each face therefore closes exactly, with no negative remainder.

**Rounded cohort shares and the physical remainder.** On each face the family
reduces the already rounded positive outline-area contributions once per cohort
with `math.fsum`. In an exact maximum-share tie, the remainder recipient has the
least pair of positions: the least vertex over every positive contributing
outline, and independently the least stored chart centre over those same
outlines. The two minima may come from different provinces. Unique maxima and
background paths require no position scan; tied outlines cache their key only
within the construction. The measured-minus-other-shares formula, individual
stock products, output order and exact footprints remain unchanged.

The selected producer's positive fan and exclusion of positive-area province
overlap distinguish the final chart-centre keys; shared least vertices are
allowed. No duplicate-centre check or ambiguity refusal is added. The two old
source arms fail all three selected sum/tie/placement controls in retained
external qualification fixtures while the candidate passes. A retained measured face has an exact tie with a `0.0009765625 m2`
residual, assigned to the same physical recipient in both candidate names.
The source-only scan correction preserves the three affected stored payloads,
stocks and footprints. These are isolated controls: the supplied non-associative
sum operands are not clipping measurements, and seeded-world frequency,
first-suture/two-slot execution, fresh-interval constructor reach, restart,
joined behaviour and runtime savings remain unqualified.

## 4. Controls and what the checks establish

The controls and their criteria were fixed in `tectonics/src/atlas_tectonics/_fixtures/cases/i04_controls_v1.json` and approved, with the
conditions above, before running. Results are in section 5.

| Control | Criterion | Establishes |
| --- | --- | --- |
| Closed-form moments: octant, split lunes, hemisphere and sphere, as full matrices; tool `drag_matrix` parity on its exact rules | `1e-11` relative (existing) | the basal and interface operators are exact |
| Per-face covariance, additivity, holes, moved networks | the derived absolute bound (R4-1), whose edge part is verified exactly | exactness at rounding level on I03 faces, including thin ones |
| Orientation guard | reversed rings and counter-clockwise holes refuse | the moment cannot silently flip sign |
| D1 closures control on I03 faces: analytic `omega`, power, frame rotation, `2D -> omega/2` (with `k` doubled), zero drive, repeat | `1e-11`; exact zero; bitwise | signs, nullspace and frame, torque and power, as in the retained control |
| Mantle rotation: plates co-move with the mantle; `2D` halves `omega - omega_m` | `1e-11` | the `D v_m` term and its power account |
| GPE two-hemisphere exact solution, `N = 32, 64, 128` | finest error `< 1e-3`; ratios in `(3.8, 4.2)`; equal to `1 - sinc(pi/N)` and to the `i01-gpe-r1` errors within `1e-12`; cancellation and work `< 1e-11` | GPE from columns on I03 geometry at the existing gates |
| Uniform `U`; a jump field | zero torque; global cancellation `< 1e-11`; `J_b` and `delta_omega_b` reported | the single-valued trace and its published sensitivity |
| Linear challenges: `L0/L -> 2 L0/L`, `C: 1 -> 0.5`, `D -> 2D` | the change equals `M^-1 delta tau` within `1e-11` | LS-I04 force-parameter challenges move the solution in the derived direction |
| Slab pull | exact torque; at every trench edge midpoint the subducting plate moves into the overriding plate, for both subducting sides; other plates exactly at rest | attached-slab pull toward the trench, and the declared omission |
| Refusals | named codes | no missing force read as zero; no double ownership; frame refusal; stale and unknown columns; water regimes |
| I03 hand-off | a driven sector plate advances; a general-axis drive at the polar triple junctions is refused by I03 | D1 output enters I03 only within its supported classes; no junction law is invented |
| Family: declared geometry at two levels | bitwise, on a record that excludes the level | the continuous geometry is independent of sampling |
| Family: per-plate and continental areas at two levels | the range-limited C7 at both levels, plus `1e-12 mu_f` per face, plus the per-edge boundary term | areas are independent of resolution up to rounding |
| Family: exact controls | plate count exact; fraction within `2e-11` plus the occupancy term, against `4 pi R^2` | starting controls, with no correction step |
| Seed-41 repeat | the layout differs when only the continental fraction changes | structure is an actual input to the layout |

**Case H (description only, development seeds)** reports morphology at 100, 250 and 500 km, and the boundary
kinematics from D1 motion. It also reports:
- the shares of trenches, ridges and transforms;
- refusal rates;
- short-edge frequencies;
- torque shares per term (GPE, slab, drag), so that initial diversity is not mistaken for driving physics.

**These checks do not establish** realistic Earth motions, generated events, morphology acceptance (case H), I09
coupled convergence, planetary runtime or Linux behaviour.

## 5. Results

Executed in the scratch candidate on Windows/CPython 3.12.14, on 3 October 2026, after approval. These are
the dated candidate results; later review and reduced-scope acceptance are
recorded at the top of this document. They are not a new current-source receipt.

**D1 and GPE** (`test_i04_driving.py`, 35 tests OK, with the round-2 fixes):
- **GPE two-hemisphere control.** Relative rotation errors of the north plate at `N = 32, 64, 128` (the test asserts
  the maximum over both plates, which agrees to about 1e-15):
  - 1.6056069643815e-3, 4.0154685032067e-4 and 1.0039578385910e-4;
  - each equals `1 - sinc(pi/N)` to about 1e-15 (the declared tolerance is 1e-12);
  - refinement ratios 3.99855 and 3.99964;
  - `|omega_y|` of 2.5592e-17, 2.5623e-17 and 2.5631e-17 rad/s, the `i01-gpe-r1` values;
  - global GPE cancellation and power closure at or below 3.5e-16.
- **D1 closures control on I03 faces.** `omega` equals the `i01-controls-r1` values to 2.5e-16 (relative norm), with
  work 406413337.597 W:
  - basal dissipation 258064739.98 W;
  - interface dissipation 148348597.62 W;
  - closure 0.0.
- **Rounding bound.** The derived edge-sum bound held on all 200 random faces. The worst observed error was 0.041 of
  the bound.
- **Authored slab control** (`C = 1`, `S = 2e12 kg/m`). The subducting plate moves toward the trench at 111 mm/yr;
  the other plates stay exactly at rest. These are authored values, not an Earth comparison.
- **Mantle rotation with a small authored torque** (round 2). With `mantle_omega` from the case file and authored
  torques down to 1e14 N m, the closure stays within `1e-11` once the mantle-traction power is in the scale.
- **I03 hand-off.**
  - A plate driven about the world axis advances through `T.advance`.
  - A general-axis drive at the polar three-plate junctions is refused by I03, as expected.

**Port record** (`test_i04_ports.py`, 13 tests OK). Header identities, the reserved P4, column ownership, unknowns,
the water-source rule, P5 refusals, and (round 2) the field each refusal names and NumPy seconds.

**Reproductions** (`test_i04_equivalence.py`, 6 tests OK; plus the family parity tests). `Datum`, `columns`,
`solve_torque`, `stream_seed`, the structure draw, `continental_profile` and `ocean_profile` are bitwise equal to the
tools, with the same refusals.

**Starting family** (`test_i04_family.py`, 37 tests OK, with F6′ and the round-1 and round-2 fixes):
- **C-7.** The declared geometry is bitwise equal at levels 1 and 2 on every development and declared review world
  that built.
- **C-8.** The largest per-plate area difference was 1.1e-4 of its bound on the development worlds, and 1.5e-4 on the
  declared review worlds. The review worlds include 10 N = 4 worlds with a rotation-built edge over 160° (the
  longest 177.7°), and N = 30 and N = 52 worlds.
- **C-9.** `|f_realised - f|` was at most 1.1e-16 against a bound of 2.1e-11, including 28 worlds under the f > 0.5
  swap. The plate count was exact.
- **Seed-41 repeat.** Changing only the continental fraction from 0.30 to 0.40 moves plate sites by up to 309 km, so
  structure is an actual input to the layout.
- **Paths exercised:**
  - minority-drawn sites (N = 52, and N = 30 under the swap);
  - suture-derived site pairs (20 of the 73 development-world sutures became mirrored pairs);
  - the exact `n_a` ties;
  - mirrored suture sites that land in ocean, which keep the province type (round 2);
  - datum refusal, on each field alone and on a twin datum (round 2);
  - named budget refusal.

**Mutation proof.** Each of 36 deliberate defects makes its named test fail (scratch `mutate_d.py`). There are 25 in
the driving kernel and ports, and 11 for the round-2 checks in the driving kernel, ports and family datum and site
rules.
- Four tests were strengthened in the first pass, until every defect was caught.
- In round 1 the slab test was rewritten to check velocity into the overriding plate at every trench midpoint, on
  both subducting sides. The old assertion could not fail, and it missed a reversed slab torque (mutation D20).
- In round 2 the datum test gained a T_ref one ulp above 293.15 with the density exactly 3300. It derives the same
  mantle-lid density, so only the exact T_ref comparison refuses it. The first version of the test missed a
  density-only gate (mutation D32).

**Case H: initial diversity on development seeds 1–8** (N = 12, f = 0.35, level 1, F6′; description only, no
acceptance).

| Range | Built | Trench/ridge/transform per world (of 30 edges) | Plate area fractions | Torque shares GPE / slab / drag |
| --- | --- | --- | --- | --- |
| default | 8 of 8 | 16/14/0, 14/14/2, 17/11/2, 14/14/2, 15/14/1, 16/13/1, 11/17/2, 15/13/2 | 0.023–0.206 | 0.04–0.09 / 0.44–0.48 / 0.47–0.48 |
| wide | 6 of 8 (seeds 5 and 8 refused: outside the 80° shape envelope) | 17/13/0, 15/13/2, 17/12/1, 13/15/2, 18/11/1, 14/14/2 | 0.018–0.208 | 0.02–0.05 / 0.46–0.49 / 0.48–0.49 |

**Metrics.**
- **Torque share** of a term is `sum_p |tau_term,p|` divided by the same sum over GPE, slab pull and the basal-drag
  reaction `M_p omega_p`. Drag balances the driving terms, so its share is close to one half.
- **RMS plate speed** is `R sqrt(mean_p |omega_p|^2)`, taken over plates.
- **Area-weighted RMS surface speed** is `sqrt(sum_p omega_p . J_p omega_p / (4 pi R^2))`.

**Sites and short edges.**
- Every world that built has `n_a = 4`: 4 anchored sites, no minority-drawn site, and 8 free sites.
- No default world has zero trenches or zero ridges.
- The shortest boundary edges are 16 km (default seed 4) and 26 km (default seed 8). Three default worlds (seeds 4,
  5 and 8) have edges shorter than the column scale `k H_max`. These are reported, not refused (ruling C2.3).

**D1 runs.** They used:
- GPE from the family columns;
- basal drag of 6.25e14 Pa s/m;
- the family's declared slabs, with a labelled `C = 1`.

**Outcomes:**
- **Power.** Every solve closed power to 2.1e-16 or better.
- **Speeds.** RMS plate speeds are 117–443 mm/yr; area-weighted RMS surface speeds are 92–341 mm/yr. With these
  authored coefficients, slab pull gives 83–96% of the driving torque. The speeds describe the authored inputs, not
  Earth.
- **Partition.** The trace partition can move a plate by up to 51 mm/yr.
- **Net rotation.** Slab pull, an external force, gives net rotations of 0.09–0.67 deg/Myr. GPE alone gives none,
  because its torques cancel.
- **B1 boundary kinematics** at 250 km, from the D1 motion:
  - opening 36–53% of boundary length;
  - shortening 36–58%;
  - shear-dominated 4–21%.

  These describe how the D1 motion relates to the labelled kinds. They are not a check of them.

**Independent verification.** Four verifiers worked on a read-only copy, each trying to break the code by running
it, and a skeptic reproduced or refuted each finding. They confirmed nine findings, all now fixed:
- **Already superseded:** the copy still followed F6, so its kind and anchor findings were already met by F6′.
- **Regression tests added for the rest:**
  - **P1 binding:** P1 columns are bound to the datum, the network frame and the start of the interval.
  - **P5 binding:** P5 is bound to its balance.
  - **Read-only record:** the issued balance's mappings cannot be changed.
  - **Power closure:** it is measured at the scale of the identity's terms.
  - **Named refusals:** the Airy regime without a declared water density refuses by name.
  - **Port refusals:** refusals on consuming a port carry `PortRefused` codes, with the I01 code in `detail`.
  - **Anchor order:** anchors are the largest provinces first, fragments included.

  Each test failed before its fix and passes after it. Five other findings were refuted, because the rules do not
  require the behaviour they expected.

**Coordinator verification, round 1** (3 October 2026). It confirmed the physics independently, and required fixes to
tests, declarations and binding:
- a slab-direction test that could not fail;
- the derived suture sites and the declared suture span;
- the datum-bound mantle density;
- P5 bound to its balance;
- the forcing frame;
- per-item omissions;
- named refusals and consistent codes;
- the `test:` water source;
- added tests (C-9 under the swap; C-7 and C-8 on long-edge and N = 4, 52 worlds);
- documentation corrections.

All are applied above. The round-1 addendum in the handoff lists each fix.

**Coordinator verification, round 2** (3 October 2026). It required:
- a forcing frame that is mandatory for axis-dependent vectors;
- the mantle-traction power in the closure scale;
- the province crust type for both mirrored suture sites, and the "larger side" declaration;
- named refusals for a wrong `columns_port` type and for non-numeric or overflowing coefficients;
- the exact two-field v1 datum gate;
- wording and number corrections.

All are applied above. Each new or extended test was run and seen to fail before its fix, with two exceptions:
- The mirror-type test already passed, because F6′ gives anchors the province type. It stays as a guard (mutation
  D33).
- The datum test's one-ulp `T_ref` case was added after the fix. It fails against the round-1 gate (mutation D36).

Case H was re-run on the round-2 code and is unchanged apart from timings.

**Measured cost.** One cold run and warm repeats in a fresh process, on Windows/CPython 3.12.14. No other Python or
Atlas desktop process ran, but Codex desktop processes were present.

| Workload | Cold | Warm | Peak traced memory |
| --- | --- | --- | --- |
| Starting family, N = 12, level 1 (240 faces) | 0.66 s | 0.66 s | 2.0 MB |
| Starting family, N = 12, level 2 (960 faces) | 1.80 s | 1.84 s | 6.0 MB |
| D1 operator assembly, family level 1 / level 2 | 26 ms / 126 ms | 26 ms / 126 ms | — |
| GPE traces (120 / 240 trace points) | 0.4 ms / 0.7 ms | 0.3 ms / 0.6 ms | — |
| Balance with the prepared operator reused | 1.4 ms / 2.1 ms | 1.3 ms / 1.9 ms | — |
| Dense `3P` solve (36 unknowns) | 0.07 ms | 0.07 ms | — |

- **Operator reuse.** Reusing the prepared operator removes 95% of a level-1 balance's time: 27.3 ms down to 1.4 ms.
  The operator is reused only while its network and resistance identity are unchanged.
- **Where the time goes.** Most of the family's time is I03's network construction.
- **After round 1.** Re-measured on the round-1 code: 0.67 s and 1.83 s cold, with peaks of 2.1 MB and 6.0 MB. That
  is unchanged within 2%.
- **Interactive limits.** New World's interactive limits (1024 cells, 256 MiB, 120 s) are quoted for information
  only; they are not a promise for evolved worlds.

## 6. Limits and what remains

- **The family is a prior, not a mechanism.** Its province shapes, anchors and kinds are labelled scenario
  assumptions. Physical boundary evolution belongs to later stages.
- **I03 junction classes.** I03 advances junctions only in its supported kinematic classes, or with a supplied
  `JunctionPath`. No family world is advanced with D1 output in Part A, and no junction-direction law is invented. The
  regional velocity bridge refuses every motion with junction paths.
- **Explicit interval.** `omega` is solved at the start of the interval and held over it, with no temporal-accuracy
  or convergence claim. I09 owns final coupled acceptance.
- **Trace partition.** The symmetric partition at plate boundaries is declared, and `J_b` and `delta_omega_b`
  publish its sensitivity. An admitted interface law would replace it.
- **Mixed faces after an advance.** A P1 producer that reads an I03 state (I05) must refuse `unresolved column` for a
  trace point whose adjacent face holds several cohort pieces it cannot place. This is a rule for that producer; Part A
  has no such producer and does not code it. The lasting exact fix is conforming
  faces (I04.1) or sub-face geometry.
- **Finite-rigidity water loading** is refused until an elastic core and a spherical flexure producer exist.
- **Plate count.** N = 2 and 3 are not supported by the v1 family. At sampling level 0, I03 refuses some small-N
  worlds on chart conditioning; levels 1 and above build them.
- **Column representation.** Family P1 columns have 30 sublayers, each linear in temperature (the port's `I01_GPE`
  representation, at most 32 layers). This is a bounded, declared discretisation, approved in round 1.
  - Ocean columns depart from the finite-plate geotherm by up to 1.5 K, and the slab section anomaly differs from the
    continuous profile's by up to 0.003%. Both are the largest over 185 sampled columns, not a proof for every age.
  - Older oceans have one sublayer in each crust rock, so they carry no temperature curve inside it.
- **One datum for v1 families** (a declared limitation, round-2 decision; R4-5). v1 families exist only on the
  3300 kg/m³ / 293.15 K datum, and `family_columns` refuses any other datum, matching both fields exactly. Adding a
  datum to the family request is a later follow-up.
- **Budget.** A request beyond the resource budget (for example N = 30 or 52 at level 3 under 256 MiB) refuses by
  name (`BUDGET_EXCEEDED`). It never escapes as an unnamed error.
- **Containment prefilter.** The `1e-12` margin of the float prefilter in province containment is declared as a
  conservative filter that decides nothing: the exact integer signs decide.
- **Short edges.** Voronoi edges as short as 16 km occur and are reported, not refused (no minimum-edge-length rule).
- **Slab column.** The slab of an F6′ trench uses the oceanic-site plate's ocean column, even where the trench crosses
  continental crust. That is consistent with the rulings, and it is a labelled prior.

## 7. Evidence effects

- Adding three package modules changes the whole-package execution identity.
- At I04a: `i02-workflow-timing-r10` binds the existing package files. Its execution identity was not checked by
  `check_current_evidence.py` (retired with `tectonics/evidence/` in #111), so adding new modules did **not** make that check fail; its staleness was proposed as
  an explicit register reclassification. `i01-finite-admission-r8` was unaffected at I04a.
- **Original integrated delivery (with I05a and I04b):** `check_current_evidence.py` (retired in #111) failed both `i01-finite-admission-r8` and
  `i02-workflow-timing-r10`, through I05a's edits to `integration_clock.py`, `integration_ledger.py` and
  `integration_transfer.py` (I04b changes none of them).
- New World `current=True` regeneration of older saves reports `SOURCE_MISMATCH`. Plain loading is unaffected.
- Original receipt bytes have not been rewritten.

## 8. Sources

**Inherited:**
- the I01 physical contract, closure matrix, GPE, water GPE, elastic core, weakening and transitions method pages;
- the I03 method page;
- the New World structure, thermal and layout pages;
- `i01_transitions_v1.json`'s attribution of alpha = 3e-5.

**Newly consulted (3 October 2026):**
- **Clennett et al. (2023), methods** (R4-5).
- **The ASPECT continental-extension cookbook** (documentation build 3.2.0-pre), for one convention only: inherited
  weakness is kept separate from newly accumulated strain and declared with zone geometry and seed. Nothing else from
  it is used. It is a prescribed-extension Cartesian example, not a starting-state producer, and it is not installed.
