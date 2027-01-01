# I04/I05 port record: the values that pass between motion and material state

This is the shared interface contract.
[Current state](../../docs/CURRENT_STATE.md#current-delivery-and-acceptance)
owns delivery and acceptance.
- **Conditions applied.** The coordinator's rulings on the decisions proposal, and its round-1 verification
  (3 October 2026), are written into this record.
- **Amendments.** Proposed changes from I05 or later stages go in their handoffs as amendments, not into a parallel
  adapter.
- **Retired ports.** P2, P3, P6, P7 and P9 were built only for I04b's reduced line belts, which are retired
  ([Retired code](../../docs/RETIRED.md)). Their record is in the
  [last published version](https://github.com/Atlantispy/atlas/blob/c9e05349fada3dbd346dbc1e3b6b59897788b1ff/tectonics/docs/I04_I05_PORTS.md). P1 and P5 remain.

The [integration plan](INTEGRATION_PLAN.md) asks I04 and I05 to "develop against one interface; complete their
coupled checks together rather than repeatedly designing adapters". This page is that interface.
- [I04_CAUSAL_START.md](I04_CAUSAL_START.md) explains how I04 uses it.
- The I03↔I05 transport port
  ([I03_SPHERICAL_NETWORK.md §7](I03_SPHERICAL_NETWORK.md#7-transport-port-i03--i05)) remains the record for moving
  material. Nothing here changes how material amounts are transferred.

## 1. Rules common to every port value

**One header.** Every value carries a `Header`
([`integration_ports.py`](../src/atlas_tectonics/integration/ports.py)) with these fields:

| Field | Meaning |
| --- | --- |
| `port` | P1 to P9; only P1 and P5 are issued. P4 is reserved: a P4 header refuses `unsupported` |
| `parent_state_id` | the accepted I02/I03 state the values belong to |
| `interval` | `(start_step, end_step, start_s, end_s)` |
| `endpoint_s` | the one time both sides evaluate at. `endpoint_s = start_s`, at the network's step and time (section 3, D-P3) |
| `network_id` | the I03 `network_id` (I03 uses `geometry_id` for its atlas, so the name differs) |
| `support_id` | the sha256 of a versioned support record bound to `network_id`. P1: the trace support `atlas.i04-trace-support.v1`, with its ordered points and sides. P5: the per-plate support `atlas.i04-plate-support.v1`, with the network's plates in order |
| `datum_id` | the sha256 of the shared datum record (pressure, compensation elevation, mantle density, gravity, reference temperature), or none for a value whose producer used no datum. P1 always needs one |
| `parameter_id` | the producer's model and parameter identity: the starting family's `family_id`, and the forcing's identity for P5 |
| `frame_id` | the network's frame, meaning the axes every vector in the value is expressed in. The declared mantle frame is those axes. A mantle label is kept only as a kinematic description |
| `owner`, `producer` | the stage responsible, and its route |

**Other rules:**
- **Units.** Each port's field names fix its units (SI, listed below), and the units are recorded in its identity.
- **One common endpoint** (CM-05, "properties from one endpoint state").
- **Owned, immutable arrays.** Values are frozen copies, never aliases of a caller's buffer. The identity is the
  sha256 of the canonical record, followed by every array's descriptor and bytes, as for I03 records.
- **Unknowns are explicit.** A required value that is unknown or absent refuses. It is never read as zero.
- **Values, not transfers.** A port never debits or credits an account. Material, mass, enthalpy and slab inventory
  move only through the I02 ledger and the I03 transfer, once.
- **Interval exchange records.** I04 port values are bound to `parent_state_id` and `network_id`.
  - Binding them to the I03 `motion_id` that consumes them is not done: P5 values do not carry it.
  - They are **not** entries in the I02 quantity catalogue. A catalogue edit changes `CATALOGUE_ID`, which every
    stored state carries, and would make stored sphere states unrestorable. Such a migration is a Codex or owner
    decision.

**Refusals.** Every port refusal raises `PortRefused`, a `TectonicsError`. It has one `.code` per refusal. When the
refusal wraps an I01 `REFUSED_*` code, a kernel message or a header field, that goes in `.detail`. The two P1
consumers (the starting family's producer and the D1 balance) use the same code for the same fault.

| Code | Meaning, and the faults that map to it |
| --- | --- |
| `missing value` | a required field, column, name or interval value is absent or not finite (`detail` names it) |
| `stale identity` | the header names a different parent state, interval, network, frame, datum, forcing or support from the one the consumer holds; `detail` names the field (`parent_state_id`, `interval`, `network_id`, `frame_id`, `datum_id`, `parameter_id`, `support_id`) |
| `incompatible support` | the values are not on the support the consumer evaluates: a P1 `support_id` that differs from the trace support's, a support that is not a trace support (`detail = support`), or a point index. A P5 `support_id` mismatch is `stale identity`, because P5 is checked field by field against its balance |
| `unit mismatch` | reserved. Units are fixed by field names in Part A, so no Part A path produces this code |
| `unresolved column` | the producer could not say which material occupies a support point |
| `unsupported` | a port, regime, field, source or value this record does not admit. `detail` carries the I01 code or reason |

## 2. The ports

| Port | Direction | Support | Owner and timing | Refusal codes |
| --- | --- | --- | --- | --- |
| **P1 columns** | I05 → I04 | **Trace support**: the midpoint of every plate-boundary edge, twice (left, then right) | I05; Part A uses authored or starting-family columns, labelled as such. Evaluated at `endpoint_s = start_s`. | `missing value` (blank or invalid name, or unmatched water fields), `unresolved column` (no declared column or a point marked unknown), `stale identity` (`detail = datum_id` when the mantle reference density disagrees with the family columns), `unsupported` (kernel message in `detail` or `REFUSED_CORE_PLACEMENT_ABSENT` for finite rigidity) |
| **P4 belt and basal state** | I05 → I04 | — | reserved | `unsupported` |
| **P5 motion** | I04 → I05, via I03 | the per-plate support | I04. Issued only by `integration_driving.motion_port` from a solved balance, at `endpoint_s = start_s`, `omega` held over the interval (explicit) | `missing value` (a balance bound to no parent state and interval; a plate without a value); `stale identity` (any header field that differs from the balance, `detail` names it); `unsupported` (a Part A endpoint not at the start of the interval). Deforming-region velocities have no field |
| **P8 force-driven sides** | I04 → I05 | strip sides | I04 or I09; **not issued in v1** (no admitted open-base strip exists) | each `I01_BASAL_CLOSURE` refusal maps to `unsupported` with the I01 code in `detail`, for example `REFUSED_SIDE_INFLOW`, `REFUSED_UNIT`, `REFUSED_OVERDETERMINED_COMPONENT`, `REFUSED_INCOMPATIBLE_NORMAL_FLUX`, `REFUSED_PRESSURE_NULLSPACE` and `REFUSED_LOCAL_FIELD_UNSPECIFIED` |

**P1 columns.**
- Per support point, layers bottom to top: `thickness_m` (m), `reference_density_kg_m3`, `alpha_per_k` (1/K),
  `bottom_temperature_k` and `top_temperature_k` (K). This is the `I01_GPE` representation. The port
  sets no layer limit; the separate gravity check `tools/check/check_i01_gpe.py` keeps its own limit of 32.
- Supply optional `water_depth_m` with a nonblank `water_source` string of at most 256 characters.
  An absent or invalid label with depths gives `missing value` with detail `water_source`.
  A label without depths gives `missing value` with detail `water_depth_m`.
- Reference mass and effective load are derived and reported separately.
- The GPE kernel refuses an anomaly above 0.1 or negative mantle fill. Water depths are used only when the Airy regime is chosen. With no regime they are ignored, and `finite` is refused.

**P5 motion.**
- `omega_rad_s` (rad/s) per plate, in the network's axes.
- `frame_id` and the D1 `balance_id`.
- The evaluation label "explicit, single evaluation at the start of the interval; no temporal-accuracy or convergence
  claim".
- **Binding.** The header must match the balance it carries, including the datum (none exactly when the balance used
  none). The fields checked are:
  - parent state;
  - interval;
  - network;
  - per-plate support;
  - frame;
  - forcing.
- **Rotations for I03** are taken from the P5 value, so the stage duration is the P5 interval's.
- Rigid material velocity is `omega × r`.

**P8 force-driven sides.** Side velocities `v_L, v_R >= 0` (m/s) from the D1 balance, for admitted open-base strips.
Not issued in v1: no open-base strip is admitted.

**Regional reactions.** Their work has its own `regional_reaction_w` line, outside `driving_w`. Power is outside the
digest, so `balance_id` and `forcing_id` do not depend on it.

The package codes P1 and P5 (`Columns`, `TraceSupport`, `PlateMotion`). P8 is not issued.

## 3. Decisions the record fixes

### D-P2. Mapping I04 supports to I05 material points

- **Area terms** use I03 faces: the measured area and closed-form second moments of each face. A material-dependent
  area coefficient, such as basal drag `D`, is supplied per face. Part A supplies per-plate scenario values.
- **GPE uses only plate-boundary traces.** The GPE torque on a rigid plate is a boundary integral
  ([I04_CAUSAL_START.md, R4-2](I04_CAUSAL_START.md#r4-2-gpe-on-the-sphere)). So P1 is evaluated at each boundary
  edge midpoint, on both sides, for the material occupying that point.

**Part A.**
- The starting-family P1 producer resolves trace points from its continuous polygons at the initial state, for the
  shared datum.
- Authored controls use boundary faces that each hold a single cohort.

**After any I03 advance, for a P1 producer that reads an I03 state (I05).** It must refuse `unresolved column` for a
trace point whose adjacent face holds several cohort pieces whose material at that point it cannot place.
- This is a rule for that producer. It is **not coded in Part A**, which has no such producer.
- An area-weighted average of per-piece `U` is not a default.

The earlier `fv-cell-mean` columns and split material traces are [retired](../../docs/RETIRED.md).

**The lasting fix is not I05's:**
- it belongs to I04.1, through faces that conform to material contacts, or to an I03 amendment that adds sub-face
  geometry. Lagrangian material-point histories are the third option;
- it is flagged as a probable blocker for runs of more than one interval, and is the main open owner decision. Under
  relative motion, history splits make pieces per face grow quadratically (I05 §4).

**P4 (ruling of 4 October 2026).** R-6, the belt state, is deferred to I05b/I07. P4 stays reserved and refuses
`unsupported`.

### D-P3. Coupling at the common endpoint

- **Part A is an explicit start-of-interval evaluation.** `endpoint_s = start_s`, at the network's step and time: P1
  is evaluated at the parent state, D1 is solved there, and `omega` is held constant over the interval.
- **Label.** Every Part A balance and P5 value carries the label "explicit, single evaluation at the start of the
  interval; no temporal-accuracy or convergence claim". That label cites the contract's unmet split-error and
  convergence requirement (§2), not a breach of CM-05. Any chaining of intervals in Part A carries the same label.
- **I09** owns the final multi-region convergence.

## 4. Persistence and later requirements

- **Saved D1 records.** Histories saved by the retired belt route carry a `driving` record with each interval. They
  still open: I05 keeps the record as plain data, bound into the interval's identity, and nothing solves it again.
- **Per-piece `kappa`.** I03 keys intensive content by cohort, but increments can vary within a cohort. When two
  pieces of one cohort merge into one receiver, their `kappa` can be neither averaged nor kept.
  - **Resolved by I05a** (ruling I05-2): one raw history per cohort. Divergent increments are committed only after
    the I03 history split of the same interval (`I03_SPHERICAL_NETWORK.md` §7).
  - The flow is two-pass: advance without splits; take the increments per endpoint piece; split; advance again;
    commit once per sub-cohort.
  - Without the split, the update refuses `history divergence`.

## 5. What the record does not do

- It does not move material, create inventory or replace the I03↔I05 transport port.
- It does not make P3 an I05 product. Thermal thickness cannot manufacture an elastic core.
- It does not admit a healing law or a pore-pressure evolution law.
- It does not supply a D5 water producer. A source label alone does not establish scientific provenance.
- It does not decide I05's transport or constitutive content. I05 writes those against this record.
